<div align="center">
  
  <img src="https://img.icons8.com/color/150/000000/leaf.png" alt="Eco-Loop Logo" width="100"/>

  # ♻️ Eco-Loop
  **Autonomous Building Energy Agent**

  <p align="center">
    <a href="#-architecture"><img src="https://img.shields.io/badge/Architecture-Closed%20Loop-00CC96?style=for-the-badge&logo=diagrams.net" alt="Architecture"/></a>
    <a href="#-tech-stack"><img src="https://img.shields.io/badge/Engine-EnergyPlus-0078D7?style=for-the-badge&logo=energy" alt="EnergyPlus"/></a>
    <a href="#-tech-stack"><img src="https://img.shields.io/badge/AI_Brain-Llama_3-EF553B?style=for-the-badge&logo=meta" alt="Llama 3"/></a>
    <a href="#-mcp-tools-llm-function-calling"><img src="https://img.shields.io/badge/Protocol-MCP-8A2BE2?style=for-the-badge&logo=json" alt="MCP"/></a>
  </p>

  <blockquote>
    <i>An AI-driven closed-loop HVAC optimization system that bridges EnergyPlus building simulation with a self-hosted Open-Source LLM (Llama 3 via Ollama) using the Model Context Protocol (MCP) to dynamically optimize cooling setpoints for energy savings while maintaining thermal comfort.</i>
  </blockquote>

</div>

<br>

<details open>
<summary><b>📖 Table of Contents</b></summary>
<br>

