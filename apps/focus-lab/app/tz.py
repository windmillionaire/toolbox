"""Lightweight, zero-dependency IANA timezone resolution for Personal Toolbox apps."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import Request

TZ_HEADER = "x-timezone"
TZ_COOKIE = "toolbox_tz"


def validate_tz(raw: str | None) -> str | None:
    """Return a validated IANA timezone name, or None if empty/invalid."""
    s = (raw or "").strip()
    if not s or len(s) > 64 or s.startswith("/") or ".." in s:
        return None
    try:
        ZoneInfo(s)
        return s
    except (ZoneInfoNotFoundError, KeyError, ValueError):
        return None


def resolve_request_tz(
    request: Request | None = None,
    *,
    explicit_tz: str | None = None,
    pinned_tz: str | None = None,
    fallback_tz: str | None = None,
    default_tz: str = "UTC",
) -> str:
    """Resolve effective IANA timezone for a request.

    Priority:
    1. explicit_tz (per-request query/body override)
    2. pinned_tz (explicit non-empty user setting override)
    3. request X-Timezone header (live browser/phone timezone)
    4. request toolbox_tz cookie (covers direct link downloads & .ics files)
    5. fallback_tz -> default_tz ('UTC')
    """
    candidates = (
        explicit_tz,
        pinned_tz,
        request.headers.get(TZ_HEADER) if request is not None else None,
        request.cookies.get(TZ_COOKIE) if request is not None else None,
        fallback_tz,
        default_tz,
    )
    for cand in candidates:
        valid = validate_tz(cand)
        if valid:
            return valid
    return "UTC"


def now_in_tz(tz_name: str | None) -> datetime:
    """Return current timezone-aware datetime in tz_name (default UTC)."""
    tz = ZoneInfo(validate_tz(tz_name) or "UTC")
    return datetime.now(tz)


def today_in_tz(tz_name: str | None) -> date:
    """Return current calendar date in tz_name (default UTC)."""
    return now_in_tz(tz_name).date()


def today_iso_in_tz(tz_name: str | None) -> str:
    """Return current YYYY-MM-DD date string in tz_name (default UTC)."""
    return today_in_tz(tz_name).isoformat()


def local_day_bounds_utc(day: date, tz_name: str | None) -> tuple[datetime, datetime]:
    """Return DST-safe [start_utc, next_day_start_utc) bounds for a local calendar day."""
    tz = ZoneInfo(validate_tz(tz_name) or "UTC")
    start_local = datetime(day.year, day.month, day.day, 0, 0, 0, tzinfo=tz)
    next_day = day + timedelta(days=1)
    end_local = datetime(next_day.year, next_day.month, next_day.day, 0, 0, 0, tzinfo=tz)
    return start_local.astimezone(UTC), end_local.astimezone(UTC)


def utc_iso_to_local_date(iso_ts: str, tz_name: str | None) -> str:
    """Project an ISO-8601 UTC timestamp string into YYYY-MM-DD in tz_name."""
    raw = (iso_ts or "").strip()
    if not raw:
        return ""
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return raw[:10]
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    tz = ZoneInfo(validate_tz(tz_name) or "UTC")
    return dt.astimezone(tz).date().isoformat()
