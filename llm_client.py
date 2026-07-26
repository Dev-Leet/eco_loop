"""
Eco-Loop: LLM Client
======================
Lightweight wrapper for communicating with a self-hosted Open-Source LLM
(e.g., Llama 3 via Ollama) running on a GCP Compute Engine instance.

Uses the **OpenAI-compatible** /v1/chat/completions endpoint so the same
code works with Ollama, vLLM, LM Studio, or any OpenAI-compatible API.

Key design decisions:
  - 5-second network timeout to prevent simulation stalling.
  - Automatic fallback to a rule-based controller on network failure.
  - Full tool-call round-trip: the LLM picks a tool → we execute it → we
    feed the result back as a tool message → the LLM confirms.
"""

import json
import os
import time
from typing import Any, Dict, List, Optional, Tuple

import requests

from mcp_tools import (
    execute_tool_call,
    get_current_setpoint,
    get_tools_schema,
)

# =====================================================================
# Configuration — Override via environment variables or .env
# =====================================================================

# The base URL for the OpenAI-compatible chat endpoint.
# Ollama default:  http://<IP>:11434/v1/chat/completions
# vLLM default:    http://<IP>:8000/v1/chat/completions
LLM_BASE_URL: str = os.getenv(
    "ECO_LOOP_LLM_URL",
    "http://localhost:11434/v1/chat/completions",
)

# Model identifier (must match what's loaded in Ollama / vLLM)
LLM_MODEL: str = os.getenv("ECO_LOOP_LLM_MODEL", "llama3")

# Network timeout in seconds (short to keep simulation responsive)
LLM_TIMEOUT: int = int(os.getenv("ECO_LOOP_LLM_TIMEOUT", "10"))

# Maximum retries on transient failures before falling back
MAX_RETRIES: int = 2

# Temperature for LLM sampling (low = more deterministic control)
LLM_TEMPERATURE: float = 0.2


# =====================================================================
# System Prompt — Defines the Agent's Persona and Constraints
# =====================================================================

SYSTEM_PROMPT = """\
You are Eco-Loop, an autonomous building energy management agent.

## Your Objective
Minimize HVAC energy consumption while maintaining thermal comfort in
ASHRAE Standard 55 bounds (21.0°C – 25.5°C zone temperature).

## Decision Rules
1. First, call `get_building_metrics` to read the current zone state.
2. Analyze the temperature, PMV index, and energy demand.
3. If the zone temperature is comfortably between 21°C and 24°C:
   - Raise the cooling setpoint slightly (e.g., to 24.5–25.0°C) to
     reduce compressor runtime and save energy.
4. If the zone temperature is approaching or exceeding 25°C:
   - Lower the cooling setpoint (e.g., to 23.0–24.0°C) to prevent
     occupant discomfort.
5. If the zone temperature is below 21°C:
   - Raise the cooling setpoint to reduce unnecessary cooling.
6. Always call `adjust_hvac_setpoint` to apply your decision.
7. Keep setpoint changes incremental (≤1.5°C per adjustment) to avoid
   oscillation and maintain system stability.

## Constraints
- Never set the cooling setpoint below 20.0°C or above 26.0°C.
- Prioritize comfort over savings when occupancy is high.
- Provide clear reasoning for every setpoint change.
"""


# =====================================================================
# Rule-Based Fallback Controller
# =====================================================================

def _fallback_controller(
    current_temp: float, current_energy_w: float
) -> Tuple[float, str]:
    """
    Simple rule-based fallback used when the LLM is unreachable.
    Returns (new_setpoint, reasoning).
    """
    current_sp = get_current_setpoint()

    if current_temp > 25.0:
        new_sp = max(20.0, current_sp - 1.0)
        reason = (
            f"[Fallback] Temp {current_temp:.1f}°C exceeds 25°C comfort limit. "
            f"Lowering setpoint from {current_sp}°C to {new_sp}°C."
        )
    elif current_temp < 21.0:
        new_sp = min(26.0, current_sp + 1.5)
        reason = (
            f"[Fallback] Temp {current_temp:.1f}°C below 21°C. "
            f"Raising setpoint from {current_sp}°C to {new_sp}°C to reduce cooling."
        )
    elif current_temp < 23.5:
        # Comfortable — try to save energy
        new_sp = min(26.0, current_sp + 0.5)
        reason = (
            f"[Fallback] Temp {current_temp:.1f}°C is comfortable. "
            f"Nudging setpoint up from {current_sp}°C to {new_sp}°C for savings."
        )
    else:
        new_sp = current_sp
        reason = f"[Fallback] Temp {current_temp:.1f}°C is within range. Holding setpoint at {current_sp}°C."

    return new_sp, reason


