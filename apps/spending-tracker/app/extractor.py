from __future__ import annotations

import base64
import json
import logging
import mimetypes
import re
from datetime import date
from io import BytesIO
from pathlib import Path
from typing import Any

import requests

from app.config import Settings

logger = logging.getLogger("spending_tracker.extractor")

HELIUM_MODEL = "gemini-helium"
GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
MAX_EXTRACT_BYTES = 12 * 1024 * 1024
MAX_IMAGE_EDGE = 2400

SUPPORTED_RECEIPT_MIMES: frozenset[str] = frozenset({
    "image/png",
    "image/jpeg",
    "image/webp",
    "image/gif",
    "application/pdf",
})

HEIC_MIMES: frozenset[str] = frozenset({
    "image/heic",
    "image/heif",
})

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

VALID_FLOW_KINDS: frozenset[str] = frozenset({"expense", "tax", "refund", "income", "transfer"})
VALID_SCOPES: frozenset[str] = frozenset({"personal", "llc"})
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

RECEIPT_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "tx_date": {
            "type": "STRING",
            "description": "Transaction or receipt date in YYYY-MM-DD format, or empty string if unknown.",
        },
        "merchant_name": {
            "type": "STRING",
            "description": "Concise clean merchant, store, contractor, or vendor display name.",
        },
        "amount_usd": {
            "type": "NUMBER",
            "nullable": True,
            "description": "Positive total paid or charged amount on the receipt (including tax and tip), or null if unreadable.",
        },
        "flow_kind": {
            "type": "STRING",
            "enum": ["expense", "tax", "refund", "income", "transfer"],
        },
        "entity_scope": {
            "type": "STRING",
            "enum": ["personal", "llc"],
        },
        "category_slug": {
            "type": "STRING",
            "description": "Best matching category slug from the provided list, or empty string if uncertain.",
        },
        "is_one_off": {
            "type": "BOOLEAN",
            "description": "True if this appears to be an irregular/extraordinary one-off purchase (e.g. major repair, appliance, trip, annual/tax payment).",
        },
        "memo": {
            "type": "STRING",
            "description": "Concise details visible on the receipt (key items, order #, payment method, tip/tax, or original currency if non-USD).",
        },
    },
    "required": ["tx_date", "merchant_name", "flow_kind", "entity_scope", "category_slug", "is_one_off", "memo"],
}


class ExtractionError(RuntimeError):
    """Raised when receipt screenshot/PDF extraction fails."""

    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def _resolve_mime(mime_type: str, filename: str) -> str:
    clean = (mime_type or "").split(";")[0].strip().lower()
    if clean == "image/jpg":
        clean = "image/jpeg"
    if clean in SUPPORTED_RECEIPT_MIMES or clean in HEIC_MIMES:
        return clean
    ext = Path(filename or "").suffix.lower()
    if ext in EXT_TO_MIME:
        return EXT_TO_MIME[ext]
    guessed = (mimetypes.guess_type(filename or "")[0] or "").lower()
    if guessed == "image/jpg":
        guessed = "image/jpeg"
    return guessed or clean


