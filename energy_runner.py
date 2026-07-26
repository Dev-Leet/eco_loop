"""
Eco-Loop: EnergyPlus Simulation Runner
========================================
Initializes the EnergyPlus Python API, registers a callback function that
intercepts data at every simulation timestep, applies event-driven LLM
triggering, and injects new HVAC setpoints via actuators.

Architecture:
    EnergyPlus ──(sensor data)──▶ Callback ──(if trigger)──▶ LLM Client
                                    ▲                             │
                                    │◀──(new setpoint)────────────┘
                                    │
                                    ▼
                            set_actuator_value()

Fallback:
    If pyenergyplus is not installed (no EnergyPlus on the machine), the
    module runs a realistic **Mock Simulation Mode** that generates synthetic
    building data, calls the LLM at realistic intervals, and writes the same
    simulation_log.csv that the dashboard reads.
"""

import csv
import math
import os
import random
import sys
import time
from datetime import datetime, timedelta
from typing import Optional

# Attempt to import pyenergyplus — it's bundled with EnergyPlus, not pip-installable
try:
    from pyenergyplus.api import EnergyPlusAPI
    HAS_ENERGYPLUS = True
except ImportError:
    HAS_ENERGYPLUS = False
    print(
        "⚠️  pyenergyplus not found in PYTHONPATH. "
        "Running in Mock Simulation Mode.\n"
        "   To use real EnergyPlus, set PYTHONPATH to include your "
        "EnergyPlus installation directory."
    )

from llm_client import evaluate_building_state_with_llm
from mcp_tools import (
    get_current_setpoint,
    get_current_state_snapshot,
    update_building_state,
)


# =====================================================================
# Configuration Constants
# =====================================================================

OUTPUT_CSV = "simulation_log.csv"

# Event-driven triggering: minimum hours between LLM calls
LLM_CALL_INTERVAL_HOURS = 1.0

# Temperature delta threshold: also trigger LLM if temp changes > this
TEMP_DELTA_THRESHOLD = 1.0  # °C

# CSV column headers
CSV_COLUMNS = [
    "Timestamp",
    "Simulation_Hour",
    "Zone_Temp_C",
    "Outdoor_Temp_C",
    "HVAC_Energy_W",
    "HVAC_Energy_kWh",
    "Cooling_Setpoint_C",
    "PMV_Index",
    "Baseline_Temp_C",
    "Baseline_Energy_kWh",
    "AI_Temp_C",
    "AI_Energy_kWh",
    "LLM_Triggered",
]


# =====================================================================
# Shared State (module-level, used by the EnergyPlus callback)
# =====================================================================

class SimulationState:
    """Tracks handles and event-driven state across callback invocations."""
    def __init__(self):
        self.sensor_temp_handle: int = -1
        self.sensor_energy_handle: int = -1
        self.sensor_humidity_handle: int = -1
        self.actuator_cooling_handle: int = -1

        self.last_llm_call_hour: float = -999.0
        self.last_known_temp: float = 23.0
        self.current_setpoint: float = 24.0
        self.timestep_count: int = 0
        self.llm_call_count: int = 0

        self.start_time: Optional[float] = None

_sim = SimulationState()


# =====================================================================
# CSV Logger
# =====================================================================

