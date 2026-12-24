from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, timedelta
from statistics import mean
from typing import Any

METRIC_META: dict[str, dict[str, Any]] = {
    "sleep_hours": {"label": "Sleep Duration", "unit": "hrs", "good_dir": "higher", "digits": 2},
    "sleep_quality": {"label": "Sleep Quality", "unit": "/5", "good_dir": "higher", "digits": 2},
    "bp_systolic": {"label": "Systolic BP", "unit": "mmHg", "good_dir": "lower", "digits": 1},
    "bp_diastolic": {"label": "Diastolic BP", "unit": "mmHg", "good_dir": "lower", "digits": 1},
    "weight_lb": {"label": "Weight", "unit": "lb", "good_dir": "lower", "digits": 1},
    "energy": {"label": "Energy", "unit": "/5", "good_dir": "higher", "digits": 2},
    "mood": {"label": "Mood", "unit": "/5", "good_dir": "higher", "digits": 2},
    "stress": {"label": "Stress", "unit": "/5", "good_dir": "lower", "digits": 2},
    "active_min": {"label": "Active Minutes", "unit": "min", "good_dir": "higher", "digits": 0},
    "glucose_mg_dl": {"label": "Blood Glucose", "unit": "mg/dL", "good_dir": "lower", "digits": 0},
}


def _avg(vals: list[float]) -> float | None:
    clean = [float(v) for v in vals if v is not None]
    return mean(clean) if clean else None


def _hour_of(ts: str) -> int:
    if not ts or "T" not in ts:
        return 12
    try:
        return int(ts.split("T", 1)[1][:2])
    except (ValueError, IndexError):
        return 12


def _minutes_of(ts: str) -> int:
    if not ts or "T" not in ts:
        return 12 * 60
    try:
        tpart = ts.split("T", 1)[1]
        return int(tpart[:2]) * 60 + int(tpart[3:5])
    except (ValueError, IndexError):
        return 12 * 60


def build_daily_series(
    entries: list[dict[str, Any]],
    vitals: list[dict[str, Any]],
    med_events: list[dict[str, Any]],
    *,
    days: int = 90,
    end_date: date | None = None,
) -> list[dict[str, Any]]:
    """Aggregate raw entries & vitals into a clean sorted list of per-day records."""
    end_dt = end_date or date.today()
    start_dt = end_dt - timedelta(days=max(1, days - 1))

    by_day: dict[str, dict[str, Any]] = {}
    cur = start_dt
    while cur <= end_dt:
        ds = cur.isoformat()
        by_day[ds] = {
            "date": ds,
            "weight_vals": [],
            "bp_sys_vals": [],
            "bp_dia_vals": [],
            "bp_sys_am": [],
            "bp_dia_am": [],
            "bp_sys_pm": [],
            "bp_dia_pm": [],
            "pulse_vals": [],
            "sleep_hours_vals": [],
            "sleep_quality_vals": [],
            "awakenings_vals": [],
            "hrv_vals": [],
            "resting_hr_vals": [],
            "energy_vals": [],
            "mood_vals": [],
            "stress_vals": [],
            "kcal_est": 0.0,
            "protein_g": 0.0,
            "fiber_g": 0.0,
            "sodium_mg": 0.0,
            "caffeine_mg": 0.0,
            "late_caffeine_13": False,
            "late_caffeine_14": False,
            "std_drinks": 0.0,
            "had_alcohol": False,
            "late_dinner": False,
            "dinner_after_1930": False,
            "high_sodium_tag": False,
            "high_sodium_meal_count": 0,
            "active_min": 0.0,
            "walk_min": 0.0,
            "meal_count": 0,
            "symptom_count": 0,
            "med_taken_count": 0,
            "has_any_log": False,
        }
        cur += timedelta(days=1)

    for v in vitals:
        ds = str(v.get("local_date") or "")[:10]
        rec = by_day.get(ds)
        if not rec:
            continue
        rec["has_any_log"] = True
        vt = v.get("vital_type")
        if vt == "weight" and v.get("weight_lb") is not None:
            rec["weight_vals"].append(float(v["weight_lb"]))
        elif vt == "bp" and v.get("systolic") is not None and v.get("diastolic") is not None:
            s = float(v["systolic"])
            d = float(v["diastolic"])
            rec["bp_sys_vals"].append(s)
            rec["bp_dia_vals"].append(d)
            if v.get("time_of_day") == "am" or _hour_of(str(v.get("recorded_at") or "")) < 12:
                rec["bp_sys_am"].append(s)
                rec["bp_dia_am"].append(d)
            else:
                rec["bp_sys_pm"].append(s)
                rec["bp_dia_pm"].append(d)
            if v.get("pulse") is not None:
                rec["pulse_vals"].append(float(v["pulse"]))
        elif vt == "sleep":
            if v.get("sleep_hours") is not None:
                rec["sleep_hours_vals"].append(float(v["sleep_hours"]))
            if v.get("sleep_quality") is not None:
                rec["sleep_quality_vals"].append(float(v["sleep_quality"]))
            if v.get("awakenings") is not None:
                rec["awakenings_vals"].append(float(v["awakenings"]))
            if v.get("hrv_ms") is not None:
                rec["hrv_vals"].append(float(v["hrv_ms"]))
            if v.get("resting_hr") is not None:
                rec["resting_hr_vals"].append(float(v["resting_hr"]))
        elif vt == "checkin":
            if v.get("energy") is not None:
                rec["energy_vals"].append(float(v["energy"]))
            if v.get("mood") is not None:
                rec["mood_vals"].append(float(v["mood"]))
            if v.get("stress") is not None:
                rec["stress_vals"].append(float(v["stress"]))

    for e in entries:
        ds = str(e.get("local_date") or "")[:10]
        rec = by_day.get(ds)
        if not rec:
            continue
        rec["has_any_log"] = True
        et = e.get("entry_type")
        m = e.get("metrics") or {}
        tags = {str(t).lower() for t in (e.get("tags") or [])}
        occ = str(e.get("occurred_at") or "")
        mins_of_day = _minutes_of(occ)

        if et == "meal":
            rec["meal_count"] += 1
            rec["kcal_est"] += float(m.get("kcal") or 0)
            rec["protein_g"] += float(m.get("protein_g") or 0)
            rec["fiber_g"] += float(m.get("fiber_g") or 0)
            rec["sodium_mg"] += float(m.get("sodium_mg") or 0)
            if "high_sodium" in tags:
                rec["high_sodium_tag"] = True
                rec["high_sodium_meal_count"] += 1
            if e.get("meal_slot") == "dinner" or mins_of_day >= 18 * 60:
                if mins_of_day >= 20 * 60:
                    rec["late_dinner"] = True
                if mins_of_day > 19 * 60 + 30:
                    rec["dinner_after_1930"] = True
        elif et == "activity":
            dur = float(m.get("duration_min") or 0)
            rec["active_min"] += dur
            title_low = str(e.get("title") or "").lower()
            if "walk" in title_low or "walking" in tags or "walk" in tags:
                rec["walk_min"] += dur
        elif et == "caffeine":
            rec["caffeine_mg"] += float(m.get("caffeine_mg") or 95)
            rec["kcal_est"] += float(m.get("kcal") or 0)
            if mins_of_day >= 13 * 60:
                rec["late_caffeine_13"] = True
            if mins_of_day >= 14 * 60:
                rec["late_caffeine_14"] = True
        elif et == "alcohol":
            drinks = float(m.get("std_drinks") or 1.0)
            rec["std_drinks"] += drinks
            rec["kcal_est"] += float(m.get("kcal") or 0)
            if drinks > 0:
                rec["had_alcohol"] = True
        elif et == "symptom":
            rec["symptom_count"] += 1

    for me in med_events:
        ds = str(me.get("local_date") or "")[:10]
        rec = by_day.get(ds)
        if rec and me.get("status") == "taken":
            rec["med_taken_count"] += 1
            rec["has_any_log"] = True

    series: list[dict[str, Any]] = []
    weight_window: list[float] = []
    for ds in sorted(by_day.keys()):
        r = by_day[ds]
        w = _avg(r["weight_vals"])
        if w is not None:
            weight_window.append(w)
            if len(weight_window) > 7:
                weight_window.pop(0)
        w_ma7 = round(mean(weight_window), 2) if weight_window else None

        series.append(
            {
                "date": ds,
                "weight_lb": round(w, 1) if w is not None else None,
                "weight_ma7": w_ma7,
                "bp_systolic": round(_avg(r["bp_sys_vals"]), 1) if r["bp_sys_vals"] else None,
                "bp_diastolic": round(_avg(r["bp_dia_vals"]), 1) if r["bp_dia_vals"] else None,
                "bp_sys_am": round(_avg(r["bp_sys_am"]), 1) if r["bp_sys_am"] else None,
                "bp_dia_am": round(_avg(r["bp_dia_am"]), 1) if r["bp_dia_am"] else None,
                "bp_sys_pm": round(_avg(r["bp_sys_pm"]), 1) if r["bp_sys_pm"] else None,
                "bp_dia_pm": round(_avg(r["bp_dia_pm"]), 1) if r["bp_dia_pm"] else None,
                "pulse": round(_avg(r["pulse_vals"]), 1) if r["pulse_vals"] else None,
                "sleep_hours": round(_avg(r["sleep_hours_vals"]), 2) if r["sleep_hours_vals"] else None,
                "sleep_quality": round(_avg(r["sleep_quality_vals"]), 2) if r["sleep_quality_vals"] else None,
                "awakenings": round(_avg(r["awakenings_vals"]), 1) if r["awakenings_vals"] else None,
                "hrv_ms": round(_avg(r["hrv_vals"]), 1) if r["hrv_vals"] else None,
                "resting_hr": round(_avg(r["resting_hr_vals"]), 1) if r["resting_hr_vals"] else None,
                "energy": round(_avg(r["energy_vals"]), 2) if r["energy_vals"] else None,
                "mood": round(_avg(r["mood_vals"]), 2) if r["mood_vals"] else None,
                "stress": round(_avg(r["stress_vals"]), 2) if r["stress_vals"] else None,
                "kcal_est": round(r["kcal_est"]),
                "protein_g": round(r["protein_g"], 1),
                "fiber_g": round(r["fiber_g"], 1),
                "sodium_mg": round(r["sodium_mg"]),
                "has_high_sodium_meal": bool(r["high_sodium_tag"]),
                "high_sodium_meal_count": int(r["high_sodium_meal_count"]),
                "high_sodium_day": bool(r["sodium_mg"] >= 2300 or (r["sodium_mg"] == 0 and r["high_sodium_tag"])),
                "caffeine_mg": round(r["caffeine_mg"]),
                "late_caffeine_13": r["late_caffeine_13"],
                "late_caffeine_14": r["late_caffeine_14"],
                "std_drinks": round(r["std_drinks"], 1),
                "had_alcohol": r["had_alcohol"],
                "late_dinner": r["late_dinner"],
                "dinner_after_1930": r["dinner_after_1930"],
                "active_min": round(r["active_min"]),
                "walk_min": round(r["walk_min"]),
                "meal_count": r["meal_count"],
                "symptom_count": r["symptom_count"],
                "med_taken_count": r["med_taken_count"],
                "has_any_log": r["has_any_log"],
            }
        )
    return series


