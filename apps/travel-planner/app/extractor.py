from __future__ import annotations

import base64
import json
import logging
import re
from datetime import date
from typing import Any

import requests

from app.config import Settings

logger = logging.getLogger("travel_planner.extractor")

HELIUM_MODEL = "gemini-helium"
GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
MAX_EXTRACT_BYTES = 12 * 1024 * 1024

SUPPORTED_EXTRACT_MIMES: frozenset[str] = frozenset({
    "image/png",
    "image/jpeg",
    "image/webp",
    "image/gif",
    "application/pdf",
})

VALID_TIME_SLOTS: frozenset[str] = frozenset({"morning", "afternoon", "evening", "dinner", "anytime"})
VALID_CATEGORIES: frozenset[str] = frozenset({
    "sight",
    "food",
    "coffee",
    "experience",
    "day_trip",
    "nightlife",
    "shopping",
    "transit",
})
VALID_SCHEDULE_STATUSES: frozenset[str] = frozenset({"idea", "to_book", "booked"})
VALID_DECISION_STATUSES: frozenset[str] = frozenset({"decided", "to_book", "booked"})

_TIME_24_RE = re.compile(r"^(\d{1,2}):(\d{2})(?::\d{2})?$")
_TIME_12_RE = re.compile(r"^(\d{1,2})(?::(\d{2}))?\s*([ap]\.?m\.?)$", re.IGNORECASE)
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

SCHEDULE_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "title": {"type": "STRING", "description": "Concise event, venue, restaurant, show, or museum title."},
        "day_date": {"type": "STRING", "description": "Event date in YYYY-MM-DD format, or empty string if unknown."},
        "start_time": {"type": "STRING", "description": "Start time in 24-hour HH:MM format, or empty string if unknown."},
        "end_time": {"type": "STRING", "description": "End time in 24-hour HH:MM format, or empty string if not shown."},
        "time_slot": {
            "type": "STRING",
            "enum": ["morning", "afternoon", "evening", "dinner", "anytime"],
        },
        "category": {
            "type": "STRING",
            "enum": ["sight", "food", "coffee", "experience", "day_trip", "nightlife", "shopping", "transit"],
        },
        "booking_status": {
            "type": "STRING",
            "enum": ["idea", "to_book", "booked"],
        },
        "location_name": {"type": "STRING", "description": "Venue, theater, museum, restaurant, or neighborhood name."},
        "address": {"type": "STRING", "description": "Full street address if visible, else empty string."},
        "confirmation_code": {
            "type": "STRING",
            "description": "Order, reservation, ticket, or confirmation code only (no label prefix).",
        },
        "estimated_cost": {
            "type": "NUMBER",
            "nullable": True,
            "description": "Total paid or quoted numeric amount, or null if not shown.",
        },
        "currency": {"type": "STRING", "description": "3-letter ISO currency code such as USD, EUR, GBP, JPY."},
        "booking_url": {"type": "STRING", "description": "Full http(s) URL if explicitly shown, else empty string."},
        "notes": {
            "type": "STRING",
            "description": "Concise booking specifics shown in the screenshot (seats, row, party size, ticket type, check-in or cancellation rules).",
        },
    },
    "required": ["title", "day_date", "start_time", "time_slot", "category", "booking_status"],
}

DECISION_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "title": {"type": "STRING", "description": "Concise flight/transit route or hotel/stay title."},
        "summary": {
            "type": "STRING",
            "description": "Concise summary of key details (times, stops, seats, room type, check-in/out dates).",
        },
        "leg_name": {"type": "STRING", "description": "Matching trip stop/city name if applicable, else empty string."},
        "booking_status": {
            "type": "STRING",
            "enum": ["decided", "to_book", "booked"],
        },
        "confirmation_code": {
            "type": "STRING",
            "description": "Confirmation / record locator / reservation code only (no label prefix).",
        },
        "estimated_cost": {
            "type": "NUMBER",
            "nullable": True,
            "description": "Total paid or quoted numeric amount, or null if not shown.",
        },
        "currency": {"type": "STRING", "description": "3-letter ISO currency code such as USD, EUR, GBP, JPY."},
        "booking_url": {"type": "STRING", "description": "Full http(s) URL if explicitly shown, else empty string."},
        "date": {"type": "STRING", "description": "Primary departure or check-in date in YYYY-MM-DD format, or empty string."},
        "address": {"type": "STRING", "description": "Property or terminal address if visible, else empty string."},
    },
    "required": ["title", "summary", "booking_status"],
}

