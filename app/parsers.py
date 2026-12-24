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
    r"(?i)\b(?:bp|blood\s*pressure)?\s*(\d{2,3})\s*/\s*(\d{2,3})(?:\s*(?:mmhg|pulse|hr|bpm)?\s*(?:[:=]\s*)?(\d{2,3}))?\b"
)
_WEIGHT_LB_RE = re.compile(r"(?i)\b(\d{2,3}(?:\.\d{1,2})?)\s*(?:lbs?|pounds?)\b")
_WEIGHT_KG_RE = re.compile(r"(?i)\b(\d{2,3}(?:\.\d{1,2})?)\s*(?:kg|kilograms?)\b")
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
    for m in _BP_RE.finditer(text):
        sys_v = int(m.group(1))
        dia_v = int(m.group(2))
        if 70 <= sys_v <= 260 and 40 <= dia_v <= 160 and sys_v > dia_v:
            pulse_v = int(m.group(3)) if m.group(3) and 35 <= int(m.group(3)) <= 220 else None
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
            consumed_spans.append(m.span())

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
    valid_vital_types = {"weight", "bp", "sleep", "checkin"}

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
        vtype = str(item.get("vital_type") or "").strip().lower()
        if vtype not in valid_vital_types:
            continue
        ld = str(item.get("local_date") or default_date)[:10]
        rec = str(item.get("recorded_at") or default_occurred_at)
        if len(rec) == 5 and ":" in rec:
            rec = f"{ld}T{rec}"

        def _f(key: str, _item: dict[str, Any] = item) -> float | None:
            v = _item.get(key)
            if v is None or v == "":
                return None
            try:
                return round(float(v), 2)
            except (ValueError, TypeError):
                return None

        def _i(key: str, _item: dict[str, Any] = item) -> int | None:
            v = _item.get(key)
            if v is None or v == "":
                return None
            try:
                return int(round(float(v)))
            except (ValueError, TypeError):
                return None

        weight_lb = _f("weight_lb")
        if weight_lb is None and item.get("weight_kg") not in (None, ""):
            kg = _f("weight_kg")
            if kg is not None:
                weight_lb = round(kg * 2.20462, 1)

        clean_vitals.append(
            {
                "vital_type": vtype,
                "local_date": ld,
                "recorded_at": rec,
                "time_of_day": str(item.get("time_of_day") or ("am" if rec[11:13] < "12" else "pm"))[:4],
                "weight_lb": weight_lb,
                "body_fat_pct": _f("body_fat_pct"),
                "systolic": _i("systolic"),
                "diastolic": _i("diastolic"),
                "pulse": _i("pulse"),
                "sleep_hours": _f("sleep_hours"),
                "sleep_quality": _i("sleep_quality"),
                "bedtime": str(item.get("bedtime") or "")[:10],
                "wake_time": str(item.get("wake_time") or "")[:10],
                "awakenings": _i("awakenings"),
                "hrv_ms": _f("hrv_ms"),
                "resting_hr": _i("resting_hr"),
                "energy": _i("energy"),
                "mood": _i("mood"),
                "stress": _i("stress"),
                "source": default_source,
                "needs_review": bool(item.get("needs_review")),
                "notes": str(item.get("notes") or "")[:500],
            }
        )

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
