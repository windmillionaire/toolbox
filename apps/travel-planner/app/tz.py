"""Lightweight, zero-dependency IANA timezone resolution + destination hints for Travel Planner."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import Request

TZ_HEADER = "x-timezone"
TZ_COOKIE = "toolbox_tz"

# Curated fallback lookup for major travel destinations and single-zone countries.
# Used ONLY when a leg has no explicit timezone saved; always validated via ZoneInfo.
_CITY_HINTS: tuple[tuple[str, str], ...] = (
    # US & Canada
    ("san francisco", "America/Los_Angeles"),
    ("los angeles", "America/Los_Angeles"),
    ("san diego", "America/Los_Angeles"),
    ("seattle", "America/Los_Angeles"),
    ("portland", "America/Los_Angeles"),
    ("las vegas", "America/Los_Angeles"),
    ("vancouver", "America/Vancouver"),
    ("napa", "America/Los_Angeles"),
    ("sonoma", "America/Los_Angeles"),
    ("yosemite", "America/Los_Angeles"),
    ("tahoe", "America/Los_Angeles"),
    ("big sur", "America/Los_Angeles"),
    ("carmel", "America/Los_Angeles"),
    ("monterey", "America/Los_Angeles"),
    ("denver", "America/Denver"),
    ("salt lake", "America/Denver"),
    ("aspen", "America/Denver"),
    ("jackson hole", "America/Denver"),
    ("banff", "America/Edmonton"),
    ("phoenix", "America/Phoenix"),
    ("sedona", "America/Phoenix"),
    ("chicago", "America/Chicago"),
    ("austin", "America/Chicago"),
    ("dallas", "America/Chicago"),
    ("houston", "America/Chicago"),
    ("new orleans", "America/Chicago"),
    ("nashville", "America/Chicago"),
    ("new york", "America/New_York"),
    ("nyc", "America/New_York"),
    ("manhattan", "America/New_York"),
    ("brooklyn", "America/New_York"),
    ("boston", "America/New_York"),
    ("washington", "America/New_York"),
    ("philadelphia", "America/New_York"),
    ("miami", "America/New_York"),
    ("atlanta", "America/New_York"),
    ("charleston", "America/New_York"),
    ("savannah", "America/New_York"),
    ("toronto", "America/Toronto"),
    ("montreal", "America/Toronto"),
    ("quebec", "America/Toronto"),
    ("honolulu", "Pacific/Honolulu"),
    ("maui", "Pacific/Honolulu"),
    ("kauai", "Pacific/Honolulu"),
    ("oahu", "Pacific/Honolulu"),
    ("hawaii", "Pacific/Honolulu"),
    ("anchorage", "America/Anchorage"),
    # Europe
    ("london", "Europe/London"),
    ("edinburgh", "Europe/London"),
    ("dublin", "Europe/Dublin"),
    ("lisbon", "Europe/Lisbon"),
    ("porto", "Europe/Lisbon"),
    ("paris", "Europe/Paris"),
    ("lyon", "Europe/Paris"),
    ("nice", "Europe/Paris"),
    ("provence", "Europe/Paris"),
    ("barcelona", "Europe/Madrid"),
    ("madrid", "Europe/Madrid"),
    ("seville", "Europe/Madrid"),
    ("granada", "Europe/Madrid"),
    ("san sebastian", "Europe/Madrid"),
    ("bilbao", "Europe/Madrid"),
    ("valencia", "Europe/Madrid"),
    ("mallorca", "Europe/Madrid"),
    ("rome", "Europe/Rome"),
    ("florence", "Europe/Rome"),
    ("venice", "Europe/Rome"),
    ("milan", "Europe/Rome"),
    ("naples", "Europe/Rome"),
    ("amalfi", "Europe/Rome"),
    ("sicily", "Europe/Rome"),
    ("tuscany", "Europe/Rome"),
    ("amsterdam", "Europe/Amsterdam"),
    ("brussels", "Europe/Brussels"),
    ("zurich", "Europe/Zurich"),
    ("geneva", "Europe/Zurich"),
    ("interlaken", "Europe/Zurich"),
    ("zermatt", "Europe/Zurich"),
    ("berlin", "Europe/Berlin"),
    ("munich", "Europe/Berlin"),
    ("vienna", "Europe/Vienna"),
    ("salzburg", "Europe/Vienna"),
    ("prague", "Europe/Prague"),
    ("budapest", "Europe/Budapest"),
    ("copenhagen", "Europe/Copenhagen"),
    ("stockholm", "Europe/Stockholm"),
    ("oslo", "Europe/Oslo"),
    ("reykjavik", "Atlantic/Reykjavik"),
    ("athens", "Europe/Athens"),
    ("santorini", "Europe/Athens"),
    ("crete", "Europe/Athens"),
    ("istanbul", "Europe/Istanbul"),
    ("dubrovnik", "Europe/Zagreb"),
    ("split", "Europe/Zagreb"),
    # Asia & Oceania
    ("tokyo", "Asia/Tokyo"),
    ("kyoto", "Asia/Tokyo"),
    ("osaka", "Asia/Tokyo"),
    ("hakone", "Asia/Tokyo"),
    ("kanazawa", "Asia/Tokyo"),
    ("hiroshima", "Asia/Tokyo"),
    ("sapporo", "Asia/Tokyo"),
    ("seoul", "Asia/Seoul"),
    ("busan", "Asia/Seoul"),
    ("taipei", "Asia/Taipei"),
    ("hong kong", "Asia/Hong_Kong"),
    ("singapore", "Asia/Singapore"),
    ("bangkok", "Asia/Bangkok"),
    ("chiang mai", "Asia/Bangkok"),
    ("phuket", "Asia/Bangkok"),
    ("hanoi", "Asia/Ho_Chi_Minh"),
    ("ho chi minh", "Asia/Ho_Chi_Minh"),
    ("bali", "Asia/Makassar"),
    ("ubud", "Asia/Makassar"),
    ("sydney", "Australia/Sydney"),
    ("melbourne", "Australia/Melbourne"),
    ("auckland", "Pacific/Auckland"),
    ("queenstown", "Pacific/Auckland"),
    # Latin America & Caribbean
    ("mexico city", "America/Mexico_City"),
    ("oaxaca", "America/Mexico_City"),
    ("cdmx", "America/Mexico_City"),
    ("cancun", "America/Cancun"),
    ("tulum", "America/Cancun"),
    ("cabo", "America/Mazatlan"),
    ("san jose del cabo", "America/Mazatlan"),
    ("puerto vallarta", "America/Bahia_Banderas"),
    ("lima", "America/Lima"),
    ("cusco", "America/Lima"),
    ("buenos aires", "America/Argentina/Buenos_Aires"),
    ("santiago", "America/Santiago"),
    ("bogota", "America/Bogota"),
    ("medellin", "America/Bogota"),
    ("cartagena", "America/Bogota"),
    ("san jose", "America/Costa_Rica"),
    # Africa & Middle East
    ("dubai", "Asia/Dubai"),
    ("abu dhabi", "Asia/Dubai"),
    ("marrakech", "Africa/Casablanca"),
    ("cape town", "Africa/Johannesburg"),
    ("cairo", "Africa/Cairo"),
)

_COUNTRY_HINTS: dict[str, str] = {
    "japan": "Asia/Tokyo",
    "south korea": "Asia/Seoul",
    "korea": "Asia/Seoul",
    "taiwan": "Asia/Taipei",
    "singapore": "Asia/Singapore",
    "thailand": "Asia/Bangkok",
    "vietnam": "Asia/Ho_Chi_Minh",
    "united kingdom": "Europe/London",
    "uk": "Europe/London",
    "england": "Europe/London",
    "scotland": "Europe/London",
    "ireland": "Europe/Dublin",
    "france": "Europe/Paris",
    "spain": "Europe/Madrid",
    "italy": "Europe/Rome",
    "portugal": "Europe/Lisbon",
    "germany": "Europe/Berlin",
    "switzerland": "Europe/Zurich",
    "austria": "Europe/Vienna",
    "netherlands": "Europe/Amsterdam",
    "belgium": "Europe/Brussels",
    "czech republic": "Europe/Prague",
    "czechia": "Europe/Prague",
    "hungary": "Europe/Budapest",
    "greece": "Europe/Athens",
    "croatia": "Europe/Zagreb",
    "denmark": "Europe/Copenhagen",
    "sweden": "Europe/Stockholm",
    "norway": "Europe/Oslo",
    "iceland": "Atlantic/Reykjavik",
    "turkey": "Europe/Istanbul",
    "new zealand": "Pacific/Auckland",
    "peru": "America/Lima",
    "colombia": "America/Bogota",
    "costa rica": "America/Costa_Rica",
    "argentina": "America/Argentina/Buenos_Aires",
    "morocco": "Africa/Casablanca",
    "south africa": "Africa/Johannesburg",
    "egypt": "Africa/Cairo",
    "uae": "Asia/Dubai",
    "united arab emirates": "Asia/Dubai",
}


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
    """Resolve effective IANA timezone for a request."""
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
    tz = ZoneInfo(validate_tz(tz_name) or "UTC")
    return datetime.now(tz)


def today_in_tz(tz_name: str | None) -> date:
    return now_in_tz(tz_name).date()


def today_iso_in_tz(tz_name: str | None) -> str:
    return today_in_tz(tz_name).isoformat()


def infer_destination_tz(name: str = "", region: str = "", country: str = "") -> str:
    """Best-effort stdlib IANA timezone inference for a destination leg, or '' if ambiguous/unknown."""
    haystack = " ".join(p.strip().lower() for p in (name, region, country) if p and p.strip())
    if not haystack:
        return ""
    for needle, tz_name in _CITY_HINTS:
        if needle in haystack:
            return validate_tz(tz_name) or ""
    c_key = (country or "").strip().lower()
    if c_key in _COUNTRY_HINTS:
        return validate_tz(_COUNTRY_HINTS[c_key]) or ""
    return ""


def local_day_bounds_utc(day: date, tz_name: str | None) -> tuple[datetime, datetime]:
    tz = ZoneInfo(validate_tz(tz_name) or "UTC")
    start_local = datetime(day.year, day.month, day.day, 0, 0, 0, tzinfo=tz)
    next_day = day + timedelta(days=1)
    end_local = datetime(next_day.year, next_day.month, next_day.day, 0, 0, 0, tzinfo=tz)
    return start_local.astimezone(UTC), end_local.astimezone(UTC)
