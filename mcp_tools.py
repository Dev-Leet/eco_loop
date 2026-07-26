"""
Eco-Loop: MCP Tool Definitions
================================
Defines the JSON schemas and Python handler functions for the LLM's tool-calling
interface. These tools follow the OpenAI function-calling specification so that
any open-source LLM (Llama 3, Mistral, Qwen) can invoke them via structured output.

Tools:
    1. get_building_metrics  — Read current zone temperature, energy, and PMV.
    2. adjust_hvac_setpoint  — Write a new cooling setpoint for a given zone.

The MCP (Model Context Protocol) pattern ensures the LLM declares exactly which
tool it wants to call and with which typed arguments, making the closed-loop
deterministic and auditable.
"""

import json
import time
from typing import Any, Dict, List, Optional


# =====================================================================
# Module-Level State Store
# =====================================================================
# This acts as a shared "building state" object that the EnergyPlus
# callback writes to and the LLM reads from via get_building_metrics.
# In a production system this would be a proper state manager or database.
# =====================================================================

_building_state: Dict[str, Any] = {
    "zone_name": "Zone 1",
    "zone_temperature_c": 23.0,
    "zone_humidity_ratio": 0.008,
    "hvac_energy_demand_w": 5000.0,
    "cooling_setpoint_c": 24.0,
    "pmv_index": 0.0,              # Predicted Mean Vote (-3 cold … +3 hot)
    "simulation_hour": 0.0,
    "outdoor_temp_c": 30.0,
    "occupancy_fraction": 1.0,
}

# Setpoint safety bounds (ASHRAE Standard 55 proxy)
SETPOINT_MIN = 20.0
SETPOINT_MAX = 26.0


def update_building_state(
    zone_temperature_c: float,
    hvac_energy_demand_w: float,
    simulation_hour: float,
    zone_humidity_ratio: float = 0.008,
    outdoor_temp_c: float = 30.0,
    occupancy_fraction: float = 1.0,
) -> None:
    """
    Called by the EnergyPlus callback to push fresh sensor readings
    into the shared state store before the LLM is consulted.
    """
    _building_state["zone_temperature_c"] = round(zone_temperature_c, 2)
    _building_state["hvac_energy_demand_w"] = round(hvac_energy_demand_w, 2)
    _building_state["simulation_hour"] = round(simulation_hour, 2)
    _building_state["zone_humidity_ratio"] = round(zone_humidity_ratio, 5)
    _building_state["outdoor_temp_c"] = round(outdoor_temp_c, 2)
    _building_state["occupancy_fraction"] = round(occupancy_fraction, 2)

    # Simplified PMV approximation (Fanger's model is complex;
    # this linear proxy is sufficient for a hackathon PoC).
    # PMV ≈ 0 at 23°C, scales ~0.5 per °C deviation
    _building_state["pmv_index"] = round((zone_temperature_c - 23.0) * 0.5, 2)


# =====================================================================
# 1. TOOL SCHEMAS — OpenAI-Compatible Function Definitions
# =====================================================================

def get_tools_schema() -> List[Dict[str, Any]]:
    """
    Returns the list of tool schemas sent to the LLM in every request.
    These follow the OpenAI `tools` format so that open-source models
    served via Ollama or vLLM can parse and call them correctly.
    """
    return [
        {
            "type": "function",
            "function": {
                "name": "get_building_metrics",
                "description": (
                    "Retrieves the current real-time building performance metrics "
                    "from the EnergyPlus simulation. Returns zone temperature (°C), "
                    "HVAC energy demand (Watts), PMV comfort index, humidity ratio, "
                    "outdoor temperature, and occupancy fraction."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "zone_name": {
                            "type": "string",
                            "description": (
                                "The thermal zone to query. "
                                "Use 'Zone 1' for the primary conditioned space."
                            ),
                        }
                    },
                    "required": ["zone_name"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "adjust_hvac_setpoint",
                "description": (
                    "Adjusts the cooling setpoint for a specific building zone. "
                    "The new setpoint must be between 20.0°C and 26.0°C. "
                    "Values outside this range will be clamped to the nearest bound. "
                    "Use this tool to save energy (raise setpoint) or improve comfort "
                    "(lower setpoint) based on the current building metrics."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "zone_name": {
                            "type": "string",
                            "description": "The thermal zone to adjust (e.g., 'Zone 1').",
                        },
                        "new_temperature": {
                            "type": "number",
                            "description": (
                                "The new cooling setpoint in degrees Celsius. "
                                "Must be a float between 20.0 and 26.0."
                            ),
                        },
                        "reasoning": {
                            "type": "string",
                            "description": (
                                "Brief justification for this setpoint change, "
                                "referencing current temperature and energy metrics."
                            ),
                        },
                    },
                    "required": ["zone_name", "new_temperature", "reasoning"],
                },
            },
        },
    ]


