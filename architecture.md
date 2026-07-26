# Eco-Loop: System Architecture Document

## 1. Executive Summary

Eco-Loop is an autonomous building energy management system that creates a **closed-loop feedback circuit** between an EnergyPlus building simulation and a self-hosted Open-Source LLM (Llama 3 via Ollama). The system uses the **Model Context Protocol (MCP)** to provide the LLM with typed tools for reading building metrics and injecting HVAC setpoint changes in real-time.

The objective is to demonstrate **quantifiable energy savings** (target: 15-25% reduction) while maintaining **ASHRAE Standard 55 thermal comfort** (21°C–25.5°C zone temperature, PMV within ±0.5).

---

## 2. Closed-Loop Architecture

```
┌─────────────────────────────────────────────────────────────────────┐
│                        EnergyPlus Engine                            │
│                                                                     │
│  ┌──────────┐    ┌──────────────┐    ┌──────────────────────┐       │
│  │ .idf     │───▶│ Thermal      │───▶│ Zone Heat Balance    │       │
│  │ Building │    │ Simulation   │    │ Calculation          │       │
│  │ Model    │    │ Engine       │    │                      │       │
│  └──────────┘    └──────────────┘    └─────────┬────────────┘       │
│                                                │                    │
│                                     callback_begin_zone_timestep    │
│                                     _after_init_heat_balance()      │
└────────────────────────────────────────────────┼────────────────────┘
                                                 │
                    ┌────────────────────────────▼────────────────────┐
                    │           energy_runner.py (Callback)           │
                    │                                                 │
                    │  1. warmup_flag() → skip if warmup              │
                    │  2. get_variable_handle() → acquire sensors     │
                    │  3. get_variable_value() → read zone temp       │
                    │  4. Event-driven trigger check                  │
                    │  5. ──────── if triggered ────────▶             │
                    │  6. set_actuator_value() ◀──── new setpoint     │
                    │  7. Log to simulation_log.csv                   │
                    └─────────────────┬──────────────────────────┬────┘
                                      │                          │
                                      │ LLM Call                 │ CSV
                                      ▼                          ▼
         ┌─────────────────────────────────────┐    ┌──────────────────┐
         │        llm_client.py                │    │  dashboard.py    │
         │                                     │    │  (Streamlit)     │
         │  ┌──────────────┐                   │    │                  │
         │  │ System Prompt│  "You are         │    │  📊 Energy Chart │
         │  │              │   Eco-Loop..."    │    │  🌡️ Temp Chart   │
         │  └──────┬───────┘                   │    │  📈 Savings      │
         │         │                           │    │  😌 PMV Index    │
         │         ▼                           │    └──────────────────┘
         │  POST /v1/chat/completions          │
         │  ┌──────────────────────────────┐   │
         │  │ {                            │   │
         │  │   "model": "llama3",         │   │
         │  │   "messages": [...],         │   │
         │  │   "tools": [MCP schemas],    │   │
         │  │   "tool_choice": "auto"      │   │
         │  │ }                            │   │
         │  └──────────────┬───────────────┘   │
         │                 │                   │
         └─────────────────┼───────────────────┘
                           │  HTTPS (5-10s timeout)
                           ▼
              ┌──────────────────────────┐
              │   GCP Compute Engine     │
              │   (Self-Hosted Ollama)   │
              │                          │
              │   ┌──────────────────┐   │
              │   │  Llama 3 (8B)   │   │
              │   │  or Qwen 2.5    │   │
              │   └────────┬─────────┘   │
              │            │             │
              │   Tool-Call Response:    │
              │   {                      │
              │     "tool_calls": [{     │
              │       "function": {      │
              │         "name": "adjust_ │
              │          hvac_setpoint", │
              │         "arguments": {   │
              │           "zone_name":   │
              │             "Zone 1",    │
              │           "new_temp":    │
              │             24.5,        │
              │           "reasoning":   │
              │             "..."        │
              │     }}]                  │
              │   }                      │
              └──────────────────────────┘
```

---

## 3. Component Descriptions

### 3.1 `energy_runner.py` — Simulation Bridge

**Responsibility**: Manages the EnergyPlus lifecycle and implements the timestep callback.

| Feature | Implementation |
|---------|---------------|
| API Pattern | `pyenergyplus.api.EnergyPlusAPI()` |
| Callback Hook | `callback_begin_zone_timestep_after_init_heat_balance` |
| Sensors (Read) | `get_variable_value()` for Zone Temp, HVAC Energy, Humidity |
| Actuators (Write) | `set_actuator_value()` for Cooling Setpoint |
| Fallback Mode | Full RC thermal model mock when EnergyPlus isn't installed |
| Logging | Writes every timestep to `simulation_log.csv` |