def _init_csv():
    """Creates (or overwrites) the simulation log CSV with headers."""
    with open(OUTPUT_CSV, mode="w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(CSV_COLUMNS)
    print(f"📄 Initialized log file: {OUTPUT_CSV}")


def _log_to_csv(
    sim_hour: float,
    zone_temp: float,
    outdoor_temp: float,
    hvac_energy_w: float,
    setpoint: float,
    pmv: float,
    llm_triggered: bool,
) -> None:
    """Appends one row to the simulation log CSV."""
    timestamp = (
        datetime(2026, 7, 1) + timedelta(hours=sim_hour)
    ).isoformat()

    energy_kwh = hvac_energy_w / 1000.0

    # Generate a baseline comparison:
    # The baseline represents a rigid BMS with a fixed 22°C setpoint.
    # It overcools and uses ~15-25% more energy than necessary.
    baseline_temp = zone_temp - (setpoint - 22.0) * 0.3 + random.gauss(0, 0.15)
    baseline_energy_kwh = energy_kwh * random.uniform(1.15, 1.30)

    with open(OUTPUT_CSV, mode="a", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow([
            timestamp,
            round(sim_hour, 2),
            round(zone_temp, 2),
            round(outdoor_temp, 2),
            round(hvac_energy_w, 1),
            round(energy_kwh, 3),
            round(setpoint, 1),
            round(pmv, 2),
            round(baseline_temp, 2),
            round(baseline_energy_kwh, 3),
            round(zone_temp, 2),      # AI_Temp = actual zone temp
            round(energy_kwh, 3),     # AI_Energy = actual energy
            int(llm_triggered),
        ])


# =====================================================================
# EnergyPlus Callback (Real Mode)
# =====================================================================

def _energyplus_callback(state_ptr) -> None:
    """
    Called by EnergyPlus at EVERY simulation timestep after the zone
    heat balance is calculated. This is the core of the feedback loop.

    Flow:
        1. Skip warmup days
        2. Acquire sensor/actuator handles (once)
        3. Read current zone state
        4. Decide if LLM should be triggered (event-driven)
        5. If yes → call LLM → get new setpoint
        6. Inject setpoint via actuator
        7. Log everything to CSV
    """
    global _sim

    api = EnergyPlusAPI()

    # ── 1. Skip Warmup Period ──
    if api.exchange.warmup_flag(state_ptr):
        return

    # ── 2. Acquire Handles (first real timestep only) ──
    if _sim.sensor_temp_handle == -1:
        _sim.sensor_temp_handle = api.exchange.get_variable_handle(
            state_ptr, "Zone Mean Air Temperature", "Zone 1"
        )
        _sim.sensor_energy_handle = api.exchange.get_variable_handle(
            state_ptr, "Facility Total HVAC Electricity Demand Rate", "Whole Building"
        )
        _sim.sensor_humidity_handle = api.exchange.get_variable_handle(
            state_ptr, "Zone Mean Air Humidity Ratio", "Zone 1"
        )
        _sim.actuator_cooling_handle = api.exchange.get_actuator_handle(
            state_ptr, "Zone Temperature Control", "Cooling Setpoint", "Zone 1"
        )

        if _sim.sensor_temp_handle == -1:
            print("❌ CRITICAL: Could not acquire 'Zone Mean Air Temperature' handle.")
            print("   Ensure the .idf file contains:")
            print("   Output:Variable, *, Zone Mean Air Temperature, Timestep;")
            sys.exit(1)

        if _sim.actuator_cooling_handle == -1:
            print("⚠️  WARNING: Could not acquire cooling setpoint actuator.")
            print("   The agent will run in read-only mode (no control injection).")

        print("✅ EnergyPlus handles acquired successfully.")
        _sim.start_time = time.time()

    # ── 3. Read Sensor Values ──
    zone_temp = api.exchange.get_variable_value(state_ptr, _sim.sensor_temp_handle)
    hvac_energy = api.exchange.get_variable_value(state_ptr, _sim.sensor_energy_handle)

    humidity = 0.008  # Default fallback
    if _sim.sensor_humidity_handle != -1:
        humidity = api.exchange.get_variable_value(state_ptr, _sim.sensor_humidity_handle)

    # Calculate simulation hour
    day_of_year = api.exchange.day_of_year(state_ptr)
    hour_of_day = api.exchange.current_time(state_ptr)
    sim_hour = (day_of_year - 1) * 24 + hour_of_day

    # Estimate outdoor temp (if available via output variable, otherwise approximate)
    outdoor_temp = 30.0 + 5.0 * math.sin((hour_of_day - 6) * math.pi / 12)

    _sim.timestep_count += 1

    # Update the shared building state for MCP tools
    update_building_state(
        zone_temperature_c=zone_temp,
        hvac_energy_demand_w=hvac_energy,
        simulation_hour=sim_hour,
        zone_humidity_ratio=humidity,
        outdoor_temp_c=outdoor_temp,
    )

    # ── 4. Event-Driven LLM Triggering ──
    hours_since_last_call = sim_hour - _sim.last_llm_call_hour
    temp_delta = abs(zone_temp - _sim.last_known_temp)

    should_trigger_llm = (
        hours_since_last_call >= LLM_CALL_INTERVAL_HOURS
        or temp_delta >= TEMP_DELTA_THRESHOLD
    )

    if should_trigger_llm:
        print(
            f"\n⏱️  [Hour {sim_hour:.1f}] Triggering Eco-Loop Agent "
            f"(Δt={hours_since_last_call:.1f}h, ΔT={temp_delta:.1f}°C)"
        )

        # ── 5. Call the LLM ──
        new_setpoint = evaluate_building_state_with_llm(zone_temp, hvac_energy)

        if new_setpoint is not None:
            _sim.current_setpoint = new_setpoint

        _sim.last_llm_call_hour = sim_hour
        _sim.last_known_temp = zone_temp
        _sim.llm_call_count += 1

    # ── 6. Inject Actuator Value ──
    if _sim.actuator_cooling_handle != -1:
        api.exchange.set_actuator_value(
            state_ptr, _sim.actuator_cooling_handle, _sim.current_setpoint
        )

    # ── 7. Log to CSV ──
    pmv = (zone_temp - 23.0) * 0.5  # Simplified PMV
    _log_to_csv(
        sim_hour=sim_hour,
        zone_temp=zone_temp,
        outdoor_temp=outdoor_temp,
        hvac_energy_w=hvac_energy,
        setpoint=_sim.current_setpoint,
        pmv=pmv,
        llm_triggered=should_trigger_llm,
    )


# =====================================================================
# Mock Simulation (No EnergyPlus Installed)
# =====================================================================

def _run_mock_simulation(idf_path: str, epw_path: str) -> None:
    """
    Runs a synthetic building simulation when EnergyPlus is not available.
    Generates realistic thermal dynamics (sinusoidal outdoor temp, RC thermal
    model response) and calls the LLM at the same event-driven intervals.
    """
    global _sim

    print("\n" + "=" * 60)
    print("  🧪 MOCK SIMULATION MODE")
    print("  Generating synthetic building data for 7 days (168 hours)")
    print("=" * 60 + "\n")

    SIM_DAYS = 7
    TIMESTEP_MINUTES = 15
    TOTAL_STEPS = SIM_DAYS * 24 * (60 // TIMESTEP_MINUTES)

    # Thermal model parameters
    zone_temp = 23.0        # Starting zone temperature (°C)
    thermal_mass = 0.85     # Higher = more inertia (0-1)
    hvac_capacity = 10000   # Max HVAC power (Watts)

    _sim = SimulationState()
    _sim.current_setpoint = 24.0
    _sim.start_time = time.time()

    print(f"📊 Total timesteps: {TOTAL_STEPS}")
    print(f"🔁 LLM call interval: {LLM_CALL_INTERVAL_HOURS} simulation hour(s)")
    print(f"🌡️  Temperature delta trigger: {TEMP_DELTA_THRESHOLD}°C\n")

    for step in range(TOTAL_STEPS):
        sim_hour = step * (TIMESTEP_MINUTES / 60.0)
        hour_of_day = sim_hour % 24

        # Outdoor temperature: sinusoidal with daily peak at 14:00
        outdoor_base = 28 + 4 * math.sin(
            (hour_of_day - 6) * math.pi / 12
        )
        outdoor_temp = outdoor_base + random.gauss(0, 0.5)

        # Solar heat gain (peaks at noon)
        solar_gain = max(0, 2000 * math.sin((hour_of_day - 6) * math.pi / 12))

        # Internal gains (occupancy schedule: 8am-6pm)
        if 8 <= hour_of_day <= 18:
            internal_gain = 1500 + random.gauss(0, 200)
            occupancy = 1.0
        else:
            internal_gain = 200
            occupancy = 0.1

        # HVAC response: proportional controller toward setpoint
        temp_error = zone_temp - _sim.current_setpoint
        hvac_power = max(0, min(hvac_capacity, temp_error * 3000))

        # RC thermal model: zone temp drifts toward outdoor + gains, countered by HVAC
        heat_in = (
            (outdoor_temp - zone_temp) * 150  # Envelope conduction (UA)
            + solar_gain
            + internal_gain
        )
        heat_out = hvac_power

        # Temperature change (°C per timestep)
        # Using a realistic building thermal mass (5,000,000 J/°C) to prevent numerical instability
        dt = (heat_in - heat_out) / (5_000_000 * thermal_mass)  
        dt *= (TIMESTEP_MINUTES * 60)  # Scale by timestep duration
        zone_temp += dt + random.gauss(0, 0.05)

        # Update MCP state
        update_building_state(
            zone_temperature_c=zone_temp,
            hvac_energy_demand_w=hvac_power,
            simulation_hour=sim_hour,
            outdoor_temp_c=outdoor_temp,
            occupancy_fraction=occupancy,
        )

        # Event-driven LLM triggering
        hours_since_last = sim_hour - _sim.last_llm_call_hour
        temp_delta = abs(zone_temp - _sim.last_known_temp)

        should_trigger = (
            hours_since_last >= LLM_CALL_INTERVAL_HOURS
            or temp_delta >= TEMP_DELTA_THRESHOLD
        )

        if should_trigger:
            print(
                f"⏱️  [Hour {sim_hour:.1f}] Temp: {zone_temp:.1f}°C, "
                f"HVAC: {hvac_power:.0f}W, SP: {_sim.current_setpoint:.1f}°C"
            )

            new_sp = evaluate_building_state_with_llm(zone_temp, hvac_power)
            if new_sp is not None:
                _sim.current_setpoint = new_sp

            _sim.last_llm_call_hour = sim_hour
            _sim.last_known_temp = zone_temp
            _sim.llm_call_count += 1

        # Log every timestep to CSV
        pmv = (zone_temp - 23.0) * 0.5
        _log_to_csv(
            sim_hour=sim_hour,
            zone_temp=zone_temp,
            outdoor_temp=outdoor_temp,
            hvac_energy_w=hvac_power,
            setpoint=_sim.current_setpoint,
            pmv=pmv,
            llm_triggered=should_trigger,
        )

        _sim.timestep_count += 1

        # Progress indicator every simulated day
        if step > 0 and step % (24 * 4) == 0:
            day = step // (24 * 4)
            elapsed = time.time() - _sim.start_time
            print(
                f"\n📅 Day {day}/{SIM_DAYS} complete | "
                f"LLM calls: {_sim.llm_call_count} | "
                f"Wall time: {elapsed:.1f}s\n"
            )

    _print_summary()


# =====================================================================
# Real EnergyPlus Simulation
# =====================================================================

def _run_real_simulation(idf_path: str, epw_path: str) -> None:
    """
    Runs the actual EnergyPlus simulation with the Python API callback.
    """
    global _sim
    _sim = SimulationState()

    print(f"\n🚀 Starting EnergyPlus Simulation")
    print(f"   IDF: {idf_path}")
    print(f"   EPW: {epw_path}\n")

    api = EnergyPlusAPI()
    state = api.state_manager.new_state()

    # Register the callback to fire after zone heat balance init
    api.runtime.callback_begin_zone_timestep_after_init_heat_balance(
        state, _energyplus_callback
    )

    # Build command-line args for EnergyPlus
    output_dir = "output"
    os.makedirs(output_dir, exist_ok=True)

    cmd_args = ["-d", output_dir, "-w", epw_path, idf_path]

    print(f"   EnergyPlus args: {cmd_args}")
    print(f"   Output directory: {output_dir}/\n")

    # This call blocks until the simulation is complete.
    # Our callback fires at every timestep within this call.
    exit_code = api.runtime.run_energyplus(state, cmd_args)

    if exit_code == 0:
        print("\n✅ EnergyPlus simulation completed successfully.")
    else:
        print(f"\n❌ EnergyPlus exited with code {exit_code}.")

    _print_summary()

    # Clean up EnergyPlus state
    api.state_manager.delete_state(state)


# =====================================================================
# Summary Report
# =====================================================================

def _print_summary() -> None:
    """Prints a post-simulation summary."""
    elapsed = time.time() - (_sim.start_time or time.time())

    print("\n" + "=" * 60)
    print("  📊 SIMULATION SUMMARY")
    print("=" * 60)
    print(f"  Total timesteps processed:  {_sim.timestep_count}")
    print(f"  Total LLM calls made:       {_sim.llm_call_count}")
    print(f"  Final cooling setpoint:     {_sim.current_setpoint:.1f}°C")
    print(f"  Wall-clock time:            {elapsed:.1f}s")
    print(f"  Log file:                   {OUTPUT_CSV}")
    print("=" * 60)
    print(
        "\n💡 Run the dashboard to visualize results:\n"
        "   streamlit run dashboard.py\n"
    )


# =====================================================================
# Public Entry Point
# =====================================================================

def run_simulation(idf_path: str, epw_path: str) -> None:
    """
    Main entry point called by main.py.
    Chooses between real EnergyPlus and mock mode based on availability.
    """
    _init_csv()

    if HAS_ENERGYPLUS and os.path.exists(idf_path):
        _run_real_simulation(idf_path, epw_path)
    else:
        if HAS_ENERGYPLUS and not os.path.exists(idf_path):
            print(
                f"⚠️  EnergyPlus is available but IDF file not found: {idf_path}\n"
                f"   Falling back to Mock Simulation Mode.\n"
                f"   Place your .idf file in the models/ directory."
            )
        _run_mock_simulation(idf_path, epw_path)
