import streamlit as st
import matplotlib.pyplot as plt

from medcare_sim import (
    load_pools,
    run_monte_carlo,
    simulate_one_scenario_table,
    simulate_one_day_timeline,
    target_end_with_buffer,
    BASE_END_MIN,
)

st.set_page_config(page_title="MEDCARE Decision Simulator", layout="wide")

# =========================
# Locked data source
# =========================
EXCEL_PATH = "MEDCARE Data.xlsx"
SHEET_NAME = "Sheet2"
arrivals, dur15, dur20 = load_pools(EXCEL_PATH, sheet_name=SHEET_NAME)

# =========================
# Style tweaks
# =========================
st.markdown(
    """
<style>
section[data-testid="stSidebar"] .stRadio > div { gap: 0.35rem; }
div, button { white-space: normal; }
</style>
""",
    unsafe_allow_html=True,
)

# =========================
# Evaluation thresholds (Stage-1 vs Final)
# =========================
# WAIT:
WAIT_EXCELLENT_AVG = 5
WAIT_EXCELLENT_P90 = 8

# Stage-1 "Good+" (more realistic for rollout; helps Aggressive reach "Good+")
WAIT_GOODPLUS_AVG = 12
WAIT_GOODPLUS_P90 = 25

# Final "Good" (your proposal target; stricter)
WAIT_FINALGOOD_AVG = 8
WAIT_FINALGOOD_P90 = 12

# IDLE (keep as-is)
IDLE_GOOD_AVG = 10
IDLE_GOOD_P90 = 16

# OVERTIME (Completion / on-time):
# Final target (strict)
OT_FINALGOOD_AVG = 8
OT_FINALGOOD_STD = 5
# Stage-1 target (rollout)
OT_GOODPLUS_AVG = 30
OT_GOODPLUS_STD = 12


# =========================
# Helpers
# =========================
def fmt_pct(x: float) -> str:
    return f"{x*100:.1f}%"


def metric_delta(new: float, base: float, suffix: str = "") -> str:
    d = new - base
    sign = "+" if d >= 0 else ""
    return f"{sign}{d:.2f}{suffix}"


def wait_level_label(wait_avg: float, wait_p90: float) -> str:
    """
    Labels are business-facing:
    - Excellent: final/ideal service level
    - Good+: rollout acceptable (Stage-1)
    - Needs work: misses Stage-1
    """
    if (wait_avg < WAIT_EXCELLENT_AVG) and (wait_p90 < WAIT_EXCELLENT_P90):
        return "🟢 Excellent"
    if (wait_avg <= WAIT_GOODPLUS_AVG) and (wait_p90 <= WAIT_GOODPLUS_P90):
        return "🟡 Good+"
    return "🔴 Needs work"


def explain_wait(wait_avg: float, wait_p90: float) -> str:
    if (wait_avg < WAIT_EXCELLENT_AVG) and (wait_p90 < WAIT_EXCELLENT_P90):
        return (
            f"🟢 Excellent — very strong patient experience "
            f"(avg<{WAIT_EXCELLENT_AVG}, p90<{WAIT_EXCELLENT_P90})."
        )

    # Stage-1 acceptable
    if (wait_avg <= WAIT_GOODPLUS_AVG) and (wait_p90 <= WAIT_GOODPLUS_P90):
        # also show whether it meets the final target
        meets_final = (wait_avg <= WAIT_FINALGOOD_AVG) and (wait_p90 <= WAIT_FINALGOOD_P90)
        if meets_final:
            return (
                f"🟡 Good+ — meets rollout targets AND also meets final targets "
                f"(avg≤{WAIT_FINALGOOD_AVG}, p90≤{WAIT_FINALGOOD_P90})."
            )
        return (
            f"🟡 Good+ — meets rollout targets "
            f"(avg≤{WAIT_GOODPLUS_AVG}, p90≤{WAIT_GOODPLUS_P90}). "
            f"Final targets are stricter (avg≤{WAIT_FINALGOOD_AVG}, p90≤{WAIT_FINALGOOD_P90})."
        )

    # Needs work: show why
    reasons = []
    if wait_avg > WAIT_GOODPLUS_AVG:
        reasons.append(f"avg WAIT exceeds {WAIT_GOODPLUS_AVG} by {wait_avg-WAIT_GOODPLUS_AVG:.2f} min")
    if wait_p90 > WAIT_GOODPLUS_P90:
        reasons.append(f"p90 WAIT exceeds {WAIT_GOODPLUS_P90} by {wait_p90-WAIT_GOODPLUS_P90:.2f} min")
    return "🔴 Needs work — " + "; ".join(reasons) + "."


