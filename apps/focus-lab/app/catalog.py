from __future__ import annotations

from typing import Any

GOALS: dict[str, dict[str, str]] = {
    "start": {"label": "Task initiation", "short": "Starting"},
    "focus": {"label": "Sustained focus", "short": "Focus"},
    "mood": {"label": "Mood & steadiness", "short": "Mood"},
    "meds": {"label": "Medication feel", "short": "Med Effects"},
    "sleep": {"label": "Sleep & mornings", "short": "Sleep"},
}

EFFORTS: dict[str, dict[str, str]] = {
    "low": {"label": "Effort: Low", "short": "Low"},
    "medium": {"label": "Effort: Medium", "short": "Medium"},
    "high": {"label": "Effort: High", "short": "High"},
}

LEGACY_EFFORT_MAP = {
    "micro": "low",
    "light": "medium",
    "medium": "medium",
    "low": "low",
    "high": "high",
}


def normalize_effort(raw: str | None) -> str:
    val = str(raw or "low").strip().lower()
    return LEGACY_EFFORT_MAP.get(val, "low")


EXPERIMENT_CATALOG: list[dict[str, Any]] = [
    # ── Effort: Low (1–2 min / minimal setup) ────────────────────────────────
    {
        "key": "morning_daylight_2m",
        "title": "2 minutes of outdoor daylight",
        "rule_text": "Step outside or sit by an open window for 2 minutes within an hour of waking.",
        "why_it_helps": "Anchors circadian timing and alertness with minimal overhead.",
        "goal": "mood",
        "effort": "low",
        "tags": ["morning", "mood", "sleep"],
        "target_days": 7,
    },
    {
        "key": "protein_first",
        "title": "Morning protein",
        "rule_text": "Have any source of protein before noon (shake, eggs, peanut butter toast, yogurt, leftovers).",
        "why_it_helps": "Stabilizes blood sugar and frequently smooths stimulant onset and late-day dips.",
        "goal": "meds",
        "effort": "low",
        "tags": ["nutrition", "meds", "focus"],
        "target_days": 7,
    },
    {
        "key": "no_caffeine_with_meds",
        "title": "No caffeine on med days",
        "rule_text": "Skip coffee and energy drinks on days you take medication (decaf or water instead).",
        "why_it_helps": "Combining caffeine with stimulants commonly increases jitteriness, anxiety, or emotional flatness.",
        "goal": "meds",
        "effort": "low",
        "tags": ["meds", "caffeine"],
        "target_days": 7,
    },
    {
        "key": "afternoon_water_snack",
        "title": "2pm water and snack",
        "rule_text": "Drink a glass of water and eat a small snack mid-afternoon regardless of appetite.",
        "why_it_helps": "Tests whether late-afternoon fog or irritability is driven by appetite suppression and dehydration.",
        "goal": "meds",
        "effort": "low",
        "tags": ["meds", "energy", "mood"],
        "target_days": 7,
    },
    {
        "key": "brown_noise_start",
        "title": "Brown noise during work blocks",
        "rule_text": "Play steady brown noise on headphones or speakers when sitting down to work.",
        "why_it_helps": "Provides consistent low-frequency background sound without lyrics competing for working memory.",
        "goal": "focus",
        "effort": "low",
        "tags": ["audio", "focus"],
        "target_days": 7,
    },
    {
        "key": "game_ost_focus",
        "title": "Instrumental game soundtrack for focus",
        "rule_text": "Use an instrumental video-game OST or ambient track (no vocals) during focus work.",
        "why_it_helps": "Game soundtracks are designed to sustain steady engagement without pulling attention off-task.",
        "goal": "focus",
        "effort": "low",
        "tags": ["audio", "focus"],
        "target_days": 7,
    },
    {
        "key": "two_minute_start",
        "title": "2-minute start rule",
        "rule_text": "Open the task and work on it for 2 minutes only; stop afterward if momentum does not catch.",
        "why_it_helps": "Reduces initial activation friction without requiring commitment to a full session.",
        "goal": "start",
        "effort": "low",
        "tags": ["initiation", "friction"],
        "target_days": 7,
    },
    {
        "key": "phone_other_room_20m",
        "title": "Phone in another room for 20 min",
        "rule_text": "Place your phone out of reach (across the room or another room) for one 20-minute block per day.",
        "why_it_helps": "Removes automatic reach-and-check loops more reliably than willpower.",
        "goal": "focus",
        "effort": "low",
        "tags": ["environment", "phone"],
        "target_days": 7,
    },
    {
        "key": "parking_lot_note",
        "title": "Scratchpad next to keyboard",
        "rule_text": "Keep a scrap of paper beside your screen to write down tangential thoughts instead of opening a new tab.",
        "why_it_helps": "Offloads intrusive ideas from working memory so they do not derail the current task.",
        "goal": "focus",
        "effort": "low",
        "tags": ["working_memory", "focus"],
        "target_days": 7,
    },
    {
        "key": "grayscale_evening",
        "title": "Grayscale phone after 10pm",
        "rule_text": "Switch phone display to grayscale late at night.",
        "why_it_helps": "Lowers visual salience of feeds and often makes it easier to stop scrolling before bed.",
        "goal": "sleep",
        "effort": "low",
        "tags": ["sleep", "phone"],
        "target_days": 7,
    },
    {
        "key": "cold_water_reset",
        "title": "Cold water reset",
        "rule_text": "When stuck or flat, splash cold water on your face or drink ice water for 30 seconds.",
        "why_it_helps": "Provides a quick autonomic/sensory reset when mental inertia stalls.",
        "goal": "mood",
        "effort": "low",
        "tags": ["reset", "mood", "start"],
        "target_days": 7,
    },
    {
        "key": "one_priority_card",
        "title": "Single daily target",
        "rule_text": "Write down one concrete thing that would make the day worthwhile and focus on it before secondary tasks.",
        "why_it_helps": "Reduces prioritization paralysis when a long task list feels undifferentiated.",
        "goal": "start",
        "effort": "low",
        "tags": ["overwhelm", "initiation"],
        "target_days": 7,
    },
    # ── Effort: Medium (5–15 min / light routine change) ─────────────────────
    {
        "key": "walk_outside_5m",
        "title": "5–10 minute walk outside",
        "rule_text": "Walk outside for 5–10 minutes (music or podcast fine), no workout gear required.",
        "why_it_helps": "Combines daylight and light movement at a fraction of the activation cost of a full workout.",
        "goal": "mood",
        "effort": "medium",
        "tags": ["movement", "mood", "outdoors"],
        "target_days": 7,
    },
    {
        "key": "body_double_block",
        "title": "One co-working / body-double block",
        "rule_text": "Work on one task in a shared environment — library, cafe, another person in the room, or a quiet study stream.",
        "why_it_helps": "Ambient social presence often stabilizes attention and makes task initiation easier.",
        "goal": "start",
        "effort": "medium",
        "tags": ["initiation", "focus", "social"],
        "target_days": 7,
    },
    {
        "key": "reverse_pomodoro",
        "title": "10-minute launch timer",
        "rule_text": "Start a visible 10-minute countdown to break inertia; keep going past the chime if in flow.",
        "why_it_helps": "Addresses task initiation without interrupting hyperfocus the way rigid Pomodoro intervals do.",
        "goal": "start",
        "effort": "medium",
        "tags": ["time_blindness", "initiation"],
        "target_days": 7,
    },
    {
        "key": "transition_buffer_5m",
        "title": "5-minute non-screen buffer between tasks",
        "rule_text": "Take 5 minutes away from feeds (stretch, water, 1 track, lie down) before switching to a demanding task.",
        "why_it_helps": "Reduces cognitive friction when switching gears between obligations.",
        "goal": "mood",
        "effort": "medium",
        "tags": ["transitions", "mood"],
        "target_days": 7,
    },
    {
        "key": "change_of_scenery",
        "title": "Switch physical spot for avoided task",
        "rule_text": "Move to a different table, room, library, or cafe for the task you have been putting off.",
        "why_it_helps": "Changing physical context breaks conditioned avoidance cues tied to a usual desk or bed.",
        "goal": "start",
        "effort": "medium",
        "tags": ["environment", "novelty"],
        "target_days": 7,
    },
    {
        "key": "night_launchpad",
        "title": "2-minute night-before setup",
        "rule_text": "Leave tomorrow's first essentials (water, notebook, laptop, meds) visible before going to bed.",
        "why_it_helps": "Removes morning decision overhead when executive function is lowest.",
        "goal": "sleep",
        "effort": "medium",
        "tags": ["morning", "friction"],
        "target_days": 7,
    },
    {
        "key": "non_phone_break",
        "title": "Non-phone break list",
        "rule_text": "Use a short list of quick resets (stretch, water, snack, step outside, 1 song) instead of opening feeds on breaks.",
        "why_it_helps": "Prevents short breaks from turning into prolonged scrolling and post-scroll fog.",
        "goal": "focus",
        "effort": "medium",
        "tags": ["breaks", "phone", "mood"],
        "target_days": 7,
    },
    {
        "key": "med_with_food",
        "title": "Take meds after food",
        "rule_text": "On medication days, eat first rather than taking them on an empty stomach.",
        "why_it_helps": "Tests whether food moderates sharp onset, physical discomfort, or afternoon comedown.",
        "goal": "meds",
        "effort": "medium",
        "tags": ["meds", "nutrition"],
        "target_days": 7,
    },
    {
        "key": "med_cutoff_time",
        "title": "Latest cutoff time for meds",
        "rule_text": "Set a latest cutoff (e.g. 10:30am or 11am) and skip taking medication past that time to protect sleep.",
        "why_it_helps": "Late stimulant dosing can degrade sleep architecture and worsen focus the next day.",
        "goal": "meds",
        "effort": "medium",
        "tags": ["meds", "sleep"],
        "target_days": 7,
    },
    {
        "key": "physical_fidget_gum",
        "title": "Gum or fidget during reading/lectures",
        "rule_text": "Chew gum or use a quiet fidget while listening or reading dense material.",
        "why_it_helps": "Provides steady low-level motor input so attention stays anchored to primary material.",
        "goal": "focus",
        "effort": "medium",
        "tags": ["sensory", "focus"],
        "target_days": 7,
    },
    {
        "key": "caffeine_after_90m",
        "title": "Delay caffeine 60–90 min after waking",
        "rule_text": "Have water first and wait an hour after waking before caffeine.",
        "why_it_helps": "Tests whether delayed caffeine reduces afternoon energy drops.",
        "goal": "sleep",
        "effort": "medium",
        "tags": ["caffeine", "energy"],
        "target_days": 7,
    },
    {
        "key": "bedtime_alarm",
        "title": "Wind-down alarm",
        "rule_text": "Set an alarm 30 minutes before target bedtime as an external time cue.",
        "why_it_helps": "Counters time blindness late at night when hours slip unnoticed.",
        "goal": "sleep",
        "effort": "medium",
        "tags": ["sleep", "time_blindness"],
        "target_days": 7,
    },
    # ── Effort: High (20+ min / bigger schedule shift) ───────────────────────
    {
        "key": "move_15m_before_focus",
        "title": "15–20 min brisk exercise before focus",
        "rule_text": "Do 15–20 minutes of elevated-heart-rate movement (brisk walk, run, bike, weights) before a key focus block.",
        "why_it_helps": "Aerobic exertion produces a measurable 1–3 hour bump in catecholamines and mood.",
        "goal": "focus",
        "effort": "high",
        "tags": ["movement", "focus", "mood"],
        "target_days": 7,
    },
    {
        "key": "consistent_wake_window",
        "title": "Fixed wake window (±30 min)",
        "rule_text": "Wake within the same 30-minute window daily regardless of bedtime drift.",
        "why_it_helps": "Consistent wake time stabilizes circadian phase and mood more reliably than forcing bedtime.",
        "goal": "sleep",
        "effort": "high",
        "tags": ["sleep", "mood"],
        "target_days": 7,
    },
    {
        "key": "phone_charges_away",
        "title": "Charge phone across the room overnight",
        "rule_text": "Plug phone in out of arm's reach of bed at night.",
        "why_it_helps": "Cuts both late-night scrolling and morning bed inertia.",
        "goal": "sleep",
        "effort": "high",
        "tags": ["sleep", "phone", "morning"],
        "target_days": 7,
    },
    {
        "key": "no_screens_first_20m",
        "title": "No feeds for first 20 min awake",
        "rule_text": "Skip social and short-form video feeds for the first 20 minutes after waking (music/texts fine).",
        "why_it_helps": "Tests whether avoiding immediate high-stimulation feeds improves baseline morning focus.",
        "goal": "focus",
        "effort": "high",
        "tags": ["morning", "phone", "dopamine"],
        "target_days": 7,
    },
    {
        "key": "weekly_reset_10m",
        "title": "10-minute Sunday desk & deadline reset",
        "rule_text": "Clear your main desk surface and list the 2–3 real deadlines for the upcoming week.",
        "why_it_helps": "Reduces visual clutter and ambient deadline uncertainty.",
        "goal": "start",
        "effort": "high",
        "tags": ["planning", "overwhelm"],
        "target_days": 7,
    },
    {
        "key": "social_check_in",
        "title": "One planned friend hangout or call",
        "rule_text": "Schedule one low-pressure coffee, walk, or voice call with a friend during the week.",
        "why_it_helps": "Tests the effect of regular social contact on baseline mood and energy.",
        "goal": "mood",
        "effort": "high",
        "tags": ["social", "mood"],
        "target_days": 7,
    },
]

