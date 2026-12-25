from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from app.tz import validate_tz

CADENCE_META: dict[str, dict[str, Any]] = {
    "quarterly": {"label": "Quarterly", "days": 90, "rrule": "FREQ=MONTHLY;INTERVAL=3"},
    "semi_annual": {"label": "Semi-Annual", "days": 182, "rrule": "FREQ=MONTHLY;INTERVAL=6"},
    "annual": {"label": "Annual", "days": 365, "rrule": "FREQ=YEARLY;INTERVAL=1"},
}


def compute_review_status(
    policy: dict[str, Any],
    accounts: list[dict[str, Any]],
    *,
    today: date | None = None,
) -> dict[str, Any]:
    cadence_key = str(policy.get("review_cadence") or "quarterly")
    meta = CADENCE_META.get(cadence_key, CADENCE_META["quarterly"])
    last_raw = str(policy.get("last_reviewed_at") or "").strip()

    ref_today = today or date.today()
    last_date: date | None = None
    if last_raw:
        try:
            last_date = date.fromisoformat(last_raw[:10])
        except ValueError:
            last_date = None

    if last_date is None:
        # Suggest next review on the upcoming quarter/period start or 7 days out
        next_due = ref_today
        status = "never_reviewed"
        days_until = 0
        message = f"No review logged yet. Once you finish reviewing your allocation, click 'Mark Reviewed' to start your {meta['label'].lower()} cadence."
    else:
        next_due = last_date + timedelta(days=meta["days"])
        days_until = (next_due - ref_today).days
        if days_until < 0:
            status = "overdue"
            message = f"Portfolio review is {abs(days_until)} day(s) overdue (last reviewed {last_date.isoformat()})."
        elif days_until <= 14:
            status = "due_soon"
            message = f"Next {meta['label'].lower()} review is due in {days_until} day(s) ({next_due.isoformat()})."
        else:
            status = "on_track"
            message = f"On track — last reviewed {last_date.isoformat()}, next {meta['label'].lower()} review due {next_due.isoformat()}."

    stale_accounts = [
        {"id": a["id"], "name": a["name"], "as_of_date": a["as_of_date"], "days_old": a["days_old"]}
        for a in accounts
        if a.get("is_stale")
    ]

    return {
        "cadence": cadence_key,
        "cadence_label": meta["label"],
        "last_reviewed_at": last_date.isoformat() if last_date else "",
        "next_review_due": next_due.isoformat(),
        "days_until_due": days_until,
        "status": status,
        "message": message,
        "stale_accounts": stale_accounts,
    }


def _ics_escape(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\n", "\\n")
    )


def generate_review_ics(
    *,
    policy: dict[str, Any],
    app_origin: str,
    user_email: str = "",
    today: date | None = None,
    tz_name: str = "",
) -> str:
    """Generate a standards-compliant RFC 5545 recurring .ics calendar reminder."""
    cadence_key = str(policy.get("review_cadence") or "quarterly")
    meta = CADENCE_META.get(cadence_key, CADENCE_META["quarterly"])
    ref_today = today or date.today()
    review = compute_review_status(policy, [], today=ref_today)

    # Schedule first occurrence on next_review_due (or next Saturday if overdue/today) at 10:00 local time
    due = date.fromisoformat(review["next_review_due"])
    if due <= ref_today:
        # Pick upcoming Saturday (weekday 5) so it's a relaxed weekend review
        days_to_sat = (5 - ref_today.weekday()) % 7 or 7
        due = ref_today + timedelta(days=days_to_sat)

    dtstart = due.strftime("%Y%m%d") + "T100000"
    dtend = due.strftime("%Y%m%d") + "T104500"
    valid_tz = validate_tz(tz_name)
    dtstart_line = f"DTSTART;TZID={valid_tz}:{dtstart}" if (valid_tz and valid_tz != "UTC") else f"DTSTART:{dtstart}"
    dtend_line = f"DTEND;TZID={valid_tz}:{dtend}" if (valid_tz and valid_tz != "UTC") else f"DTEND:{dtend}"
    dtstamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    uid = f"portfolio-review-{cadence_key}@portfolio-planner"
    app_url = app_origin.rstrip("/")

    description = (
        f"Scheduled {meta['label']} Portfolio & Rebalance Check-In.\\n\\n"
        f"1. Open Portfolio Planner: {app_url}\\n"
        "2. Drop in latest broker CSV/PDF statements (or click Refresh Prices).\\n"
        "3. Check drift bands and generate your tax-aware Rebalance To-Do List.\\n"
        "4. Click 'Mark Reviewed' once done."
    )

    summary_text = _ics_escape(f"Portfolio Rebalance Review ({meta['label']})")
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Portfolio Planner//Review Cadence//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "BEGIN:VEVENT",
        f"UID:{uid}",
        f"DTSTAMP:{dtstamp}",
        dtstart_line,
        dtend_line,
        f"RRULE:{meta['rrule']}",
        f"SUMMARY:{summary_text}",
        f"DESCRIPTION:{description}",
        f"URL:{app_url}",
        "BEGIN:VALARM",
        "TRIGGER:-PT30M",
        "ACTION:DISPLAY",
        "DESCRIPTION:Time for your scheduled portfolio drift & rebalance check-in.",
        "END:VALARM",
        "END:VEVENT",
        "END:VCALENDAR",
    ]
    return "\r\n".join(lines) + "\r\n"
