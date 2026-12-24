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

    def extract(
        self,
        *,
        raw_bytes: bytes = b"",
        mime_type: str = "",
        snippet_text: str = "",
        target: str = "schedule",
        trip_context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        api_key = self.settings.gemini_api_key.strip()
        if not api_key:
            raise ExtractionError("GEMINI_API_KEY is not configured on the server.")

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
            parts = ((candidates[0].get("content") or {}).get("parts") or []) if candidates else []
            text_part = ""
            for part in parts:
                if not isinstance(part, dict) or part.get("thought"):
                    continue
                if isinstance(part.get("text"), str) and part["text"].strip():
                    text_part = part["text"].strip()
                    break
            if not text_part:
                raise ExtractionError("Gemini Helium could not read booking details from that image.")
            parsed = json.loads(text_part)
        except ExtractionError:
            raise
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            logger.warning("Failed to parse Gemini Helium JSON: %s", exc)
            raise ExtractionError("Could not parse structured booking details from screenshot.") from exc

        if clean_target == "decision":
            normalized = normalize_extracted_decision(parsed)
        elif clean_target == "option":
            normalized = normalize_extracted_option(parsed)
        else:
            normalized = normalize_extracted_schedule(parsed)
        raw_usage = body.get("usageMetadata") or {}
        usage = {
            "input_tokens": int(raw_usage.get("promptTokenCount") or 0),
            "output_tokens": int(raw_usage.get("candidatesTokenCount") or 0),
            "thinking_tokens": int(raw_usage.get("thoughtsTokenCount") or 0),
        }
        return {
            "extracted": normalized,
            "model": self.model,
            "usage": usage,
        }
