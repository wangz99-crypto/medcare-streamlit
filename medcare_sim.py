import numpy as np
import pandas as pd

# =========================
# Business timing constants
# =========================
BASE_END_MIN = 12 * 60  # 12:00 baseline target end time
BUFFER_SLOTS = (10, 12, 14)  # buffers inserted before these appointments (1-based within day)

# =========================
# Evaluation thresholds (must match app.py)
# =========================
# WAIT
WAIT_EXCELLENT_AVG = 5
WAIT_EXCELLENT_P90 = 8

WAIT_GOODPLUS_AVG = 12
WAIT_GOODPLUS_P90 = 25

# Final strict (kept for reference / reporting)
WAIT_FINALGOOD_AVG = 8
WAIT_FINALGOOD_P90 = 12

# IDLE
IDLE_GOOD_AVG = 10
IDLE_GOOD_P90 = 16

# OVERTIME
OT_FINALGOOD_AVG = 8
OT_FINALGOOD_STD = 5

OT_GOODPLUS_AVG = 30
OT_GOODPLUS_STD = 12


def target_end_with_buffer(buffer_minutes: int) -> int:
    """Target end time = 12:00 + 3*buffer_minutes (structure change policy)."""
    return BASE_END_MIN + buffer_minutes * len(BUFFER_SLOTS)