def explain_overtime(overtime_avg: float, overtime_std: float) -> str:
    """
    Note: 'overtime' is computed vs target end time:
      target = 12:00 + 3×buffer_minutes (structure adjustment)
    """
    # Final strict
    if (overtime_avg <= OT_FINALGOOD_AVG) and (overtime_std <= OT_FINALGOOD_STD):
        return f"🟢 Excellent — consistently on-time (avg≤{OT_FINALGOOD_AVG}, std≤{OT_FINALGOOD_STD})."

    # Stage-1 acceptable
    if (overtime_avg <= OT_GOODPLUS_AVG) and (overtime_std <= OT_GOODPLUS_STD):
        return (
            f"🟡 Good+ — acceptable stability for rollout "
            f"(avg≤{OT_GOODPLUS_AVG}, std≤{OT_GOODPLUS_STD}). "
            f"Final target is stricter (avg≤{OT_FINALGOOD_AVG}, std≤{OT_FINALGOOD_STD})."
        )

    reasons = []
    if overtime_avg > OT_GOODPLUS_AVG:
        reasons.append(f"avg Overtime exceeds {OT_GOODPLUS_AVG} by {overtime_avg-OT_GOODPLUS_AVG:.2f} min")
    if overtime_std > OT_GOODPLUS_STD:
        reasons.append(f"Overtime std exceeds {OT_GOODPLUS_STD} by {overtime_std-OT_GOODPLUS_STD:.2f} min")
    return "🔴 Needs work — " + "; ".join(reasons) + "."


def explain_idle(idle_avg: float, idle_p90: float) -> str:
    ok_avg = idle_avg <= IDLE_GOOD_AVG
    ok_p90 = idle_p90 <= IDLE_GOOD_P90
    if ok_avg and ok_p90:
        return f"🟢 Good — idle is within targets (avg≤{IDLE_GOOD_AVG}, p90≤{IDLE_GOOD_P90})."
    reasons = []
    if not ok_avg:
        reasons.append(f"avg IDLE exceeds {IDLE_GOOD_AVG} by {idle_avg-IDLE_GOOD_AVG:.2f} min")
    if not ok_p90:
        reasons.append(f"p90 IDLE exceeds {IDLE_GOOD_P90} by {idle_p90-IDLE_GOOD_P90:.2f} min")
    return "🔴 Needs work — " + "; ".join(reasons) + "."


def gantt_plot_day(df_day, buffer_minutes: int, title: str):
    """
    Simple Gantt-like chart:
      - Scheduled bar (thin)
      - Actual bar (thick)
      - Target end line = 12:00 + 3×buffer_minutes
    """
    fig = plt.figure()
    ax = plt.gca()

    slots = df_day["Slot"].tolist()
    y = list(reversed(slots))

    x0 = 7 * 60  # 07:00 baseline for plotting
    sched_start = df_day["Scheduled Start (min)"].to_numpy() - x0
    sched_end = df_day["Scheduled End (min)"].to_numpy() - x0
    act_start = df_day["Actual Start (min)"].to_numpy() - x0
    act_end = df_day["Actual End (min)"].to_numpy() - x0

    for i, slot in enumerate(slots):
        yy = y[i]
        ax.barh(yy, sched_end[i] - sched_start[i], left=sched_start[i], height=0.25, alpha=0.6)
        ax.barh(yy, act_end[i] - act_start[i], left=act_start[i], height=0.45, alpha=0.9)

    ax.set_title(title)
    ax.set_xlabel("Minutes since 07:00")
    ax.set_ylabel("Slot (1=earliest)")
    ax.set_yticks(y)
    ax.set_yticklabels(list(reversed([str(s) for s in slots])))

    # Target end time line (12:00 + 3*buffer)
    target_end = (12 * 60) + buffer_minutes * 3
    target = target_end - x0
    ax.axvline(target, linestyle="--", linewidth=1)

    st.pyplot(fig)


def set_preset(name: str):
    if name == "Baseline":
        st.session_state["grace"] = 10
        st.session_state["cap_overrun"] = 6
        st.session_state["buffer_minutes"] = 0
    elif name == "Conservative Buffer":
        st.session_state["grace"] = 10
        st.session_state["cap_overrun"] = 6
        st.session_state["buffer_minutes"] = 2
    elif name == "Aggressive Buffer":
        st.session_state["grace"] = 8
        st.session_state["cap_overrun"] = 3
        st.session_state["buffer_minutes"] = 5