def _prepare_receipt_bytes(raw_bytes: bytes, mime_type: str, filename: str = "") -> tuple[bytes, str]:
    if not raw_bytes:
        raise ExtractionError("Uploaded receipt file is empty.", status_code=400)
    if len(raw_bytes) > MAX_EXTRACT_BYTES:
        raise ExtractionError("Receipt file is too large for instant extraction (12 MiB max).", status_code=413)

    resolved_mime = _resolve_mime(mime_type, filename)

    if resolved_mime in HEIC_MIMES:
        try:
            import pillow_heif
            from PIL import Image, ImageOps

            pillow_heif.register_heif_opener()
        except ImportError as exc:
            raise ExtractionError(
                "HEIC/HEIF conversion is unavailable on this server. Please upload PNG, JPEG, WebP, GIF, or PDF.",
                status_code=400,
            ) from exc
        try:
            with Image.open(BytesIO(raw_bytes)) as img:
                img = ImageOps.exif_transpose(img)
                if max(img.size) > MAX_IMAGE_EDGE:
                    img.thumbnail((MAX_IMAGE_EDGE, MAX_IMAGE_EDGE), Image.Resampling.LANCZOS)
                buf = BytesIO()
                img.convert("RGB").save(buf, format="JPEG", quality=88, optimize=True)
                return buf.getvalue(), "image/jpeg"
        except Exception as exc:
            raise ExtractionError("Could not decode HEIC/HEIF receipt image.", status_code=400) from exc

    if resolved_mime not in SUPPORTED_RECEIPT_MIMES:
        raise ExtractionError(
            f"Unsupported file type '{resolved_mime or 'unknown'}' for receipt extraction. Use PNG, JPEG, WebP, GIF, HEIC, or PDF.",
            status_code=400,
        )

    # Optionally downscale very large images when Pillow is installed
    if resolved_mime in {"image/jpeg", "image/png", "image/webp"} and len(raw_bytes) > 4 * 1024 * 1024:
        try:
            from PIL import Image, ImageOps

            with Image.open(BytesIO(raw_bytes)) as img:
                img = ImageOps.exif_transpose(img)
                if max(img.size) > MAX_IMAGE_EDGE:
                    img.thumbnail((MAX_IMAGE_EDGE, MAX_IMAGE_EDGE), Image.Resampling.LANCZOS)
                    buf = BytesIO()
                    fmt = "PNG" if resolved_mime == "image/png" else ("WEBP" if resolved_mime == "image/webp" else "JPEG")
                    if fmt == "JPEG":
                        img.convert("RGB").save(buf, format="JPEG", quality=88, optimize=True)
                    elif fmt == "WEBP":
                        img.save(buf, format="WEBP", quality=88)
                    else:
                        img.save(buf, format="PNG", optimize=True)
                    return buf.getvalue(), resolved_mime
        except ImportError:
            pass
        except Exception:
            logger.debug("Optional Pillow resize skipped for receipt image.", exc_info=True)

    return raw_bytes, resolved_mime


def _normalize_date_iso(raw: Any) -> str:
    s = str(raw or "").strip()[:10]
    if not _ISO_DATE_RE.match(s):
        return ""
    try:
        date.fromisoformat(s)
    except ValueError:
        return ""
    return s


def _clean_amount(raw: Any) -> float | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, str):
        cleaned = re.sub(r"[^0-9.\-]", "", raw)
        if not cleaned:
            return None
        raw = cleaned
    try:
        val = abs(float(raw))
    except (TypeError, ValueError):
        return None
    if val <= 0:
        return None
    return round(val, 2)


def normalize_extracted_receipt(
    raw: Any,
    categories: list[dict[str, Any]] | None = None,
    *,
    default_scope: str = "personal",
) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ExtractionError("Model returned an invalid response structure.", status_code=502)

    cats = categories or []
    cat_by_slug = {str(c.get("slug") or "").strip().lower(): c for c in cats if c.get("slug")}
    cat_by_name = {str(c.get("name") or "").strip().lower(): c for c in cats if c.get("name")}

    flow_kind = str(raw.get("flow_kind") or "expense").strip().lower()
    if flow_kind not in VALID_FLOW_KINDS:
        flow_kind = "expense"

    fallback_scope = default_scope if default_scope in VALID_SCOPES else "personal"
    entity_scope = str(raw.get("entity_scope") or fallback_scope).strip().lower()
    if entity_scope not in VALID_SCOPES:
        entity_scope = fallback_scope

    raw_slug = str(raw.get("category_slug") or "").strip().lower()
    matched_cat = cat_by_slug.get(raw_slug) or cat_by_name.get(raw_slug)
    if matched_cat and flow_kind in {"expense", "refund"}:
        category_id = matched_cat.get("id")
        category_slug = str(matched_cat.get("slug") or "")
        category_name = str(matched_cat.get("name") or "")
        cat_scope = str(matched_cat.get("entity_scope") or "")
        if cat_scope in VALID_SCOPES:
            entity_scope = cat_scope
    else:
        category_id = None
        category_slug = ""
        category_name = ""

    return {
        "tx_date": _normalize_date_iso(raw.get("tx_date")),
        "merchant_name": str(raw.get("merchant_name") or "").strip()[:140],
        "amount_usd": _clean_amount(raw.get("amount_usd")),
        "flow_kind": flow_kind,
        "entity_scope": entity_scope,
        "category_id": category_id,
        "category_slug": category_slug,
        "category_name": category_name,
        "is_one_off": bool(raw.get("is_one_off", False)),
        "memo": str(raw.get("memo") or "").strip()[:360],
    }