ABSENCE_AUTO_RULES = frozenset(
    {
        "no_alcohol",
        "no_caffeine_after_13",
        "no_caffeine_after_14",
        "dinner_before_1930",
        "sodium_under_2300",
    }
)


def auto_detect_intervention_status(
    rule: str, day_rec: dict[str, Any] | None, *, is_today: bool = False
) -> str | None:
    """Infer daily adherence ('done' / 'on_track' / 'missed' / None) from Omni-Log & vitals."""
    if not rule or not day_rec:
        return None
    has_log = bool(day_rec.get("has_any_log"))
    if not has_log and not (is_today and rule in ABSENCE_AUTO_RULES):
        return None
    if rule == "no_caffeine_after_13":
        if day_rec.get("late_caffeine_13"):
            return "missed"
        return "on_track" if is_today else "done"
    if rule == "no_caffeine_after_14":
        if day_rec.get("late_caffeine_14"):
            return "missed"
        return "on_track" if is_today else "done"
    if rule == "no_alcohol":
        if day_rec.get("had_alcohol"):
            return "missed"
        return "on_track" if is_today else "done"
    if rule == "walk_30m":
        if (day_rec.get("walk_min") or 0) >= 25:
            return "done"
        return None if is_today else "missed"
    if rule == "activity_30m":
        if (day_rec.get("active_min") or 0) >= 25:
            return "done"
        return None if is_today else "missed"
    if rule == "dinner_before_1930":
        if day_rec.get("dinner_after_1930"):
            return "missed"
        if is_today:
            return "on_track"
        if day_rec.get("meal_count", 0) == 0:
            return None
        return "done"
    if rule == "protein_100g":
        if (day_rec.get("protein_g") or 0) >= 100:
            return "done"
        if is_today or day_rec.get("meal_count", 0) == 0:
            return None
        return "missed"
    if rule == "sodium_under_2300":
        if day_rec.get("high_sodium_day"):
            return "missed"
        if is_today:
            return "on_track"
        if day_rec.get("meal_count", 0) == 0:
            return None
        return "done"
    if rule == "sleep_7h":
        sh = day_rec.get("sleep_hours")
        if sh is None:
            return None
        return "done" if sh >= 7.0 else "missed"
    return None