# =====================================================================
# 2. TOOL HANDLERS — Execute the LLM's Chosen Action
# =====================================================================

def _handle_get_building_metrics(zone_name: str) -> Dict[str, Any]:
    """
    Returns the current building state for the requested zone.
    This is the 'read' side of the closed loop.
    """
    if zone_name != _building_state.get("zone_name", "Zone 1"):
        return {
            "error": f"Unknown zone '{zone_name}'. Available zones: ['Zone 1']",
            "success": False,
        }

    return {
        "success": True,
        "zone_name": _building_state["zone_name"],
        "zone_temperature_c": _building_state["zone_temperature_c"],
        "hvac_energy_demand_w": _building_state["hvac_energy_demand_w"],
        "hvac_energy_demand_kwh": round(_building_state["hvac_energy_demand_w"] / 1000.0, 3),
        "pmv_index": _building_state["pmv_index"],
        "zone_humidity_ratio": _building_state["zone_humidity_ratio"],
        "outdoor_temp_c": _building_state["outdoor_temp_c"],
        "occupancy_fraction": _building_state["occupancy_fraction"],
        "current_cooling_setpoint_c": _building_state["cooling_setpoint_c"],
        "simulation_hour": _building_state["simulation_hour"],
        "comfort_band": {"min_c": SETPOINT_MIN + 1, "max_c": SETPOINT_MAX - 0.5},
    }


def _handle_adjust_hvac_setpoint(
    zone_name: str, new_temperature: float, reasoning: str
) -> Dict[str, Any]:
    """
    Applies a new cooling setpoint with safety clamping.
    This is the 'write' / 'actuation' side of the closed loop.
    """
    # Enforce safety guardrails
    clamped = max(SETPOINT_MIN, min(SETPOINT_MAX, float(new_temperature)))
    was_clamped = (clamped != float(new_temperature))

    old_setpoint = _building_state["cooling_setpoint_c"]
    _building_state["cooling_setpoint_c"] = clamped

    print(f"🛠️  [MCP Tool] adjust_hvac_setpoint")
    print(f"   📍 Zone:       {zone_name}")
    print(f"   🌡️  Old SP:     {old_setpoint}°C → New SP: {clamped}°C"
          + (" (clamped!)" if was_clamped else ""))
    print(f"   🧠 Reasoning:  {reasoning}")

    return {
        "success": True,
        "zone_name": zone_name,
        "previous_setpoint_c": old_setpoint,
        "applied_setpoint_c": clamped,
        "was_clamped": was_clamped,
        "reasoning": reasoning,
    }


# =====================================================================
# 3. TOOL DISPATCHER — Routes LLM tool-call to the right handler
# =====================================================================

# Registry mapping tool names to their handler + required args
_TOOL_REGISTRY: Dict[str, Dict[str, Any]] = {
    "get_building_metrics": {
        "handler": _handle_get_building_metrics,
        "required_args": ["zone_name"],
    },
    "adjust_hvac_setpoint": {
        "handler": _handle_adjust_hvac_setpoint,
        "required_args": ["zone_name", "new_temperature", "reasoning"],
    },
}


def execute_tool_call(tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
    """
    Dispatches an LLM tool-call to the appropriate handler function.

    Args:
        tool_name:  The name of the tool the LLM chose to invoke.
        arguments:  The arguments dict parsed from the LLM's JSON response.

    Returns:
        A result dictionary from the handler, or an error dict if the
        tool name is unknown or required args are missing.
    """
    tool_entry = _TOOL_REGISTRY.get(tool_name)

    if tool_entry is None:
        available = list(_TOOL_REGISTRY.keys())
        print(f"⚠️  [MCP Error] Unknown tool '{tool_name}'. Available: {available}")
        return {"error": f"Unknown tool: {tool_name}", "success": False}

    # Validate required arguments are present
    missing = [
        arg for arg in tool_entry["required_args"] if arg not in arguments
    ]
    if missing:
        print(f"⚠️  [MCP Error] Tool '{tool_name}' missing required args: {missing}")
        return {
            "error": f"Missing required arguments: {missing}",
            "success": False,
        }

    # Invoke the handler
    try:
        result = tool_entry["handler"](**{
            k: arguments[k] for k in tool_entry["required_args"]
        })
        return result
    except Exception as exc:
        print(f"❌ [MCP Error] Exception in '{tool_name}': {exc}")
        return {"error": str(exc), "success": False}


def get_current_setpoint() -> float:
    """Convenience accessor for the energy runner to read back the current setpoint."""
    return _building_state["cooling_setpoint_c"]


def get_current_state_snapshot() -> Dict[str, Any]:
    """Returns a shallow copy of the full building state for logging."""
    return dict(_building_state)
