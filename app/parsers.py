from __future__ import annotations

import io
import json
import re
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pypdf import PdfReader

_JSON_OBJ_FENCE_RE = re.compile(r"```(?:json)?\s*\n(\{.*?\})\n```", re.DOTALL)

# Privacy scrubbing patterns for uploaded lab PDFs before sending text to AI
_SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_PHONE_RE = re.compile(r"\b(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}\b")
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_MRN_RE = re.compile(r"(?i)\b(?:mrn|patient\s*id|account\s*#?|accession\s*#?)\s*[:#]?\s*[A-Z0-9-]{4,}\b")
_DOB_RE = re.compile(r"(?i)\b(?:dob|date\s+of\s+birth)\s*[:#]?\s*\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b")
_STRICT_NUM_RE = re.compile(r"^[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?$")
_LEADING_NUM_RE = re.compile(r"^([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*(.*)$")
_RANGE_BETWEEN_RE = re.compile(
    r"([+-]?\d+(?:\.\d+)?)\s*(?:-|–|—|\bto\b)\s*([+-]?\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
_RANGE_LT_RE = re.compile(r"^[<≤]\s*=?\s*([+-]?\d+(?:\.\d+)?)")
_RANGE_GT_RE = re.compile(r"^[>≥]\s*=?\s*([+-]?\d+(?:\.\d+)?)")

# Fast local regexes for zero-latency structured capture
_BP_RE = re.compile(
    r"(?i)\b(?:(?:bp|blood\s*pressure)\s*(?:[:=]|is|was)?\s*)?"
    r"(\d{2,3})\s*/\s*(\d{2,3})"
    r"(?:\s*mm\s*hg)?"
    r"(?:"
    r"(?:\s*(?:,|;|/|with|\band\b)\s*|\s+)"
    r"(?:(?:pulse|heart\s*rate|hr)\s*(?:[:=]|is|was)?\s*|p\s*[:=]\s*)"
    r"(\d{2,3})(?:\s*bpm)?"
    r"|"
    r"(?:\s*(?:,|;|/|with|\band\b)\s*|\s+)(\d{2,3})\s*bpm"
    r")?\b"
)
_PULSE_STANDALONE_RE = re.compile(
    r"(?i)\b(?:(?:pulse|heart\s*rate|hr)\s*(?:[:=]|is|was)?\s*|p\s*[:=]\s*)(\d{2,3})(?:\s*bpm)?\b"
)
_WEIGHT_LB_RE = re.compile(
    r"(?i)\b(?:(?:weight|weighed|wt)\s*(?:[:=]|is|was)?\s*)?(\d{2,3}(?:\.\d{1,2})?)\s*(?:lbs?|pounds?)\b"
)
_WEIGHT_KG_RE = re.compile(
    r"(?i)\b(?:(?:weight|weighed|wt)\s*(?:[:=]|is|was)?\s*)?(\d{2,3}(?:\.\d{1,2})?)\s*(?:kg|kilograms?)\b"
)
_SLEEP_RE = re.compile(r"(?i)\bslept\s+(\d(?:\.\d{1,2})?)\s*(?:h|hrs?|hours?)\b")
_WALK_HALF_RE = re.compile(r"(?i)\bhalf\s*(?:an?\s*)?hour\s+(walk|run|jog|bike|ride|swim|hike|workout)\b")
_ACTIVITY_MIN_RE = re.compile(
    r"(?i)\b(\d{1,3})\s*(?:m|min|mins|minutes?)\s+(walk|walking|run|running|jog|bike|cycling|swim|hike|lift|lifting|weights|strength|yoga|peloton|workout)\b"
)
_TIME_12H_RE = re.compile(r"(?i)\b(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b")
_TIME_24H_RE = re.compile(r"\b(?:at\s+)?([01]?\d|2[0-3]):([0-5]\d)\b")


def now_in_tz(tz_name: str = "America/Chicago") -> datetime:
    try:
        tz = ZoneInfo(tz_name or "America/Chicago")
    except ZoneInfoNotFoundError:
        tz = ZoneInfo("America/Chicago")
    return datetime.now(tz)


def infer_local_datetime(text: str, tz_name: str = "America/Chicago", ref_dt: datetime | None = None) -> tuple[str, str, str]:
    """Infer (local_date, occurred_at, meal_slot) from natural language hints."""
    now = ref_dt or now_in_tz(tz_name)
    low = (text or "").lower()
    target_date = now.date()
    if "yesterday" in low or "last night" in low:
        target_date = target_date - timedelta(days=1)

    hour = now.hour
    minute = now.minute
    meal_slot = ""

    m12 = _TIME_12H_RE.search(low)
    m24 = _TIME_24H_RE.search(low)
    if m12:
        h = int(m12.group(1))
        m = int(m12.group(2) or 0)
        ampm = m12.group(3).lower()
        if ampm == "pm" and h < 12:
            h += 12
        elif ampm == "am" and h == 12:
            h = 0
        hour, minute = min(23, h), min(59, m)
    elif m24:
        hour, minute = int(m24.group(1)), int(m24.group(2))
    elif "breakfast" in low or "this morning" in low:
        hour, minute = 8, 0
        if "breakfast" in low:
            meal_slot = "breakfast"
    elif "lunch" in low:
        hour, minute = 12, 30
        meal_slot = "lunch"
    elif "dinner" in low or "last night" in low or "tonight" in low:
        hour, minute = 19, 0
        if "dinner" in low:
            meal_slot = "dinner"
    elif "afternoon" in low:
        hour, minute = 15, 0
    elif "evening" in low:
        hour, minute = 19, 30
    elif "bedtime" in low or "before bed" in low:
        hour, minute = 22, 0

    if not meal_slot:
        if 5 <= hour < 11:
            meal_slot = "breakfast"
        elif 11 <= hour < 15:
            meal_slot = "lunch"
        elif 17 <= hour < 22:
            meal_slot = "dinner"
        else:
            meal_slot = "snack"

    ds = target_date.isoformat()
    return ds, f"{ds}T{hour:02d}:{minute:02d}", meal_slot


def scrub_lab_text(raw: str) -> str:
    txt = _SSN_RE.sub("[REDACTED-SSN]", raw or "")
    txt = _PHONE_RE.sub("[REDACTED-PHONE]", txt)
    txt = _EMAIL_RE.sub("[REDACTED-EMAIL]", txt)
    txt = _MRN_RE.sub("[REDACTED-ID]", txt)
    txt = _DOB_RE.sub("DOB: [REDACTED-DOB]", txt)
    return txt


def extract_pdf_text(data: bytes, max_chars: int = 24000) -> str:
    reader = PdfReader(io.BytesIO(data))
    parts: list[str] = []
    total = 0
    for page in reader.pages:
        t = (page.extract_text() or "").strip()
        if not t:
            continue
        parts.append(t)
        total += len(t)
        if total >= max_chars:
            break
    return scrub_lab_text("\n\n".join(parts)[:max_chars])


def _extract_bp_matches(text: str) -> list[tuple[int, int, int | None, list[tuple[int, int]]]]:
    """Extract plausible (systolic, diastolic, pulse, consumed_spans) tuples from freeform text."""
    results: list[tuple[int, int, int | None, list[tuple[int, int]]]] = []
    used_spans: list[tuple[int, int]] = []
    for m in _BP_RE.finditer(text or ""):
        sys_v = int(m.group(1))
        dia_v = int(m.group(2))
        if 70 <= sys_v <= 260 and 40 <= dia_v <= 160 and sys_v > dia_v:
            raw_pulse = m.group(3) or m.group(4)
            pulse_v = int(raw_pulse) if raw_pulse and 35 <= int(raw_pulse) <= 220 else None
            spans = [m.span()]
            used_spans.append(m.span())
            results.append((sys_v, dia_v, pulse_v, spans))

    # If a single BP reading lacked inline pulse, attach a standalone "pulse 72" / "hr 72" token
    if len(results) == 1 and results[0][2] is None:
        bp_start, bp_end = used_spans[0]
        for pm in _PULSE_STANDALONE_RE.finditer(text or ""):
            ps, pe = pm.span()
            if pe <= bp_start or ps >= bp_end:
                pv = int(pm.group(1))
                if 35 <= pv <= 220:
                    sys_v, dia_v, _, spans = results[0]
                    spans.append((ps, pe))
                    results[0] = (sys_v, dia_v, pv, spans)
                    break
    return results


def parse_quick_local(
    raw_text: str, *, tz_name: str = "America/Chicago", ref_dt: datetime | None = None
) -> dict[str, Any]:
    """
    Deterministic fast-path parser for obvious structured numbers (BP, weight, sleep, simple walks)
    and clean fallback when AI parsing is unavailable or running offline.
    Returns {entries, vitals, med_events, labs, needs_ai, summary}.
    """
    text = (raw_text or "").strip()
    local_date, occurred_at, meal_slot = infer_local_datetime(text, tz_name=tz_name, ref_dt=ref_dt)
    hour = int(occurred_at[11:13])
    tod = "am" if hour < 12 else "pm"

    entries: list[dict[str, Any]] = []
    vitals: list[dict[str, Any]] = []
    consumed_spans: list[tuple[int, int]] = []

    # 1. Blood pressure (guard plausible physiological ranges: 70-260 / 40-160)
    for sys_v, dia_v, pulse_v, spans in _extract_bp_matches(text):
        vitals.append(
            {
                "vital_type": "bp",
                "local_date": local_date,
                "recorded_at": occurred_at,
                "time_of_day": tod,
                "systolic": sys_v,
                "diastolic": dia_v,
                "pulse": pulse_v,
                "source": "manual",
            }
        )
        consumed_spans.extend(spans)

    # 2. Weight
    for m in _WEIGHT_LB_RE.finditer(text):
        w = float(m.group(1))
        if 50 <= w <= 600:
            vitals.append(
                {
                    "vital_type": "weight",
                    "local_date": local_date,
                    "recorded_at": occurred_at,
                    "time_of_day": tod,
                    "weight_lb": round(w, 1),
                    "source": "manual",
                }
            )
            consumed_spans.append(m.span())

    for m in _WEIGHT_KG_RE.finditer(text):
        kg = float(m.group(1))
        if 25 <= kg <= 300:
            vitals.append(
                {
                    "vital_type": "weight",
                    "local_date": local_date,
                    "recorded_at": occurred_at,
                    "time_of_day": tod,
                    "weight_lb": round(kg * 2.20462, 1),
                    "source": "manual",
                }
            )
            consumed_spans.append(m.span())

    # 3. Sleep hours
    for m in _SLEEP_RE.finditer(text):
        hrs = float(m.group(1))
        if 0.5 <= hrs <= 18.0:
            vitals.append(
                {
                    "vital_type": "sleep",
                    "local_date": local_date,
                    "recorded_at": occurred_at,
                    "sleep_hours": round(hrs, 2),
                    "source": "manual",
                }
            )
            consumed_spans.append(m.span())

    # Compute leftover freeform text outside pure vital tokens
    leftover_chars = list(text)
    for start, end in consumed_spans:
        for i in range(start, end):
            leftover_chars[i] = " "
    leftover = re.sub(r"[\s,;]+", " ", "".join(leftover_chars)).strip()
    if vitals and leftover and not re.sub(r"(?i)(?:[\s,;.&+\-/]+|\band\b|\bwith\b)+", "", leftover):
        leftover = ""

    # Check if leftover has freeform items needing AI (meals, mixed notes, etc.)
    needs_ai = bool(leftover and len(leftover) >= 2)

    # Also build deterministic fallback entries for leftover so it's immediately usable even without AI
    if leftover:
        parts = [p.strip() for p in re.split(r"[,;\n]+|\band\b", leftover, flags=re.IGNORECASE) if p.strip()]
        for part in parts:
            low = part.lower()
            mh = _WALK_HALF_RE.search(part)
            ma = _ACTIVITY_MIN_RE.search(part)
            if mh:
                act = mh.group(1).lower()
                entries.append(
                    {
                        "entry_type": "activity",
                        "local_date": local_date,
                        "occurred_at": occurred_at,
                        "title": f"30-min {act}",
                        "raw_input": part,
                        "tags": [act, "cardio"],
                        "metrics": {"duration_min": 30, "intensity": "moderate", "active_kcal": 150},
                        "confidence": "medium",
                        "needs_review": False,
                        "source": "manual",
                    }
                )
            elif ma:
                mins = int(ma.group(1))
                act = ma.group(2).lower()
                entries.append(
                    {
                        "entry_type": "activity",
                        "local_date": local_date,
                        "occurred_at": occurred_at,
                        "title": f"{mins}-min {act}",
                        "raw_input": part,
                        "tags": [act, "exercise"],
                        "metrics": {
                            "duration_min": mins,
                            "intensity": "moderate",
                            "active_kcal": int(round(mins * 5.2)),
                        },
                        "confidence": "medium",
                        "needs_review": False,
                        "source": "manual",
                    }
                )
            elif any(w in low for w in ("coffee", "espresso", "latte", "cappuccino", "matcha", "cold brew", "tea", "celsius", "red bull")):
                entries.append(
                    {
                        "entry_type": "caffeine",
                        "local_date": local_date,
                        "occurred_at": occurred_at,
                        "title": part[:120],
                        "raw_input": part,
                        "tags": ["caffeine"],
                        "metrics": {"caffeine_mg": 120},
                        "confidence": "medium",
                        "needs_review": False,
                        "source": "manual",
                    }
                )
            elif any(w in low for w in ("beer", "ipa", "wine", "whiskey", "bourbon", "cocktail", "margarita", "martini", "vodka", "gin")):
                entries.append(
                    {
                        "entry_type": "alcohol",
                        "local_date": local_date,
                        "occurred_at": occurred_at,
                        "title": part[:120],
                        "raw_input": part,
                        "tags": ["alcohol"],
                        "metrics": {"std_drinks": 1.0, "kcal": 150},
                        "confidence": "medium",
                        "needs_review": False,
                        "source": "manual",
                    }
                )
            elif any(w in low for w in ("headache", "migraine", "reflux", "heartburn", "nausea", "sore", "fatigue", "dizzy", "bloated", "woke up")):
                entries.append(
                    {
                        "entry_type": "symptom",
                        "local_date": local_date,
                        "occurred_at": occurred_at,
                        "title": part[:120],
                        "raw_input": part,
                        "tags": ["symptom"],
                        "metrics": {"severity_1_5": 3},
                        "confidence": "medium",
                        "needs_review": False,
                        "source": "manual",
                    }
                )
            else:
                entries.append(
                    {
                        "entry_type": "meal",
                        "local_date": local_date,
                        "occurred_at": occurred_at,
                        "title": part[:140],
                        "raw_input": part,
                        "meal_slot": meal_slot,
                        "tags": [],
                        "metrics": {},
                        "confidence": "low",
                        "needs_review": True,
                        "source": "manual",
                    }
                )

    return {
        "entries": entries,
        "vitals": vitals,
        "med_events": [],
        "labs": [],
        "needs_ai": needs_ai,
        "summary": f"Parsed {len(entries)} item(s) and {len(vitals)} vital(s).",
    }


def extract_ai_parse_json(text: str) -> dict[str, Any] | None:
    """Safely extract the structured JSON object from a Helium multimodal parse worker."""
    if not text:
        return None
    matches = _JSON_OBJ_FENCE_RE.findall(text)
    candidates = list(reversed(matches))
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        candidates.append(text[start : end + 1])

    for raw in candidates:
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and any(k in obj for k in ("entries", "vitals", "med_events", "labs")):
            return {
                "entries": obj.get("entries") if isinstance(obj.get("entries"), list) else [],
                "vitals": obj.get("vitals") if isinstance(obj.get("vitals"), list) else [],
                "med_events": obj.get("med_events") if isinstance(obj.get("med_events"), list) else [],
                "labs": obj.get("labs") if isinstance(obj.get("labs"), list) else [],
                "summary": str(obj.get("summary") or "").strip(),
            }
    return None


def _format_lab_num(val: float) -> str:
    if float(val).is_integer():
        return str(int(val))
    return f"{val:g}"


def _normalize_iso_date(raw: Any, default_date: str) -> str:
    s = str(raw or "").strip()
    if not s:
        return default_date[:10]
    m_iso = re.match(r"^(\d{4}-\d{2}-\d{2})", s)
    if m_iso:
        return m_iso.group(1)
    # Strip trailing time like "Sep 04, 2026 9:20 AM" or "6/4/2026 9:03 AM"
    cleaned = re.sub(r"\s+\d{1,2}:\d{2}(?::\d{2})?\s*(?:AM|PM)?$", "", s, flags=re.IGNORECASE).strip()
    for fmt in (
        "%b %d, %Y",
        "%B %d, %Y",
        "%b %d %Y",
        "%B %d %Y",
        "%d %b %Y",
        "%d %B %Y",
        "%m/%d/%Y",
        "%m/%d/%y",
        "%m-%d-%Y",
        "%Y/%m/%d",
    ):
        try:
            return datetime.strptime(cleaned, fmt).date().isoformat()
        except ValueError:
            continue
    return default_date[:10]


def _parse_ref_range_str(raw: Any) -> tuple[float | None, float | None]:
    s = str(raw or "").strip()
    if not s:
        return None, None
    m_bet = _RANGE_BETWEEN_RE.search(s)
    if m_bet:
        try:
            return float(m_bet.group(1)), float(m_bet.group(2))
        except ValueError:
            return None, None
    m_lt = _RANGE_LT_RE.search(s)
    if m_lt:
        try:
            return None, float(m_lt.group(1))
        except ValueError:
            return None, None
    m_gt = _RANGE_GT_RE.search(s)
    if m_gt:
        try:
            return float(m_gt.group(1)), None
        except ValueError:
            return None, None
    return None, None


def _normalize_lab_flag(raw: Any) -> str:
    f = str(raw or "").strip().lower()
    if f in {"normal", "n", "neg", "negative", "within normal limits", "wnl", ""}:
        return "normal"
    if f in {"high", "h", "hh", "above", "elevated", "abnormal high"}:
        return "high"
    if f in {"low", "l", "ll", "below", "abnormal low"}:
        return "low"
    if f in {"borderline", "equivocal", "indeterminate"}:
        return "borderline"
    if f in {"abnormal", "a", "positive", "pos", "reactive", "critical", "crit"}:
        return "abnormal"
    return "normal"


def _first_present(item: dict[str, Any], *keys: str) -> Any:
    for k in keys:
        v = item.get(k)
        if v is not None and v != "":
            return v
    return None


def _parse_float_loose(raw: Any) -> float | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return float(raw)
    s = str(raw).strip()
    if _STRICT_NUM_RE.match(s):
        try:
            return float(s.replace(",", ""))
        except ValueError:
            return None
    return None


def _sanitize_lab_item(item: dict[str, Any], *, default_date: str) -> dict[str, Any] | None:
    biomarker = str(_first_present(item, "biomarker", "name", "test_name", "test", "analyte") or "").strip()
    if not biomarker:
        return None

    unit = str(_first_present(item, "unit", "units") or "").strip()[:40]
    raw_val_num = _first_present(item, "value_num", "numeric_value")
    raw_val_text = _first_present(item, "value_text", "value", "result", "result_value")

    val_num: float | None = None
    if raw_val_num is not None:
        parsed_n = _parse_float_loose(raw_val_num)
        if parsed_n is not None:
            val_num = round(parsed_n, 3)

    val_text = ""
    if raw_val_text is not None:
        if isinstance(raw_val_text, (int, float)) and not isinstance(raw_val_text, bool):
            parsed_n = round(float(raw_val_text), 3)
            if val_num is None:
                val_num = parsed_n
            val_text = _format_lab_num(parsed_n)
        else:
            val_text = str(raw_val_text).strip()
            # If value_text repeats the unit at the end (e.g. "115 mg/dL"), strip the duplicate unit
            if unit and val_text.lower().endswith(f" {unit.lower()}"):
                val_text = val_text[: -(len(unit) + 1)].strip()
            # Strictly numeric string (does NOT start with <, >, <=, >=) -> also populate value_num
            if val_num is None:
                strict = _parse_float_loose(val_text)
                if strict is not None:
                    val_num = round(strict, 3)
                else:
                    # Handle combined string like "115 High" or "115 mg/dL" when unit wasn't set
                    m_lead = _LEADING_NUM_RE.match(val_text)
                    if m_lead and m_lead.group(2):
                        tail = m_lead.group(2).strip()
                        tail_low = tail.lower()
                        if tail_low in {"high", "low", "h", "l", "normal", "abnormal"}:
                            val_num = round(float(m_lead.group(1).replace(",", "")), 3)
                            val_text = m_lead.group(1)
                            if not _first_present(item, "flag", "status", "abnormal_flag"):
                                item = {**item, "flag": tail_low}
                        elif not unit and len(tail) <= 24 and not tail_low.startswith(("to ", "- ")):
                            val_num = round(float(m_lead.group(1).replace(",", "")), 3)
                            val_text = m_lead.group(1)
                            unit = tail[:40]

    if not val_text and val_num is not None:
        val_text = _format_lab_num(val_num)

    ref_low = _parse_float_loose(_first_present(item, "ref_low", "reference_low", "normal_low"))
    ref_high = _parse_float_loose(_first_present(item, "ref_high", "reference_high", "normal_high"))
    if ref_low is None and ref_high is None:
        range_str = _first_present(item, "reference_range", "ref_range", "normal_range")
        if range_str is not None:
            ref_low, ref_high = _parse_ref_range_str(range_str)

    raw_flag = _first_present(item, "flag", "status", "abnormal_flag")
    flag = _normalize_lab_flag(raw_flag)
    if raw_flag is None and val_num is not None:
        if ref_high is not None and val_num > ref_high:
            flag = "high"
        elif ref_low is not None and val_num < ref_low:
            flag = "low"

    test_date = _normalize_iso_date(
        _first_present(item, "test_date", "collection_date", "collected_date", "date", "local_date"),
        default_date,
    )
    panel_name = str(_first_present(item, "panel_name", "panel", "category", "test_panel") or "Lab Panel").strip()[:100]
    notes = str(_first_present(item, "notes", "comment", "comments") or "").strip()[:300]

    return {
        "test_date": test_date,
        "panel_name": panel_name or "Lab Panel",
        "biomarker": biomarker[:120],
        "value_num": val_num,
        "value_text": val_text[:80],
        "unit": unit,
        "ref_low": ref_low,
        "ref_high": ref_high,
        "flag": flag,
        "notes": notes,
    }


def _parse_vital_float(raw: Any) -> float | None:
    """Parse a float from numeric values or unit-suffixed strings like '130 mmHg' / '72 bpm'."""
    strict = _parse_float_loose(raw)
    if strict is not None:
        return strict
    if raw is None or isinstance(raw, bool):
        return None
    s = str(raw).strip()
    if not s or "/" in s:
        return None
    m = _LEADING_NUM_RE.match(s)
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", ""))
    except ValueError:
        return None


def _sanitize_vital_item(
    item: dict[str, Any],
    *,
    default_date: str,
    default_occurred_at: str,
    default_source: str,
    raw_input: str = "",
) -> dict[str, Any] | None:
    """Normalize flat/nested/aliased AI vital dicts and reject empty/all-null vitals."""
    raw_vtype = str(_first_present(item, "vital_type", "type") or "").strip().lower()
    vtype_aliases = {
        "bp": "bp",
        "blood_pressure": "bp",
        "blood pressure": "bp",
        "bloodpressure": "bp",
        "weight": "weight",
        "body_weight": "weight",
        "bodyweight": "weight",
        "sleep": "sleep",
        "checkin": "checkin",
        "check_in": "checkin",
        "check-in": "checkin",
        "check in": "checkin",
        "daily_checkin": "checkin",
    }
    vtype = vtype_aliases.get(raw_vtype, "")
    if not vtype:
        return None

    # Support LLMs that nest numeric fields inside "metrics" / "values" / "data"
    merged: dict[str, Any] = {}
    for sub_key in ("data", "values", "metrics"):
        sub = item.get(sub_key)
        if isinstance(sub, dict):
            merged.update(sub)
    merged.update(item)

    ld = _normalize_iso_date(_first_present(merged, "local_date", "date"), default_date)
    rec_raw = str(_first_present(merged, "recorded_at", "occurred_at", "timestamp") or default_occurred_at).strip()
    if len(rec_raw) == 5 and ":" in rec_raw:
        rec = f"{ld}T{rec_raw}"
    elif len(rec_raw) == 10 and re.match(r"^\d{4}-\d{2}-\d{2}$", rec_raw):
        fallback_t = default_occurred_at[11:16] if len(default_occurred_at) >= 16 else "08:00"
        rec = f"{rec_raw}T{fallback_t}"
    else:
        rec = rec_raw or default_occurred_at

    rec_hour = rec[11:13] if len(rec) >= 13 and "T" in rec else "08"
    raw_tod = str(_first_present(merged, "time_of_day", "period") or "").strip().lower()
    if raw_tod in {"am", "morning"}:
        tod = "am"
    elif raw_tod in {"pm", "afternoon", "evening", "night"}:
        tod = "pm"
    else:
        tod = "am" if rec_hour < "12" else "pm"

    def _f_any(*keys: str) -> float | None:
        for k in keys:
            v = _parse_vital_float(merged.get(k))
            if v is not None:
                return round(v, 2)
        return None

    def _i_any(*keys: str) -> int | None:
        for k in keys:
            v = _parse_vital_float(merged.get(k))
            if v is not None:
                return int(round(v))
        return None

    weight_lb = _f_any("weight_lb", "weight_lbs", "lbs", "pounds")
    weight_kg = _f_any("weight_kg", "kg", "kilograms")
    if weight_lb is None and weight_kg is None and merged.get("weight") not in (None, ""):
        raw_w = merged.get("weight")
        w_val = _parse_vital_float(raw_w)
        if w_val is not None:
            unit_hint = f"{merged.get('unit', '')} {merged.get('units', '')} {raw_w}".lower()
            if "kg" in unit_hint or "kilogram" in unit_hint:
                weight_kg = w_val
            else:
                weight_lb = round(w_val, 1)
    if weight_lb is None and weight_kg is not None:
        weight_lb = round(weight_kg * 2.20462, 1)
    body_fat_pct = _f_any("body_fat_pct", "body_fat", "bf_pct", "body_fat_percent")

    systolic = _i_any("systolic", "bp_systolic", "bp_sys", "sys", "systolic_bp", "systolic_mmhg")
    diastolic = _i_any("diastolic", "bp_diastolic", "bp_dia", "dia", "diastolic_bp", "diastolic_mmhg")
    pulse = _i_any("pulse", "heart_rate", "hr", "bpm", "pulse_bpm", "heart_rate_bpm", "pulse_rate")

    if vtype == "bp":
        if systolic is None or diastolic is None or pulse is None:
            for str_key in ("bp", "blood_pressure", "reading", "value", "value_text", "title", "notes"):
                sval = merged.get(str_key)
                if isinstance(sval, str) and sval.strip():
                    bp_hits = _extract_bp_matches(sval)
                    if bp_hits:
                        s_hit, d_hit, p_hit, _ = bp_hits[0]
                        if systolic is None:
                            systolic = s_hit
                        if diastolic is None:
                            diastolic = d_hit
                        if pulse is None and p_hit is not None:
                            pulse = p_hit
                        break
        if (systolic is None or diastolic is None or pulse is None) and raw_input:
            raw_hits = _extract_bp_matches(raw_input)
            if len(raw_hits) == 1:
                s_hit, d_hit, p_hit, _ = raw_hits[0]
                if systolic is None:
                    systolic = s_hit
                if diastolic is None:
                    diastolic = d_hit
                if pulse is None and p_hit is not None:
                    pulse = p_hit
        if pulse is not None and not (25 <= pulse <= 240):
            pulse = None
        if systolic is None or diastolic is None or not (40 <= systolic <= 300 and 20 <= diastolic <= 200 and systolic > diastolic):
            return None

    sleep_hours = _f_any("sleep_hours", "hours", "duration_hours", "duration_hrs", "total_sleep_hours")
    if sleep_hours is None:
        sleep_mins = _f_any("sleep_minutes", "duration_min", "total_sleep_minutes")
        if sleep_mins is not None and sleep_mins > 0:
            sleep_hours = round(sleep_mins / 60.0, 2)
    sleep_quality = _i_any("sleep_quality", "quality", "quality_1_5")
    bedtime = str(_first_present(merged, "bedtime", "bed_time") or "")[:10]
    wake_time = str(_first_present(merged, "wake_time", "waketime") or "")[:10]
    awakenings = _i_any("awakenings", "wakeups", "wake_ups")
    hrv_ms = _f_any("hrv_ms", "hrv")
    resting_hr = _i_any("resting_hr", "rhr", "resting_heart_rate")

    energy = _i_any("energy", "energy_1_5")
    mood = _i_any("mood", "mood_1_5")
    stress = _i_any("stress", "stress_1_5")

    if vtype == "weight":
        if weight_lb is None and raw_input:
            m_lb = _WEIGHT_LB_RE.search(raw_input)
            m_kg = _WEIGHT_KG_RE.search(raw_input)
            if m_lb:
                w = float(m_lb.group(1))
                if 50 <= w <= 600:
                    weight_lb = round(w, 1)
            elif m_kg:
                kg = float(m_kg.group(1))
                if 25 <= kg <= 300:
                    weight_lb = round(kg * 2.20462, 1)
        if weight_lb is None and body_fat_pct is None:
            return None
    elif vtype == "sleep":
        if sleep_hours is None and raw_input:
            m_sl = _SLEEP_RE.search(raw_input)
            if m_sl:
                hrs = float(m_sl.group(1))
                if 0.5 <= hrs <= 18.0:
                    sleep_hours = round(hrs, 2)
        if all(x is None for x in (sleep_hours, sleep_quality, awakenings, hrv_ms, resting_hr)) and not bedtime and not wake_time:
            return None
    elif vtype == "checkin":
        if all(x is None for x in (energy, mood, stress)):
            return None

    return {
        "vital_type": vtype,
        "local_date": ld,
        "recorded_at": rec,
        "time_of_day": tod,
        "weight_lb": weight_lb,
        "body_fat_pct": body_fat_pct,
        "systolic": systolic,
        "diastolic": diastolic,
        "pulse": pulse,
        "sleep_hours": sleep_hours,
        "sleep_quality": sleep_quality,
        "bedtime": bedtime,
        "wake_time": wake_time,
        "awakenings": awakenings,
        "hrv_ms": hrv_ms,
        "resting_hr": resting_hr,
        "energy": energy,
        "mood": mood,
        "stress": stress,
        "source": default_source,
        "needs_review": bool(merged.get("needs_review")),
        "notes": str(merged.get("notes") or "")[:500],
    }


def sanitize_parsed_payload(
    parsed: dict[str, Any],
    *,
    default_date: str,
    default_occurred_at: str,
    default_source: str,
    raw_input: str = "",
) -> dict[str, Any]:
    """Validate & normalize AI-extracted entries, vitals, med_events, and labs."""
    valid_entry_types = {"meal", "activity", "caffeine", "alcohol", "symptom", "note"}

    clean_entries: list[dict[str, Any]] = []
    for item in parsed.get("entries") or []:
        if not isinstance(item, dict):
            continue
        etype = str(item.get("entry_type") or "note").strip().lower()
        if etype not in valid_entry_types:
            etype = "note"
        ld = str(item.get("local_date") or default_date)[:10]
        occ = str(item.get("occurred_at") or default_occurred_at)
        if len(occ) == 5 and ":" in occ:
            occ = f"{ld}T{occ}"
        conf = str(item.get("confidence") or "medium").lower()
        if conf not in {"high", "medium", "low"}:
            conf = "medium"
        raw_tags = item.get("tags") if isinstance(item.get("tags"), list) else []
        tags = [str(t).strip().lower().replace(" ", "_")[:36] for t in raw_tags if str(t).strip()][:10]
        metrics = item.get("metrics") if isinstance(item.get("metrics"), dict) else {}
        clean_metrics: dict[str, Any] = {}
        for mk, mv in metrics.items():
            if mv is None or mv == "":
                continue
            if mk in {
                "kcal",
                "protein_g",
                "carbs_g",
                "fat_g",
                "fiber_g",
                "sodium_mg",
                "sugar_g",
                "duration_min",
                "distance_mi",
                "active_kcal",
                "avg_hr",
                "caffeine_mg",
                "std_drinks",
                "severity_1_5",
            }:
                try:
                    clean_metrics[mk] = round(float(mv), 2)
                except (ValueError, TypeError):
                    pass
            elif mk == "intensity":
                clean_metrics[mk] = str(mv).strip().lower()[:20]
        clean_entries.append(
            {
                "entry_type": etype,
                "local_date": ld,
                "occurred_at": occ,
                "title": str(item.get("title") or "Logged item").strip()[:160],
                "raw_input": raw_input[:1000],
                "meal_slot": str(item.get("meal_slot") or "").strip().lower()[:20],
                "tags": tags,
                "metrics": clean_metrics,
                "confidence": conf,
                "needs_review": bool(item.get("needs_review")) or conf == "low",
                "source": default_source,
                "notes": str(item.get("notes") or "").strip()[:500],
            }
        )

    clean_vitals: list[dict[str, Any]] = []
    for item in parsed.get("vitals") or []:
        if not isinstance(item, dict):
            continue
        cleaned_v = _sanitize_vital_item(
            item,
            default_date=default_date,
            default_occurred_at=default_occurred_at,
            default_source=default_source,
            raw_input=raw_input,
        )
        if cleaned_v is not None:
            clean_vitals.append(cleaned_v)

    clean_meds: list[dict[str, Any]] = []
    for item in parsed.get("med_events") or []:
        if not isinstance(item, dict) or not str(item.get("med_name") or "").strip():
            continue
        ld = str(item.get("local_date") or default_date)[:10]
        clean_meds.append(
            {
                "med_name": str(item.get("med_name")).strip()[:120],
                "dose": str(item.get("dose") or "").strip()[:80],
                "schedule_slot": str(item.get("schedule_slot") or "prn").strip().lower()[:20],
                "local_date": ld,
                "taken_at": str(item.get("taken_at") or default_occurred_at),
                "status": "skipped" if str(item.get("status") or "").lower() == "skipped" else "taken",
                "notes": str(item.get("notes") or "")[:300],
            }
        )

    clean_labs: list[dict[str, Any]] = []
    for item in parsed.get("labs") or []:
        if not isinstance(item, dict):
            continue
        cleaned = _sanitize_lab_item(item, default_date=default_date)
        if cleaned is not None:
            clean_labs.append(cleaned)

    return {
        "entries": clean_entries,
        "vitals": clean_vitals,
        "med_events": clean_meds,
        "labs": clean_labs,
        "summary": str(parsed.get("summary") or "").strip(),
    }