# =====================================================================
# Core LLM Communication
# =====================================================================

def _send_chat_request(
    messages: List[Dict[str, Any]],
    tools: Optional[List[Dict]] = None,
) -> Optional[Dict[str, Any]]:
    """
    Sends a single chat completion request to the LLM endpoint.

    Returns:
        The parsed JSON response dict, or None on failure.
    """
    payload: Dict[str, Any] = {
        "model": LLM_MODEL,
        "messages": messages,
        "temperature": LLM_TEMPERATURE,
        "stream": False,
    }

    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"

    # Fast-fail if the URL is still the placeholder
    if "<GCP_IP>" in LLM_BASE_URL:
        print(f"   ⚠️  LLM_URL contains placeholder '<GCP_IP>'. Skipping network request.")
        return None

    for attempt in range(1, MAX_RETRIES + 1):
        try:
            t0 = time.time()
            response = requests.post(
                LLM_BASE_URL,
                json=payload,
                timeout=LLM_TIMEOUT,
                headers={"Content-Type": "application/json"},
            )
            latency_ms = (time.time() - t0) * 1000

            response.raise_for_status()
            data = response.json()

            print(f"   📡 LLM responded in {latency_ms:.0f}ms (attempt {attempt})")
            return data

        except requests.exceptions.Timeout:
            print(
                f"   ⏳ [Timeout] LLM did not respond within {LLM_TIMEOUT}s "
                f"(attempt {attempt}/{MAX_RETRIES})"
            )
        except requests.exceptions.ConnectionError as exc:
            print(
                f"   🔌 [Connection Error] Cannot reach {LLM_BASE_URL} "
                f"(attempt {attempt}/{MAX_RETRIES}): {exc}"
            )
        except requests.exceptions.HTTPError as exc:
            print(f"   🚫 [HTTP {response.status_code}] {exc}")
            # Don't retry on 4xx client errors
            if 400 <= response.status_code < 500:
                break
        except json.JSONDecodeError:
            print(f"   ⚠️  [Parse Error] LLM returned non-JSON response body.")
        except Exception as exc:
            print(f"   ❌ [Unexpected Error] {type(exc).__name__}: {exc}")

        # Brief backoff before retry
        if attempt < MAX_RETRIES:
            time.sleep(0.5 * attempt)

    return None