def _build_receipt_prompt(
    categories: list[dict[str, Any]],
    *,
    llc_label: str = "LLC",
    default_scope: str = "personal",
    today_iso: str = "",
) -> str:
    cat_lines = [
        f"- `{c['slug']}` ({c.get('entity_scope', 'personal')}): {c['name']}"
        for c in categories[:60]
        if c.get("slug") and c.get("name")
    ]
    cats_block = "\n".join(cat_lines) if cat_lines else "- (no categories configured)"
    today_iso = (today_iso or "").strip()[:10] or date.today().isoformat()
    return f"""Extract transaction details from this receipt, invoice, screenshot, or PDF so the user can log a manual transaction.

Context:
- Today's date: {today_iso}
- Default entity scope when ambiguous: {default_scope}
- Business scope display name (`llc`): {llc_label}
- Available categories (`slug` (scope): name):
{cats_block}

Rules:
- Extract only facts visible in the receipt/document. Leave unknown fields as empty string or null; never fabricate dates or amounts.
- Format `tx_date` strictly as `YYYY-MM-DD`. If the receipt omits the year, assume the most recent plausible year relative to {today_iso}.
- Put the FINAL total paid/charged (including tax and tip) as a positive number in `amount_usd`.
- Put a clean, concise merchant or vendor display name in `merchant_name` (strip store numbers, POS noise, or card masks).
- Choose `flow_kind`: usually `"expense"`, or `"refund"` for credit/refund receipts, `"tax"` for tax payments, `"income"` for payouts.
- Choose `entity_scope`: `"llc"` if clearly a business/work invoice or matching an `llc` category, else `"{default_scope}"`.
- Choose the single best `category_slug` from the list above (matching `entity_scope`), or `""` for tax/transfer/income or if unsure.
- Set `is_one_off` to `true` for irregular, major, or one-time expenses (e.g. contractor repair, furniture, flight, equipment) and `false` for routine spending (groceries, dining, coffee, gas, recurring bills).
- Put brief helpful receipt specifics in `memo` (e.g. main items purchased, cash/check note, tip amount, invoice #, or non-USD currency note).
- Return strictly valid JSON matching the schema."""


class GeminiReceiptExtractor:
    """Direct multimodal Gemini Helium extractor for receipt screenshots & PDFs."""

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
        raw_bytes: bytes,
        mime_type: str,
        filename: str = "",
        categories: list[dict[str, Any]] | None = None,
        llc_label: str = "LLC",
        default_scope: str = "personal",
        today_iso: str = "",
    ) -> dict[str, Any]:
        api_key = self.settings.gemini_api_key.strip()
        if not api_key:
            raise ExtractionError(
                "GEMINI_API_KEY is not configured on the server. Use NL Quick-Add or manual entry instead.",
                status_code=503,
            )

        prepared_bytes, resolved_mime = _prepare_receipt_bytes(raw_bytes, mime_type, filename)
        cats = categories or []
        prompt = _build_receipt_prompt(
            cats, llc_label=llc_label, default_scope=default_scope, today_iso=today_iso
        )
        encoded = base64.b64encode(prepared_bytes).decode("ascii")

        payload = {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"inline_data": {"mime_type": resolved_mime, "data": encoded}},
                        {"text": prompt},
                    ],
                }
            ],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseSchema": RECEIPT_RESPONSE_SCHEMA,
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
            logger.warning("Gemini Helium receipt extraction request failed: %s", exc)
            raise ExtractionError(
                "Could not reach Gemini Helium right now. Please try again or use Quick-Add.",
                status_code=503,
            ) from exc

        if not resp.ok:
            detail = ""
            try:
                err_obj = resp.json().get("error") or {}
                detail = str(err_obj.get("message") or "").strip()
            except ValueError:
                detail = resp.text.strip()[:200]
            logger.warning("Gemini Helium returned %s: %s", resp.status_code, detail)
            raise ExtractionError(
                detail or f"Gemini Helium extraction failed (HTTP {resp.status_code}).",
                status_code=502 if resp.status_code >= 500 else 400,
            )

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
                raise ExtractionError("Gemini Helium could not read receipt details from that image.", status_code=400)
            parsed = json.loads(text_part)
        except ExtractionError:
            raise
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            logger.warning("Failed to parse Gemini Helium receipt JSON: %s", exc)
            raise ExtractionError("Could not parse structured receipt details from image.", status_code=502) from exc

        normalized = normalize_extracted_receipt(parsed, cats, default_scope=default_scope)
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
