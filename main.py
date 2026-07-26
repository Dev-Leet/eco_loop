"""
Eco-Loop: Main Orchestrator
==============================
Entry point for the Eco-Loop Autonomous Building Agent system.

This script:
  1. Validates the environment (Python version, dependencies, LLM connectivity)
  2. Locates the EnergyPlus IDF and EPW files
  3. Launches the simulation (real or mock)
  4. Provides post-run guidance

Usage:
    python main.py                         # Run with defaults
    python main.py --idf models/custom.idf # Custom IDF file
    python main.py --mock                  # Force mock mode

Environment Variables:
    ECO_LOOP_LLM_URL    — LLM endpoint URL (default: http://localhost:11434/v1/chat/completions)
    ECO_LOOP_LLM_MODEL  — Model name (default: llama3)
    ECO_LOOP_LLM_TIMEOUT — Request timeout in seconds (default: 10)
"""

import argparse
import os
import sys
import time
from typing import Optional

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass



def _print_banner() -> None:
    """Prints the Eco-Loop ASCII banner."""
    banner = r"""
    ╔══════════════════════════════════════════════════════════╗
    ║                                                          ║
    ║      ♻️   E C O - L O O P                                ║
    ║      Autonomous Building Energy Agent                    ║
    ║                                                          ║
    ║      EnergyPlus  ←→  Open-Source LLM  ←→  MCP Tools      ║
    ║                                                          ║
    ╚══════════════════════════════════════════════════════════╝
    """
    print(banner)


def _check_environment() -> dict:
    """
    Validates that required components are available.
    Returns a status dict for display.
    """
    status = {
        "python": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        "energyplus": False,
        "requests": False,
        "streamlit": False,
        "pandas": False,
        "llm_url": os.getenv("ECO_LOOP_LLM_URL", "http://localhost:11434/v1/chat/completions"),
        "llm_model": os.getenv("ECO_LOOP_LLM_MODEL", "llama3"),
    }

    # Check pyenergyplus
    try:
        from pyenergyplus.api import EnergyPlusAPI
        status["energyplus"] = True
    except ImportError:
        pass

    # Check required packages
    try:
        import requests
        status["requests"] = True
    except ImportError:
        pass

    try:
        import streamlit
        status["streamlit"] = True
    except ImportError:
        pass

    try:
        import pandas
        status["pandas"] = True
    except ImportError:
        pass

    return status


def _print_status(status: dict) -> None:
    """Displays the environment check results."""
    print("  🔍 Environment Check")
    print("  " + "─" * 50)

    def icon(ok: bool) -> str:
        return "✅" if ok else "❌"

    print(f"  {icon(True)}  Python:         {status['python']}")
    print(f"  {icon(status['energyplus'])}  pyenergyplus:   {'Available' if status['energyplus'] else 'Not found (will use Mock Mode)'}")
    print(f"  {icon(status['requests'])}  requests:       {'Installed' if status['requests'] else 'MISSING — pip install requests'}")
    print(f"  {icon(status['streamlit'])}  streamlit:      {'Installed' if status['streamlit'] else 'MISSING — pip install streamlit'}")
    print(f"  {icon(status['pandas'])}  pandas:         {'Installed' if status['pandas'] else 'MISSING — pip install pandas'}")
    print(f"  🌐 LLM Endpoint:  {status['llm_url']}")
    print(f"  🧠 LLM Model:     {status['llm_model']}")
    print()


def _check_llm_connectivity(url: str) -> bool:
    """Quick health check of the LLM endpoint."""
    try:
        import requests
        # Try the models endpoint to verify connectivity
        base = url.rsplit("/v1/", 1)[0]
        health_url = f"{base}/v1/models"
        resp = requests.get(health_url, timeout=3)
        if resp.status_code == 200:
            print(f"  ✅ LLM endpoint reachable: {health_url}")
            return True
        else:
            print(f"  ⚠️  LLM endpoint returned HTTP {resp.status_code}")
            return False
    except Exception as e:
        print(f"  ⚠️  Cannot reach LLM endpoint: {e}")
        print(f"     The agent will use the fallback rule-based controller.")
        return False


def _parse_args() -> argparse.Namespace:
    """Parses command-line arguments."""
    parser = argparse.ArgumentParser(
        description="Eco-Loop: Autonomous Building Energy Agent",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python main.py                              # Default run
  python main.py --idf models/baseline.idf    # Custom IDF
  python main.py --mock                       # Force mock simulation
  python main.py --epw models/weather.epw     # Custom weather file
        """,
    )
    parser.add_argument(
        "--idf",
        type=str,
        default=os.path.join("models", "modified.idf"),
        help="Path to the EnergyPlus IDF file (default: models/modified.idf)",
    )
    parser.add_argument(
        "--epw",
        type=str,
        default=os.path.join("models", "weather.epw"),
        help="Path to the EnergyPlus EPW weather file (default: models/weather.epw)",
    )
    parser.add_argument(
        "--mock",
        action="store_true",
        help="Force mock simulation mode (skip EnergyPlus even if available)",
    )
    return parser.parse_args()


def main() -> None:
    """Main entry point for the Eco-Loop system."""
    _print_banner()

    args = _parse_args()

    # ── Environment Check ──
    status = _check_environment()
    _print_status(status)

    # Check critical dependencies
    if not status["requests"]:
        print("❌ FATAL: 'requests' package is required. Install with:")
        print("   pip install -r requirements.txt")
        sys.exit(1)

    # ── LLM Connectivity Check ──
    print("  🌐 Checking LLM connectivity...")
    _check_llm_connectivity(status["llm_url"])
    print()

    # ── Model Files Check ──
    os.makedirs("models", exist_ok=True)
    os.makedirs("output", exist_ok=True)

    idf_path = args.idf
    epw_path = args.epw

    if not os.path.exists(idf_path):
        print(f"  ⚠️  IDF file not found: {idf_path}")
        print(f"     Place your building model in the models/ directory.")
        print(f"     See models/README.md for instructions.\n")

    if not os.path.exists(epw_path):
        print(f"  ⚠️  EPW weather file not found: {epw_path}")
        print(f"     Download from: https://climate.onebuilding.org/\n")

    # ── Launch Simulation ──
    print("  🚀 Launching Eco-Loop simulation...\n")

    t0 = time.time()

    # Import here to allow the environment check to run first
    from energy_runner import run_simulation

    if args.mock:
        # Force mock mode by providing a non-existent IDF
        run_simulation("__mock__", epw_path)
    else:
        run_simulation(idf_path, epw_path)

    elapsed = time.time() - t0

    # ── Post-Run Instructions ──
    print("\n" + "=" * 60)
    print("  🎉 Eco-Loop Run Complete!")
    print(f"  ⏱️  Total wall-clock time: {elapsed:.1f}s")
    print("=" * 60)
    print()
    print("  Next steps:")
    print("  ─────────────────────────────────────────────")
    print("  1. View the dashboard:")
    print("     streamlit run dashboard.py")
    print()
    print("  2. Check raw simulation data:")
    print("     simulation_log.csv")
    print()
    print("  3. Read the architecture document:")
    print("     architecture.md")
    print()


if __name__ == "__main__":
    main()
