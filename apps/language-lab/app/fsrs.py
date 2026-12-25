"""Pure-Python FSRS-4.5 spaced repetition scheduler for Language Lab.

Grades:
  1 = Again (forgot / mispronounced badly)
  2 = Hard  (recalled with difficulty)
  3 = Good  (recalled comfortably)
  4 = Easy  (instant effortless recall)
"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from typing import Any

# FSRS-4.5 default 17 weights
DEFAULT_WEIGHTS: tuple[float, ...] = (
    0.4872,
    1.4003,
    3.7145,
    13.8206,
    5.1618,
    1.2298,
    0.8975,
    0.031,
    1.6474,
    0.1367,
    1.0461,
    2.1072,
    0.0793,
    0.3246,
    1.587,
    0.2272,
    2.8755,
)

DECAY = -0.5
FACTOR = 19.0 / 81.0
REQUEST_RETENTION = 0.90
MAX_INTERVAL_DAYS = 365.0

GRADE_LABELS: dict[int, str] = {
    1: "Again",
    2: "Hard",
    3: "Good",
    4: "Easy",
}


def utc_now_dt() -> datetime:
    return datetime.now(UTC)


def parse_iso_utc(raw: str | None) -> datetime | None:
    text = (raw or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def to_iso_utc(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _clamp_difficulty(d: float) -> float:
    return max(1.0, min(10.0, d))


def _init_stability(grade: int, w: tuple[float, ...] = DEFAULT_WEIGHTS) -> float:
    return max(0.1, w[grade - 1])


def _init_difficulty(grade: int, w: tuple[float, ...] = DEFAULT_WEIGHTS) -> float:
    return _clamp_difficulty(w[4] - (grade - 3) * w[5])


def _retrievability(elapsed_days: float, stability: float) -> float:
    if stability <= 0:
        return 0.0
    if elapsed_days <= 0:
        return 1.0
    return (1.0 + FACTOR * elapsed_days / stability) ** DECAY


def _next_interval_days(stability: float, retention: float = REQUEST_RETENTION) -> float:
    interval = (stability / FACTOR) * (retention ** (1.0 / DECAY) - 1.0)
    return max(1.0, min(MAX_INTERVAL_DAYS, round(interval, 2)))


def _next_difficulty(d: float, grade: int, w: tuple[float, ...] = DEFAULT_WEIGHTS) -> float:
    next_d = d - w[6] * (grade - 3)
    # Mean reversion toward initial Good difficulty
    mean_d = _init_difficulty(3, w)
    return _clamp_difficulty(w[7] * mean_d + (1.0 - w[7]) * next_d)


def _next_recall_stability(
    d: float,
    s: float,
    r: float,
    grade: int,
    w: tuple[float, ...] = DEFAULT_WEIGHTS,
) -> float:
    hard_penalty = w[15] if grade == 2 else 1.0
    easy_bonus = w[16] if grade == 4 else 1.0
    inc = (
        math.exp(w[8])
        * (11.0 - d)
        * (s ** (-w[9]))
        * (math.exp((1.0 - r) * w[10]) - 1.0)
        * hard_penalty
        * easy_bonus
    )
    return max(0.1, s * (1.0 + inc))


def _next_forget_stability(
    d: float,
    s: float,
    r: float,
    w: tuple[float, ...] = DEFAULT_WEIGHTS,
) -> float:
    new_s = w[11] * (d ** (-w[12])) * (((s + 1.0) ** w[13]) - 1.0) * math.exp((1.0 - r) * w[14])
    return max(0.1, min(s, new_s))


def format_interval(days: float) -> str:
    if days < 1.0 / 24.0:
        mins = max(1, round(days * 24.0 * 60.0))
        return f"{mins}m"
    if days < 1.0:
        hrs = max(1, round(days * 24.0))
        return f"{hrs}h"
    if days < 14.0:
        d = max(1, round(days))
        return f"{d}d"
    if days < 60.0:
        wks = round(days / 7.0, 1)
        return f"{int(wks)}w" if wks == int(wks) else f"{wks}w"
    mos = round(days / 30.0, 1)
    return f"{int(mos)}mo" if mos == int(mos) else f"{mos}mo"


def schedule_review(
    card_state: dict[str, Any] | None,
    grade: int,
    *,
    now: datetime | None = None,
    retention: float = REQUEST_RETENTION,
) -> dict[str, Any]:
    """Compute the next FSRS-4.5 state and due timestamp for a review grade (1..4)."""
    if grade not in {1, 2, 3, 4}:
        raise ValueError("Grade must be 1 (Again), 2 (Hard), 3 (Good), or 4 (Easy).")

    ts = (now or utc_now_dt()).astimezone(UTC)
    cur = card_state or {}
    state = str(cur.get("state") or "new").strip().lower()
    stability = float(cur.get("stability") or 0.0)
    difficulty = float(cur.get("difficulty") or 0.0)
    reps = int(cur.get("reps") or 0)
    lapses = int(cur.get("lapses") or 0)
    last_reviewed = parse_iso_utc(cur.get("last_reviewed_at"))

    if state == "new" or reps == 0 or stability <= 0.0:
        new_s = _init_stability(grade)
        new_d = _init_difficulty(grade)
        if grade == 1:
            new_state = "learning"
            interval_days = 10.0 / (24.0 * 60.0)  # 10 min
            lapses += 1
        elif grade == 2:
            new_state = "learning"
            interval_days = 0.5  # 12 hours
        elif grade == 3:
            new_state = "review"
            interval_days = max(1.0, round(_next_interval_days(new_s, retention)))
        else:
            new_state = "review"
            interval_days = max(3.0, round(_next_interval_days(new_s, retention)))
        reps += 1
    else:
        elapsed_days = 0.0
        if last_reviewed is not None:
            elapsed_days = max(0.0, (ts - last_reviewed).total_seconds() / 86400.0)
        r = _retrievability(elapsed_days, stability)
        new_d = _next_difficulty(difficulty or _init_difficulty(3), grade)

        if grade == 1:
            new_s = _next_forget_stability(new_d, stability, r)
            new_state = "relearning"
            interval_days = 10.0 / (24.0 * 60.0)  # 10 min retry
            lapses += 1
            reps += 1
        else:
            new_s = _next_recall_stability(new_d, stability, r, grade)
            new_state = "review"
            raw_days = _next_interval_days(new_s, retention)
            if grade == 2:
                interval_days = max(1.0, round(raw_days * 0.8))
            elif grade == 4:
                interval_days = max(2.0, round(raw_days * 1.3))
            else:
                interval_days = max(1.0, round(raw_days))
            reps += 1

    due_dt = ts + timedelta(days=interval_days)
    return {
        "state": new_state,
        "stability": round(new_s, 4),
        "difficulty": round(new_d, 4),
        "reps": reps,
        "lapses": lapses,
        "interval_days": round(interval_days, 4),
        "interval_label": format_interval(interval_days),
        "last_reviewed_at": to_iso_utc(ts),
        "due_at": to_iso_utc(due_dt),
    }


def preview_intervals(
    card_state: dict[str, Any] | None,
    *,
    now: datetime | None = None,
) -> dict[str, str]:
    """Return next-interval label previews keyed by grade string ('1'..'4')."""
    ts = now or utc_now_dt()
    return {
        str(g): schedule_review(card_state, g, now=ts)["interval_label"]
        for g in (1, 2, 3, 4)
    }