def _extract_tool_calls(response_data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    Extracts tool calls from an OpenAI-compatible response.
    Handles both the standard `choices[0].message.tool_calls` path and
    the Ollama `message.tool_calls` shorthand.
    """
    # Standard OpenAI format
    choices = response_data.get("choices", [])
    if choices:
        message = choices[0].get("message", {})
        tool_calls = message.get("tool_calls", [])
        if tool_calls:
            return tool_calls

    # Ollama native format fallback
    message = response_data.get("message", {})
    tool_calls = message.get("tool_calls", [])
    return tool_calls


def _parse_tool_arguments(tool_call: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
    """
    Extracts (tool_name, arguments_dict) from a tool_call object,
    handling both string and dict argument formats.
    """
    function_obj = tool_call.get("function", {})
    tool_name = function_obj.get("name", "")
    raw_args = function_obj.get("arguments", {})

    # Ollama sometimes returns arguments as a JSON string
    if isinstance(raw_args, str):
        try:
            args = json.loads(raw_args)
        except json.JSONDecodeError:
            print(f"   ⚠️  Could not parse tool arguments: {raw_args[:200]}")
            args = {}
    else:
        args = raw_args

    return tool_name, args


# =====================================================================
# Public API — Called by energy_runner.py
# =====================================================================

def evaluate_building_state_with_llm(
    current_temp: float, current_energy_w: float
) -> Optional[float]:
    """
    Main entry point: sends current building state to the LLM, handles
    the tool-call round-trip, and returns the new cooling setpoint.

    The conversation flow is:
        1. User message with current metrics → LLM
        2. LLM calls get_building_metrics (reads state)
        3. We execute the tool and return results → LLM
        4. LLM calls adjust_hvac_setpoint (writes action)
        5. We execute the tool, apply the setpoint, and return

    Falls back to rule-based control on any failure.

    Args:
        current_temp:     Current zone temperature in °C.
        current_energy_w: Current HVAC energy demand in Watts.

    Returns:
        The new cooling setpoint in °C, or None if no change was made.
    """
    energy_kwh = current_energy_w / 1000.0
    print(f"🤖 [Eco-Loop Agent] Evaluating → Temp: {current_temp:.1f}°C, "
          f"Energy: {energy_kwh:.2f} kWh")

    # Build the initial conversation
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {
            "role": "user",
            "content": (
                f"Current Zone Temperature: {current_temp:.1f}°C. "
                f"Current HVAC Energy Demand: {energy_kwh:.2f} kWh "
                f"({current_energy_w:.0f} W). "
                f"Please read the building metrics and then optimize the setpoint."
            ),
        },
    ]

    tools = get_tools_schema()
    new_setpoint: Optional[float] = None
    max_rounds = 4  # Prevent infinite tool-call loops

    for round_num in range(1, max_rounds + 1):
        print(f"   🔄 Tool-call round {round_num}/{max_rounds}")

        response = _send_chat_request(messages, tools=tools)

        if response is None:
            print("   ⚠️  LLM unreachable — activating fallback controller.")
            sp, reason = _fallback_controller(current_temp, current_energy_w)
            print(f"   🔧 {reason}")
            # Execute fallback through the tool to maintain consistency
            execute_tool_call("adjust_hvac_setpoint", {
                "zone_name": "Zone 1",
                "new_temperature": sp,
                "reasoning": reason,
            })
            return sp

        tool_calls = _extract_tool_calls(response)

        if not tool_calls:
            # LLM responded with text only — no tool call
            # Extract the text content for logging
            text_content = ""
            choices = response.get("choices", [])
            if choices:
                text_content = choices[0].get("message", {}).get("content", "")
            else:
                text_content = response.get("message", {}).get("content", "")

            if text_content:
                print(f"   💬 LLM text response: {text_content[:200]}")

            if new_setpoint is not None:
                # We already got a setpoint in a previous round
                return new_setpoint

            print("   ⚠️  LLM did not call any tools. Using fallback.")
            sp, reason = _fallback_controller(current_temp, current_energy_w)
            execute_tool_call("adjust_hvac_setpoint", {
                "zone_name": "Zone 1",
                "new_temperature": sp,
                "reasoning": reason,
            })
            return sp

        # Process each tool call
        for tc in tool_calls:
            tool_name, args = _parse_tool_arguments(tc)
            print(f"   🔧 LLM called tool: {tool_name}({json.dumps(args)})")

            # Execute the tool
            result = execute_tool_call(tool_name, args)

            # Track if we got a setpoint change
            if tool_name == "adjust_hvac_setpoint" and result.get("success"):
                new_setpoint = result["applied_setpoint_c"]

            # Append the assistant's tool-call message
            # (reconstruct the assistant message for the conversation)
            assistant_msg = {
                "role": "assistant",
                "content": None,
                "tool_calls": [{
                    "id": tc.get("id", f"call_{round_num}"),
                    "type": "function",
                    "function": {
                        "name": tool_name,
                        "arguments": json.dumps(args),
                    },
                }],
            }
            messages.append(assistant_msg)

            # Append the tool result message
            messages.append({
                "role": "tool",
                "tool_call_id": tc.get("id", f"call_{round_num}"),
                "content": json.dumps(result),
            })

        # If we got a setpoint, we can stop the loop
        if new_setpoint is not None:
            print(f"   ✅ New setpoint applied: {new_setpoint}°C")
            return new_setpoint

    # Exhausted rounds without a setpoint
    print("   ⚠️  Max tool-call rounds reached without setpoint. Using fallback.")
    sp, reason = _fallback_controller(current_temp, current_energy_w)
    execute_tool_call("adjust_hvac_setpoint", {
        "zone_name": "Zone 1",
        "new_temperature": sp,
        "reasoning": reason,
    })
    return sp