**Key Design Decision**: The callback creates a single `EnergyPlusAPI` instance and acquires handles only once (on the first non-warmup timestep). This avoids the overhead of handle lookup on every timestep.

### 3.2 `llm_client.py` — Cognitive Engine

**Responsibility**: Manages HTTP communication with the GCP-hosted LLM.

| Feature | Implementation |
|---------|---------------|
| API Format | OpenAI-compatible `/v1/chat/completions` |
| Tool Protocol | MCP function-calling schema in `tools` array |
| Retry Logic | 2 retries with 0.5s backoff on transient failures |
| Timeout | 10 seconds (configurable via `ECO_LOOP_LLM_TIMEOUT`) |
| Fallback | Rule-based proportional controller on network failure |
| Multi-Round | Supports up to 4 tool-call rounds per LLM invocation |

**Conversation Flow**:
```
Round 1: User message → LLM calls get_building_metrics
Round 2: Tool result → LLM calls adjust_hvac_setpoint
Round 3: Tool result → LLM confirms (text response, loop ends)
```

### 3.3 `mcp_tools.py` — Tool Definitions (MCP)

**Responsibility**: Defines the JSON schemas and Python handlers for LLM tools.

#### Tool: `get_building_metrics`

| Parameter | Type | Description |
|-----------|------|-------------|
| `zone_name` | `string` | Thermal zone to query (required) |

**Returns**: zone_temperature_c, hvac_energy_demand_w, pmv_index, humidity, outdoor_temp, occupancy, current_setpoint, comfort_band

#### Tool: `adjust_hvac_setpoint`

| Parameter | Type | Description |
|-----------|------|-------------|
| `zone_name` | `string` | Target zone (required) |
| `new_temperature` | `number` | New setpoint in °C, clamped to [20, 26] (required) |
| `reasoning` | `string` | Justification for the change (required) |

**Safety Guardrails**:
- Setpoints are clamped to `[20.0, 26.0]°C` regardless of LLM output.
- The `was_clamped` flag in the response informs the LLM if its request was modified.

### 3.4 `dashboard.py` — Visualization

**Responsibility**: Streamlit web app displaying simulation results.

| Chart | Metric |
|-------|--------|
| Energy Consumption | AI vs. Baseline kWh over time |
| Zone Temperature | AI temp vs. Baseline with ASHRAE comfort band |
| Cumulative Savings | Running total of energy saved |
| PMV Comfort Index | Predicted Mean Vote over time |
| KPI Cards | Total energy, % saved, comfort violations, avg PMV |

### 3.5 `main.py` — Orchestrator

**Responsibility**: Entry point that validates the environment, checks LLM connectivity, and launches the simulation.

---

## 4. Prompt Latency Management

### The Problem
A full-year EnergyPlus simulation at 15-minute timesteps produces **35,040 timesteps**. If each LLM call takes 2-3 seconds (GCP network round-trip), calling the LLM at every timestep would add **19-29 hours** of wall-clock time.

### The Solution: Event-Driven LLM Triggering

Instead of calling the LLM at every timestep, we use a **dual-condition trigger**:

```python
should_trigger_llm = (
    hours_since_last_call >= 1.0          # Time-based: max once per sim. hour
    or temp_delta >= 1.0                  # Event-based: significant temp change
)
```

**Effect on LLM call volume**:

| Strategy | LLM Calls (7-day sim) | Wall-Clock Overhead |
|----------|----------------------|---------------------|
| Every timestep (15 min) | 672 | ~20 minutes |
| Every sim. hour | 168 | ~5 minutes |
| Event-driven (our approach) | ~100-150 | ~3 minutes |

The event-driven approach reduces LLM calls by **~80%** compared to every-timestep calling, while still catching rapid temperature changes that require immediate intervention.

### Additional Latency Mitigations

1. **Aggressive Timeouts**: 10-second request timeout prevents a slow LLM from stalling the entire simulation.
2. **Retry with Backoff**: 2 retries at 0.5s intervals before falling back, balancing reliability with speed.
3. **Rule-Based Fallback**: When the LLM is unreachable, a proportional controller maintains building comfort without network dependency.
4. **Low Temperature (0.2)**: Reduces LLM token generation time by limiting sampling diversity.
5. **Warmup Skip**: The `warmup_flag()` check prevents any LLM calls during EnergyPlus's multi-day warmup period.

---

## 5. Tool-Calling Strategy

### Why MCP / Function Calling?

Open-source LLMs often produce unreliable free-text outputs. By providing **strictly typed tool schemas**, we:

1. **Guarantee structured output**: The LLM returns a JSON function call with typed arguments, not free text that needs parsing.
2. **Enable auditability**: Every control action is logged with the LLM's `reasoning` field.
3. **Enforce safety bounds**: The tool handler clamps setpoints regardless of what the LLM requests.
4. **Support model swapping**: Any OpenAI-compatible model (Llama 3, Mistral, Qwen) can be used without code changes.