def _minutes_to_hhmm(m: float) -> str:
    m = int(round(m))
    h = (m // 60) % 24
    mi = m % 60
    ampm = "AM" if h < 12 else "PM"
    h12 = h % 12
    if h12 == 0:
        h12 = 12
    return f"{h12}:{mi:02d} {ampm}"


def build_daily_schedule_minutes(buffer_minutes: int = 0, buffer_before=BUFFER_SLOTS):
    """
    1-day schedule (16 slots):
      Slots 1-8 : 15-min each starting 07:30
      Slots 9-16: 20-min each starting 09:30

    Buffer policy: insert buffer_minutes BEFORE slot #10/#12/#14 (1-based).
    This shifts that slot and all subsequent slots later.
    """
    start0 = 7 * 60 + 30  # 07:30
    starts = []

    # slots 1..8 (15-min)
    for i in range(8):
        starts.append(start0 + 15 * i)

    # slot 9 starts at 09:30
    start9 = start0 + 15 * 8
    for j in range(8):
        starts.append(start9 + 20 * j)

    # apply buffers
    if buffer_minutes > 0:
        shifted = []
        add = 0
        for idx, s in enumerate(starts, start=1):
            if idx in buffer_before:
                add += buffer_minutes
            shifted.append(s + add)
        starts = shifted

    sched_durs = np.array([15] * 8 + [20] * 8, dtype=int)
    return np.array(starts, dtype=float), sched_durs


def _pctl(x, p):
    x = np.asarray(x, dtype=float)
    return 0.0 if x.size == 0 else float(np.percentile(x, p))


def _find_col(df: pd.DataFrame, contains: str):
    cols = [c for c in df.columns if isinstance(c, str) and contains.lower() in c.lower()]
    if not cols:
        raise ValueError(f"Cannot find column containing: {contains}. Available columns: {list(df.columns)}")
    return cols[0]


def load_pools(excel_path: str, sheet_name: str = "Sheet2"):
    """
    Expected pools on Sheet2:
      - Patient Arrivals (minutes early or late)
      - 15 Min Appt Durations (minutes)
      - 20 Min Appt Durations (minutes)
    """
    df = pd.read_excel(excel_path, sheet_name=sheet_name)
    col_arr = _find_col(df, "Patient Arrivals")
    col_15 = _find_col(df, "15 Min Appt Durations")
    col_20 = _find_col(df, "20 Min Appt Durations")

    arrivals = df[col_arr].dropna().to_numpy(dtype=float)
    dur15 = df[col_15].dropna().to_numpy(dtype=float)
    dur20 = df[col_20].dropna().to_numpy(dtype=float)
    return arrivals, dur15, dur20


def run_one_scenario(
    arrivals_1000: np.ndarray,
    dur15_500: np.ndarray,
    dur20_500: np.ndarray,
    grace_max_late: int,
    cap_overrun: int,
    buffer_minutes: int,
    rng: np.random.Generator,
):
    """
    One scenario = one F5 outcome:
      - shuffle arrivals (1000) without replacement
      - shuffle dur15 (500) without replacement
      - shuffle dur20 (500) without replacement
      - simulate 62 full days * 16 slots = 992 patients
        (uses 496 dur15 + 496 dur20)
    """
    n_days = 62
    slots_today = 16
    total_slots = n_days * slots_today  # 992
    need15 = n_days * 8                 # 496
    need20 = n_days * 8                 # 496

    # shuffle without replacement
    a = np.array(arrivals_1000, dtype=float, copy=True)
    d15 = np.array(dur15_500, dtype=float, copy=True)
    d20 = np.array(dur20_500, dtype=float, copy=True)
    rng.shuffle(a)
    rng.shuffle(d15)
    rng.shuffle(d20)

    # sanity
    if len(a) < total_slots:
        raise ValueError(f"Arrival pool too small: need {total_slots}, have {len(a)}")
    if len(d15) < need15:
        raise ValueError(f"15-min duration pool too small: need {need15}, have {len(d15)}")
    if len(d20) < need20:
        raise ValueError(f"20-min duration pool too small: need {need20}, have {len(d20)}")

    # truncate to needed size (consistent scenario)
    a = a[:total_slots]
    d15 = d15[:need15]
    d20 = d20[:need20]

    # grace cap (late only): cap upper tail
    a = np.minimum(a, grace_max_late)

    # build schedule template for 1 day
    day_starts, day_sched_durs = build_daily_schedule_minutes(buffer_minutes=buffer_minutes)

    target_end = target_end_with_buffer(buffer_minutes)

    waits_all = []
    idles_all = []
    overtime_by_day = []       # max(0, end - target)
    earlyfinish_by_day = []    # max(0, target - end)
    day_end_times = []

    idx15 = 0
    idx20 = 0
    patient_idx = 0

    for _day in range(n_days):
        prev_end = None
        day_complete_end = None

        for s in range(slots_today):
            slot_num = s + 1  # 1..16 within day
            sched_start = float(day_starts[s])
            sched_base = int(day_sched_durs[s])

            arrival_dev = float(a[patient_idx])

            # pick actual duration from correct pool WITHOUT replacement
            if slot_num <= 8:
                actual_dur = float(d15[idx15])
                idx15 += 1
            else:
                actual_dur = float(d20[idx20])
                idx20 += 1

            # duration policy: cap "overrun" above scheduled base
            actual_dur = min(actual_dur, sched_base + cap_overrun)

            arrival_time = sched_start + arrival_dev

            if prev_end is None:
                actual_start = arrival_time
                idle = 0.0
            else:
                actual_start = max(prev_end, arrival_time)
                idle = max(0.0, arrival_time - prev_end)

            wait = max(0.0, actual_start - arrival_time)
            end_time = actual_start + actual_dur

            waits_all.append(wait)
            idles_all.append(idle)

            prev_end = end_time
            day_complete_end = end_time
            patient_idx += 1

        diff = float(day_complete_end - target_end)  # can be negative (early finish)
        overtime = max(0.0, diff)
        early_finish = max(0.0, -diff)

        overtime_by_day.append(overtime)
        earlyfinish_by_day.append(early_finish)
        day_end_times.append(float(day_complete_end))

    waits_all = np.array(waits_all, dtype=float)
    idles_all = np.array(idles_all, dtype=float)
    overtime_by_day = np.array(overtime_by_day, dtype=float)
    earlyfinish_by_day = np.array(earlyfinish_by_day, dtype=float)
    day_end_times = np.array(day_end_times, dtype=float)

    out = {
        # WAIT (patient-level)
        "wait_avg": float(waits_all.mean()),
        "wait_p90": _pctl(waits_all, 90),
        # IDLE (patient-level)
        "idle_avg": float(idles_all.mean()),
        "idle_p90": _pctl(idles_all, 90),

        # OVERTIME / EARLY FINISH (day-level)
        "overtime_avg": float(overtime_by_day.mean()),
        "overtime_std": float(overtime_by_day.std(ddof=1)) if overtime_by_day.size > 1 else 0.0,
        "overtime_p90": _pctl(overtime_by_day, 90),

        "earlyfinish_avg": float(earlyfinish_by_day.mean()),
        "earlyfinish_p90": _pctl(earlyfinish_by_day, 90),

        # end time
        "avg_end_time_min": float(day_end_times.mean()),
        "avg_end_time_hhmm": _minutes_to_hhmm(float(day_end_times.mean())),

        # for plotting (optional)
        "dist_wait": waits_all,
        "dist_overtime": overtime_by_day,
    }
    return out


def simulate_one_scenario_table(
    arrivals_1000: np.ndarray,
    dur15_500: np.ndarray,
    dur20_500: np.ndarray,
    grace_max_late: int,
    cap_overrun: int,
    buffer_minutes: int,
    seed: int,
    days_to_show: int = 2,
):
    """
    Excel-like appointment table for a single scenario (first N days).
    Includes day-level Overtime/EarlyFinish in the last row of each day.
    """
    rng = np.random.default_rng(seed)

    n_days = 62
    slots_today = 16
    total_slots = n_days * slots_today  # 992
    need15 = n_days * 8
    need20 = n_days * 8

    a = np.array(arrivals_1000, dtype=float, copy=True)
    d15 = np.array(dur15_500, dtype=float, copy=True)
    d20 = np.array(dur20_500, dtype=float, copy=True)
    rng.shuffle(a); rng.shuffle(d15); rng.shuffle(d20)

    a = a[:total_slots]
    d15 = d15[:need15]
    d20 = d20[:need20]

    a = np.minimum(a, grace_max_late)

    day_starts, day_sched_durs = build_daily_schedule_minutes(buffer_minutes=buffer_minutes)
    target_end = target_end_with_buffer(buffer_minutes)

    records = []
    idx15 = 0
    idx20 = 0
    patient_idx = 0
    appt_global = 1

    for day in range(1, n_days + 1):
        prev_end = None
        day_complete_end = None

        for s in range(slots_today):
            slot_num = s + 1
            sched_start = float(day_starts[s])
            sched_base = int(day_sched_durs[s])
            sched_end = sched_start + sched_base

            arrival_dev = float(a[patient_idx])
            arrival_time = sched_start + arrival_dev

            if slot_num <= 8:
                actual_dur = float(d15[idx15]); idx15 += 1
            else:
                actual_dur = float(d20[idx20]); idx20 += 1

            actual_dur = min(actual_dur, sched_base + cap_overrun)

            if prev_end is None:
                actual_start = arrival_time
                idle = 0.0
            else:
                actual_start = max(prev_end, arrival_time)
                idle = max(0.0, arrival_time - prev_end)

            wait = max(0.0, actual_start - arrival_time)
            end_time = actual_start + actual_dur

            records.append({
                "Day": day,
                "Appointment #": appt_global,
                "Scheduled Start": _minutes_to_hhmm(sched_start),
                "Scheduled Dur": sched_base,
                "Scheduled End": _minutes_to_hhmm(sched_end),

                "Arrival Dev (min)": round(arrival_dev, 0),
                "Arrival Time": _minutes_to_hhmm(arrival_time),

                "Actual Start": _minutes_to_hhmm(actual_start),
                "Actual Dur": round(actual_dur, 0),
                "Actual End": _minutes_to_hhmm(end_time),

                "WAIT (min)": round(wait, 0),
                "IDLE (min)": round(idle, 0),

                "Target End": _minutes_to_hhmm(target_end),
                "OVERTIME (min)": "",
                "EARLY FINISH (min)": "",
            })

            prev_end = end_time
            day_complete_end = end_time
            patient_idx += 1
            appt_global += 1

        diff = float(day_complete_end - target_end)
        overtime = max(0.0, diff)
        early_finish = max(0.0, -diff)
        records[-1]["OVERTIME (min)"] = round(overtime, 0)
        records[-1]["EARLY FINISH (min)"] = round(early_finish, 0)

        if day >= days_to_show:
            break

    return pd.DataFrame(records)


def simulate_one_day_timeline(
    arrivals_1000: np.ndarray,
    dur15_500: np.ndarray,
    dur20_500: np.ndarray,
    grace_max_late: int,
    cap_overrun: int,
    buffer_minutes: int,
    seed: int,
    day_index: int = 1,
):
    """
    Return one day (1-based) timeline for Gantt:
    scheduled_start/end, actual_start/end, wait, idle
    Also returns day-level meta: target end, end time, overtime, early finish.
    """
    if day_index < 1 or day_index > 62:
        raise ValueError("day_index must be 1..62")

    rng = np.random.default_rng(seed)

    n_days = 62
    slots_today = 16
    total_slots = n_days * slots_today  # 992
    need15 = n_days * 8
    need20 = n_days * 8

    a = np.array(arrivals_1000, dtype=float, copy=True)
    d15 = np.array(dur15_500, dtype=float, copy=True)
    d20 = np.array(dur20_500, dtype=float, copy=True)
    rng.shuffle(a); rng.shuffle(d15); rng.shuffle(d20)

    a = a[:total_slots]
    d15 = d15[:need15]
    d20 = d20[:need20]
    a = np.minimum(a, grace_max_late)

    day_starts, day_sched_durs = build_daily_schedule_minutes(buffer_minutes=buffer_minutes)
    target_end = target_end_with_buffer(buffer_minutes)

    # skip to the given day
    prior_days = day_index - 1
    patient_idx = prior_days * 16
    idx15 = prior_days * 8
    idx20 = prior_days * 8

    rows = []
    prev_end = None
    day_complete_end = None

    for s in range(slots_today):
        slot_num = s + 1
        sched_start = float(day_starts[s])
        sched_base = int(day_sched_durs[s])
        sched_end = sched_start + sched_base

        arrival_dev = float(a[patient_idx])
        arrival_time = sched_start + arrival_dev

        if slot_num <= 8:
            actual_dur = float(d15[idx15]); idx15 += 1
        else:
            actual_dur = float(d20[idx20]); idx20 += 1

        actual_dur = min(actual_dur, sched_base + cap_overrun)

        if prev_end is None:
            actual_start = arrival_time
            idle = 0.0
        else:
            actual_start = max(prev_end, arrival_time)
            idle = max(0.0, arrival_time - prev_end)

        wait = max(0.0, actual_start - arrival_time)
        actual_end = actual_start + actual_dur

        rows.append({
            "Slot": slot_num,
            "Scheduled Start (min)": sched_start,
            "Scheduled End (min)": sched_end,
            "Actual Start (min)": actual_start,
            "Actual End (min)": actual_end,
            "Arrival Time (min)": arrival_time,
            "WAIT (min)": wait,
            "IDLE (min)": idle,

            "Scheduled Start": _minutes_to_hhmm(sched_start),
            "Scheduled End": _minutes_to_hhmm(sched_end),
            "Actual Start": _minutes_to_hhmm(actual_start),
            "Actual End": _minutes_to_hhmm(actual_end),
        })

        prev_end = actual_end
        day_complete_end = actual_end
        patient_idx += 1

    diff = float(day_complete_end - target_end)
    overtime = max(0.0, diff)
    early_finish = max(0.0, -diff)

    out = pd.DataFrame(rows)
    meta = {
        "day_index": day_index,
        "target_end_min": float(target_end),
        "target_end_hhmm": _minutes_to_hhmm(float(target_end)),
        "day_end_hhmm": _minutes_to_hhmm(float(day_complete_end)),
        "overtime_min": overtime,
        "early_finish_min": early_finish,
    }
    return out, meta


def run_monte_carlo(
    excel_path: str,
    n_scenarios: int,
    seed: int,
    grace_max_late: int,
    cap_overrun: int,
    buffer_minutes: int,
    sheet_name: str = "Sheet2",
):
    arrivals, dur15, dur20 = load_pools(excel_path, sheet_name=sheet_name)
    rng = np.random.default_rng(seed)

    rows = []
    for i in range(n_scenarios):
        out = run_one_scenario(
            arrivals_1000=arrivals,
            dur15_500=dur15,
            dur20_500=dur20,
            grace_max_late=grace_max_late,
            cap_overrun=cap_overrun,
            buffer_minutes=buffer_minutes,
            rng=rng,
        )
        rows.append({
            "scenario": i + 1,
            "wait_avg": out["wait_avg"],
            "wait_p90": out["wait_p90"],
            "idle_avg": out["idle_avg"],
            "idle_p90": out["idle_p90"],

            "overtime_avg": out["overtime_avg"],
            "overtime_std": out["overtime_std"],
            "overtime_p90": out["overtime_p90"],

            "earlyfinish_avg": out["earlyfinish_avg"],
            "earlyfinish_p90": out["earlyfinish_p90"],

            "avg_end_time_min": out["avg_end_time_min"],
        })

    res = pd.DataFrame(rows)

    # scenario-averaged KPIs (robustness)
    summary = {
        "E_wait_avg": float(res["wait_avg"].mean()),
        "E_wait_p90": float(res["wait_p90"].mean()),

        "E_idle_avg": float(res["idle_avg"].mean()),
        "E_idle_p90": float(res["idle_p90"].mean()),

        "E_overtime_avg": float(res["overtime_avg"].mean()),
        "E_overtime_std": float(res["overtime_std"].mean()),
        "E_overtime_p90": float(res["overtime_p90"].mean()),

        "E_earlyfinish_avg": float(res["earlyfinish_avg"].mean()),
        "E_earlyfinish_p90": float(res["earlyfinish_p90"].mean()),

        "E_end_time_hhmm": _minutes_to_hhmm(float(res["avg_end_time_min"].mean())),
        "Target_end_hhmm": _minutes_to_hhmm(float(target_end_with_buffer(buffer_minutes))),
    }

    # --- Evaluation standards (must match app.py) ---
    # WAIT probabilities:
    summary["Pr_WAIT_Excellent"] = float(((res["wait_avg"] < WAIT_EXCELLENT_AVG) & (res["wait_p90"] < WAIT_EXCELLENT_P90)).mean())
    summary["Pr_WAIT_Good_or_better"] = float(((res["wait_avg"] <= WAIT_GOODPLUS_AVG) & (res["wait_p90"] <= WAIT_GOODPLUS_P90)).mean())

    # (Optional reference) Final strict "Good"
    summary["Pr_WAIT_FinalGood"] = float(((res["wait_avg"] <= WAIT_FINALGOOD_AVG) & (res["wait_p90"] <= WAIT_FINALGOOD_P90)).mean())

    # IDLE:
    summary["Pr_IDLE_Good"] = float(((res["idle_avg"] <= IDLE_GOOD_AVG) & (res["idle_p90"] <= IDLE_GOOD_P90)).mean())

    # OVERTIME (Completion) — Stage-1 + Final reference:
    summary["Pr_OVERTIME_GoodPlus"] = float(((res["overtime_avg"] <= OT_GOODPLUS_AVG) & (res["overtime_std"] <= OT_GOODPLUS_STD)).mean())
    summary["Pr_OVERTIME_FinalGood"] = float(((res["overtime_avg"] <= OT_FINALGOOD_AVG) & (res["overtime_std"] <= OT_FINALGOOD_STD)).mean())

    return res, summary