CATALOG_BY_KEY: dict[str, dict[str, Any]] = {item["key"]: item for item in EXPERIMENT_CATALOG}


def match_catalog_signals(analytics: dict[str, Any] | None) -> dict[str, tuple[int, str]]:
    """
    Deterministically scores built-in experiment keys against live analytics signals
    and attaches a concise 1-line empirical match_reason string.
    """
    if not isinstance(analytics, dict):
        return {}

    matches: dict[str, tuple[int, str]] = {}

    def _record(key: str, score: int, reason: str) -> None:
        if key not in CATALOG_BY_KEY or not reason:
            return
        prev = matches.get(key)
        if prev is None or score > prev[0]:
            matches[key] = (score, reason)

    win = int(analytics.get("window_days") or 30)
    cov = analytics.get("coverage") or {}
    mc = analytics.get("med_comparison") or {}
    cfp = analytics.get("crash_fingerprint") or {}
    tod = analytics.get("time_of_day") or {}
    mw = analytics.get("mood_watch") or {}
    sigs = analytics.get("context_signals") or []
    sig_by_tag = {str(s.get("tag") or ""): s for s in sigs if isinstance(s, dict)}

    # 1. Crash / wear-off frequency & crash-window fingerprint
    crash_pulses = int(cov.get("crash_pulses_window") or 0)
    drop_pulses = max(crash_pulses, int(cfp.get("drop_pulses") or 0))
    if drop_pulses >= 2:
        clock_w = str(cfp.get("typical_clock_window") or "")
        win_hint = f" ({clock_w})" if clock_w else ""
        label_word = "crashes" if crash_pulses >= 2 else "wear-off/crash entries"
        cnt_show = crash_pulses if crash_pulses >= 2 else drop_pulses
        _record("afternoon_water_snack", 95, f"Matched: {cnt_show} {label_word} in {win}d{win_hint}")
        _record("protein_first", 90, f"Matched: {cnt_show} {label_word} in {win}d")
        _record("med_with_food", 82, f"Matched: {cnt_show} {label_word} in {win}d")

    # 2. Med + Caffeine split (worse mood/focus or wired energy with caffeine)
    caff_split = mc.get("med_caffeine_split") or {}
    if caff_split.get("sufficient"):
        wc = caff_split.get("with_caffeine") or {}
        nc = caff_split.get("without_caffeine") or {}
        mood_worse = (
            wc.get("mood") is not None
            and nc.get("mood") is not None
            and (wc["mood"] - nc["mood"]) <= -0.15
        )
        focus_worse = (
            wc.get("focus") is not None
            and nc.get("focus") is not None
            and (wc["focus"] - nc["focus"]) <= -0.15
        )
        wired_spike = (
            wc.get("energy") is not None
            and nc.get("energy") is not None
            and wc["energy"] >= 2.5
            and (wc["energy"] - nc["energy"]) >= 0.3
        )
        if mood_worse or focus_worse or wired_spike:
            _record(
                "no_caffeine_with_meds",
                98,
                f"Matched: med + caffeine days ({wc.get('days', 0)}d) dip vs no-caffeine",
            )
            _record(
                "caffeine_after_90m",
                80,
                f"Matched: caffeine shifts your med days ({wc.get('days', 0)}d)",
            )

    # 3. Med + Protein split (positive signal -> lock in morning protein)
    prot_split = mc.get("med_protein_split") or {}
    if prot_split.get("sufficient"):
        wp = prot_split.get("with_protein") or {}
        np_ = prot_split.get("without_protein") or {}
        mood_better = (
            wp.get("mood") is not None
            and np_.get("mood") is not None
            and (wp["mood"] - np_["mood"]) >= 0.15
        )
        focus_better = (
            wp.get("focus") is not None
            and np_.get("focus") is not None
            and (wp["focus"] - np_["focus"]) >= 0.15
        )
        if mood_better or focus_better:
            _record(
                "protein_first",
                94,
                f"Matched: med + protein days ({wp.get('days', 0)}d) score higher",
            )

    # 4. Context tag signals
    def _is_negative_sig(s: dict[str, Any]) -> bool:
        return (s.get("focus_delta") or 0) <= -0.15 or (s.get("mood_delta") or 0) <= -0.15

    if "phone_spiral" in sig_by_tag:
        s = sig_by_tag["phone_spiral"]
        if _is_negative_sig(s) or int(s.get("days_with") or 0) >= 3:
            dw = int(s.get("days_with") or 0)
            _record("phone_other_room_20m", 93, f"Matched: Screen spiral dips focus/mood ({dw}d)")
            _record("non_phone_break", 84, f"Matched: Screen spiral logged on {dw}d")
            _record("no_screens_first_20m", 76, f"Matched: Screen spiral logged on {dw}d")

    if "bad_sleep" in sig_by_tag:
        s = sig_by_tag["bad_sleep"]
        if _is_negative_sig(s) or int(s.get("days_with") or 0) >= 3:
            dw = int(s.get("days_with") or 0)
            _record("grayscale_evening", 88, f"Matched: Rough sleep logged on {dw}d")
            _record("bedtime_alarm", 85, f"Matched: Rough sleep logged on {dw}d")
            _record("consistent_wake_window", 78, f"Matched: Rough sleep logged on {dw}d")
            _record("med_cutoff_time", 74, f"Matched: Rough sleep logged on {dw}d")

    skipped_meal_sig = sig_by_tag.get("skipped_meal")
    skipped_in_crash = any(t.get("tag") == "skipped_meal" for t in (cfp.get("top_tags") or []))
    if skipped_in_crash or (skipped_meal_sig and (_is_negative_sig(skipped_meal_sig) or int(skipped_meal_sig.get("days_with") or 0) >= 2)):
        dw = int((skipped_meal_sig or {}).get("days_with") or cfp.get("crash_days") or 2)
        _record("afternoon_water_snack", 93, f"Matched: Skipped meal paired with dips ({dw}d)")
        _record("protein_first", 88, f"Matched: Skipped meal logged on {dw}d")

    if "stuck" in sig_by_tag:
        s = sig_by_tag["stuck"]
        if _is_negative_sig(s) or int(s.get("days_with") or 0) >= 2:
            dw = int(s.get("days_with") or 0)
            _record("two_minute_start", 91, f"Matched: 'Stuck' logged on {dw}d")
            _record("reverse_pomodoro", 83, f"Matched: 'Stuck' logged on {dw}d")
            _record("body_double_block", 79, f"Matched: 'Stuck' logged on {dw}d")

    # 5. Reported med feel tags (anxious / wired / flat)
    feel_counts = {str(t.get("tag") or ""): int(t.get("count") or 0) for t in (mc.get("top_feel_tags") or [])}
    if feel_counts.get("anxious", 0) >= 2 or feel_counts.get("wired", 0) >= 2:
        tag_lbl = "Anxious" if feel_counts.get("anxious", 0) >= feel_counts.get("wired", 0) else "Wired"
        cnt = max(feel_counts.get("anxious", 0), feel_counts.get("wired", 0))
        _record("no_caffeine_with_meds", 89, f"Matched: {tag_lbl} reported {cnt}× on med days")
        _record("walk_outside_5m", 81, f"Matched: {tag_lbl} reported {cnt}× on med days")
    if feel_counts.get("flat", 0) >= 2:
        cnt = feel_counts["flat"]
        _record("walk_outside_5m", 84, f"Matched: Flat feel reported {cnt}× on med days")
        _record("cold_water_reset", 78, f"Matched: Flat feel reported {cnt}× on med days")

    # 6. Mood watch & afternoon slump
    if mw.get("active"):
        heavy = int(mw.get("heavy_days_14") or 0)
        logged14 = int(mw.get("logged_mood_days_14") or 0)
        _record("morning_daylight_2m", 87, f"Matched: Low mood on {heavy} of {logged14} recent days")
        _record("walk_outside_5m", 85, f"Matched: Low mood stretch ({heavy}d in 14d)")

    morn = tod.get("morning") or {}
    aft = tod.get("afternoon") or {}
    if int(morn.get("count") or 0) >= 2 and int(aft.get("count") or 0) >= 2:
        f_dip = (
            morn.get("focus") is not None
            and aft.get("focus") is not None
            and (morn["focus"] - aft["focus"]) >= 0.4
        )
        e_dip = (
            morn.get("energy") is not None
            and aft.get("energy") is not None
            and (morn["energy"] - aft["energy"]) >= 0.4
        )
        if f_dip or e_dip:
            _record("afternoon_water_snack", 86, "Matched: Afternoon focus/energy dips vs morning")
            _record("transition_buffer_5m", 77, "Matched: Afternoon slump vs morning")

    return matches