def compute_correlations(series: list[dict[str, Any]], *, min_group_n: int = 4) -> list[dict[str, Any]]:
    """Compute sample-size-guarded, lag-aware behavioral -> outcome correlations."""
    # Map date -> index for next-day lag lookups
    pairs = [
        {
            "id": "late_caffeine_sleep",
            "factor": "Caffeine after 1:00 PM",
            "outcome_key": "sleep_hours",
            "outcome_label": "Sleep Duration",
            "unit": "hrs",
            "lag": 0,
            "good_dir": "higher",
            "predicate": lambda d: bool(d["late_caffeine_13"]),
            "yes_label": "Days w/ afternoon caffeine",
            "no_label": "No caffeine after 1 PM",
            "min_effect": 0.2,
        },
        {
            "id": "alcohol_sleep",
            "factor": "Alcohol",
            "outcome_key": "sleep_hours",
            "outcome_label": "Sleep Duration",
            "unit": "hrs",
            "lag": 0,
            "good_dir": "higher",
            "predicate": lambda d: bool(d["had_alcohol"]),
            "yes_label": "Nights w/ alcohol",
            "no_label": "Alcohol-free nights",
            "min_effect": 0.2,
        },
        {
            "id": "walk_next_bp",
            "factor": "25+ min Activity / Walk",
            "outcome_key": "bp_systolic",
            "outcome_label": "Next-Morning Systolic BP",
            "unit": "mmHg",
            "lag": 1,
            "good_dir": "lower",
            "predicate": lambda d: (d["active_min"] or 0) >= 25,
            "yes_label": "After active days",
            "no_label": "After sedentary days",
            "min_effect": 2.0,
        },
        {
            "id": "sodium_next_bp",
            "factor": "High-Sodium Day",
            "outcome_key": "bp_systolic",
            "outcome_label": "Next-Morning Systolic BP",
            "unit": "mmHg",
            "lag": 1,
            "good_dir": "lower",
            "predicate": lambda d: bool(d["high_sodium_day"]),
            "yes_label": "After high-sodium days",
            "no_label": "After normal-sodium days",
            "min_effect": 2.0,
        },
        {
            "id": "walk_sleep",
            "factor": "25+ min Activity / Walk",
            "outcome_key": "sleep_hours",
            "outcome_label": "Sleep Duration",
            "unit": "hrs",
            "lag": 0,
            "good_dir": "higher",
            "predicate": lambda d: (d["active_min"] or 0) >= 25,
            "yes_label": "Active days",
            "no_label": "Sedentary days",
            "min_effect": 0.15,
        },
        {
            "id": "late_dinner_sleep",
            "factor": "Late Dinner (8 PM+)",
            "outcome_key": "sleep_hours",
            "outcome_label": "Sleep Duration",
            "unit": "hrs",
            "lag": 0,
            "good_dir": "higher",
            "predicate": lambda d: bool(d["late_dinner"]),
            "yes_label": "Late dinner nights",
            "no_label": "Earlier dinner nights",
            "min_effect": 0.2,
        },
        {
            "id": "sleep_energy",
            "factor": "7+ Hours Sleep",
            "outcome_key": "energy",
            "outcome_label": "Daily Energy",
            "unit": "/5",
            "lag": 0,
            "good_dir": "higher",
            "predicate": lambda d: d["sleep_hours"] is not None and d["sleep_hours"] >= 7.0,
            "yes_label": "Days w/ 7+ hr sleep",
            "no_label": "Days w/ <7 hr sleep",
            "min_effect": 0.35,
        },
    ]

    results: list[dict[str, Any]] = []
    n = len(series)
    for spec in pairs:
        yes_vals: list[float] = []
        no_vals: list[float] = []
        lag = spec["lag"]
        for i in range(n - lag):
            src = series[i]
            tgt = series[i + lag]
            if not src["has_any_log"]:
                continue
            val = tgt.get(spec["outcome_key"])
            if val is None:
                continue
            # Special guard for sleep_energy so days without sleep data aren't placed in "<7 hr"
            if spec["id"] == "sleep_energy" and src.get("sleep_hours") is None:
                continue
            if spec["predicate"](src):
                yes_vals.append(float(val))
            else:
                no_vals.append(float(val))

        if len(yes_vals) < min_group_n or len(no_vals) < min_group_n:
            continue

        avg_yes = mean(yes_vals)
        avg_no = mean(no_vals)
        delta = avg_yes - avg_no
        if abs(delta) < spec["min_effect"]:
            continue

        favorable = (delta > 0) if spec["good_dir"] == "higher" else (delta < 0)
        total_n = len(yes_vals) + len(no_vals)
        conf = "strong" if (len(yes_vals) >= 8 and len(no_vals) >= 8) else ("moderate" if total_n >= 14 else "emerging")
        sign = "+" if delta > 0 else ""
        digits = 1 if spec["unit"] == "mmHg" else 2

        unit_sep = "" if str(spec["unit"]).startswith("/") else " "
        results.append(
            {
                "id": spec["id"],
                "factor": spec["factor"],
                "outcome_key": spec["outcome_key"],
                "outcome_label": spec["outcome_label"],
                "unit": spec["unit"],
                "lag_days": lag,
                "avg_yes": round(avg_yes, digits),
                "avg_no": round(avg_no, digits),
                "n_yes": len(yes_vals),
                "n_no": len(no_vals),
                "delta": round(delta, digits),
                "favorable": favorable,
                "confidence": conf,
                "summary": (
                    f"{spec['yes_label']}: {round(avg_yes, digits)}{unit_sep}{spec['unit']} vs "
                    f"{spec['no_label']}: {round(avg_no, digits)}{unit_sep}{spec['unit']} "
                    f"({sign}{round(delta, digits)}{unit_sep}{spec['unit']}, n={len(yes_vals)} vs {len(no_vals)})"
                ),
            }
        )

    # Sort strongest / largest relative impact first
    order = {"strong": 0, "moderate": 1, "emerging": 2}
    results.sort(key=lambda r: (order.get(r["confidence"], 9), -abs(r["delta"])))
    return results


