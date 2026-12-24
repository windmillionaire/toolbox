from __future__ import annotations

import base64
import json
import logging
import re
from datetime import datetime
from typing import Any

import requests

from app.config import Settings

logger = logging.getLogger("health_tracker.extractor")

HELIUM_MODEL = "gemini-helium"
GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
MAX_EXTRACT_BYTES = 12 * 1024 * 1024

SUPPORTED_MED_MIMES: frozenset[str] = frozenset(
    {
        "image/png",
        "image/jpeg",
        "image/webp",
        "image/gif",
        "application/pdf",
    }
)

EXT_TO_MIME: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".pdf": "application/pdf",
    ".heic": "image/heic",
    ".heif": "image/heif",
}

VALID_MED_KINDS: frozenset[str] = frozenset({"medication", "supplement"})
VALID_SCHEDULE_SLOTS: frozenset[str] = frozenset(
    {"morning", "evening", "bedtime", "with_meals", "weekly", "prn"}
)
VALID_WEEKDAYS: frozenset[str] = frozenset(
    {"monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"}
)

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

MED_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "name": {
            "type": "STRING",
            "description": "Concise medication or supplement name (generic or brand shown on label, e.g. Metformin, Vitamin D3).",
        },
        "kind": {
            "type": "STRING",
            "enum": ["medication", "supplement"],
            "description": "Whether this is a prescription/OTC medication or a dietary supplement/vitamin.",
        },
        "dose": {
            "type": "STRING",
            "description": "Strength / dosage per unit or serving shown on label (e.g. '500 mg', '2000 IU', '0.5 mg').",
        },
        "schedule_slot": {
            "type": "STRING",
            "enum": ["morning", "evening", "bedtime", "with_meals", "weekly", "prn"],
            "description": "Best-matching schedule slot based on label directions.",
        },
        "schedule_day": {
            "type": "STRING",
            "description": "Lowercase weekday name (monday..sunday) only if schedule_slot is 'weekly' and a specific day is shown, else empty string.",
        },
        "started_on": {
            "type": "STRING",
            "description": "Fill/dispense date in YYYY-MM-DD format if clearly visible on label, else empty string.",
        },
        "notes": {
            "type": "STRING",
            "description": "Concise dosing instructions, frequency (e.g. 'Take 1 tablet twice daily with meals'), or indication shown on label.",
        },
    },
    "required": ["name", "kind", "dose", "schedule_slot"],
}