DECISION_PREFILL_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "title": {
            "type": "STRING",
            "description": "Concise canonical trip decision title (hotel name, flight route, or destination/route).",
        },
        "summary": {
            "type": "STRING",
            "description": "Concise practical summary synthesizing already-decided details (neighborhood, nights/dates, cancellation or room notes, carrier/times/stops, or route pacing).",
        },
        "leg_id": {
            "type": "STRING",
            "description": "Exact matching leg id from the trip's stops list if this decision belongs to a specific stop/city; empty string only if genuinely trip-wide.",
        },
        "leg_name": {
            "type": "STRING",
            "description": "Matching trip stop/city name if applicable, else empty string.",
        },
        "booking_status": {
            "type": "STRING",
            "enum": ["decided", "to_book", "booked"],
        },
        "confirmation_code": {
            "type": "STRING",
            "description": "Confirmation / record locator / reservation code ONLY if explicitly stated in the option, comments, or chat; else empty string.",
        },
        "estimated_cost": {
            "type": "NUMBER",
            "nullable": True,
            "description": "Total estimated or paid numeric amount (for stays, total stay estimate across the matched stop's nights if known), or null if unknown.",
        },
        "currency": {
            "type": "STRING",
            "description": "3-letter ISO currency code such as USD, EUR, GBP, JPY.",
        },
        "booking_url": {
            "type": "STRING",
            "description": "Full http(s) URL explicitly present in the option or chat, else empty string.",
        },
        "attachment_filename": {
            "type": "STRING",
            "description": "Exact filename from the trip's uploads list ONLY if clearly tied to this decision's confirmation, else empty string.",
        },
        "trip_start_date": {
            "type": "STRING",
            "description": "Trip start date in YYYY-MM-DD format if already decided in trip notes/chat/legs (for destinations stage), else empty string.",
        },
        "date": {
            "type": "STRING",
            "description": "Primary departure or check-in date in YYYY-MM-DD format if known, else empty string.",
        },
        "address": {
            "type": "STRING",
            "description": "Property or terminal street address if known, else empty string.",
        },
    },
    "required": ["title", "summary", "leg_id", "booking_status"],
}

OPTION_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "title": {
            "type": "STRING",
            "description": "Concise option name: hotel/stay name, restaurant/sight name, flight route label, destination name, or checklist item.",
        },
        "subtitle": {
            "type": "STRING",
            "description": "Concise subtitle matching the board: neighborhood/area, country/region, carrier/airline, pacing, or checklist due timing.",
        },
        "estimated_cost": {
            "type": "NUMBER",
            "nullable": True,
            "description": "Nightly rate, ticket price, estimated cost, or budget amount as a plain number, or null if not shown.",
        },
        "currency": {"type": "STRING", "description": "3-letter ISO currency code such as USD, EUR, GBP, JPY."},
        "booking_url": {"type": "STRING", "description": "Full http(s) URL if explicitly shown, else empty string."},
        "location": {"type": "STRING", "description": "Neighborhood, city, or street address if visible, else empty string."},
        "notes": {
            "type": "STRING",
            "description": "Concise practical highlights or summary visible in the image or snippet (rating, room/flight details, cancellation, key highlights).",
        },
    },
    "required": ["title", "subtitle", "notes"],
}


class ExtractionError(RuntimeError):
    """Raised when screenshot/PDF booking extraction fails."""


def _normalize_date_iso(raw: Any) -> str:
    s = str(raw or "").strip()[:10]
    if not _ISO_DATE_RE.match(s):
        return ""
    try:
        date.fromisoformat(s)
    except ValueError:
        return ""
    return s


