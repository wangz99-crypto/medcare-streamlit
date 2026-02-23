# 🏥 MEDCARE Appointment System — Monte Carlo Decision Simulator

A simulation-based decision tool to evaluate appointment scheduling policies under real-world uncertainty.

This project models MEDCARE’s daily clinic schedule and evaluates operational improvements using Monte Carlo simulation.

## 🎯 Objective

The goal is to:

- **Quantify system robustness** under arrival and duration variability
- **Compare baseline vs proposed** scheduling policies
- Evaluate impact on:
  -  **Patient WAIT time**
  -  **Doctor IDLE time**
  -  **Overtime / On-time completion**
- **Support data-driven operational decisions**

## 🧠 Business Context

Each clinic day schedules:

- **8 × 15-minute appointments**
- **8 × 20-minute appointments**

**Baseline target end time:** 12:00 PM

Real-world variability includes:

- **Early / late patient arrivals**
- **Appointment duration overruns**

This variability creates cascading delays that impact:

- **Patient satisfaction**
- **Staff fatigue**
- **Operational predictability**

## 🔬 Methodology

We use **Monte Carlo simulation**:

- **Historical arrival pool** (~1000 observations)
- **15-minute duration pool** (~500 observations)
- **20-minute duration pool** (~500 observations)

Each simulation scenario:

- **Reshuffles data without replacement**
- **Simulates 62 full clinic days**
- **Computes system performance metrics**

We then evaluate performance across hundreds of scenarios to measure robustness.

## 📊 Performance Metrics

### WAIT (Patient Experience)

**Final target:**

- **avg WAIT ≤ 8 minutes**
- **p90 WAIT ≤ 12 minutes**

**Stage-1 target:**

- **avg WAIT ≤ 12 minutes**
- **p90 WAIT ≤ 25 minutes**

### COMPLETE (On-Time Performance)

Measured using **overtime** (minutes past target end time).

Final target:

- **avg overtime ≤ 8 minutes**
- **overtime std ≤ 5 minutes**

Stage-1 target:

- **avg overtime ≤ 30 minutes**
- **overtime std ≤ 12 minutes**

### IDLE (Doctor Utilization)

- **avg idle ≤ 10 minutes**
- **p90 idle ≤ 16 minutes**

## ⚙️ Evaluated Policies

The simulator allows testing combinations of:

### 1️⃣ Buffer Insertions

Insert **3 structural buffers** before appointments #10, #12, #14.

### 2️⃣ Grace Period Reduction

Cap **maximum tolerated lateness**.

### 3️⃣ Duration Overrun Cap

Limit **appointment overrun above scheduled duration**.

### 4️⃣ Structural Target Adjustment

Target end time becomes:

**12:00 PM + 3 × buffer_minutes**

### 5️⃣ Nurse Pre-Check Optimization (Enhanced Model)

Early-arriving patients complete intake procedures before physician time.

**Up to 5 minutes of physician time saved.**

Reduces effective service duration.

Improves system smoothing without extending clinic hours.

This represents **resource optimization** rather than schedule expansion.

## Application Structure

### app.py

Streamlit front-end:

- **Decision simulator**
- **Baseline vs proposed comparison**
- **Scenario-level visualization**
- **Gantt timeline**
- **KPI distribution plots**

### medcare_sim.py

Core simulation engine:

- **Monte Carlo logic**
- **Scheduling mechanics**
- **Policy implementation**
- **Performance metric computation**

### MEDCARE Data.xlsx

**Historical variability pools** (Sheet2).

### excel_model/

Contains:

- **MEDCARE_Full_Model.xlsx**
- **explanation.pdf** (model logic documentation)

## 🚀 Running the App

Install dependencies:

```
pip install -r requirements.txt
```
Run locally:
```
streamlit run app.py
```


## 📈 What This Demonstrates

This project showcases:

- **Simulation-based operational modeling**
- **Monte Carlo robustness evaluation**
- **Policy sensitivity analysis**
- **Business-facing analytics storytelling**
- **Streamlit-based decision interface**

## 🧩 Implementation Recommendation

For real-world deployment:

- **Pilot selected policies** (buffers + nurse pre-check).
- **Monitor WAIT and overtime** metrics.
- **Refresh arrival and duration pools** quarterly.
- **Recalibrate model parameters**.

## 📌 Key Insight

The baseline system is **vulnerable to routine variability**.

Combining structural buffers with nurse pre-check optimization:

- **Reduces patient waiting**
- **Improves on-time completion stability**
- **Maintains high resource utilization**
- **Enhances predictability** without extending clinic hours