class MedExtractionError(Exception):
    """Raised when medication/supplement bottle extraction cannot complete."""

    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def _normalize_date_iso(raw: Any) -> str:
    s = str(raw or "").strip()
    if not s:
        return ""
    if _ISO_DATE_RE.match(s[:10]):
        return s[:10]
    for fmt in ("%m/%d/%Y", "%m/%d/%y", "%m-%d-%Y", "%b %d, %Y", "%B %d, %Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    return ""


def normalize_extracted_med(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise MedExtractionError("Model returned an invalid medication payload.", status_code=502)

    name = str(raw.get("name") or "").strip()[:120]
    kind = str(raw.get("kind") or "medication").strip().lower()
    if kind not in VALID_MED_KINDS:
        kind = "medication"

    dose = str(raw.get("dose") or "").strip()[:80]
    slot = str(raw.get("schedule_slot") or "morning").strip().lower()
    if slot not in VALID_SCHEDULE_SLOTS:
        slot = "morning"

    day = str(raw.get("schedule_day") or "").strip().lower()
    if slot != "weekly" or day not in VALID_WEEKDAYS:
        day = ""

    started_on = _normalize_date_iso(raw.get("started_on"))
    notes = str(raw.get("notes") or "").strip()[:400]

    return {
        "name": name,
        "kind": kind,
        "dose": dose,
        "schedule_slot": slot,
        "schedule_day": day,
        "started_on": started_on,
        "notes": notes,
    }


def _build_med_extraction_prompt() -> str:
    return (
        "Extract medication or supplement details from the attached prescription bottle photo, "
        "supplement label, pharmacy receipt, or text snippet to prefill a personal medication regimen form.\n\n"
        "Rules:\n"
        "- Extract ONLY facts visible on the label or in the snippet; leave unknown fields as empty string.\n"
        "- Ignore patient names, addresses, phone numbers, Rx/account numbers, and pharmacy addresses (never put PII in notes).\n"
        "- Put the clean medication/supplement name in `name` (e.g. 'Metformin', 'Lisinopril', 'Magnesium Glycinate').\n"
        "- Put the strength/dosage in `dose` (e.g. '500 mg', '2000 IU', '10 mg').\n"
        "- Choose `kind`: 'supplement' for vitamins, minerals, probiotics, omega-3/fish oil, herbal/OTC supplements; 'medication' for prescriptions and drugs.\n"
        "- Choose `schedule_slot`: 'with_meals' if directions say with food/meals/dinner/breakfast; 'bedtime' if at bedtime/before sleep; "
        "'evening' if evening/PM; 'weekly' if once weekly; 'prn' if as needed; otherwise 'morning'.\n"
        "- Put concise directions/frequency (e.g. 'Take 1 tablet twice daily with meals') into `notes`.\n"
        "- Return strictly valid JSON matching the schema."
    )


def _maybe_convert_heic(raw_bytes: bytes, mime_type: str) -> tuple[bytes, str]:
    if mime_type not in {"image/heic", "image/heif"}:
        return raw_bytes, mime_type
    try:
        import io

        from PIL import Image  # type: ignore[import-not-found]

        try:
            import pillow_heif  # type: ignore[import-not-found]

            pillow_heif.register_heif_opener()
        except ImportError:
            pass
        with Image.open(io.BytesIO(raw_bytes)) as img:
            out = io.BytesIO()
            img.convert("RGB").save(out, format="JPEG", quality=88)
            return out.getvalue(), "image/jpeg"
    except Exception as exc:
        raise MedExtractionError(
            "HEIC photo conversion is unavailable on this server. Please paste a PNG, JPEG, or WebP photo.",
            status_code=400,
        ) from exc


class GeminiMedExtractor:
    """Direct multimodal Gemini Helium extractor for prescription bottle & supplement label photos."""

    def __init__(
        self,
        settings: Settings,
        *,
        model: str = HELIUM_MODEL,
        timeout_seconds: float = 30.0,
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
    ) -> dict[str, Any]:
        api_key = self.settings.gemini_api_key.strip()
        if not api_key:
            raise MedExtractionError(
                "Photo extraction unavailable (GEMINI_API_KEY is not configured). Use Quick Fill text or enter fields manually.",
                status_code=503,
            )

        clean_snippet = str(snippet_text or "").strip()[:4000]
        if raw_bytes:
            if len(raw_bytes) > MAX_EXTRACT_BYTES:
                raise MedExtractionError("Photo is too large for extraction (12 MiB max).", status_code=400)
            raw_bytes, mime_type = _maybe_convert_heic(raw_bytes, mime_type)
            if mime_type not in SUPPORTED_MED_MIMES:
                raise MedExtractionError(
                    f"Unsupported file type '{mime_type or 'unknown'}'. Use PNG, JPEG, WebP, GIF, or PDF.",
                    status_code=400,
                )
        elif not clean_snippet:
            raise MedExtractionError("Paste a bottle photo or label text first.", status_code=400)

        prompt = _build_med_extraction_prompt()
        parts: list[dict[str, Any]] = []
        if raw_bytes:
            encoded = base64.b64encode(raw_bytes).decode("ascii")
            parts.append({"inline_data": {"mime_type": mime_type, "data": encoded}})
            if clean_snippet:
                parts.append({"text": f"{prompt}\n\nAdditional user note:\n{clean_snippet}"})
            else:
                parts.append({"text": prompt})
        else:
            parts.append({"text": f"{prompt}\n\nLabel / medication text:\n{clean_snippet}"})

        payload = {
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseSchema": MED_RESPONSE_SCHEMA,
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
            logger.warning("Gemini Helium med extraction request failed: %s", exc)
            raise MedExtractionError(
                "Could not reach Gemini Helium right now. Use Quick Fill text or try again.",
                status_code=503,
            ) from exc

        if not resp.ok:
            detail = ""
            try:
                err_obj = resp.json().get("error") or {}
                detail = str(err_obj.get("message") or "").strip()
            except ValueError:
                detail = resp.text.strip()[:200]
            logger.warning("Gemini Helium med extraction returned %s: %s", resp.status_code, detail)
            raise MedExtractionError(
                detail or f"Medication photo extraction failed (HTTP {resp.status_code}).",
                status_code=502,
            )

        try:
            body = resp.json()
            candidates = body.get("candidates") or []
            res_parts = ((candidates[0].get("content") or {}).get("parts") or []) if candidates else []
            text_part = ""
            for part in res_parts:
                if not isinstance(part, dict) or part.get("thought"):
                    continue
                if isinstance(part.get("text"), str) and part["text"].strip():
                    text_part = part["text"].strip()
                    break
            if not text_part:
                raise MedExtractionError(
                    "Could not read medication details from that image.",
                    status_code=422,
                )
            parsed = json.loads(text_part)
        except MedExtractionError:
            raise
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            logger.warning("Failed to parse Gemini Helium med JSON: %s", exc)
            raise MedExtractionError(
                "Could not parse structured medication details from that photo.",
                status_code=502,
            ) from exc

        normalized = normalize_extracted_med(parsed)
        raw_usage = body.get("usageMetadata") or {}
        usage = {
            "input_tokens": int(raw_usage.get("promptTokenCount") or 0),
            "output_tokens": int(raw_usage.get("candidatesTokenCount") or 0),
            "cached_tokens": int(raw_usage.get("cachedContentTokenCount") or 0),
        }
        return {
            "extracted": normalized,
            "model": self.model,
            "usage": usage,
        }