def deal_experiments(
    *,
    existing_catalog_keys: set[str],
    goal: str = "all",
    effort: str = "low_medium",
    exclude_keys: set[str] | None = None,
    count: int = 3,
    custom_ideas: list[dict[str, Any]] | None = None,
    analytics: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Returns up to `count` (default 3) untried experiments filtered by goal and effort tier,
    merging user-added and Advisor-added ideas ahead of built-ins and prioritizing
    pattern-matched catalog ideas from live analytics signals.
    """
    excluded = set(exclude_keys or set())
    allowed_efforts = {
        "low_medium": {"low", "medium"},
        "gentle": {"low", "medium"},
        "low": {"low"},
        "micro": {"low"},
        "medium": {"medium"},
        "light": {"medium"},
        "high": {"high"},
        "all": {"low", "medium", "high"},
    }.get(effort, {"low", "medium"})

    signal_matches = match_catalog_signals(analytics)

    combined: list[dict[str, Any]] = []
    for idea in custom_ideas or []:
        combined.append(
            {
                "key": idea["key"],
                "id": idea.get("id", ""),
                "title": idea["title"],
                "rule_text": idea["rule_text"],
                "why_it_helps": idea.get("why_it_helps", ""),
                "goal": idea.get("goal", "custom"),
                "effort": normalize_effort(idea.get("effort")),
                "tags": [],
                "target_days": int(idea.get("target_days") or 7),
                "source": idea.get("source", "user"),
                "is_custom": True,
                "match_reason": "",
                "_match_score": 0,
            }
        )
    for item in EXPERIMENT_CATALOG:
        m_score, m_reason = signal_matches.get(item["key"], (0, ""))
        combined.append(
            {
                **item,
                "source": "builtin",
                "is_custom": False,
                "match_reason": m_reason,
                "_match_score": m_score,
            }
        )

    eligible: list[dict[str, Any]] = []
    for item in combined:
        if item["key"] in existing_catalog_keys:
            continue
        if item["effort"] not in allowed_efforts:
            continue
        if goal != "all" and item["goal"] != goal:
            continue
        eligible.append(item)

    fresh = [item for item in eligible if item["key"] not in excluded]
    wrapped = False
    pool = fresh
    if not pool and eligible:
        pool = eligible
        wrapped = True

    effort_rank = {"low": 0, "medium": 1, "high": 2}
    ordered = sorted(
        pool,
        key=lambda x: (
            0 if x.get("is_custom") else 1,
            -int(x.get("_match_score") or 0),
            effort_rank.get(x["effort"], 9),
            x["key"],
        ),
    )

    dealt: list[dict[str, Any]] = []
    seen_goals: set[str] = set()
    prioritized = [item for item in ordered if item.get("is_custom") or int(item.get("_match_score") or 0) > 0]
    remainder = [item for item in ordered if item not in prioritized]

    if goal == "all":
        for group in (prioritized, remainder):
            for item in group:
                if len(dealt) >= count:
                    break
                if item["goal"] not in seen_goals:
                    dealt.append(item)
                    seen_goals.add(item["goal"])
            for item in group:
                if len(dealt) >= count:
                    break
                if item not in dealt:
                    dealt.append(item)
    else:
        for item in ordered:
            if len(dealt) >= count:
                break
            dealt.append(item)

    clean_dealt = [{k: v for k, v in item.items() if k != "_match_score"} for item in dealt]

    return {
        "items": clean_dealt,
        "total_eligible": len(eligible),
        "remaining_fresh": max(0, len(fresh) - len(clean_dealt)),
        "wrapped": wrapped,
    }