# =========================
# Sidebar navigation
# =========================
st.sidebar.title("MEDCARE")
page = st.sidebar.radio(
    "Pages",
    [
        "Overview",
        "Evaluation Standards",
        "Decision Simulator",
        "Scenario View",
        "Final Recommendations",
    ],
    index=0,
)

st.title("MEDCARE Appointment System — Decision Simulator")

# =========================
# Page: Overview
# =========================
if page == "Overview":
    st.markdown(
        """
### Business context
The clinic schedules **16 appointments per day**:
- first 8 appointments are **15 minutes**
- last 8 appointments are **20 minutes**

Real operations include uncertainty:
- patients arrive early/late
- service duration varies

This creates three measurable outcomes:
- **WAIT** (patient experience)
- **IDLE** (capacity waste)
- **Overtime / Early finish** (staff cost & burnout vs efficient completion)

### Why Monte Carlo (robustness)
A single schedule can look good just by luck.  
We run **scenario-based Monte Carlo**: each scenario reshuffles the same observed pools **without replacement**,
then we measure how often the system meets targets.

### What this tool does
- quantify robustness under uncertainty
- compare **Baseline vs Proposed**
- show an Excel-like scenario table + **Gantt** chart for clear storytelling
"""
    )
    st.info("Baseline target end time is **12:00 PM**. With buffers, target end becomes **12:00 + 3×buffer_minutes** (structure adjustment).")


# =========================
# Page: Evaluation Standards
# =========================
elif page == "Evaluation Standards":
    st.subheader("Evaluation Standards (Excellent vs Good+ vs Needs work)")

    st.markdown(
        f"""
### WAIT (patient waiting)
We report two targets:
- **Final target (strict)**: avg WAIT ≤ {WAIT_FINALGOOD_AVG} and p90 WAIT ≤ {WAIT_FINALGOOD_P90}  
- **Rollout target (Stage-1)**: avg WAIT ≤ {WAIT_GOODPLUS_AVG} and p90 WAIT ≤ {WAIT_GOODPLUS_P90}

Levels:
- 🟢 **Excellent**: avg < {WAIT_EXCELLENT_AVG} AND p90 < {WAIT_EXCELLENT_P90}  
- 🟡 **Good+**: meets rollout target (avg ≤ {WAIT_GOODPLUS_AVG}, p90 ≤ {WAIT_GOODPLUS_P90})  
- 🔴 **Needs work**: misses rollout target

### IDLE (doctor idle)
- ✅ **Good**: avg IDLE ≤ {IDLE_GOOD_AVG} AND p90 IDLE ≤ {IDLE_GOOD_P90}

### On-time completion (Overtime)
Target end time:
- **Baseline**: 12:00 PM  
- **With buffers**: 12:00 PM + 3×buffer_minutes (structure adjustment)

We evaluate **Overtime** (minutes past the target):
- 🟢 **Excellent**: avg ≤ {OT_FINALGOOD_AVG} AND std ≤ {OT_FINALGOOD_STD} (strict)  
- 🟡 **Good+**: avg ≤ {OT_GOODPLUS_AVG} AND std ≤ {OT_GOODPLUS_STD} (Stage-1)

Also reported (for interpretation):
- **Early Finish**: minutes before the target end (higher means earlier finish)
"""
    )


