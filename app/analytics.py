from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from typing import Any

from app.catalog import EFFORTS, GOALS, normalize_effort
from app.db import slugify_tag

_STOPWORDS = frozenset(
    {
        "a", "an", "the", "and", "or", "but", "if", "in", "on", "at", "to", "for", "of", "with",
        "by", "from", "up", "about", "into", "over", "after", "before", "between", "out", "off",
        "is", "am", "are", "was", "were", "be", "been", "being", "have", "has", "had", "do",
        "does", "did", "will", "would", "could", "should", "can", "may", "might", "must",
        "i", "me", "my", "we", "you", "your", "it", "its", "this", "that", "these", "those",
        "just", "very", "really", "pretty", "kind", "sort", "like", "bit", "lot", "much", "more",
        "most", "some", "any", "all", "no", "not", "too", "so", "than", "then", "now", "today",
        "still", "again", "feel", "feeling", "felt", "get", "got", "getting", "going", "went",
        "make", "made", "thing", "things", "stuff", "time", "day", "hour", "hours", "right",
        "little", "super", "actually", "maybe", "okay", "good", "bad", "low", "high", "hard",
    }
)
_WORD_RE = re.compile(r"[a-z][a-z0-9'-]{1,24}")


def suggest_tags_from_history(
    *,
    pulses: list[dict[str, Any]],
    existing_tag_slugs: set[str],
    limit: int = 6,
) -> list[dict[str, Any]]:
    """
    Finds recurring activities or repeated short phrases from quick notes (>=2 occurrences)
    that are not yet active context tags, so the user can promote them with 1 tap.
    """
    act_counts: Counter[str] = Counter()
    act_display: dict[str, str] = {}
    bigram_counts: Counter[str] = Counter()
    word_counts: Counter[str] = Counter()

    for p in pulses[:250]:
        act = str(p.get("activity") or "").strip()
        if act:
            slug = slugify_tag(act)
            if slug and slug not in existing_tag_slugs:
                act_counts[slug] += 1
                act_display.setdefault(slug, act[:36])

        note = str(p.get("note") or "").strip().lower()
        if note:
            words = _WORD_RE.findall(note)
            seen_in_note: set[str] = set()
            meaningful_indices: list[tuple[int, str]] = []
            for idx, w in enumerate(words):
                w_clean = w.strip("'-")
                if len(w_clean) >= 3 and w_clean not in _STOPWORDS:
                    meaningful_indices.append((idx, w_clean))
                    if w_clean not in seen_in_note:
                        word_counts[w_clean] += 1
                        seen_in_note.add(w_clean)
            seen_bigrams: set[str] = set()
            for a_i in range(len(meaningful_indices) - 1):
                pos1, w1 = meaningful_indices[a_i]
                pos2, w2 = meaningful_indices[a_i + 1]
                if pos2 == pos1 + 1:
                    bg = f"{w1} {w2}"
                    if bg not in seen_bigrams:
                        bigram_counts[bg] += 1
                        seen_bigrams.add(bg)

    suggestions: list[dict[str, Any]] = []
    used_slugs = set(existing_tag_slugs)
    used_words: set[str] = set()

    # 1. Recurring activities first (cleanest signal)
    for slug, cnt in act_counts.most_common(limit):
        if cnt < 2 or slug in used_slugs:
            continue
        label = act_display[slug].strip()
        if label.islower():
            label = label.capitalize()
        suggestions.append({"slug": slug, "label": label, "count": cnt, "source": "activity"})
        used_slugs.add(slug)
        used_words.update(slug.split("_"))

    # 2. Recurring 2-word phrases in notes
    for bg, cnt in bigram_counts.most_common(limit * 2):
        if len(suggestions) >= limit:
            break
        if cnt < 2:
            continue
        slug = slugify_tag(bg)
        if not slug or slug in used_slugs:
            continue
        suggestions.append({"slug": slug, "label": bg.capitalize(), "count": cnt, "source": "notes"})
        used_slugs.add(slug)
        used_words.update(bg.split())

    # 3. Recurring single words in notes not already covered by a bigram/activity
    for w, cnt in word_counts.most_common(limit * 2):
        if len(suggestions) >= limit:
            break
        if cnt < 2 or w in used_words:
            continue
        slug = slugify_tag(w)
        if not slug or slug in used_slugs:
            continue
        suggestions.append({"slug": slug, "label": w.capitalize(), "count": cnt, "source": "notes"})
        used_slugs.add(slug)

    suggestions.sort(key=lambda x: (-int(x["count"]), x["label"]))
    return suggestions[:limit]

