"""
Eco-Loop: Streamlit Dashboard
================================
Visualizes the quantitative energy savings and thermal comfort metrics
from the Eco-Loop autonomous building agent simulation.

Features:
  • Side-by-side KPI cards (energy saved, comfort violations, PMV)
  • Interactive Plotly charts for energy consumption over time
  • Zone temperature with ASHRAE comfort band overlay
  • Cooling setpoint trajectory plot
  • Cumulative energy savings waterfall
  • Auto-generates demo data if simulation_log.csv is missing

Run with:
    streamlit run dashboard.py
"""

import os
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import plotly.express as px
import streamlit as st


# =====================================================================
# 1. PAGE CONFIGURATION
# =====================================================================

st.set_page_config(
    page_title="Eco-Loop Dashboard",
    page_icon="♻️",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Premium CSS styling
st.markdown("""
<style>
    @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');

    html, body, [class*="css"] {
        font-family: 'Inter', sans-serif;
    }

    .main > div {
        padding-top: 1.5rem;
    }

    .stMetric {
        background: linear-gradient(135deg, #1a1a2e 0%, #16213e 100%);
        border-radius: 12px;
        padding: 16px;
        border: 1px solid rgba(255, 255, 255, 0.08);
        box-shadow: 0 4px 20px rgba(0, 0, 0, 0.3);
    }

    .stMetric label {
        color: #8892b0 !important;
        font-size: 0.85rem !important;
        font-weight: 500 !important;
        text-transform: uppercase;
        letter-spacing: 0.5px;
    }

    .stMetric [data-testid="stMetricValue"] {
        color: #ccd6f6 !important;
        font-size: 1.8rem !important;
        font-weight: 700 !important;
    }

    h1 {
        background: linear-gradient(90deg, #64ffda, #48bb78, #38b2ac);
        -webkit-background-clip: text;
        -webkit-text-fill-color: transparent;
        font-weight: 700;
    }

    .eco-header {
        text-align: center;
        padding: 1rem 0;
        margin-bottom: 1rem;
    }

    .eco-badge {
        display: inline-block;
        background: linear-gradient(135deg, #64ffda20, #48bb7820);
        border: 1px solid #64ffda40;
        border-radius: 20px;
        padding: 4px 14px;
        font-size: 0.75rem;
        color: #64ffda;
        letter-spacing: 1px;
        text-transform: uppercase;
        margin-bottom: 8px;
    }
</style>
""", unsafe_allow_html=True)


# =====================================================================
# 2. DATA LOADING
# =====================================================================

CSV_PATH = "simulation_log.csv"

# ASHRAE comfort bounds
COMFORT_MIN = 21.0
COMFORT_MAX = 25.5


@st.cache_data(ttl=30)  # Refresh every 30s for live simulation watching
def load_simulation_data() -> pd.DataFrame:
    """
    Loads the simulation log CSV. If it doesn't exist, generates
    realistic synthetic data for dashboard demonstration.
    """
    if os.path.exists(CSV_PATH):
        df = pd.read_csv(CSV_PATH)
        df["Timestamp"] = pd.to_datetime(df["Timestamp"])
        return df

    # ── Generate Demo Data ──
    st.sidebar.warning("📂 No simulation_log.csv found. Showing demo data.")

    days = 7
    steps_per_hour = 4  # 15-min intervals
    n = days * 24 * steps_per_hour

    timestamps = [
        datetime(2026, 7, 1) + timedelta(minutes=15 * i)
        for i in range(n)
    ]
    sim_hours = np.arange(n) * 0.25

    # Outdoor temperature (sinusoidal, peaks at 14:00)
    hour_of_day = sim_hours % 24
    outdoor_temp = 28 + 5 * np.sin((hour_of_day - 6) * np.pi / 12)
    outdoor_temp += np.random.normal(0, 0.3, n)

    # Baseline: rigid BMS at 22°C setpoint — overcools, wastes energy
    baseline_temp = 22.0 + np.sin(sim_hours * np.pi / 12) * 1.5
    baseline_temp += np.random.normal(0, 0.2, n)
    baseline_energy = 5.0 + np.maximum(0, (outdoor_temp - baseline_temp) * 0.4)
    baseline_energy += np.random.normal(0, 0.3, n)

    # AI-optimized: Eco-Loop agent — floats setpoint intelligently
    ai_setpoint = 24.0 + np.sin(sim_hours * np.pi / 12) * 0.8
    ai_temp = 23.5 + np.sin(sim_hours * np.pi / 12) * 1.0
    ai_temp += np.random.normal(0, 0.15, n)
    ai_energy = 3.5 + np.maximum(0, (outdoor_temp - ai_temp) * 0.25)
    ai_energy += np.random.normal(0, 0.2, n)

    pmv = (ai_temp - 23.0) * 0.5

    df = pd.DataFrame({
        "Timestamp": timestamps,
        "Simulation_Hour": sim_hours,
        "Zone_Temp_C": ai_temp,
        "Outdoor_Temp_C": outdoor_temp,
        "HVAC_Energy_W": ai_energy * 1000,
        "HVAC_Energy_kWh": ai_energy,
        "Cooling_Setpoint_C": ai_setpoint,
        "PMV_Index": pmv,
        "Baseline_Temp_C": baseline_temp,
        "Baseline_Energy_kWh": baseline_energy,
        "AI_Temp_C": ai_temp,
        "AI_Energy_kWh": ai_energy,
        "LLM_Triggered": (np.random.random(n) > 0.85).astype(int),
    })
    return df


df = load_simulation_data()


# =====================================================================
# 3. KPI CALCULATIONS
# =====================================================================

total_baseline_energy = df["Baseline_Energy_kWh"].sum()
total_ai_energy = df["AI_Energy_kWh"].sum()
energy_saved = total_baseline_energy - total_ai_energy
pct_saved = (energy_saved / total_baseline_energy) * 100 if total_baseline_energy > 0 else 0

baseline_violations = len(
    df[(df["Baseline_Temp_C"] < COMFORT_MIN) | (df["Baseline_Temp_C"] > COMFORT_MAX)]
)
ai_violations = len(
    df[(df["AI_Temp_C"] < COMFORT_MIN) | (df["AI_Temp_C"] > COMFORT_MAX)]
)

avg_pmv = df["PMV_Index"].mean() if "PMV_Index" in df.columns else 0.0
llm_calls = int(df["LLM_Triggered"].sum()) if "LLM_Triggered" in df.columns else 0


# =====================================================================
# 4. DASHBOARD HEADER
# =====================================================================

st.markdown("""
<div class="eco-header">
    <div class="eco-badge">Autonomous Building Agent</div>
</div>
""", unsafe_allow_html=True)

st.title("♻️ Eco-Loop: AI-Driven HVAC Optimization")
st.markdown(
    "**Real-time validation of Agentic HVAC Control vs. Rigid BMS Scheduling**  \n"
    "Powered by Open-Source LLM (Llama 3) via Model Context Protocol (MCP)"
)
st.divider()


# =====================================================================
# 5. KEY METRICS ROW
# =====================================================================

col1, col2, col3, col4, col5 = st.columns(5)

with col1:
    st.metric(
        label="Baseline Energy",
        value=f"{total_baseline_energy:,.0f} kWh",
    )
with col2:
    st.metric(
        label="Eco-Loop Energy",
        value=f"{total_ai_energy:,.0f} kWh",
        delta=f"-{pct_saved:.1f}%",
        delta_color="inverse",
    )
with col3:
    st.metric(
        label="Energy Saved",
        value=f"{energy_saved:,.0f} kWh",
        delta=f"{pct_saved:.1f}% reduction",
        delta_color="off",
    )
with col4:
    st.metric(
        label="Avg PMV Index",
        value=f"{avg_pmv:+.2f}",
        help="Predicted Mean Vote: 0 = neutral, ±0.5 = slightly warm/cool",
    )
with col5:
    delta_v = ai_violations - baseline_violations
    st.metric(
        label="Comfort Violations",
        value=f"{ai_violations} vs {baseline_violations}",
        delta=f"{delta_v:+d} (AI vs BMS)",
        delta_color="inverse",
    )

st.divider()


# =====================================================================
# 5B. QUANTITATIVE SUMMARY TABLE (Judges requirement)
# =====================================================================

st.subheader("📋 Quantitative Savings Summary")

sum_col1, sum_col2 = st.columns([2, 1])

with sum_col1:
    summary_data = {
        "Metric": [
            "Total Energy Consumed (kWh)",
            "Energy Saved (kWh)",
            "Percentage Reduction (%)",
            "Avg Zone Temperature (°C)",
            "Comfort Violations (timesteps)",
            "Avg PMV Index",
            "Simulation Duration (days)",
        ],
        "Baseline BMS": [
            f"{total_baseline_energy:,.1f}",
            "—",
            "—",
            f"{df['Baseline_Temp_C'].mean():.2f}",
            f"{baseline_violations}",
            "N/A",
            f"{(df['Timestamp'].max() - df['Timestamp'].min()).days}",
        ],
        "Eco-Loop (AI Agent)": [
            f"{total_ai_energy:,.1f}",
            f"{energy_saved:,.1f}",
            f"{pct_saved:.1f}%",
            f"{df['AI_Temp_C'].mean():.2f}",
            f"{ai_violations}",
            f"{avg_pmv:+.2f}",
            f"{(df['Timestamp'].max() - df['Timestamp'].min()).days}",
        ],
    }
    summary_df = pd.DataFrame(summary_data)
    st.dataframe(
        summary_df,
        use_container_width=True,
        hide_index=True,
    )

with sum_col2:
    st.markdown("### 💾 Export Data")
    st.markdown("Download the full simulation log for independent verification.")

    # CSV download button
    csv_export = df.to_csv(index=False).encode("utf-8")
    st.download_button(
        label="📥 Download Simulation Data (CSV)",
        data=csv_export,
        file_name="eco_loop_results.csv",
        mime="text/csv",
        use_container_width=True,
    )

    # Summary download
    summary_csv = summary_df.to_csv(index=False).encode("utf-8")
    st.download_button(
        label="📥 Download Summary Table (CSV)",
        data=summary_csv,
        file_name="eco_loop_summary.csv",
        mime="text/csv",
        use_container_width=True,
    )

st.divider()


# =====================================================================
# 6. ENERGY CONSUMPTION CHART
# =====================================================================

st.subheader("⚡ Energy Consumption: AI Agent vs. Baseline BMS")

fig_energy = go.Figure()

fig_energy.add_trace(go.Scatter(
    x=df["Timestamp"], y=df["Baseline_Energy_kWh"],
    mode="lines",
    name="Baseline BMS (Fixed 22°C)",
    line=dict(color="#636e72", width=1.5, dash="dot"),
    opacity=0.7,
))

fig_energy.add_trace(go.Scatter(
    x=df["Timestamp"], y=df["AI_Energy_kWh"],
    mode="lines",
    name="Eco-Loop (AI Agent)",
    line=dict(color="#00b894", width=2.5),
    fill="tonexty",
    fillcolor="rgba(0, 184, 148, 0.08)",
))

fig_energy.update_layout(
    xaxis_title="Simulation Time",
    yaxis_title="Energy Consumption (kWh)",
    hovermode="x unified",
    template="plotly_dark",
    plot_bgcolor="rgba(0,0,0,0)",
    paper_bgcolor="rgba(0,0,0,0)",
    margin=dict(l=0, r=0, t=30, b=0),
    legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
    height=400,
)
st.plotly_chart(fig_energy, use_container_width=True)


# =====================================================================
# 7. TEMPERATURE & COMFORT CHART
# =====================================================================

st.subheader("🌡️ Zone Temperature & Thermal Comfort Bounds")

fig_temp = go.Figure()

# ASHRAE Comfort Band (shaded region)
fig_temp.add_trace(go.Scatter(
    x=df["Timestamp"].tolist() + df["Timestamp"].tolist()[::-1],
    y=[COMFORT_MAX] * len(df) + [COMFORT_MIN] * len(df),
    fill="toself",
    fillcolor="rgba(100, 255, 218, 0.08)",
    line=dict(color="rgba(100, 255, 218, 0.3)", width=1, dash="dash"),
    name="ASHRAE Comfort Zone (21–25.5°C)",
    hoverinfo="skip",
))

fig_temp.add_trace(go.Scatter(
    x=df["Timestamp"], y=df["Baseline_Temp_C"],
    mode="lines",
    name="Baseline Zone Temp",
    line=dict(color="#636e72", width=1.5, dash="dot"),
    opacity=0.7,
))

fig_temp.add_trace(go.Scatter(
    x=df["Timestamp"], y=df["AI_Temp_C"],
    mode="lines",
    name="Eco-Loop Zone Temp",
    line=dict(color="#fd79a8", width=2.5),
))

# Show setpoint line if available
if "Cooling_Setpoint_C" in df.columns:
    fig_temp.add_trace(go.Scatter(
        x=df["Timestamp"], y=df["Cooling_Setpoint_C"],
        mode="lines",
        name="AI Cooling Setpoint",
        line=dict(color="#ffeaa7", width=1.5, dash="dash"),
        opacity=0.6,
    ))

fig_temp.update_layout(
    xaxis_title="Simulation Time",
    yaxis_title="Temperature (°C)",
    hovermode="x unified",
    template="plotly_dark",
    plot_bgcolor="rgba(0,0,0,0)",
    paper_bgcolor="rgba(0,0,0,0)",
    margin=dict(l=0, r=0, t=30, b=0),
    legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
    height=400,
)
st.plotly_chart(fig_temp, use_container_width=True)


# =====================================================================
# 8. CUMULATIVE ENERGY SAVINGS
# =====================================================================

st.subheader("📈 Cumulative Energy Savings Over Time")

df_cum = df.copy()
df_cum["Cumulative_Baseline"] = df_cum["Baseline_Energy_kWh"].cumsum()
df_cum["Cumulative_AI"] = df_cum["AI_Energy_kWh"].cumsum()
df_cum["Cumulative_Savings"] = df_cum["Cumulative_Baseline"] - df_cum["Cumulative_AI"]

fig_cumulative = go.Figure()

fig_cumulative.add_trace(go.Scatter(
    x=df_cum["Timestamp"], y=df_cum["Cumulative_Savings"],
    mode="lines",
    name="Cumulative Energy Saved (kWh)",
    line=dict(color="#00cec9", width=3),
    fill="tozeroy",
    fillcolor="rgba(0, 206, 201, 0.12)",
))

fig_cumulative.update_layout(
    xaxis_title="Simulation Time",
    yaxis_title="Cumulative Energy Saved (kWh)",
    template="plotly_dark",
    plot_bgcolor="rgba(0,0,0,0)",
    paper_bgcolor="rgba(0,0,0,0)",
    margin=dict(l=0, r=0, t=30, b=0),
    height=350,
)
st.plotly_chart(fig_cumulative, use_container_width=True)


# =====================================================================
# 9. PMV COMFORT INDEX OVER TIME
# =====================================================================

if "PMV_Index" in df.columns:
    st.subheader("😌 Predicted Mean Vote (PMV) Comfort Index")

    fig_pmv = go.Figure()

    # Comfortable band: PMV between -0.5 and +0.5
    fig_pmv.add_trace(go.Scatter(
        x=df["Timestamp"].tolist() + df["Timestamp"].tolist()[::-1],
        y=[0.5] * len(df) + [-0.5] * len(df),
        fill="toself",
        fillcolor="rgba(85, 239, 196, 0.1)",
        line=dict(color="rgba(85, 239, 196, 0.3)", width=1),
        name="Comfortable (PMV ±0.5)",
        hoverinfo="skip",
    ))

    fig_pmv.add_trace(go.Scatter(
        x=df["Timestamp"], y=df["PMV_Index"],
        mode="lines",
        name="PMV Index",
        line=dict(color="#a29bfe", width=2),
    ))

    fig_pmv.add_hline(y=0, line_dash="dash", line_color="rgba(255,255,255,0.2)")

    fig_pmv.update_layout(
        xaxis_title="Simulation Time",
        yaxis_title="PMV Index",
        yaxis_range=[-2, 2],
        template="plotly_dark",
        plot_bgcolor="rgba(0,0,0,0)",
        paper_bgcolor="rgba(0,0,0,0)",
        margin=dict(l=0, r=0, t=30, b=0),
        height=300,
    )
    st.plotly_chart(fig_pmv, use_container_width=True)


# =====================================================================
# 10. SIDEBAR — AGENT INFO & CONTROLS
# =====================================================================

with st.sidebar:
    st.header("♻️ Eco-Loop Agent")
    st.divider()

    st.markdown("### 🤖 Agent Configuration")
    st.markdown(f"""
    | Parameter | Value |
    |-----------|-------|
    | **LLM Model** | Llama 3 (Ollama) |
    | **Protocol** | MCP (Tool Calling) |
    | **Trigger Mode** | Event-Driven |
    | **Call Interval** | 1 sim. hour |
    | **Temp Δ Trigger** | 1.0°C |
    | **Total LLM Calls** | {llm_calls} |
    """)

    st.divider()

    st.markdown("### 🛡️ Safety Bounds")
    st.slider(
        "Comfort Max (°C)", 22.0, 28.0, COMFORT_MAX, step=0.5, disabled=True
    )
    st.slider(
        "Comfort Min (°C)", 18.0, 22.0, COMFORT_MIN, step=0.5, disabled=True
    )
    st.slider(
        "Setpoint Max (°C)", 24.0, 28.0, 26.0, step=0.5, disabled=True
    )
    st.slider(
        "Setpoint Min (°C)", 18.0, 22.0, 20.0, step=0.5, disabled=True
    )

    st.divider()

    st.markdown("### 📊 Simulation Stats")
    st.info(f"📝 Data points: {len(df):,}")
    st.info(f"⏱️ Simulation span: {(df['Timestamp'].max() - df['Timestamp'].min()).days} days")

    if os.path.exists(CSV_PATH):
        st.success("✅ Connected to live simulation data")
    else:
        st.warning("🧪 Running in demo mode (synthetic data)")

    st.divider()
    st.caption("Eco-Loop v1.0 • Hackathon PoC • 2026")