# =========================
# Page: Decision Simulator
# =========================
elif page == "Decision Simulator":
    st.subheader("Decision Simulator")

    st.sidebar.markdown("### Presets")
    preset = st.sidebar.radio(
        "Choose a policy preset",
        ["Baseline", "Conservative Buffer", "Aggressive Buffer"],
        index=0,
    )
    set_preset(preset)

    st.sidebar.markdown("### Monte Carlo")
    n_scenarios = st.sidebar.slider("Number of scenarios", 50, 2000, 500, step=50)
    seed = st.sidebar.number_input("Random seed", value=42, step=1)

    st.sidebar.markdown("### Proposed policy knobs")
    grace = st.sidebar.slider("Grace cap: max lateness (min)", 0, 15, st.session_state.get("grace", 10))
    cap_overrun = st.sidebar.slider("Duration cap: max overrun (min)", 0, 10, st.session_state.get("cap_overrun", 6))
    buffer_minutes = st.sidebar.slider("Buffer minutes (inserted 3 times)", 0, 10, st.session_state.get("buffer_minutes", 0))

    st.session_state["grace"] = grace
    st.session_state["cap_overrun"] = cap_overrun
    st.session_state["buffer_minutes"] = buffer_minutes

    st.sidebar.divider()
    st.sidebar.markdown("### Baseline settings (for 1-click compare)")
    base_grace = st.sidebar.slider("Baseline grace cap", 0, 15, 10, key="base_grace")
    base_cap = st.sidebar.slider("Baseline overrun cap", 0, 10, 6, key="base_cap")
    base_buffer = st.sidebar.slider("Baseline buffer minutes", 0, 10, 0, key="base_buffer")

    colr1, colr2 = st.columns([1, 1])
    with colr1:
        run_single = st.button("Run Proposed Only")
    with colr2:
        run_compare = st.button("Run Baseline vs Proposed")

    if not (run_single or run_compare):
        st.info("Choose a preset or adjust policy knobs, then run simulations.")
        st.stop()

    if run_single:
        with st.spinner("Running Monte Carlo (Proposed)..."):
            df_p, s_p = run_monte_carlo(
                excel_path=EXCEL_PATH,
                sheet_name=SHEET_NAME,
                n_scenarios=int(n_scenarios),
                seed=int(seed),
                grace_max_late=int(grace),
                cap_overrun=int(cap_overrun),
                buffer_minutes=int(buffer_minutes),
            )

        st.markdown("### Proposed — KPI Summary (expected across scenarios)")
        lvl = wait_level_label(s_p["E_wait_avg"], s_p["E_wait_p90"])

        c1, c2, c3, c4 = st.columns(4)
        c1.metric("⏳ Avg WAIT", f'{s_p["E_wait_avg"]:.2f} min')
        c1.metric("📌 P90 WAIT", f'{s_p["E_wait_p90"]:.2f} min')
        c2.metric("🧭 Waiting Level", lvl)
        c2.metric("🎯 Pr(WAIT Good+)", fmt_pct(s_p["Pr_WAIT_Good_or_better"]))
        c3.metric("🪑 Avg IDLE", f'{s_p["E_idle_avg"]:.2f} min')
        c3.metric("📌 P90 IDLE", f'{s_p["E_idle_p90"]:.2f} min')
        c4.metric("⏰ Avg Overtime", f'{s_p["E_overtime_avg"]:.2f} min')
        c4.metric("✅ Avg Early Finish", f'{s_p["E_earlyfinish_avg"]:.2f} min')

        st.caption(f"Target end time: {s_p['Target_end_hhmm']} (12:00 + 3×buffer_minutes). Avg end time: {s_p['E_end_time_hhmm']}.")

        st.markdown("#### Interpretation (why it is Good+ / Needs work)")
        st.write(explain_wait(s_p["E_wait_avg"], s_p["E_wait_p90"]))
        st.write(explain_idle(s_p["E_idle_avg"], s_p["E_idle_p90"]))
        st.write(explain_overtime(s_p["E_overtime_avg"], s_p["E_overtime_std"]))

        st.divider()
        st.subheader("Distributions across scenarios (Proposed)")
        left, right = st.columns(2)
        with left:
            fig = plt.figure()
            plt.hist(df_p["wait_avg"], bins=30)
            plt.title("WAIT avg (per scenario)")
            st.pyplot(fig)

            fig = plt.figure()
            plt.hist(df_p["wait_p90"], bins=30)
            plt.title("WAIT p90 (per scenario)")
            st.pyplot(fig)

        with right:
            fig = plt.figure()
            plt.hist(df_p["overtime_avg"], bins=30)
            plt.title("Overtime avg (per scenario)")
            st.pyplot(fig)

            fig = plt.figure()
            plt.hist(df_p["earlyfinish_avg"], bins=30)
            plt.title("Early Finish avg (per scenario)")
            st.pyplot(fig)

        st.divider()
        st.subheader("Scenario KPI table (first 50)")
        st.dataframe(df_p.head(50), use_container_width=True)

    else:
        with st.spinner("Running Monte Carlo (Baseline)..."):
            df_b, s_b = run_monte_carlo(
                excel_path=EXCEL_PATH,
                sheet_name=SHEET_NAME,
                n_scenarios=int(n_scenarios),
                seed=int(seed),
                grace_max_late=int(base_grace),
                cap_overrun=int(base_cap),
                buffer_minutes=int(base_buffer),
            )

        with st.spinner("Running Monte Carlo (Proposed)..."):
            df_p, s_p = run_monte_carlo(
                excel_path=EXCEL_PATH,
                sheet_name=SHEET_NAME,
                n_scenarios=int(n_scenarios),
                seed=int(seed),
                grace_max_late=int(grace),
                cap_overrun=int(cap_overrun),
                buffer_minutes=int(buffer_minutes),
            )

        st.markdown("### Baseline vs Proposed — One-click Comparison")

        colA, colB, colC, colD = st.columns(4)

        # WAIT (lower is better)
        colA.metric(
            "⏳ Avg WAIT (min)",
            f'{s_p["E_wait_avg"]:.2f}',
            delta=metric_delta(s_p["E_wait_avg"], s_b["E_wait_avg"]),
            delta_color="inverse",
        )
        colB.metric(
            "📌 P90 WAIT (min)",
            f'{s_p["E_wait_p90"]:.2f}',
            delta=metric_delta(s_p["E_wait_p90"], s_b["E_wait_p90"]),
            delta_color="inverse",
        )

        # Overtime (lower is better)
        colC.metric(
            "⏰ Avg Overtime (min)",
            f'{s_p["E_overtime_avg"]:.2f}',
            delta=metric_delta(s_p["E_overtime_avg"], s_b["E_overtime_avg"]),
            delta_color="inverse",
        )

        # Probability (higher is better)
        colD.metric(
            "🎯 Pr(WAIT Good+)",
            fmt_pct(s_p["Pr_WAIT_Good_or_better"]),
            delta=f'{(s_p["Pr_WAIT_Good_or_better"]-s_b["Pr_WAIT_Good_or_better"])*100:+.1f}%',
            delta_color="normal",
        )

        st.markdown(
            f"""
**Targets & end-time baseline**  
- Baseline target end: **{s_b["Target_end_hhmm"]}** (12:00 + 3×buffer)  
- Proposed target end: **{s_p["Target_end_hhmm"]}**  

**Average end time**  
- Baseline: **{s_b["E_end_time_hhmm"]}**  
- Proposed: **{s_p["E_end_time_hhmm"]}**  

**Waiting Level (Baseline → Proposed)**  
- {wait_level_label(s_b["E_wait_avg"], s_b["E_wait_p90"])} → {wait_level_label(s_p["E_wait_avg"], s_p["E_wait_p90"])}
            """
        )

        st.divider()
        st.subheader("Interpretation (why Baseline/Proposed pass or fail)")
        cL, cR = st.columns(2)
        with cL:
            st.markdown("**Baseline**")
            st.write(explain_wait(s_b["E_wait_avg"], s_b["E_wait_p90"]))
            st.write(explain_idle(s_b["E_idle_avg"], s_b["E_idle_p90"]))
            st.write(explain_overtime(s_b["E_overtime_avg"], s_b["E_overtime_std"]))
        with cR:
            st.markdown("**Proposed**")
            st.write(explain_wait(s_p["E_wait_avg"], s_p["E_wait_p90"]))
            st.write(explain_idle(s_p["E_idle_avg"], s_p["E_idle_p90"]))
            st.write(explain_overtime(s_p["E_overtime_avg"], s_p["E_overtime_std"]))

        st.divider()
        st.subheader("Distributions (Baseline vs Proposed)")
        left, right = st.columns(2)
        with left:
            fig = plt.figure()
            plt.hist(df_b["wait_avg"], bins=30, alpha=0.6, label="Baseline")
            plt.hist(df_p["wait_avg"], bins=30, alpha=0.6, label="Proposed")
            plt.title("WAIT avg (per scenario)")
            plt.legend()
            st.pyplot(fig)

            fig = plt.figure()
            plt.hist(df_b["wait_p90"], bins=30, alpha=0.6, label="Baseline")
            plt.hist(df_p["wait_p90"], bins=30, alpha=0.6, label="Proposed")
            plt.title("WAIT p90 (per scenario)")
            plt.legend()
            st.pyplot(fig)
        with right:
            fig = plt.figure()
            plt.hist(df_b["overtime_avg"], bins=30, alpha=0.6, label="Baseline")
            plt.hist(df_p["overtime_avg"], bins=30, alpha=0.6, label="Proposed")
            plt.title("Overtime avg (per scenario)")
            plt.legend()
            st.pyplot(fig)

            fig = plt.figure()
            plt.hist(df_b["earlyfinish_avg"], bins=30, alpha=0.6, label="Baseline")
            plt.hist(df_p["earlyfinish_avg"], bins=30, alpha=0.6, label="Proposed")
            plt.title("Early Finish avg (per scenario)")
            plt.legend()
            st.pyplot(fig)

        st.divider()
        st.subheader("Scenario KPI table (Proposed, first 50)")
        st.dataframe(df_p.head(50), use_container_width=True)

        st.download_button(
            "Download Proposed scenario results as CSV",
            data=df_p.to_csv(index=False).encode("utf-8"),
            file_name="medcare_proposed_results.csv",
            mime="text/csv",
        )