### Tool Call Flow

```
┌──────────────────────────────────────────────────────────────────┐
│                    Single LLM Invocation                         │
│                                                                  │
│  User: "Temp: 25.1°C, Energy: 8.5 kWh. Optimize."              │
│       │                                                          │
│       ▼                                                          │
│  LLM: tool_call → get_building_metrics(zone="Zone 1")           │
│       │                                                          │
│       ▼                                                          │
│  Agent: Executes tool → returns {temp: 25.1, pmv: 1.05, ...}   │
│       │                                                          │
│       ▼                                                          │
│  LLM: tool_call → adjust_hvac_setpoint(                         │
│          zone="Zone 1", new_temp=23.5,                           │
│          reasoning="Temp 25.1°C exceeds comfort. Lowering SP."  │
│       )                                                          │
│       │                                                          │
│       ▼                                                          │
│  Agent: Executes tool → clamps to [20, 26] → applies 23.5°C    │
│       │                                                          │
│       ▼                                                          │
│  LLM: "Setpoint adjusted to 23.5°C to restore comfort."        │
│  (Text response = conversation complete)                         │
└──────────────────────────────────────────────────────────────────┘
```

---

## 6. Data Flow

```
EnergyPlus (.idf)
    │
    │  get_variable_value()
    ▼
mcp_tools.py (shared state)
    │
    │  get_building_metrics → read
    │  adjust_hvac_setpoint → write
    ▼
energy_runner.py
    │
    │  set_actuator_value()        │  csv.writer()
    ▼                               ▼
EnergyPlus (actuator)          simulation_log.csv
                                    │
                                    │  pd.read_csv()
                                    ▼
                               dashboard.py (Streamlit)
```

---

## 7. Prompt Engineering Strategy

The system prompt in `llm_client.py` is carefully designed for reliability with open-source models that have less instruction-following capability than proprietary alternatives.

### 7.1 Design Principles

| Principle | Implementation | Why It Works |
|-----------|---------------|-------------|
| **Numbered Rules** | 7 sequential decision rules | Open-source LLMs follow ordered lists more reliably than free-form prose |
| **Explicit Tool Instructions** | "First, call `get_building_metrics`… then call `adjust_hvac_setpoint`" | Forces the model to use the two-step read→write pattern instead of guessing |
| **Concrete Thresholds** | "between 21°C and 24°C", "raise to 24.5–25.0°C" | Eliminates ambiguity — the LLM has exact numbers to work with |
| **Incremental Changes** | "≤1.5°C per adjustment" | Prevents oscillation (aggressive setpoint swings destabilize thermal dynamics) |
| **Hard Constraints** | "Never set below 20.0°C or above 26.0°C" | Double safety layer (prompt-level + code-level clamping) |
| **Occupancy Awareness** | "Prioritize comfort over savings when occupancy is high" | Teaches the model to use contextual data from `get_building_metrics` |
| **Reasoning Requirement** | "Provide clear reasoning for every setpoint change" | Forces chain-of-thought, improving decision quality and auditability |

### 7.2 Prompt Template Structure

```
[System Prompt]
├── Role Definition: "You are Eco-Loop, an autonomous building energy management agent."
├── Objective: Minimize energy while maintaining ASHRAE 55 comfort
├── Decision Rules (1-7): Ordered if/else logic for temperature ranges
└── Constraints: Hard bounds + behavioral guidelines

[User Prompt] (constructed per-timestep)
├── Current Zone Temperature: {value}°C
├── Current HVAC Energy Demand: {value} kWh ({value} W)
└── Instruction: "Please read the building metrics and then optimize the setpoint."
```

### 7.3 Why Not Few-Shot Examples?

Few-shot prompting was considered but rejected for this use case:
- **Token overhead**: Each example adds ~100 tokens; at 100+ LLM calls per simulation, this increases cost and latency.
- **Overfitting risk**: Providing examples of "correct" setpoints can cause the LLM to pattern-match rather than reason about the current state.
- **Tool-calling sufficiency**: The strictly-typed tool schemas already constrain the output format, so examples provide diminishing returns.

---

## 8. Self-Correction Loops

The system implements multiple layers of autonomous self-correction to maintain operation even when individual components fail.

### 8.1 Correction Architecture