FOCUS_LABELS = {1: "Low", 2: "Okay", 3: "High"}
MOOD_LABELS = {1: "Low", 2: "Flat", 3: "Good"}
ENERGY_LABELS = {1: "Low", 2: "Steady", 3: "Wired"}

CONTEXT_TAG_LABELS: dict[str, str] = {
    "bad_sleep": "Rough sleep",
    "good_sleep": "Good sleep",
    "ate_protein": "Ate protein",
    "skipped_meal": "Skipped meal",
    "caffeine": "Caffeine",
    "got_outside": "Outside",
    "moved": "Moved",
    "phone_spiral": "Screen spiral",
    "in_flow": "In flow",
    "stuck": "Stuck",
    "social": "Social",
}

MED_FEEL_LABELS: dict[str, str] = {
    "smooth": "Smooth",
    "flat": "Flat / blunted",
    "wired": "Wired",
    "anxious": "Anxious",
    "crash": "Crash",
    "no_appetite": "No appetite",
    "headache": "Headache",
}


def _avg(vals: list[float | int]) -> float | None:
    if not vals:
        return None
    return round(sum(vals) / len(vals), 2)


def _time_bucket(time_label: str, occurred_at: str) -> str:
    hh = -1
    if time_label and ":" in time_label:
        try:
            hh = int(time_label.split(":", 1)[0])
        except ValueError:
            hh = -1
    if hh < 0 and "T" in occurred_at:
        try:
            hh = int(occurred_at.split("T", 1)[1][:2])
        except ValueError:
            hh = -1
    if hh < 0:
        return "afternoon"
    if hh < 12:
        return "morning"
    if hh < 17:
        return "afternoon"
    return "evening"


def _parse_iso(ts: str) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None