# =========================
# Page: Scenario View
# =========================
elif page == "Scenario View":
    st.subheader("Scenario View (Excel-like + Gantt)")

    st.markdown(
        """
This page is for clear storytelling:
- an Excel-like appointment table (what happened slot-by-slot)
- a 1-day Gantt chart (scheduled vs actual) to visualize congestion vs idle time
"""
    )

    st.markdown("#### Scenario controls (only for this page)")
    c1, c2, c3 = st.columns(3)
    with c1:
        scenario_seed = st.number_input("Scenario seed", value=123, step=1)
    with c2:
        days_to_show = st.selectbox("Show first N days (table)", [1, 2, 3], index=1)
    with c3:
        day_for_gantt = st.selectbox("Gantt day", list(range(1, 63)), index=0)

    st.markdown("#### Policy for this scenario")
    c4, c5, c6 = st.columns(3)
    with c4:
        grace = st.slider("Grace cap (min)", 0, 15, 10)
    with c5:
        cap_overrun = st.slider("Overrun cap (min)", 0, 10, 6)
    with c6:
        buffer_minutes = st.slider("Buffer minutes (3 inserts)", 0, 10, 0)

    st.caption(
        f"Target end time for this policy: "
        f"{target_end_with_buffer(buffer_minutes)//60}:{target_end_with_buffer(buffer_minutes)%60:02d} "
        f"(12:00 + 3×buffer)."
    )

    st.divider()
    st.markdown("### Excel-like appointment table")
    df_one = simulate_one_scenario_table(
        arrivals_1000=arrivals,
        dur15_500=dur15,
        dur20_500=dur20,
        grace_max_late=int(grace),
        cap_overrun=int(cap_overrun),
        buffer_minutes=int(buffer_minutes),
        seed=int(scenario_seed),
        days_to_show=int(days_to_show),
    )
    st.dataframe(df_one, use_container_width=True)

    st.divider()
    st.markdown("### Gantt chart (Scheduled vs Actual)")
    df_day, meta = simulate_one_day_timeline(
        arrivals_1000=arrivals,
        dur15_500=dur15,
        dur20_500=dur20,
        grace_max_late=int(grace),
        cap_overrun=int(cap_overrun),
        buffer_minutes=int(buffer_minutes),
        seed=int(scenario_seed),
        day_index=int(day_for_gantt),
    )

    st.markdown(
        f"""
**Day {meta['day_index']}**  
- Target end: **{meta['target_end_hhmm']}**  
- Actual end: **{meta['day_end_hhmm']}**  
- Overtime: **{meta['overtime_min']:.0f} min**  
- Early finish: **{meta['early_finish_min']:.0f} min**
"""
    )

    gantt_plot_day(
        df_day,
        buffer_minutes=int(buffer_minutes),
        title=f"Day {meta['day_index']} — Scheduled(thin) vs Actual(thick)"
    )

    with st.expander("See day timeline table"):
        show_cols = ["Slot", "Scheduled Start", "Scheduled End", "Actual Start", "Actual End", "WAIT (min)", "IDLE (min)"]
        st.dataframe(df_day[show_cols], use_container_width=True)


# =========================
# Page: Final Recommendations
# =========================
else:
    st.subheader("Final Recommendations (business-facing)")

    st.markdown(
        """
### What the simulation tells decision-makers
If a policy meets targets **across many randomized scenarios**, the schedule is more robust to routine variability.

### How to use results responsibly
This is a simplified simulator built from historical arrival and duration pools. Before a real rollout:
- validate feasibility with clinicians, nurses, and front desk workflows
- confirm patient communication rules (reminders, check-in, late arrivals)
- pilot and monitor: wait times, overtime, satisfaction, staff workload
- refresh the pools periodically with new data

### Suggested next step
Run a **2–4 week pilot**, collect updated samples, and re-calibrate the simulator.
"""
    )