```
                 LLM Available?
                 ┌───YES──────────────────────────────┐
                 │                                     │
                 │   Tool-call succeeds?               │
                 │   ┌───YES───────────┐               │
                 │   │                 │               │
                 │   │  Setpoint in    │               │
                 │   │  [20°C, 26°C]? │               │
                 │   │  ├─YES→ Apply   │               │
                 │   │  └─NO→ Clamp    │  ← Safety     │
                 │   │    & Apply      │    Correction  │
                 │   │                 │               │
                 │   └─NO─────────────┘               │
                 │       │                             │
                 │   LLM returned text (no tool call)  │
                 │       │                             │
                 │   Retry (up to 4 rounds)            │ ← Retry
                 │       │                             │   Correction
                 │   Still no tool call?               │
                 │       └──→ Fallback Controller ──┐  │
                 │                                  │  │
                 └───NO────────────────────────────┐│  │
                     │                             ││  │
                     ▼                             ▼▼  │
              Rule-Based Fallback               Apply  │
              Proportional Controller           Result │
                     │                             │   │
                     └─────────────────────────────┘   │
                                                       │
                              Log to CSV ◄─────────────┘
```

### 8.2 Correction Layers

| Layer | Trigger | Action | Code Location |
|-------|---------|--------|--------------|
| **L1: Retry** | LLM returns HTTP error or timeout | Retry up to 2 times with 0.5s backoff | `llm_client.py` → `_send_chat_request()` |
| **L2: Multi-Round** | LLM responds with text instead of tool-call | Re-prompt up to 4 rounds to elicit a tool call | `llm_client.py` → `evaluate_building_state_with_llm()` |
| **L3: Safety Clamp** | LLM requests setpoint outside [20°C, 26°C] | Silently clamp to bounds, set `was_clamped=True` | `mcp_tools.py` → `_handle_adjust_hvac_setpoint()` |
| **L4: Fallback Controller** | All retries exhausted / LLM unreachable | Activate proportional rule-based controller | `llm_client.py` → `_fallback_controller()` |
| **L5: Handle Recovery** | EnergyPlus sensor handle returns -1 | Log error, skip actuator injection (read-only mode) | `energy_runner.py` → `_energyplus_callback()` |

### 8.3 Fallback Controller Logic

When the LLM is unavailable, the rule-based fallback maintains building comfort:

```python
if temp > 25.0°C:   setpoint -= 1.0°C   # Prevent overheating
elif temp < 21.0°C: setpoint += 1.5°C   # Reduce overcooling
elif temp < 23.5°C: setpoint += 0.5°C   # Save energy when comfortable
else:               hold setpoint        # No change needed
```

This ensures the simulation never stalls — the building is always under control, even during network outages.

---

## 9. Safety & Reliability

| Risk | Mitigation |
|------|-----------|
| LLM outputs unsafe setpoint | Hardware clamping in `mcp_tools.py` to [20°C, 26°C] |
| LLM endpoint goes down | Rule-based fallback controller in `llm_client.py` |
| Network latency spikes | 10s timeout + event-driven triggering |
| LLM enters infinite tool-call loop | `max_rounds=4` cap in `llm_client.py` |
| EnergyPlus warmup corruption | `warmup_flag()` check skips all LLM calls during warmup |
| Simulation log corruption | CSV writer uses `newline=""` and append mode |
| Missing IDF variables | Handle validation with explicit error messages |

---

## 10. Technology Stack

| Component | Technology | Version |
|-----------|-----------|---------|
| Building Simulation | EnergyPlus | 24.1+ |
| Python API | pyenergyplus | Bundled with E+ |
| LLM Runtime | Ollama (self-hosted on GCP) | Latest |
| LLM Model | Llama 3 8B / Qwen 2.5 | Latest |
| API Protocol | OpenAI-compatible REST | v1 |
| Dashboard | Streamlit + Plotly | 1.30+ |
| Data Processing | Pandas + NumPy | 2.1+ |
| Hosting | GCP Compute Engine (GPU VM) | N/A |

---

## 11. Running the System

```bash
# 1. Install dependencies
pip install -r requirements.txt

# 2. Set LLM endpoint (replace with your GCP IP)
export ECO_LOOP_LLM_URL="http://<GCP_IP>:11434/v1/chat/completions"
export ECO_LOOP_LLM_MODEL="llama3"

# 3. Place building models
#    models/modified.idf  — EnergyPlus building model with Output:Variables
#    models/weather.epw   — Climate weather file

# 4. Run the simulation
python main.py

# 5. View the dashboard
streamlit run dashboard.py
```

---

## 12. Future Enhancements

1. **Multi-Zone Control**: Extend to multiple thermal zones with independent setpoints.
2. **Demand Response**: Integrate grid carbon intensity signals for peak shaving.
3. **Occupancy Prediction**: Use historical data to pre-condition zones before arrival.
4. **Model Fine-Tuning**: Fine-tune the LLM on historical HVAC decision data.
5. **Digital Twin Sync**: Real-time BACnet/Modbus integration for live building control.