def _effective_day_map(
    daily_logs: list[dict[str, Any]],
    pulses: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """
    Aggregates all timestamped entries (`moment_pulses`) per day, while seamlessly
    merging any legacy `daily_logs` rows if present.
    """
    by_day: dict[str, dict[str, Any]] = {}
    pulses_by_day: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for p in pulses:
        pulses_by_day[str(p["local_date"])[:10]].append(p)

    all_days = set(pulses_by_day.keys()) | {str(d["local_date"])[:10] for d in daily_logs}
    daily_index = {str(d["local_date"])[:10]: d for d in daily_logs}

    for day in sorted(all_days):
        dl = daily_index.get(day) or {}
        ps = pulses_by_day.get(day) or []

        p_focus = [p["focus"] for p in ps if p.get("focus") in {1, 2, 3}]
        p_mood = [p["mood"] for p in ps if p.get("mood") in {1, 2, 3}]
        p_energy = [p["energy"] for p in ps if p.get("energy") in {1, 2, 3}]

        if dl.get("focus") in {1, 2, 3}:
            p_focus.append(dl["focus"])
        if dl.get("mood") in {1, 2, 3}:
            p_mood.append(dl["mood"])
        if dl.get("energy") in {1, 2, 3}:
            p_energy.append(dl["energy"])

        focus = _avg(p_focus)
        mood = _avg(p_mood)
        energy = _avg(p_energy)

        med_status = str(dl.get("med_status") or "")
        if any(
            p.get("med_event") in {"took_med", "kicking_in", "peaking", "wearing_off", "crash"}
            for p in ps
        ):
            med_status = "taken"
        elif not med_status and any(p.get("med_event") == "no_med" for p in ps):
            med_status = "none"

        med_feel_tags = list(dl.get("med_feel_tags") or [])
        for p in ps:
            if p.get("med_event") == "crash" and "crash" not in med_feel_tags:
                med_feel_tags.append("crash")
            for t in p.get("tags") or []:
                if t in MED_FEEL_LABELS and t not in med_feel_tags and med_status in {"taken", "half"}:
                    med_feel_tags.append(t)

        context_tags = list(dl.get("context_tags") or [])
        for p in ps:
            for t in p.get("tags") or []:
                if t and t not in context_tags:
                    context_tags.append(t)

        med_names = [str(p.get("med_name") or "").strip() for p in ps if str(p.get("med_name") or "").strip()]
        activities = [str(p.get("activity") or "").strip().lower() for p in ps if str(p.get("activity") or "").strip()]
        has_signal = any(x is not None for x in (focus, mood, energy)) or bool(med_status) or bool(ps)
        by_day[day] = {
            "local_date": day,
            "focus": focus,
            "mood": mood,
            "energy": energy,
            "med_status": med_status,
            "med_names": list(dict.fromkeys(med_names)),
            "med_time_slot": str(dl.get("med_time_slot") or ""),
            "med_feel_tags": med_feel_tags,
            "context_tags": context_tags,
            "activities": activities,
            "pulse_count": len(ps),
            "note": str(dl.get("note") or ""),
            "has_signal": has_signal,
        }
    return by_day


def build_analytics_bundle(
    *,
    daily_logs: list[dict[str, Any]],
    pulses: list[dict[str, Any]],
    experiments: list[dict[str, Any]],
    checkins: list[dict[str, Any]],
    today_str: str,
    window_days: int = 30,
    user_tags: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    today = date.fromisoformat(today_str[:10])
    since_7 = (today - timedelta(days=6)).isoformat()
    since_14 = (today - timedelta(days=13)).isoformat()
    since_win = (today - timedelta(days=max(6, window_days - 1))).isoformat()

    day_map = _effective_day_map(daily_logs, pulses)

    series: list[dict[str, Any]] = []
    for offset in range(window_days - 1, -1, -1):
        d_str = (today - timedelta(days=offset)).isoformat()
        rec = day_map.get(d_str)
        series.append(
            {
                "date": d_str,
                "focus": rec["focus"] if rec else None,
                "mood": rec["mood"] if rec else None,
                "energy": rec["energy"] if rec else None,
                "med_status": rec["med_status"] if rec else "",
                "pulse_count": rec["pulse_count"] if rec else 0,
            }
        )

    logged_7 = sum(1 for d, r in day_map.items() if d >= since_7 and r["has_signal"])
    logged_14 = sum(1 for d, r in day_map.items() if d >= since_14 and r["has_signal"])
    logged_win = [r for d, r in day_map.items() if d >= since_win and r["has_signal"]]
    pulses_win = [p for p in pulses if str(p["local_date"])[:10] >= since_win]
    pulses_7 = sum(1 for p in pulses if str(p["local_date"])[:10] >= since_7)

    # Med vs. No-Med comparison
    med_days = [r for r in logged_win if r["med_status"] in {"taken", "half"}]
    nomed_days = [r for r in logged_win if r["med_status"] == "none"]
    med_feel_counts = Counter()
    for r in med_days:
        for t in r["med_feel_tags"]:
            med_feel_counts[t] += 1

    med_with_protein = [r for r in med_days if "ate_protein" in r["context_tags"]]
    med_no_protein = [r for r in med_days if "ate_protein" not in r["context_tags"]]
    med_with_caffeine = [r for r in med_days if "caffeine" in r["context_tags"]]
    med_no_caffeine = [r for r in med_days if "caffeine" not in r["context_tags"]]

    # Same-day hours from took_med -> wearing_off/crash
    med_lag_hours: list[float] = []
    pulses_by_day: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for p in pulses_win:
        pulses_by_day[str(p["local_date"])[:10]].append(p)
    for day_ps in pulses_by_day.values():
        took_times = sorted(
            dt for p in day_ps if p.get("med_event") == "took_med" and (dt := _parse_iso(str(p.get("occurred_at") or "")))
        )
        drop_times = sorted(
            dt
            for p in day_ps
            if p.get("med_event") in {"wearing_off", "crash"}
            and (dt := _parse_iso(str(p.get("occurred_at") or "")))
        )
        if took_times and drop_times:
            diff_h = (drop_times[0] - took_times[0]).total_seconds() / 3600.0
            if 0.5 <= diff_h <= 18.0:
                med_lag_hours.append(round(diff_h, 1))

    def _summary_metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "days": len(rows),
            "focus": _avg([r["focus"] for r in rows if r["focus"] is not None]),
            "mood": _avg([r["mood"] for r in rows if r["mood"] is not None]),
            "energy": _avg([r["energy"] for r in rows if r["energy"] is not None]),
        }

    # Per-medication breakdown when specific medications are named
    by_med_days: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in med_days:
        for mname in r.get("med_names") or []:
            by_med_days[mname].append(r)
    by_medication: list[dict[str, Any]] = []
    for mname, mrows in by_med_days.items():
        mfeel = Counter()
        for r in mrows:
            for t in r["med_feel_tags"]:
                mfeel[t] += 1
        by_medication.append(
            {
                "med_name": mname,
                **_summary_metrics(mrows),
                "top_feel_tags": [
                    {"tag": tag, "label": MED_FEEL_LABELS.get(tag, tag.replace("_", " ").capitalize()), "count": cnt}
                    for tag, cnt in mfeel.most_common(4)
                ],
            }
        )
    by_medication.sort(key=lambda x: x["days"], reverse=True)

    med_comparison = {
        "sufficient": len(med_days) >= 2 and len(nomed_days) >= 2,
        "med": _summary_metrics(med_days),
        "no_med": _summary_metrics(nomed_days),
        "by_medication": by_medication,
        "avg_hours_to_drop": _avg(med_lag_hours),
        "top_feel_tags": [
            {"tag": tag, "label": MED_FEEL_LABELS.get(tag, tag), "count": cnt}
            for tag, cnt in med_feel_counts.most_common(6)
        ],
        "med_protein_split": {
            "sufficient": len(med_with_protein) >= 2 and len(med_no_protein) >= 2,
            "with_protein": _summary_metrics(med_with_protein),
            "without_protein": _summary_metrics(med_no_protein),
        },
        "med_caffeine_split": {
            "sufficient": len(med_with_caffeine) >= 2 and len(med_no_caffeine) >= 2,
            "with_caffeine": _summary_metrics(med_with_caffeine),
            "without_caffeine": _summary_metrics(med_no_caffeine),
        },
    }

    # Within-day time-of-day breakdown
    buckets: dict[str, list[dict[str, Any]]] = {"morning": [], "afternoon": [], "evening": []}
    crash_pulses = 0
    for p in pulses_win:
        b = _time_bucket(str(p.get("time_label") or ""), str(p.get("occurred_at") or ""))
        buckets[b].append(p)
        if p.get("med_event") == "crash" or "crash" in (p.get("tags") or []):
            crash_pulses += 1

    time_of_day = {
        name: {
            "count": len(items),
            "focus": _avg([p["focus"] for p in items if p.get("focus") in {1, 2, 3}]),
            "mood": _avg([p["mood"] for p in items if p.get("mood") in {1, 2, 3}]),
            "energy": _avg([p["energy"] for p in items if p.get("energy") in {1, 2, 3}]),
        }
        for name, items in buckets.items()
    }

    # Activity signals (grouped by normalized activity label when logged >=2 times)
    act_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for p in pulses_win:
        act = str(p.get("activity") or "").strip().lower()
        if act:
            act_groups[act].append(p)
    activity_signals: list[dict[str, Any]] = []
    for act, items in act_groups.items():
        if len(items) >= 2:
            activity_signals.append(
                {
                    "activity": act,
                    "count": len(items),
                    "focus": _avg([p["focus"] for p in items if p.get("focus") in {1, 2, 3}]),
                    "mood": _avg([p["mood"] for p in items if p.get("mood") in {1, 2, 3}]),
                    "energy": _avg([p["energy"] for p in items if p.get("energy") in {1, 2, 3}]),
                }
            )
    activity_signals.sort(key=lambda x: x["count"], reverse=True)

    # Context tag correlations across both built-in AND custom user/research tags
    tag_label_map: dict[str, str] = {**CONTEXT_TAG_LABELS, **MED_FEEL_LABELS}
    for ut in user_tags or []:
        tag_label_map[str(ut["slug"])] = str(ut["label"])
    observed_tags = {t for r in logged_win for t in r["context_tags"]}
    for t in observed_tags:
        tag_label_map.setdefault(t, t.replace("_", " ").capitalize())

    context_signals: list[dict[str, Any]] = []
    for tag, label in tag_label_map.items():
        with_t = [r for r in logged_win if tag in r["context_tags"]]
        without_t = [r for r in logged_win if tag not in r["context_tags"]]
        if len(with_t) >= 2 and len(without_t) >= 2:
            f_with = _avg([r["focus"] for r in with_t if r["focus"] is not None])
            f_out = _avg([r["focus"] for r in without_t if r["focus"] is not None])
            m_with = _avg([r["mood"] for r in with_t if r["mood"] is not None])
            m_out = _avg([r["mood"] for r in without_t if r["mood"] is not None])
            f_delta = round(f_with - f_out, 2) if f_with is not None and f_out is not None else None
            m_delta = round(m_with - m_out, 2) if m_with is not None and m_out is not None else None
            best_mag = max(abs(f_delta or 0), abs(m_delta or 0))
            context_signals.append(
                {
                    "tag": tag,
                    "label": label,
                    "days_with": len(with_t),
                    "days_without": len(without_t),
                    "focus_with": f_with,
                    "focus_without": f_out,
                    "focus_delta": f_delta,
                    "mood_with": m_with,
                    "mood_without": m_out,
                    "mood_delta": m_delta,
                    "magnitude": round(best_mag, 2),
                }
            )
    context_signals.sort(key=lambda x: x["magnitude"], reverse=True)

    # Experiment summaries
    checkins_by_exp: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for c in checkins:
        checkins_by_exp[str(c["experiment_id"])].append(c)

    enriched_experiments: list[dict[str, Any]] = []
    rotate_ready: list[dict[str, Any]] = []

    for exp in experiments:
        eid = exp["id"]
        effort_key = normalize_effort(exp.get("lift"))
        c_list = checkins_by_exp.get(eid) or []
        done_dates = {c["local_date"] for c in c_list if c["status"] in {"done", "partial"}}
        skipped_dates = {c["local_date"] for c in c_list if c["status"] == "skipped"}

        start_d = date.fromisoformat(exp["start_date"][:10])
        elapsed_days = max(1, (today - start_d).days + 1)
        target_days = int(exp.get("target_days") or 7)
        cycle_done = sum(1 for d in done_dates if d >= exp["start_date"][:10])
        cycle_logged = sum(1 for d in (done_dates | skipped_dates) if d >= exp["start_date"][:10])

        on_days = [day_map[d] for d in done_dates if d in day_map]
        off_days = [r for d, r in day_map.items() if d not in done_dates and r["has_signal"]]

        impact = {
            "sufficient": len(on_days) >= 2 and len(off_days) >= 2,
            "on_days": len(on_days),
            "off_days": len(off_days),
            "focus_on": _avg([r["focus"] for r in on_days if r["focus"] is not None]),
            "focus_off": _avg([r["focus"] for r in off_days if r["focus"] is not None]),
            "mood_on": _avg([r["mood"] for r in on_days if r["mood"] is not None]),
            "mood_off": _avg([r["mood"] for r in off_days if r["mood"] is not None]),
            "energy_on": _avg([r["energy"] for r in on_days if r["energy"] is not None]),
            "energy_off": _avg([r["energy"] for r in off_days if r["energy"] is not None]),
        }

        today_checkin = next((c for c in c_list if c["local_date"] == today_str[:10]), None)
        ready_for_verdict = (
            exp["status"] == "active"
            and (elapsed_days >= target_days or cycle_logged >= max(4, target_days - 2))
        )
        is_rotate_ready = (
            exp["status"] == "shelved"
            and bool(exp.get("rotate_after_date"))
            and str(exp["rotate_after_date"])[:10] <= today_str[:10]
        )

        item = {
            **exp,
            "effort": effort_key,
            "goal_label": (GOALS.get(exp["goal"]) or {}).get("short", "General"),
            "effort_label": (EFFORTS.get(effort_key) or {}).get("short", "Low"),
            "elapsed_days": elapsed_days,
            "cycle_done": cycle_done,
            "cycle_logged": cycle_logged,
            "total_done": len(done_dates),
            "today_status": today_checkin["status"] if today_checkin else "",
            "ready_for_verdict": ready_for_verdict,
            "rotate_ready": is_rotate_ready,
            "impact": impact,
            "recent_dates": [
                {
                    "date": (today - timedelta(days=o)).isoformat(),
                    "status": next(
                        (
                            c["status"]
                            for c in c_list
                            if c["local_date"] == (today - timedelta(days=o)).isoformat()
                        ),
                        "",
                    ),
                }
                for o in range(6, -1, -1)
            ],
        }
        enriched_experiments.append(item)
        if is_rotate_ready:
            rotate_ready.append(item)

    # Objective Mood Pattern Observation
    mood_14_vals = [
        r["mood"] for d, r in day_map.items() if d >= since_14 and r["mood"] is not None
    ]
    low_mood_14 = sum(1 for m in mood_14_vals if m <= 1.25)
    avg_mood_14 = _avg(mood_14_vals)
    mood_watch_active = len(mood_14_vals) >= 5 and low_mood_14 >= 5 and (avg_mood_14 or 3) <= 1.45
    mood_watch = {
        "active": mood_watch_active,
        "heavy_days_14": low_mood_14,
        "logged_mood_days_14": len(mood_14_vals),
        "avg_mood_14": avg_mood_14,
        "message": (
            f"Mood logged as Low on {low_mood_14} of the last {len(mood_14_vals)} logged days "
            f"(avg {avg_mood_14}/3). Included in the Doctor Summary if you want to review it with a clinician."
            if mood_watch_active
            else ""
        ),
    }

    return {
        "today": today_str[:10],
        "window_days": window_days,
        "coverage": {
            "logged_7": logged_7,
            "logged_14": logged_14,
            "logged_window": len(logged_win),
            "pulses_7": pulses_7,
            "total_pulses_window": len(pulses_win),
            "crash_pulses_window": crash_pulses,
        },
        "averages_window": _summary_metrics(logged_win),
        "series": series,
        "med_comparison": med_comparison,
        "time_of_day": time_of_day,
        "activity_signals": activity_signals,
        "context_signals": context_signals,
        "experiments": enriched_experiments,
        "rotate_ready": rotate_ready,
        "mood_watch": mood_watch,
    }


def build_prescriber_summary_markdown(
    *,
    profile: dict[str, Any],
    analytics: dict[str, Any],
    daily_logs: list[dict[str, Any]],
    pulses: list[dict[str, Any]],
    medications: list[dict[str, Any]] | None = None,
) -> str:
    today = analytics["today"]
    win = analytics["window_days"]
    cov = analytics["coverage"]
    avg = analytics["averages_window"]
    med = analytics["med_comparison"]
    tod = analytics["time_of_day"]
    exps = analytics["experiments"]

    lines: list[str] = [
        f"# Focus, Mood & Medication Summary ({win} Days ending {today})",
        "",
        "> Self-tracked timestamped log (1–3 scales: Focus 1=Low / 2=Okay / 3=High; "
        "Mood 1=Low / 2=Flat / 3=Good; Energy 1=Low / 2=Steady / 3=Wired).",
        "",
    ]

    active_meds = [m for m in (medications or []) if int(m.get("active", 1)) == 1]
    if active_meds:
        med_items: list[str] = []
        for m in active_meds:
            label = f"{m.get('name', '')} {m.get('dose', '')}".strip()
            note_txt = str(m.get("notes") or "").strip()
            if note_txt:
                label = f"{label} ({note_txt})"
            if label:
                med_items.append(label)
        if med_items:
            lines.append(f"**Medications on file:** {', '.join(med_items)}")
            lines.append("")
    elif profile.get("med_name") or profile.get("med_typical_dose"):
        med_desc = f"{profile.get('med_name', '')} {profile.get('med_typical_dose', '')}".strip()
        lines.append(f"**Medication on file:** {med_desc}")
        lines.append("")

    lines.extend(
        [
            "## Overview",
            f"- **Days with entries:** {cov['logged_window']} of last {win} days ({cov['total_pulses_window']} timestamped entries)",
            f"- **Overall averages:** Focus `{avg['focus'] or '—'}/3`, Mood `{avg['mood'] or '—'}/3`, Energy `{avg['energy'] or '—'}/3`",
        ]
    )
    if analytics["mood_watch"]["active"]:
        mw = analytics["mood_watch"]
        lines.append(
            f"- **Mood trend (last 14d):** Rated *Low* on **{mw['heavy_days_14']} of {mw['logged_mood_days_14']}** logged days (avg `{mw['avg_mood_14']}/3`)."
        )
    lines.append("")

    profile_notes = str(profile.get("notes") or "").strip()
    if profile_notes:
        lines.extend(
            [
                "## Background & Context Notes",
                profile_notes,
                "",
            ]
        )

    lines.append("## Medication vs. No-Medication Days")
    if med["med"]["days"] == 0 and med["no_med"]["days"] == 0:
        lines.append("- No medication status logged in this window.")
    else:
        m = med["med"]
        nm = med["no_med"]
        lines.append(
            f"- **Med days ({m['days']}):** Focus `{m['focus'] or '—'}/3`, Mood `{m['mood'] or '—'}/3`, Energy `{m['energy'] or '—'}/3`"
        )
        lines.append(
            f"- **No-med days ({nm['days']}):** Focus `{nm['focus'] or '—'}/3`, Mood `{nm['mood'] or '—'}/3`, Energy `{nm['energy'] or '—'}/3`"
        )
        if med.get("by_medication"):
            for bm in med["by_medication"]:
                tags_s = ", ".join(f"{t['label']} ({t['count']}x)" for t in bm.get("top_feel_tags") or [])
                suffix = f" — feel: {tags_s}" if tags_s else ""
                lines.append(
                    f"- **{bm['med_name']} ({bm['days']}d):** Focus `{bm['focus'] or '—'}/3`, Mood `{bm['mood'] or '—'}/3`, Energy `{bm['energy'] or '—'}/3`{suffix}"
                )
        if med.get("avg_hours_to_drop") is not None:
            lines.append(f"- **Average time from dose to wearing-off/crash entry:** `{med['avg_hours_to_drop']} hrs`")
        if med["top_feel_tags"]:
            tags_str = ", ".join(f"{t['label']} ({t['count']}x)" for t in med["top_feel_tags"])
            lines.append(f"- **Reported med effects:** {tags_str}")
        if med["med_protein_split"]["sufficient"]:
            wp = med["med_protein_split"]["with_protein"]
            np_ = med["med_protein_split"]["without_protein"]
            lines.append(
                f"- **Med + morning protein ({wp['days']}d) vs. without ({np_['days']}d):** "
                f"Mood `{wp['mood'] or '—'}` vs `{np_['mood'] or '—'}`, Focus `{wp['focus'] or '—'}` vs `{np_['focus'] or '—'}`"
            )
        if med["med_caffeine_split"]["sufficient"]:
            wc = med["med_caffeine_split"]["with_caffeine"]
            nc = med["med_caffeine_split"]["without_caffeine"]
            lines.append(
                f"- **Med + caffeine ({wc['days']}d) vs. no caffeine ({nc['days']}d):** "
                f"Mood `{wc['mood'] or '—'}` vs `{nc['mood'] or '—'}`, Energy `{wc['energy'] or '—'}` vs `{nc['energy'] or '—'}`"
            )
    lines.append("")

    if cov["total_pulses_window"] > 0:
        lines.append("## Within-Day Timing")
        for label, key in (("Morning", "morning"), ("Afternoon", "afternoon"), ("Evening", "evening")):
            b = tod[key]
            if b["count"] > 0:
                lines.append(
                    f"- **{label} ({b['count']} entries):** Focus `{b['focus'] or '—'}`, Mood `{b['mood'] or '—'}`, Energy `{b['energy'] or '—'}`"
                )
        if cov["crash_pulses_window"] > 0:
            lines.append(f"- **Crash / rebound entries:** {cov['crash_pulses_window']}")
        lines.append("")

    kept = [e for e in exps if e["status"] in {"playbook", "shelved"}]
    archived = [e for e in exps if e["status"] == "archived"]
    active = [e for e in exps if e["status"] == "active"]
    lines.append("## Behavioral Interventions Tested")
    if kept:
        lines.append("**Kept (Playbook / Shelved for rotation):**")
        for e in kept:
            extra = f" — {e['verdict_note']}" if e.get("verdict_note") else ""
            lines.append(f"- {e['title']} (Effort: {e['effort_label']}, {e['total_done']} days done){extra}")
    if active:
        lines.append("**Currently testing:**")
        for e in active:
            lines.append(f"- {e['title']} (day {e['elapsed_days']}/{e['target_days']}, {e['cycle_done']} done)")
    if archived:
        lines.append("**Archived:**")
        for e in archived[:8]:
            extra = f" — {e['verdict_note']}" if e.get("verdict_note") else ""
            lines.append(f"- {e['title']}{extra}")
    if not (kept or active or archived):
        lines.append("- No interventions tested yet.")
    lines.append("")

    pulse_notes = [
        f"- `{p['local_date']} {p.get('time_label', '')}`"
        + (f" [{p['activity']}]" if p.get("activity") else "")
        + (f": {p['note']}" if p.get("note") else "")
        for p in pulses[:15]
        if str(p.get("note") or "").strip() or str(p.get("activity") or "").strip()
    ]
    legacy_notes = [
        f"- `{d['local_date']}`: {d['note']}"
        for d in daily_logs[:10]
        if str(d.get("note") or "").strip()
    ]
    if pulse_notes or legacy_notes:
        lines.append("## Recent Timestamped Notes")
        lines.extend((pulse_notes + legacy_notes)[:12])
        lines.append("")

    return "\n".join(lines)