def _normalize_time_24h(raw: Any) -> str:
    s = str(raw or "").strip()
    if not s:
        return ""
    m24 = _TIME_24_RE.match(s)
    if m24:
        hh = int(m24.group(1))
        mm = int(m24.group(2))
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            return f"{hh:02d}:{mm:02d}"
        return ""
    m12 = _TIME_12_RE.match(s)
    if m12:
        hh = int(m12.group(1))
        mm = int(m12.group(2) or "0")
        meridiem = m12.group(3).lower().replace(".", "")
        if 1 <= hh <= 12 and 0 <= mm <= 59:
            if meridiem == "pm" and hh != 12:
                hh += 12
            elif meridiem == "am" and hh == 12:
                hh = 0
            return f"{hh:02d}:{mm:02d}"
    return ""


def _infer_time_slot(start_time: str, category: str) -> str:
    if not start_time:
        return "anytime"
    try:
        hour = int(start_time.split(":")[0])
    except (ValueError, IndexError):
        return "anytime"
    if hour < 12:
        return "morning"
    if hour < 17:
        return "afternoon"
    if category == "food":
        return "dinner"
    return "evening"


def _clean_cost(raw: Any) -> float | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, str):
        cleaned = re.sub(r"[^0-9.\-]", "", raw)
        if not cleaned:
            return None
        raw = cleaned
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    if val < 0:
        return None
    return round(val, 2)


def _clean_currency(raw: Any) -> str:
    s = re.sub(r"[^A-Za-z]", "", str(raw or "").strip()).upper()[:8]
    return s if len(s) == 3 else "USD"


def _clean_url(raw: Any) -> str:
    s = str(raw or "").strip()
    return s[:400] if s.startswith(("https://", "http://")) else ""