def evaluate_interventions(
    interventions: list[dict[str, Any]],
    checkins: list[dict[str, Any]],
    series: list[dict[str, Any]],
    *,
    today: date | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """
    Evaluate all interventions (Playbook, Testing, Paused, Archived) with:
    - Manual + auto-detected daily status
    - Baseline vs. Experiment delta (for 'testing')
    - Rolling 7d/30d adherence, streak, & Regression / Drift Watch (for 'playbook')
    Returns (evaluated_interventions, regression_alerts).
    """
    ref = today or date.today()
    today_str = ref.isoformat()
    series_by_date = {d["date"]: d for d in series}

    manual_by_int: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    for c in checkins:
        manual_by_int[c["intervention_id"]][c["local_date"]] = c

    evaluated: list[dict[str, Any]] = []
    regression_alerts: list[dict[str, Any]] = []

    for item in interventions:
        iid = item["id"]
        status = item["status"]
        metric_key = item.get("target_metric") or "sleep_hours"
        meta = METRIC_META.get(metric_key, {"label": metric_key, "unit": "", "good_dir": "higher", "digits": 2})
        target_dir = item.get("target_direction") or meta["good_dir"]
        auto_rule = item.get("auto_detect_rule") or ""
        lag = max(0, min(3, int(item.get("outcome_lag_days") or 0)))
        start_s = str(item.get("start_date") or today_str)[:10]
        try:
            start_dt = date.fromisoformat(start_s)
        except ValueError:
            start_dt = ref
        baseline_days = max(5, int(item.get("baseline_days") or 14))
        planned_days = 14
        if item.get("planned_end_date"):
            try:
                planned_days = max(1, (date.fromisoformat(item["planned_end_date"]) - start_dt).days)
            except ValueError:
                planned_days = 14

        if status == "idea":
            rec = dict(item)
            rec.update(
                {
                    "metric_label": meta["label"],
                    "metric_unit": meta["unit"],
                    "outcome_lag_days": lag,
                    "today_status": "idea",
                    "today_source": "",
                    "recent_dots": [],
                    "adherence_7d_done": 0,
                    "adherence_7d_total": 0,
                    "adherence_30d_done": 0,
                    "adherence_30d_total": 0,
                    "streak_days": 0,
                    "days_active": 0,
                    "planned_days": planned_days,
                    "baseline_avg": None,
                    "baseline_n": 0,
                    "during_avg": None,
                    "during_n": 0,
                    "delta": None,
                    "improving": None,
                    "regression_alert": None,
                }
            )
            evaluated.append(rec)
            continue

        def _day_status(
            ds: str, _iid: str = iid, _rule: str = auto_rule, _start: str = start_s
        ) -> tuple[str | None, str]:
            if ds < _start:
                return "pre_start", ""
            man = manual_by_int.get(_iid, {}).get(ds)
            if man:
                return str(man["status"]), str(man.get("source") or "manual")
            auto = auto_detect_intervention_status(_rule, series_by_date.get(ds), is_today=(ds == today_str))
            if auto:
                return auto, "auto"
            return None, ""

        today_status, today_source = _day_status(today_str)

        # Rolling 7-day & 30-day adherence + streak
        last7_days = [(ref - timedelta(days=k)).isoformat() for k in range(7)]
        last7_done = 0
        last7_tracked = 0
        recent_dots: list[dict[str, str]] = []
        for ds in reversed(last7_days):
            st, src = _day_status(ds)
            recent_dots.append({"date": ds, "status": st or "none", "source": src})
            if st in {"done", "missed", "partial"}:
                last7_tracked += 1
                if st == "done":
                    last7_done += 1

        last30_done = 0
        last30_tracked = 0
        for k in range(30):
            ds = (ref - timedelta(days=k)).isoformat()
            if ds < start_s:
                break
            st, _ = _day_status(ds)
            if st in {"done", "missed", "partial"}:
                last30_tracked += 1
                if st == "done":
                    last30_done += 1

        streak = 0
        for k in range(60):
            ds = (ref - timedelta(days=k)).isoformat()
            if ds < start_s:
                break
            st, _ = _day_status(ds)
            if st == "done":
                streak += 1
            elif k == 0 and st in (None, "on_track"):
                continue
            else:
                break

        # Baseline vs. During experiment comparison (lag-aware: day D pairs with day D + lag)
        base_start = (start_dt - timedelta(days=baseline_days)).isoformat()
        base_end = (start_dt - timedelta(days=1)).isoformat()
        base_vals: list[float] = []
        during_vals: list[float] = []
        adherent_metric_vals: list[float] = []
        recent7_metric_vals: list[float] = []
        recent7_set = set(last7_days)

        def _lagged_metric(ds: str, _lag: int = lag, _mkey: str = metric_key) -> float | None:
            if _lag == 0:
                target_ds = ds
            else:
                try:
                    target_ds = (date.fromisoformat(ds) + timedelta(days=_lag)).isoformat()
                except ValueError:
                    return None
            rec_t = series_by_date.get(target_ds)
            if not rec_t:
                return None
            val = rec_t.get(_mkey)
            return float(val) if val is not None else None

        for d in series:
            ds = d["date"]
            fval = _lagged_metric(ds)
            if fval is None:
                continue
            if base_start <= ds <= base_end:
                base_vals.append(fval)
            if ds >= start_s:
                during_vals.append(fval)
                st, _ = _day_status(ds)
                if st == "done":
                    adherent_metric_vals.append(fval)
            if ds in recent7_set:
                recent7_metric_vals.append(fval)

        base_avg = round(mean(base_vals), meta["digits"]) if base_vals else None
        during_avg = round(mean(during_vals), meta["digits"]) if during_vals else None
        delta = round(during_avg - base_avg, meta["digits"]) if (base_avg is not None and during_avg is not None) else None
        improving = None
        if delta is not None:
            improving = (delta > 0) if target_dir == "higher" else (delta < 0)

        # Regression / Drift Watch for Graduated Playbook Habits!
        regression_alert: dict[str, Any] | None = None
        if status == "playbook":
            adh_7_pct = (last7_done / max(1, last7_tracked)) if last7_tracked >= 3 else None
            adherent_avg = mean(adherent_metric_vals) if len(adherent_metric_vals) >= 4 else None
            recent7_avg = mean(recent7_metric_vals) if len(recent7_metric_vals) >= 3 else None
            metric_slip = None
            if adherent_avg is not None and recent7_avg is not None:
                diff = recent7_avg - adherent_avg
                # Slip = moving opposite of target_dir
                slipped = (diff < -0.25) if target_dir == "higher" else (diff > 2.0 if meta["unit"] == "mmHg" else diff > 0.3)
                if slipped:
                    metric_slip = round(diff, meta["digits"])

            if adh_7_pct is not None and adh_7_pct < 0.65:
                msg = f"Adherence slipped to {last7_done}/{last7_tracked} days this week"
                if metric_slip is not None:
                    sign = "+" if metric_slip > 0 else ""
                    msg += f" and {meta['label']} drifted {sign}{metric_slip} {meta['unit']} vs. adherent days"
                regression_alert = {
                    "intervention_id": iid,
                    "title": item["title"],
                    "severity": "warning" if metric_slip is not None else "info",
                    "adherence_7d": f"{last7_done}/{last7_tracked}",
                    "metric_slip": metric_slip,
                    "unit": meta["unit"],
                    "message": msg,
                }
                regression_alerts.append(regression_alert)

        days_active = max(0, (ref - start_dt).days + 1)

        rec = dict(item)
        rec.update(
            {
                "metric_label": meta["label"],
                "metric_unit": meta["unit"],
                "outcome_lag_days": lag,
                "today_status": today_status or "pending",
                "today_source": today_source,
                "recent_dots": recent_dots,
                "adherence_7d_done": last7_done,
                "adherence_7d_total": last7_tracked,
                "adherence_30d_done": last30_done,
                "adherence_30d_total": last30_tracked,
                "streak_days": streak,
                "days_active": days_active,
                "planned_days": planned_days,
                "baseline_avg": base_avg,
                "baseline_n": len(base_vals),
                "during_avg": during_avg,
                "during_n": len(during_vals),
                "delta": delta,
                "improving": improving,
                "regression_alert": regression_alert,
            }
        )
        evaluated.append(rec)

    return evaluated, regression_alerts


def compute_timeline_markers(
    meds: list[dict[str, Any]], interventions: list[dict[str, Any]], start_date: str
) -> list[dict[str, str]]:
    """Vertical markers for charts: med starts/stops & intervention start/graduation."""
    markers: list[dict[str, str]] = []
    for m in meds:
        if m.get("started_on") and m["started_on"] >= start_date:
            markers.append(
                {
                    "date": m["started_on"],
                    "kind": "med",
                    "label": f"Started {m['name']} {m.get('dose', '')}".strip(),
                }
            )
        if m.get("ended_on") and m["ended_on"] >= start_date:
            markers.append(
                {
                    "date": m["ended_on"],
                    "kind": "med",
                    "label": f"Stopped {m['name']}",
                }
            )
    for iv in interventions:
        if iv.get("start_date") and iv["start_date"] >= start_date and iv["status"] in {"testing", "playbook"}:
            markers.append(
                {
                    "date": iv["start_date"],
                    "kind": "intervention",
                    "label": f"Started: {iv['title']}",
                }
            )
        grad = str(iv.get("graduated_at") or "")[:10]
        if grad and grad >= start_date and iv["status"] == "playbook":
            markers.append(
                {
                    "date": grad,
                    "kind": "playbook",
                    "label": f"Graduated: {iv['title']}",
                }
            )
    markers.sort(key=lambda x: x["date"])
    return markers


def classify_bp_aha(sys_val: float | None, dia_val: float | None) -> dict[str, str] | None:
    """Classify average adult blood pressure into AHA/ACC clinical categories."""
    if sys_val is None or dia_val is None:
        return None
    s = float(sys_val)
    d = float(dia_val)
    if s >= 180 or d >= 120:
        return {"stage": "Crisis", "tone": "danger"}
    if s >= 140 or d >= 90:
        return {"stage": "Stage 2", "tone": "danger"}
    if s >= 130 or d >= 80:
        return {"stage": "Stage 1", "tone": "warn"}
    if s >= 120 and d < 80:
        return {"stage": "Elevated", "tone": "warn"}
    return {"stage": "Normal", "tone": "ok"}


def find_urgent_bp_alert(vitals: list[dict[str, Any]], *, days: int = 7, today: date | None = None) -> dict[str, Any] | None:
    """Flag hypertensive crisis range readings (>=180 systolic OR >=120 diastolic) in recent days."""
    ref = today or date.today()
    cutoff = (ref - timedelta(days=days)).isoformat()
    for v in vitals:
        if v.get("vital_type") != "bp":
            continue
        if str(v.get("local_date") or "") < cutoff:
            continue
        sys_v = v.get("systolic")
        dia_v = v.get("diastolic")
        if (sys_v is not None and sys_v >= 180) or (dia_v is not None and dia_v >= 120):
            sys_disp = sys_v if sys_v is not None else "—"
            dia_disp = dia_v if dia_v is not None else "—"
            return {
                "date": v["local_date"],
                "recorded_at": v.get("recorded_at", ""),
                "systolic": sys_v,
                "diastolic": dia_v,
                "message": (
                    f"Urgent BP reading logged ({sys_disp}/{dia_disp} mmHg on {v['local_date']}). "
                    "Readings ≥180/120 mmHg warrant prompt medical evaluation — recheck after 5 minutes of rest "
                    "and contact a clinician urgently (or seek emergency care if experiencing chest pain, "
                    "shortness of breath, vision changes, or neurological symptoms)."
                ),
            }
    return None


def compute_dashboard(
    *,
    profile: dict[str, Any],
    entries: list[dict[str, Any]],
    vitals: list[dict[str, Any]],
    meds: list[dict[str, Any]],
    med_events: list[dict[str, Any]],
    labs: list[dict[str, Any]],
    interventions: list[dict[str, Any]],
    checkins: list[dict[str, Any]],
    days: int = 30,
    today: date | None = None,
) -> dict[str, Any]:
    ref = today or date.today()
    today_str = ref.isoformat()
    # Build 90-day series for robust correlations & baselines, slice requested window for charts
    full_series = build_daily_series(entries, vitals, med_events, days=max(90, days), end_date=ref)
    chart_series = full_series[-days:]
    last7 = full_series[-7:]
    prev7 = full_series[-14:-7]
    last30 = full_series[-30:]

    def _window_avg(rows: list[dict[str, Any]], key: str, digits: int = 1) -> float | None:
        vals = [float(r[key]) for r in rows if r.get(key) is not None]
        return round(mean(vals), digits) if vals else None

    latest_weight = next((r["weight_lb"] for r in reversed(full_series) if r["weight_lb"] is not None), None)
    latest_weight_ma7 = next((r["weight_ma7"] for r in reversed(full_series) if r["weight_ma7"] is not None), None)
    prev_weight_ma7 = next((r["weight_ma7"] for r in reversed(full_series[:-7]) if r["weight_ma7"] is not None), None)

    bp_sys_7d = _window_avg(last7, "bp_systolic", 0)
    bp_dia_7d = _window_avg(last7, "bp_diastolic", 0)
    bp_sys_30d = _window_avg(last30, "bp_systolic", 0)
    bp_dia_30d = _window_avg(last30, "bp_diastolic", 0)
    bp_sys_delta_7d_vs_30d = (
        int(bp_sys_7d) - int(bp_sys_30d)
        if (bp_sys_7d is not None and bp_sys_30d is not None)
        else None
    )
    bp_dia_delta_7d_vs_30d = (
        int(bp_dia_7d) - int(bp_dia_30d)
        if (bp_dia_7d is not None and bp_dia_30d is not None)
        else None
    )
    bp_aha = classify_bp_aha(bp_sys_7d, bp_dia_7d)
    sleep_7d = _window_avg(last7, "sleep_hours", 2)
    sleep_prev7 = _window_avg(prev7, "sleep_hours", 2)
    active_7d_total = int(sum(r["active_min"] for r in last7))
    energy_7d = _window_avg(last7, "energy", 1)

    # Top-8 frequent repeatable entries for 1-tap Quick-Repeat chips (H1)
    repeatable_types = {"meal", "activity", "caffeine", "alcohol", "water"}
    freq_buckets: dict[tuple[str, str], dict[str, Any]] = {}
    for e in entries:
        et = str(e.get("entry_type") or "").strip().lower()
        title = str(e.get("title") or "").strip()
        if et not in repeatable_types or not title:
            continue
        fkey = (et, title.lower())
        rec_ts = str(e.get("occurred_at") or e.get("local_date") or "")
        bucket_f = freq_buckets.get(fkey)
        if bucket_f is None:
            freq_buckets[fkey] = {"count": 1, "latest_ts": rec_ts, "latest": e}
        else:
            bucket_f["count"] += 1
            if rec_ts >= bucket_f["latest_ts"]:
                bucket_f["latest_ts"] = rec_ts
                bucket_f["latest"] = e
    freq_sorted = sorted(freq_buckets.values(), key=lambda b: (b["count"], b["latest_ts"]), reverse=True)
    frequent_entries = [
        {
            "entry_type": b["latest"]["entry_type"],
            "title": b["latest"]["title"],
            "meal_slot": b["latest"].get("meal_slot") or "",
            "tags": list(b["latest"].get("tags") or []),
            "metrics": dict(b["latest"].get("metrics") or {}),
            "count": b["count"],
            "last_date": str(b["latest"].get("local_date") or "")[:10],
        }
        for b in freq_sorted[:8]
    ]

    correlations = compute_correlations(full_series)
    eval_interventions, regression_alerts = evaluate_interventions(
        interventions, checkins, full_series, today=ref
    )
    markers = compute_timeline_markers(meds, interventions, chart_series[0]["date"] if chart_series else today_str)
    urgent_bp = find_urgent_bp_alert(vitals, today=ref)

    # Today's med stack status (supports daily stacks, weekly weekday schedules & PRN quick-log)
    weekdays = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
    today_wd_idx = ref.weekday()
    today_taken_by_regimen: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for me in med_events:
        if (
            me.get("local_date") == today_str
            and (me.get("status") or "taken") == "taken"
            and me.get("regimen_id")
        ):
            today_taken_by_regimen[me["regimen_id"]].append(me)
    for ev_list in today_taken_by_regimen.values():
        ev_list.sort(key=lambda x: str(x.get("taken_at") or x.get("created_at") or ""), reverse=True)

    stacks: dict[str, dict[str, Any]] = {}
    prn_meds: list[dict[str, Any]] = []
    for m in meds:
        if not m.get("active"):
            continue
        slot = m.get("schedule_slot") or "morning"
        if slot == "prn":
            evs_today = today_taken_by_regimen.get(m["id"], [])
            prn_meds.append(
                {
                    "id": m["id"],
                    "name": m["name"],
                    "dose": m["dose"],
                    "kind": m.get("kind") or "medication",
                    "notes": m.get("notes") or "",
                    "today_count": len(evs_today),
                    "latest_today_event_id": evs_today[0]["id"] if evs_today else "",
                    "latest_today_time": str(evs_today[0].get("taken_at") or "")[11:16] if evs_today else "",
                }
            )
            continue
        if slot == "weekly":
            sched_day = str(m.get("schedule_day") or "friday").strip().lower()
            if sched_day not in weekdays:
                sched_day = "friday"
            target_wd_idx = weekdays.index(sched_day)
            days_since_due = (today_wd_idx - target_wd_idx) % 7
            last_due_date = (ref - timedelta(days=days_since_due)).isoformat()
            weekly_ev = next(
                (
                    me
                    for me in med_events
                    if me.get("regimen_id") == m["id"]
                    and (me.get("status") or "taken") == "taken"
                    and str(me.get("local_date") or "") >= last_due_date
                ),
                None,
            )
            taken_this_week = weekly_ev is not None
            key = f"weekly:{sched_day}"
            bucket = stacks.setdefault(
                key,
                {
                    "slot": "weekly",
                    "schedule_day": sched_day,
                    "label": f"Weekly — {sched_day.capitalize()}",
                    "due_today": days_since_due == 0,
                    "overdue": days_since_due in {1, 2} and not taken_this_week,
                    "meds": [],
                    "taken_count": 0,
                    "total_count": 0,
                },
            )
            bucket["meds"].append(
                {
                    "id": m["id"],
                    "name": m["name"],
                    "dose": m["dose"],
                    "taken": taken_this_week,
                    "today_event_id": weekly_ev["id"] if weekly_ev else "",
                }
            )
            bucket["total_count"] += 1
            if taken_this_week:
                bucket["taken_count"] += 1
            else:
                if days_since_due in {1, 2}:
                    bucket["overdue"] = True
            continue

        bucket = stacks.setdefault(
            slot,
            {
                "slot": slot,
                "schedule_day": "",
                "label": f"{slot.replace('_', ' ').title()} Medications",
                "due_today": True,
                "overdue": False,
                "meds": [],
                "taken_count": 0,
                "total_count": 0,
            },
        )
        evs_today = today_taken_by_regimen.get(m["id"], [])
        taken = bool(evs_today)
        bucket["meds"].append(
            {
                "id": m["id"],
                "name": m["name"],
                "dose": m["dose"],
                "taken": taken,
                "today_event_id": evs_today[0]["id"] if evs_today else "",
            }
        )
        bucket["total_count"] += 1
        if taken:
            bucket["taken_count"] += 1

    today_rec = full_series[-1] if full_series else {}
    needs_review_count = sum(1 for e in entries if e.get("needs_review")) + sum(1 for v in vitals if v.get("needs_review"))

    return {
        "today": today_str,
        "days": days,
        "kpis": {
            "latest_weight_lb": latest_weight,
            "weight_ma7_lb": latest_weight_ma7,
            "weight_delta_7d_lb": (
                round(latest_weight_ma7 - prev_weight_ma7, 1)
                if (latest_weight_ma7 is not None and prev_weight_ma7 is not None)
                else None
            ),
            "bp_sys_7d": int(bp_sys_7d) if bp_sys_7d is not None else None,
            "bp_dia_7d": int(bp_dia_7d) if bp_dia_7d is not None else None,
            "bp_sys_30d": int(bp_sys_30d) if bp_sys_30d is not None else None,
            "bp_dia_30d": int(bp_dia_30d) if bp_dia_30d is not None else None,
            "bp_sys_delta_7d_vs_30d": bp_sys_delta_7d_vs_30d,
            "bp_dia_delta_7d_vs_30d": bp_dia_delta_7d_vs_30d,
            "bp_aha_stage": bp_aha["stage"] if bp_aha else None,
            "bp_aha_tone": bp_aha["tone"] if bp_aha else None,
            "sleep_7d_hrs": sleep_7d,
            "sleep_delta_7d_hrs": (
                round(sleep_7d - sleep_prev7, 2) if (sleep_7d is not None and sleep_prev7 is not None) else None
            ),
            "active_7d_min": active_7d_total,
            "energy_7d": energy_7d,
            "today_kcal_est": today_rec.get("kcal_est", 0),
            "today_protein_g": today_rec.get("protein_g", 0),
            "today_fiber_g": today_rec.get("fiber_g", 0),
            "today_sodium_mg": today_rec.get("sodium_mg", 0),
            "today_high_sodium": bool(today_rec.get("high_sodium_day", False)),
            "today_has_high_sodium_meal": bool(today_rec.get("has_high_sodium_meal", False)),
            "today_high_sodium_meal_count": int(today_rec.get("high_sodium_meal_count") or 0),
            "today_active_min": today_rec.get("active_min", 0),
            "today_caffeine_mg": today_rec.get("caffeine_mg", 0),
            "today_late_caffeine_13": bool(today_rec.get("late_caffeine_13", False)),
            "today_std_drinks": today_rec.get("std_drinks", 0),
            "needs_review_count": needs_review_count,
            "playbook_count": sum(1 for i in eval_interventions if i["status"] == "playbook"),
            "testing_count": sum(1 for i in eval_interventions if i["status"] == "testing"),
            "ideas_count": sum(1 for i in eval_interventions if i["status"] == "idea"),
            "regression_count": len(regression_alerts),
        },
        "urgent_bp": urgent_bp,
        "frequent_entries": frequent_entries,
        "med_stacks": list(stacks.values()),
        "prn_meds": prn_meds,
        "today_checkin": {
            "energy": today_rec.get("energy"),
            "mood": today_rec.get("mood"),
            "stress": today_rec.get("stress"),
        },
        "series": chart_series,
        "markers": markers,
        "correlations": correlations,
        "interventions": eval_interventions,
        "regression_alerts": regression_alerts,
        "recent_labs_count": len(labs),
    }


def build_doctor_summary(
    *,
    profile: dict[str, Any],
    entries: list[dict[str, Any]],
    vitals: list[dict[str, Any]],
    meds: list[dict[str, Any]],
    med_events: list[dict[str, Any]],
    labs: list[dict[str, Any]],
    interventions: list[dict[str, Any]],
    checkins: list[dict[str, Any]],
    days: int = 90,
    today: date | None = None,
) -> dict[str, Any]:
    """Build a clean, clinician-ready 90-day health summary (JSON + printable Markdown)."""
    ref = today or date.today()
    start_dt = ref - timedelta(days=days - 1)
    start_s = start_dt.isoformat()
    end_s = ref.isoformat()

    series = build_daily_series(entries, vitals, med_events, days=days, end_date=ref)
    eval_ints, _ = evaluate_interventions(interventions, checkins, series, today=ref)

    bp_rows = [
        v for v in vitals
        if v.get("vital_type") == "bp"
        and start_s <= str(v.get("local_date") or "") <= end_s
        and v.get("systolic") is not None
        and v.get("diastolic") is not None
    ]
    bp_am = [v for v in bp_rows if v.get("time_of_day") == "am" or _hour_of(str(v.get("recorded_at") or "")) < 12]
    bp_pm = [v for v in bp_rows if v not in bp_am]
    elevated_cnt = sum(1 for v in bp_rows if (v["systolic"] >= 130 or (v.get("diastolic") or 0) >= 80))
    urgent_cnt = sum(1 for v in bp_rows if (v["systolic"] >= 180 or (v.get("diastolic") or 0) >= 120))

    def _bp_stat(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
        if not rows:
            return None
        return {
            "count": len(rows),
            "avg_sys": round(mean(float(r["systolic"]) for r in rows), 1),
            "avg_dia": round(mean(float(r["diastolic"]) for r in rows), 1),
            "max_sys": max(int(r["systolic"]) for r in rows),
            "min_sys": min(int(r["systolic"]) for r in rows),
        }

    w_points = [r["weight_lb"] for r in series if r["weight_lb"] is not None]
    sleep_points = [r["sleep_hours"] for r in series if r["sleep_hours"] is not None]
    active_days = [r["active_min"] for r in series if r["has_any_log"]]

    # 30-day med adherence per active scheduled med
    cutoff_30 = (ref - timedelta(days=29)).isoformat()
    active_meds = []
    for m in meds:
        if not m.get("active"):
            continue
        taken_days = len(
            {
                me["local_date"]
                for me in med_events
                if me.get("regimen_id") == m["id"] and me.get("status") == "taken" and me["local_date"] >= cutoff_30
            }
        )
        active_meds.append(
            {
                "name": m["name"],
                "kind": m["kind"],
                "dose": m["dose"],
                "schedule_slot": m["schedule_slot"],
                "schedule_day": m.get("schedule_day", ""),
                "started_on": m["started_on"],
                "adherence_30d_days": taken_days,
                "notes": m.get("notes", ""),
            }
        )

    # Top symptoms in window
    sym_counts = Counter(
        e["title"]
        for e in entries
        if e.get("entry_type") == "symptom" and start_s <= str(e.get("local_date") or "") <= end_s
    )
    top_symptoms = [{"symptom": k, "count": v} for k, v in sym_counts.most_common(8)]

    playbook = [i for i in eval_ints if i["status"] == "playbook"]
    testing = [i for i in eval_ints if i["status"] == "testing"]

    summary_data = {
        "generated_on": end_s,
        "window_start": start_s,
        "window_end": end_s,
        "days": days,
        "profile": {
            "age": profile.get("age"),
            "sex": profile.get("sex"),
            "height_in": profile.get("height_in"),
            "goals_text": profile.get("goals_text", ""),
        },
        "blood_pressure": {
            "overall": _bp_stat(bp_rows),
            "am": _bp_stat(bp_am),
            "pm": _bp_stat(bp_pm),
            "pct_ge_130_80": round((elevated_cnt / len(bp_rows)) * 100, 1) if bp_rows else None,
            "urgent_ge_180_120_count": urgent_cnt,
        },
        "weight": {
            "count": len(w_points),
            "start_lb": w_points[0] if w_points else None,
            "latest_lb": w_points[-1] if w_points else None,
            "change_lb": round(w_points[-1] - w_points[0], 1) if len(w_points) >= 2 else None,
        },
        "sleep": {
            "count": len(sleep_points),
            "avg_hours": round(mean(sleep_points), 2) if sleep_points else None,
            "nights_under_6h": sum(1 for s in sleep_points if s < 6.0),
        },
        "activity": {
            "avg_daily_min": round(mean(active_days), 1) if active_days else None,
            "avg_weekly_min": round(mean(active_days) * 7, 0) if active_days else None,
        },
        "active_medications": active_meds,
        "recent_labs": labs[:30],
        "symptoms": top_symptoms,
        "playbook_interventions": [
            {"title": i["title"], "effect": i["proven_effect_summary"], "adherence_30d": f"{i['adherence_30d_done']}/{i['adherence_30d_total']}"}
            for i in playbook
        ],
        "active_experiments": [
            {"title": i["title"], "start_date": i["start_date"], "delta": i["delta"], "unit": i["metric_unit"]}
            for i in testing
        ],
        "doctor_questions": profile.get("doctor_questions") or [],
    }

    # Render clean printable Markdown
    lines = [
        f"# Personal Health Summary ({start_s} to {end_s})",
        "",
        f"- **Generated:** {end_s} · **Window:** Last {days} days",
    ]
    if profile.get("age") or profile.get("height_in"):
        meta_bits = []
        if profile.get("age"):
            meta_bits.append(f"Age {profile['age']}")
        if profile.get("sex"):
            meta_bits.append(str(profile["sex"]))
        if profile.get("height_in"):
            h = float(profile["height_in"])
            meta_bits.append(f"{int(h // 12)}'{int(round(h % 12))}\"")
        lines.append("- **Profile:** " + " · ".join(meta_bits))
    if profile.get("goals_text"):
        lines.append(f"- **Goals:** {profile['goals_text']}")

    lines.extend(["", "## Blood Pressure"])
    bp_ov = summary_data["blood_pressure"]["overall"]
    if bp_ov:
        lines.append(
            f"- **Overall ({bp_ov['count']} readings):** {bp_ov['avg_sys']}/{bp_ov['avg_dia']} mmHg "
            f"(systolic range {bp_ov['min_sys']}–{bp_ov['max_sys']}; {summary_data['blood_pressure']['pct_ge_130_80']}% ≥130/80)"
        )
        if summary_data["blood_pressure"]["am"]:
            am = summary_data["blood_pressure"]["am"]
            lines.append(f"- **Morning (AM, n={am['count']}):** {am['avg_sys']}/{am['avg_dia']} mmHg")
        if summary_data["blood_pressure"]["pm"]:
            pm = summary_data["blood_pressure"]["pm"]
            lines.append(f"- **Evening (PM, n={pm['count']}):** {pm['avg_sys']}/{pm['avg_dia']} mmHg")
        if urgent_cnt:
            lines.append(f"- **Urgent readings (≥180/120):** {urgent_cnt}")
    else:
        lines.append("- No blood pressure readings logged in this window.")

    lines.extend(["", "## Weight, Sleep & Activity"])
    if w_points:
        chg = summary_data["weight"]["change_lb"]
        chg_str = f" ({'+' if chg > 0 else ''}{chg} lb)" if chg is not None else ""
        lines.append(f"- **Weight:** Latest {w_points[-1]} lb{chg_str} across {len(w_points)} weigh-ins")
    if sleep_points:
        lines.append(
            f"- **Sleep:** Avg {summary_data['sleep']['avg_hours']} hrs/night "
            f"({len(sleep_points)} nights; {summary_data['sleep']['nights_under_6h']} nights <6h)"
        )
    if summary_data["activity"]["avg_weekly_min"] is not None:
        lines.append(f"- **Activity:** ~{int(summary_data['activity']['avg_weekly_min'])} active min/week")

    lines.extend(["", "## Active Medications & Supplements"])
    if active_meds:
        for m in active_meds:
            sched_txt = (
                f"weekly ({m['schedule_day'].capitalize()})"
                if m["schedule_slot"] == "weekly" and m.get("schedule_day")
                else m["schedule_slot"]
            )
            adh = (
                f" · 30d logged: {m['adherence_30d_days']} dose(s)"
                if m["schedule_slot"] == "weekly"
                else (f" · 30d logged: {m['adherence_30d_days']}d" if m["schedule_slot"] != "prn" else "")
            )
            lines.append(f"- **{m['name']}** {m['dose']} ({sched_txt}, started {m['started_on']}{adh})")
    else:
        lines.append("- None recorded.")

    if labs:
        lines.extend(["", "## Recent Lab Results"])
        for lb in labs[:50]:
            flag_txt = f" **[{lb['flag'].upper()}]**" if lb.get("flag") and lb["flag"] != "normal" else ""
            ref_low = lb.get("ref_low")
            ref_high = lb.get("ref_high")
            ref_txt = ""
            if ref_low is not None and ref_high is not None:
                ref_txt = f" (ref {ref_low:g}–{ref_high:g})"
            elif ref_high is not None:
                ref_txt = f" (ref <{ref_high:g})"
            elif ref_low is not None:
                ref_txt = f" (ref >{ref_low:g})"
            val_display = f"{lb.get('value_text') or (lb.get('value_num') if lb.get('value_num') is not None else '')}".strip()
            unit_txt = f" {lb['unit']}" if lb.get("unit") else ""
            panel_txt = f" [{lb['panel_name']}]" if lb.get("panel_name") and lb["panel_name"] not in {"General", "Lab Panel"} else ""
            note_txt = f" — _{lb['notes']}_" if lb.get("notes") else ""
            lines.append(
                f"- {lb['test_date']}{panel_txt} · **{lb['biomarker']}**: {val_display}{unit_txt}{ref_txt}{flag_txt}{note_txt}"
            )

    if top_symptoms:
        lines.extend(["", "## Logged Symptoms"])
        for s in top_symptoms:
            lines.append(f"- {s['symptom']} ({s['count']}×)")

    if playbook or testing:
        lines.extend(["", "## Lifestyle Habits & Experiments"])
        for p in playbook:
            lines.append(f"- **[Habit]** {p['title']} — {p['proven_effect_summary'] or 'Active habit'} (30d: {p['adherence_30d_done']}/{p['adherence_30d_total']})")
        for t in testing:
            lines.append(f"- **[Testing since {t['start_date']}]** {t['title']}")

    questions = profile.get("doctor_questions") or []
    if questions:
        lines.extend(["", "## Questions for My Clinician"])
        for q in questions:
            lines.append(f"- {q}")

    summary_data["markdown"] = "\n".join(lines)
    return summary_data