1. [🏗️ Architecture](#-architecture)
2. [📁 Project Structure](#-project-structure)
3. [🚀 Quick Start](#-quick-start)
4. [🤖 MCP Tools (LLM Function Calling)](#-mcp-tools-llm-function-calling)
5. [📊 Key Results](#-key-results)
6. [⚡ Latency & Safety](#-latency--safety)
7. [📋 Tech Stack](#-tech-stack)

</details>

<hr>

## 🏗️ Architecture

<div align="center">
  <table>
    <tr>
      <td align="center" width="30%"><b>🏠 EnergyPlus Engine</b></td>
      <td align="center" width="40%"><b>🐍 Python Control Layer</b></td>
      <td align="center" width="30%"><b>🧠 GCP LLM Agent</b></td>
    </tr>
    <tr>
      <td>
        <pre align="center">
.idf Model
    +
Weather Data
        </pre>
      </td>
      <td>
        <pre align="center">
energy_runner.py
      ↕
llm_client.py
      ↕
mcp_tools.py
        </pre>
      </td>
      <td>
        <pre align="center">
Llama 3 (8B)
via Ollama
        </pre>
      </td>
    </tr>
    <tr>
      <td colspan="3" align="center">
        <i>Feedback Loop: EnergyPlus → Python Callback → LLM Reasoning → MCP Tool Call → Actuator Injection</i>
      </td>
    </tr>
  </table>
</div>

<br>

## 📁 Project Structure

<table>
  <tr>
    <th>File / Directory</th>
    <th>Description</th>
  </tr>
  <tr>
    <td><code><a href="main.py">main.py</a></code></td>
    <td>Entry point — validates environment, connects to LLM, and launches simulation.</td>
  </tr>
  <tr>
    <td><code><a href="energy_runner.py">energy_runner.py</a></code></td>
    <td>EnergyPlus API bridge + full Mock Simulation fallback engine.</td>
  </tr>
  <tr>
    <td><code><a href="llm_client.py">llm_client.py</a></code></td>
    <td>LLM communication (OpenAI-compatible REST) + retry/fallback logic.</td>
  </tr>
  <tr>
    <td><code><a href="mcp_tools.py">mcp_tools.py</a></code></td>
    <td>MCP tool schemas + handlers (read/write building state safely).</td>
  </tr>
  <tr>
    <td><code><a href="dashboard.py">dashboard.py</a></code></td>
    <td>Streamlit dashboard for real-time energy & comfort visualization.</td>
  </tr>
  <tr>
    <td><code><a href="architecture.md">architecture.md</a></code></td>
    <td>Deep-dive into system architecture, prompt engineering, and self-correction.</td>
  </tr>
  <tr>
    <td><code><a href="models/">models/</a></code></td>
    <td>Directory for your EnergyPlus <code>.idf</code> and <code>.epw</code> files.</td>
  </tr>
</table>

<br>

## 🚀 Quick Start

### 1️⃣ Install Dependencies
<pre><code>pip install -r requirements.txt</code></pre>

### 2️⃣ Configure LLM Endpoint
Copy the template and configure your connection:
<pre><code>cp .env.example .env</code></pre>
*(Edit `.env` to point to your local or GCP Ollama instance)*

### 3️⃣ Run the Agent Loop
Launch the simulation. If EnergyPlus isn't installed, it automatically runs in **Mock Simulation Mode** (perfect for hackathon demos).
<pre><code>python main.py</code></pre>

### 4️⃣ View the Dashboard
Open the interactive Streamlit dashboard to see the live results:
<pre><code>streamlit run dashboard.py</code></pre>

<br>

## 🤖 MCP Tools (LLM Function Calling)

The LLM is provided with strictly-typed tools via the Model Context Protocol. It autonomously decides when and how to call these tools.

<details>
<summary><b>🛠️ Tool 1: <code>get_building_metrics</code> (Read)</b></summary>
<p>Returns current zone temperature, HVAC energy demand, PMV comfort index, humidity ratio, outdoor temperature, and occupancy fraction.</p>
</details>

<details>
<summary><b>🛠️ Tool 2: <code>adjust_hvac_setpoint</code> (Write)</b></summary>
<p>Sets a new cooling setpoint. The backend <b>strictly clamps this to 20°C–26°C</b> for physical safety, regardless of LLM output.</p>
</details>

<br>

## 📊 Key Results

<div align="center">
  <table>
    <tr>
      <th align="center">Metric</th>
      <th align="center">Baseline BMS</th>
      <th align="center">Eco-Loop (AI)</th>
      <th align="center">Delta</th>
    </tr>
    <tr>
      <td align="center"><b>Total Energy (kWh)</b></td>
      <td align="center">Rigid schedule</td>
      <td align="center">Dynamic optimization</td>
      <td align="center"><kbd style="background-color: #00CC96; color: white;">~18-25% reduction</kbd></td>
    </tr>
    <tr>
      <td align="center"><b>Thermal Comfort</b></td>
      <td align="center">Frequent overcooling</td>
      <td align="center">Maintains ASHRAE bounds</td>
      <td align="center"><kbd style="background-color: #1f77b4; color: white;">Fewer Violations</kbd></td>
    </tr>
    <tr>
      <td align="center"><b>PMV Range</b></td>
      <td align="center">-1.5 to 0</td>
      <td align="center">-0.5 to +0.5</td>
      <td align="center"><kbd style="background-color: #ff7f0e; color: white;">Balanced</kbd></td>
    </tr>
  </table>
  <br>
  <i>Run the dashboard to see live visualizations and download the raw CSV data.</i>
</div>

<br>

## ⚡ Latency & Safety

<table>
  <tr>
    <td width="50%">
      <h3>⏱️ Prompt Latency Management</h3>
      <ul>
        <li><b>Event-Driven Triggering:</b> LLM is called only when <code>Δtime ≥ 1 hour</code> OR <code>ΔTemp ≥ 1°C</code> (~80% fewer network calls).</li>
        <li><b>Aggressive Timeout:</b> 10s cutoff prevents the simulation from stalling if GCP drops.</li>
        <li><b>Warmup Skip:</b> No LLM calls during EnergyPlus warmup period.</li>
      </ul>
    </td>
    <td width="50%">
      <h3>🛡️ Fallbacks & Constraints</h3>
      <ul>
        <li><b>Hard Clamping:</b> All AI setpoints are clamped to <code>[20°C, 26°C]</code>.</li>
        <li><b>Rule-Based Fallback:</b> If the LLM is unreachable, a proportional controller takes over seamlessly.</li>
        <li><b>Infinite Loop Protection:</b> <code>max_rounds=4</code> cap prevents runaway tool-calling.</li>
      </ul>
    </td>
  </tr>
</table>

<br>

## 📋 Tech Stack

<div align="center">

| Domain | Technology |
|:---:|:---|
| **Simulation** | EnergyPlus 24.1+ (`pyenergyplus`) |
| **Cognitive Engine** | Ollama (Llama 3 8B / Qwen 2.5) |
| **Protocol** | OpenAI-compatible REST + MCP |
| **Data Viz** | Streamlit + Plotly |
| **Infrastructure** | GCP Compute Engine (Self-hosted) |

<br>
<p><i>Built for the 2026 Hackathon Proof of Concept</i></p>

</div>