def normalize_extracted_schedule(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ExtractionError("Model returned an invalid response structure.")

    title = str(raw.get("title") or "").strip()[:140]
    day_date = _normalize_date_iso(raw.get("day_date"))
    start_time = _normalize_time_24h(raw.get("start_time"))
    end_time = _normalize_time_24h(raw.get("end_time"))

    cat = str(raw.get("category") or "sight").strip().lower()
    if cat not in VALID_CATEGORIES:
        cat = "sight"

    slot = str(raw.get("time_slot") or "anytime").strip().lower()
    if slot not in VALID_TIME_SLOTS:
        slot = "anytime"
    if slot == "anytime" and start_time:
        slot = _infer_time_slot(start_time, cat)

    conf = str(raw.get("confirmation_code") or "").strip()[:80]
    status = str(raw.get("booking_status") or "").strip().lower()
    if status not in VALID_SCHEDULE_STATUSES:
        status = "booked" if conf else "idea"

    return {
        "title": title,
        "day_date": day_date,
        "start_time": start_time,
        "end_time": end_time,
        "time_slot": slot,
        "category": cat,
        "booking_status": status,
        "location_name": str(raw.get("location_name") or "").strip()[:120],
        "address": str(raw.get("address") or "").strip()[:220],
        "confirmation_code": conf,
        "estimated_cost": _clean_cost(raw.get("estimated_cost")),
        "currency": _clean_currency(raw.get("currency")),
        "booking_url": _clean_url(raw.get("booking_url")),
        "notes": str(raw.get("notes") or "").strip()[:360],
    }


def normalize_extracted_decision(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ExtractionError("Model returned an invalid response structure.")

    conf = str(raw.get("confirmation_code") or "").strip()[:80]
    status = str(raw.get("booking_status") or "").strip().lower()
    if status not in VALID_DECISION_STATUSES:
        status = "booked" if conf else "decided"

    return {
        "title": str(raw.get("title") or "").strip()[:160],
        "summary": str(raw.get("summary") or "").strip()[:300],
        "leg_name": str(raw.get("leg_name") or "").strip()[:100],
        "booking_status": status,
        "confirmation_code": conf,
        "estimated_cost": _clean_cost(raw.get("estimated_cost")),
        "currency": _clean_currency(raw.get("currency")),
        "booking_url": _clean_url(raw.get("booking_url")),
        "date": _normalize_date_iso(raw.get("date")),
        "address": str(raw.get("address") or "").strip()[:220],
    }


def normalize_prefilled_decision(
    raw: Any,
    *,
    legs: list[dict[str, Any]] | None = None,
    valid_uploads: set[str] | frozenset[str] | None = None,
) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ExtractionError("Model returned an invalid response structure.")

    base = normalize_extracted_decision(raw)
    leg_list = [leg for leg in (legs or []) if isinstance(leg, dict) and leg.get("id")]
    leg_by_id = {str(leg["id"]): leg for leg in leg_list}

    resolved_leg_id = str(raw.get("leg_id") or "").strip()
    resolved_leg_name = base["leg_name"]
    if resolved_leg_id in leg_by_id:
        resolved_leg_name = str(leg_by_id[resolved_leg_id].get("name") or resolved_leg_name)[:100]
    else:
        resolved_leg_id = ""
        if resolved_leg_name:
            target_l = resolved_leg_name.lower()
            exact = next(
                (leg for leg in leg_list if str(leg.get("name") or "").strip().lower() == target_l),
                None,
            )
            matched = exact or next(
                (
                    leg
                    for leg in leg_list
                    if (ln := str(leg.get("name") or "").strip().lower())
                    and (ln in target_l or target_l in ln)
                ),
                None,
            )
            if matched:
                resolved_leg_id = str(matched["id"])
                resolved_leg_name = str(matched.get("name") or resolved_leg_name)[:100]

    raw_attach = str(raw.get("attachment_filename") or "").strip()
    if valid_uploads is not None:
        attachment_filename = raw_attach if raw_attach in valid_uploads else ""
    else:
        attachment_filename = ""

    return {
        **base,
        "leg_id": resolved_leg_id,
        "leg_name": resolved_leg_name,
        "attachment_filename": attachment_filename,
        "trip_start_date": _normalize_date_iso(raw.get("trip_start_date")),
    }


def _build_decision_prefill_prompt(
    *,
    stage: str,
    option: dict[str, Any] | None = None,
    artifact: dict[str, Any] | None = None,
    trip_context: dict[str, Any] | None = None,
    title_hint: str = "",
    summary_hint: str = "",
) -> str:
    ctx = trip_context or {}
    sections: list[str] = []

    trip_meta: list[str] = [f"- Target decision stage: {stage}"]
    if ctx.get("trip_title"):
        trip_meta.append(f"- Trip: {ctx['trip_title']}")
    if ctx.get("home_origin"):
        trip_meta.append(f"- Home / departure origin: {ctx['home_origin']}")
    if ctx.get("budget_notes"):
        trip_meta.append(f"- Budget / style notes: {ctx['budget_notes']}")
    if ctx.get("description"):
        trip_meta.append(f"- Trip overview / constraints: {str(ctx['description'])[:500]}")
    if title_hint.strip():
        trip_meta.append(f"- Existing form title hint: {title_hint.strip()[:160]}")
    if summary_hint.strip():
        trip_meta.append(f"- Existing form summary hint: {summary_hint.strip()[:300]}")
    sections.append("Trip metadata:\n" + "\n".join(trip_meta))

    legs = ctx.get("legs") or []
    if legs:
        leg_lines: list[str] = []
        for leg in legs[:15]:
            bits = [f"id={leg.get('id', '')}", f"name={leg.get('name', 'Stop')}"]
            if leg.get("country"):
                bits.append(f"country={leg['country']}")
            if leg.get("start_date") and leg.get("end_date"):
                bits.append(f"dates={leg['start_date']} to {leg['end_date']}")
            elif leg.get("start_date"):
                bits.append(f"start_date={leg['start_date']}")
            if leg.get("nights"):
                bits.append(f"nights={leg['nights']}")
            if leg.get("notes"):
                bits.append(f"notes={str(leg['notes'])[:120]}")
            leg_lines.append("- " + " | ".join(bits))
        sections.append("Trip stops / legs:\n" + "\n".join(leg_lines))
    else:
        sections.append("Trip stops / legs:\n- (None configured yet)")

    decisions = ctx.get("decisions") or []
    if decisions:
        dec_lines: list[str] = []
        for d in decisions[:15]:
            bits = [
                f"[{d.get('stage', '')}]",
                str(d.get("title") or ""),
                f"status={d.get('booking_status', 'decided')}",
            ]
            if d.get("leg_id"):
                bits.append(f"leg_id={d['leg_id']}")
            if d.get("summary"):
                bits.append(f"summary={str(d['summary'])[:120]}")
            if d.get("confirmation_code"):
                bits.append(f"conf={d['confirmation_code']}")
            dec_lines.append("- " + " · ".join(bits))
        sections.append("Existing locked trip decisions:\n" + "\n".join(dec_lines))

    if artifact:
        art_lines = [
            f"- Board title: {artifact.get('title', '')}",
            f"- Template: {artifact.get('template_type', '')}",
            f"- Board leg_id: {artifact.get('leg_id') or '(none)'}",
        ]
        if artifact.get("summary"):
            art_lines.append(f"- Board summary: {str(artifact['summary'])[:240]}")
        opt_id = str((option or {}).get("id") or "")
        comments = artifact.get("comments") or []
        rel_comments = [
            c for c in comments if (c.get("option_id") or "") in {"", opt_id}
        ][-8:]
        if rel_comments:
            art_lines.append("- Relevant board/option comments:")
            for cm in rel_comments:
                who = cm.get("user_name") or cm.get("user_email") or "Traveler"
                art_lines.append(f"  - {who}: {str(cm.get('body') or '')[:220]}")
        sections.append("Source board context:\n" + "\n".join(art_lines))

    if option:
        opt_json = json.dumps(option, ensure_ascii=False)[:3500]
        sections.append(f"Selected board option JSON:\n{opt_json}")

    uploads = ctx.get("uploads") or []
    if uploads:
        up_lines = [
            f"- {u.get('filename', '')} (original: {u.get('original_name', '')})"
            for u in uploads[:15]
            if u.get("filename")
        ]
        if up_lines:
            sections.append("Uploaded trip files:\n" + "\n".join(up_lines))

    turns = ctx.get("recent_turns") or []
    if turns:
        turn_lines: list[str] = []
        for t in turns[-10:]:
            who = t.get("user_name") or t.get("user_email") or "Traveler"
            prompt_txt = " ".join(str(t.get("user_prompt") or "").split())[:260]
            resp_txt = " ".join(str(t.get("response_md") or "").split())[:380]
            turn_lines.append(f"- {who}: {prompt_txt}")
            if resp_txt:
                turn_lines.append(f"  Assistant: {resp_txt}")
        sections.append("Recent shared trip chat:\n" + "\n".join(turn_lines))

    body = "\n\n".join(sections)
    return f"""Pre-fill the Save Trip Decision form using ONLY already-decided facts from the trip context below (selected board option, board comments, trip stops/dates, existing decisions, and recent trip chat).

{body}

Rules:
- Ground every field strictly in the provided context. NEVER fabricate confirmation codes, URLs, prices, addresses, or dates. Leave unknown fields as empty string or null.
- `title`: concise canonical decision title (e.g., hotel name, flight/transit route, or destination/route name).
- `summary`: write a genuinely useful 1-line decision summary (<= 220 chars) combining key already-decided facts rather than repeating a bare neighborhood name — e.g. for stays include neighborhood, matched stop dates/nights if available, nightly rate or cancellation/key standout; for flights include carrier, route, times, stops, duration; for destinations include stops & nights/dates.
- `leg_id` & `leg_name`: match the exact `id` from `Trip stops / legs` whenever this decision belongs to a specific stop/city (for example, a hotel in Barcelona MUST use Barcelona's `id`, NOT empty string!). Use empty string ONLY when `stage` is `destinations` or the decision genuinely spans multiple stops / the whole trip (such as an international round-trip flight).
- `booking_status`: set `"booked"` ONLY if chat, comments, or option explicitly state it is already booked or give a confirmation code; `"to_book"` if travelers explicitly noted they still need to book it; `"decided"` otherwise.
- `estimated_cost` & `currency`: for stays, prefer `total_estimate` if given, otherwise compute `nightly_rate * leg.nights` when a single nightly rate and the matched stop's night count are known (or use an explicit total paid/quoted amount from chat); for flights, use total ticket/fare cost if stated.
- `booking_url`: carry over the real booking/check URL from the option or chat if present.
- `attachment_filename`: ONLY choose an exact filename from `Uploaded trip files` if chat or filename clearly ties that upload to this decision's confirmation.
- `trip_start_date`: for `destinations` stage, fill `YYYY-MM-DD` if a trip start date was already agreed in chat, trip notes, or existing legs; otherwise empty string.
- Return strictly valid JSON matching the schema."""


def normalize_extracted_option(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ExtractionError("Model returned an invalid response structure.")

    subtitle = str(raw.get("subtitle") or "").strip()[:140]
    location = str(raw.get("location") or "").strip()[:140]
    if not subtitle and location:
        subtitle = location

    return {
        "title": str(raw.get("title") or "").strip()[:140],
        "subtitle": subtitle,
        "estimated_cost": _clean_cost(raw.get("estimated_cost")),
        "currency": _clean_currency(raw.get("currency")),
        "booking_url": _clean_url(raw.get("booking_url")),
        "location": location,
        "notes": str(raw.get("notes") or "").strip()[:360],
    }


def _build_extraction_prompt(target: str, trip_context: dict[str, Any] | None = None) -> str:
    ctx = trip_context or {}
    ctx_lines: list[str] = []
    if ctx.get("trip_title"):
        ctx_lines.append(f"- Trip: {ctx['trip_title']}")
    legs = ctx.get("legs") or []
    if legs:
        leg_strs = []
        for leg in legs[:10]:
            span = ""
            if leg.get("start_date") and leg.get("end_date"):
                span = f" ({leg['start_date']} to {leg['end_date']})"
            elif leg.get("start_date"):
                span = f" (from {leg['start_date']})"
            leg_strs.append(f"{leg.get('name', 'Stop')}{span}")
        ctx_lines.append(f"- Trip stops & dates: {'; '.join(leg_strs)}")
    days = ctx.get("days") or []
    dated_days = [d for d in days if d.get("day_date")]
    if dated_days:
        day_strs = [f"Day {d.get('day_index')}: {d['day_date']}" for d in dated_days[:21]]
        ctx_lines.append(f"- Calendar days: {', '.join(day_strs)}")
    if ctx.get("stage"):
        ctx_lines.append(f"- Form stage: {ctx['stage']}")
    if ctx.get("template_type"):
        ctx_lines.append(f"- Board template: {ctx['template_type']}")
    if ctx.get("existing_title"):
        ctx_lines.append(f"- Existing item title in form: {ctx['existing_title']}")

    context_block = "\n".join(ctx_lines) if ctx_lines else "- (No trip dates configured yet)"

    if target == "option":
        return f"""Extract travel option details from the attached screenshot, PDF, or text snippet to fill a stage comparison board option (hotel/stay, restaurant/activity, flight/transit, destination, route, or prep checklist item).

Trip context:
{context_block}

Rules:
- Extract only facts visible in the image/document/snippet; leave unknown fields as empty string or null. Never fabricate prices, URLs, or locations.
- Put the concise place, hotel, flight route, destination, or item name in `title`.
- Put the neighborhood/area, country, airline/carrier, pacing, or checklist due timing in `subtitle` (and specific neighborhood/address in `location` if shown).
- Put a single plain numeric cost (nightly rate for stays, ticket price for flights, estimated cost per person/activity) in `estimated_cost` and 3-letter code in `currency`.
- Put concise highlights, standout details, cancellation/timing info, or address specifics visible in the source into `notes`.
- Return strictly valid JSON matching the schema."""

    if target == "decision":
        return f"""Extract travel booking or itinerary details from the attached screenshot or PDF to fill a trip decision form (flight, transit, hotel/stay, or destination).

Trip context:
{context_block}

Rules:
- Extract only facts visible in the image/document; leave unknown fields as empty string or null. Never fabricate confirmation codes, prices, or dates.
- If the document shows a month and day without a year, infer the year from the trip's calendar dates above.
- Set `booking_status` to `"booked"` when the image shows a confirmed ticket, receipt, reservation, or confirmation number; `"to_book"` if it's an unbooked quote/cart; `"decided"` otherwise.
- Put only the code itself in `confirmation_code` (no "Conf #" or "Locator:" label).
- Put concise key specifics (flight times, seats, room type, check-in/out times, cancellation policy) in `summary`.
- Return strictly valid JSON matching the schema."""

    return f"""Extract event, reservation, ticket, restaurant, museum, or activity booking details from the attached screenshot or PDF to fill a trip schedule item form.

Trip context:
{context_block}

Rules:
- Extract only facts visible in the image/document; leave unknown fields as empty string or null. Never fabricate confirmation codes, addresses, prices, or times.
- Format `day_date` strictly as `YYYY-MM-DD`. If the image omits the year (e.g., "Wed, Jan 6"), infer the year from the trip's calendar dates above.
- Format `start_time` and `end_time` in 24-hour `HH:MM` (e.g., `19:30`, `10:30`). Leave `end_time` empty if no end time is shown.
- Choose `time_slot` matching the time/event (`morning`, `afternoon`, `evening`, `dinner`, or `anytime`).
- Set `booking_status` to `"booked"` when the image shows a confirmed reservation, order, ticket, receipt, or confirmation number; `"to_book"` for an unbooked checkout/quote; `"idea"` otherwise.
- Put only the code/number itself in `confirmation_code` (no "Order #" or "Confirmation:" prefix).
- Put total paid/quoted amount as a plain number in `estimated_cost` and 3-letter code in `currency`.
- Put concise practical booking specifics from the screenshot into `notes` (such as seat/row numbers, auditorium, party size, ticket tier, timed-entry instructions, or cancellation window). Do not invent generic travel tips.
- Return strictly valid JSON matching the schema."""


class GeminiBookingExtractor:
    """Direct multimodal Gemini Helium extractor for booking screenshots & confirmation PDFs."""

    def __init__(
        self,
        settings: Settings,
        *,
        model: str = HELIUM_MODEL,
        timeout_seconds: float = 35.0,
    ) -> None:
        self.settings = settings
        self.model = model
        self.timeout_seconds = timeout_seconds

    def _call_helium_json(
        self,
        *,
        parts: list[dict[str, Any]],
        schema: dict[str, Any],
        empty_error_msg: str,
        parse_error_msg: str,
    ) -> tuple[Any, dict[str, int]]:
        api_key = self.settings.gemini_api_key.strip()
        if not api_key:
            raise ExtractionError("GEMINI_API_KEY is not configured on the server.")

        payload = {
            "contents": [
                {
                    "role": "user",
                    "parts": parts,
                }
            ],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseSchema": schema,
                "temperature": 0.1,
                "thinkingConfig": {"thinkingLevel": "LOW"},
            },
        }

        url = f"{GEMINI_API_BASE}/{self.model}:generateContent"
        try:
            resp = requests.post(
                url,
                headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                json=payload,
                timeout=self.timeout_seconds,
            )
        except requests.RequestException as exc:
            logger.warning("Gemini Helium extraction request failed: %s", exc)
            raise ExtractionError("Could not reach Gemini Helium right now. Please try again.") from exc

        if not resp.ok:
            detail = ""
            try:
                err_obj = resp.json().get("error") or {}
                detail = str(err_obj.get("message") or "").strip()
            except ValueError:
                detail = resp.text.strip()[:200]
            logger.warning("Gemini Helium returned %s: %s", resp.status_code, detail)
            raise ExtractionError(detail or f"Gemini Helium extraction failed (HTTP {resp.status_code}).")

        try:
            body = resp.json()
            candidates = body.get("candidates") or []
            resp_parts = ((candidates[0].get("content") or {}).get("parts") or []) if candidates else []
            text_part = ""
            for part in resp_parts:
                if not isinstance(part, dict) or part.get("thought"):
                    continue
                if isinstance(part.get("text"), str) and part["text"].strip():
                    text_part = part["text"].strip()
                    break
            if not text_part:
                raise ExtractionError(empty_error_msg)
            parsed = json.loads(text_part)
        except ExtractionError:
            raise
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            logger.warning("Failed to parse Gemini Helium JSON: %s", exc)
            raise ExtractionError(parse_error_msg) from exc

        raw_usage = body.get("usageMetadata") or {}
        usage = {
            "input_tokens": int(raw_usage.get("promptTokenCount") or 0),
            "output_tokens": int(raw_usage.get("candidatesTokenCount") or 0),
            "thinking_tokens": int(raw_usage.get("thoughtsTokenCount") or 0),
        }
        return parsed, usage

    def extract(
        self,
        *,
        raw_bytes: bytes = b"",
        mime_type: str = "",
        snippet_text: str = "",
        target: str = "schedule",
        trip_context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        clean_snippet = str(snippet_text or "").strip()[:8000]
        if raw_bytes:
            if mime_type not in SUPPORTED_EXTRACT_MIMES:
                raise ExtractionError(
                    f"Unsupported file type '{mime_type}' for screenshot extraction. Use PNG, JPEG, WebP, GIF, HEIC, or PDF."
                )
            if len(raw_bytes) > MAX_EXTRACT_BYTES:
                raise ExtractionError("File is too large for instant extraction (12 MiB max).")
        elif not clean_snippet:
            raise ExtractionError("Paste a screenshot, PDF, or text snippet first.")

        clean_target = target if target in {"decision", "option", "schedule"} else "schedule"
        if clean_target == "decision":
            schema = DECISION_RESPONSE_SCHEMA
        elif clean_target == "option":
            schema = OPTION_RESPONSE_SCHEMA
        else:
            schema = SCHEDULE_RESPONSE_SCHEMA
        prompt = _build_extraction_prompt(clean_target, trip_context)

        parts: list[dict[str, Any]] = []
        if raw_bytes:
            encoded = base64.b64encode(raw_bytes).decode("ascii")
            parts.append({"inline_data": {"mime_type": mime_type, "data": encoded}})
            parts.append({"text": prompt})
        else:
            parts.append({"text": f"{prompt}\n\nPasted travel snippet:\n{clean_snippet}"})

        parsed, usage = self._call_helium_json(
            parts=parts,
            schema=schema,
            empty_error_msg="Gemini Helium could not read booking details from that image.",
            parse_error_msg="Could not parse structured booking details from screenshot.",
        )

        if clean_target == "decision":
            normalized = normalize_extracted_decision(parsed)
        elif clean_target == "option":
            normalized = normalize_extracted_option(parsed)
        else:
            normalized = normalize_extracted_schedule(parsed)
        return {
            "extracted": normalized,
            "model": self.model,
            "usage": usage,
        }

    def prefill_decision(
        self,
        *,
        stage: str,
        option: dict[str, Any] | None = None,
        artifact: dict[str, Any] | None = None,
        trip_context: dict[str, Any] | None = None,
        title_hint: str = "",
        summary_hint: str = "",
    ) -> dict[str, Any]:
        ctx = trip_context or {}
        prompt = _build_decision_prefill_prompt(
            stage=stage,
            option=option,
            artifact=artifact,
            trip_context=ctx,
            title_hint=title_hint,
            summary_hint=summary_hint,
        )
        parsed, usage = self._call_helium_json(
            parts=[{"text": prompt}],
            schema=DECISION_PREFILL_RESPONSE_SCHEMA,
            empty_error_msg="Gemini Helium could not synthesize trip decision details.",
            parse_error_msg="Could not parse structured trip decision details from Gemini Helium.",
        )
        valid_uploads = {
            str(u.get("filename"))
            for u in (ctx.get("uploads") or [])
            if isinstance(u, dict) and u.get("filename")
        }
        normalized = normalize_prefilled_decision(
            parsed,
            legs=ctx.get("legs") or [],
            valid_uploads=valid_uploads,
        )
        return {
            "prefill": normalized,
            "model": self.model,
            "usage": usage,
        }
