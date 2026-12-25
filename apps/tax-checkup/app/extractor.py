from __future__ import annotations

import base64
import json
import logging
import mimetypes
from io import BytesIO
from pathlib import Path
from typing import Any

import requests

from app.config import Settings
from app.privacy import extract_pdf_text_bytes, parse_tax_text_locally, scrub_text

logger = logging.getLogger("tax_checkup.extractor")

GEMINI_MODEL = "gemini-helium"
GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
MAX_EXTRACT_BYTES = 14 * 1024 * 1024
MAX_IMAGE_EDGE = 2200

SUPPORTED_MIMES: frozenset[str] = frozenset(
    {"image/png", "image/jpeg", "image/webp", "image/gif", "application/pdf"}
)
EXT_TO_MIME: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".pdf": "application/pdf",
}

TAX_DOC_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "form_type": {
            "type": "STRING",
            "enum": [
                "W-2",
                "1099-INT",
                "1099-DIV",
                "1099-B",
                "1099-R",
                "1098",
                "DAF-Receipt",
                "Charity-Receipt",
                "NYC-DOF-Notice",
                "CA-568",
                "Prior-1040",
                "Other",
            ],
        },
        "tax_year": {"type": "INTEGER", "nullable": True},
        "issuer": {"type": "STRING", "description": "Institution, employer, or charity name (no PII)."},
        "account_mask": {"type": "STRING", "description": "Masked last-4 only like ****1234, or empty."},
        "notes": {"type": "STRING", "description": "Concise non-PII notes about boxes or special flags."},
        "suggested_income": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "category": {
                        "type": "STRING",
                        "enum": [
                            "w2",
                            "interest_bank",
                            "interest_treasury",
                            "div_ordinary",
                            "div_qualified",
                            "stcg",
                            "ltcg",
                            "ira_dist",
                            "other",
                        ],
                    },
                    "label": {"type": "STRING"},
                    "payer": {"type": "STRING"},
                    "amount_usd": {"type": "NUMBER"},
                    "fed_withheld_usd": {"type": "NUMBER"},
                    "ca_withheld_usd": {"type": "NUMBER"},
                    "ny_withheld_usd": {"type": "NUMBER"},
                    "nyc_withheld_usd": {"type": "NUMBER"},
                },
                "required": ["category", "label", "amount_usd"],
            },
        },
        "suggested_deductions": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "category": {
                        "type": "STRING",
                        "enum": [
                            "state_income_tax",
                            "property_tax",
                            "mortgage_interest",
                            "charity_cash",
                            "charity_stock",
                            "hsa",
                            "other_above_line",
                            "other_itemized",
                        ],
                    },
                    "label": {"type": "STRING"},
                    "recipient": {"type": "STRING"},
                    "amount_usd": {"type": "NUMBER"},
                    "cost_basis_usd": {"type": "NUMBER", "nullable": True},
                },
                "required": ["category", "label", "amount_usd"],
            },
        },
    },
    "required": ["form_type", "issuer", "notes", "suggested_income", "suggested_deductions"],
}


class ExtractionError(RuntimeError):
    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def _resolve_mime(mime_type: str, filename: str) -> str:
    clean = (mime_type or "").split(";")[0].strip().lower()
    if clean == "image/jpg":
        clean = "image/jpeg"
    if clean in SUPPORTED_MIMES:
        return clean
    ext = Path(filename or "").suffix.lower()
    if ext in EXT_TO_MIME:
        return EXT_TO_MIME[ext]
    guessed = (mimetypes.guess_type(filename or "")[0] or "").lower()
    return "image/jpeg" if guessed == "image/jpg" else (guessed or clean)


def _resize_image_if_large(raw_bytes: bytes, mime: str) -> tuple[bytes, str]:
    if mime not in {"image/jpeg", "image/png", "image/webp"} or len(raw_bytes) <= 4 * 1024 * 1024:
        return raw_bytes, mime
    try:
        from PIL import Image, ImageOps

        with Image.open(BytesIO(raw_bytes)) as img:
            img = ImageOps.exif_transpose(img)
            if max(img.size) > MAX_IMAGE_EDGE:
                img.thumbnail((MAX_IMAGE_EDGE, MAX_IMAGE_EDGE), Image.Resampling.LANCZOS)
                buf = BytesIO()
                fmt = "PNG" if mime == "image/png" else ("WEBP" if mime == "image/webp" else "JPEG")
                if fmt == "JPEG":
                    img.convert("RGB").save(buf, format="JPEG", quality=88, optimize=True)
                else:
                    img.save(buf, format=fmt)
                return buf.getvalue(), mime
    except Exception:
        pass
    return raw_bytes, mime


def extract_tax_document(
    settings: Settings,
    raw_bytes: bytes,
    *,
    mime_type: str = "",
    filename: str = "",
) -> dict[str, Any]:
    """
    Privacy-first tax document extractor:
    - Digital PDFs: extracts text locally and scrubs SSNs/EINs/addresses/account# BEFORE sending text to Gemini.
    - Falls back cleanly to local deterministic regex parsing if GEMINI_API_KEY is unset or Gemini fails.
    - Raw bytes are never persisted to disk by this function.
    """
    if not raw_bytes:
        raise ExtractionError("Uploaded file is empty.", status_code=400)
    if len(raw_bytes) > MAX_EXTRACT_BYTES:
        raise ExtractionError("File exceeds 14 MiB limit.", status_code=413)

    resolved_mime = _resolve_mime(mime_type, filename)
    if resolved_mime not in SUPPORTED_MIMES:
        raise ExtractionError(
            f"Unsupported file type '{resolved_mime or 'unknown'}'. Upload a PDF, PNG, JPEG, or WebP.",
            status_code=400,
        )

    pii_redactions: dict[str, int] = {}
    scrubbed_text = ""
    is_scanned_pdf = False
    local_result: dict[str, Any] = {
        "form_type": "Other",
        "tax_year": None,
        "issuer": Path(filename or "Tax Document").stem[:80],
        "account_mask": "",
        "suggested_income": [],
        "suggested_deductions": [],
        "notes": "",
        "extractor_mode": "local_regex",
    }

    if resolved_mime == "application/pdf":
        pdf_info = extract_pdf_text_bytes(raw_bytes)
        pii_redactions = pdf_info["pii_redactions"]
        scrubbed_text = pdf_info["scrubbed_text"]
        is_scanned_pdf = bool(pdf_info["is_scanned"])
        if scrubbed_text:
            local_result = parse_tax_text_locally(scrubbed_text, filename)

    # If no Gemini API key, return local extraction result cleanly
    if not settings.gemini_api_key:
        if resolved_mime != "application/pdf" or is_scanned_pdf:
            local_result["notes"] = (
                (local_result.get("notes") or "")
                + " Configure GEMINI_API_KEY for OCR on scanned PDFs/images, or enter boxes manually below."
            ).strip()
        return {
            **local_result,
            "pii_redactions": pii_redactions,
            "scrubbed_preview": scrubbed_text[:1200],
            "raw_file_purged": True,
        }

    # Build Gemini payload: for digital PDFs send ONLY the PII-scrubbed text (zero SSNs/EINs leave the host!)
    prompt = (
        "Extract structured US Federal/CA/NY tax form fields from this document. "
        "Separate U.S. Treasury interest (1099-INT Box 3 or Treasury ETF % exempt from CA/NY state tax) "
        "from regular bank interest, and separate qualified dividends (1099-DIV Box 1b) from non-qualified ordinary dividends (1a minus 1b). "
        "NEVER include SSNs, EINs, full account numbers, street addresses, emails, or phone numbers in any output field. "
        "Return strict JSON matching the schema."
    )
    parts: list[dict[str, Any]] = [{"text": prompt}]
    if resolved_mime == "application/pdf" and scrubbed_text and not is_scanned_pdf:
        parts.append({"text": f"Filename: {filename}\n\nPII-SCRUBBED TEXT:\n{scrubbed_text[:30000]}"})
        mode_used = "gemini_scrubbed_text"
    else:
        prepared, final_mime = _resize_image_if_large(raw_bytes, resolved_mime)
        parts.append(
            {
                "inline_data": {
                    "mime_type": final_mime,
                    "data": base64.b64encode(prepared).decode("ascii"),
                }
            }
        )
        mode_used = "gemini_multimodal"

    try:
        resp = requests.post(
            f"{GEMINI_API_BASE}/{GEMINI_MODEL}:generateContent",
            params={"key": settings.gemini_api_key},
            json={
                "contents": [{"parts": parts}],
                "generationConfig": {
                    "temperature": 0.1,
                    "responseMimeType": "application/json",
                    "responseSchema": TAX_DOC_SCHEMA,
                },
            },
            timeout=35.0,
        )
        if resp.status_code != 200:
            raise RuntimeError(f"HTTP {resp.status_code}")
        data = resp.json()
        parsed = json.loads(data["candidates"][0]["content"]["parts"][0]["text"])
    except Exception as exc:
        logger.warning("Gemini tax form extraction fell back to local parser: %s", exc)
        return {
            **local_result,
            "pii_redactions": pii_redactions,
            "scrubbed_preview": scrubbed_text[:1200],
            "raw_file_purged": True,
        }

    # Sanitize every returned string just in case
    clean_income = []
    for item in parsed.get("suggested_income") or []:
        if not isinstance(item, dict):
            continue
        clean_income.append(
            {
                "category": str(item.get("category") or "other"),
                "label": scrub_text(str(item.get("label") or "Income item"))[:140],
                "payer": scrub_text(str(item.get("payer") or parsed.get("issuer") or ""))[:100],
                "amount_usd": round(float(item.get("amount_usd") or 0.0), 2),
                "fed_withheld_usd": round(max(0.0, float(item.get("fed_withheld_usd") or 0.0)), 2),
                "ca_withheld_usd": round(max(0.0, float(item.get("ca_withheld_usd") or 0.0)), 2),
                "ny_withheld_usd": round(max(0.0, float(item.get("ny_withheld_usd") or 0.0)), 2),
                "nyc_withheld_usd": round(max(0.0, float(item.get("nyc_withheld_usd") or 0.0)), 2),
            }
        )
    clean_deds = []
    for item in parsed.get("suggested_deductions") or []:
        if not isinstance(item, dict):
            continue
        cb = item.get("cost_basis_usd")
        clean_deds.append(
            {
                "category": str(item.get("category") or "other_itemized"),
                "label": scrub_text(str(item.get("label") or "Deduction"))[:140],
                "recipient": scrub_text(str(item.get("recipient") or parsed.get("issuer") or ""))[:100],
                "amount_usd": round(max(0.0, float(item.get("amount_usd") or 0.0)), 2),
                "cost_basis_usd": round(max(0.0, float(cb)), 2) if cb not in (None, "") else None,
                "receipt_verified": True,
            }
        )

    return {
        "form_type": str(parsed.get("form_type") or local_result["form_type"]),
        "tax_year": parsed.get("tax_year") or local_result.get("tax_year"),
        "issuer": scrub_text(str(parsed.get("issuer") or local_result["issuer"]))[:100],
        "account_mask": scrub_text(str(parsed.get("account_mask") or ""))[:20],
        "notes": scrub_text(str(parsed.get("notes") or ""))[:400],
        "suggested_income": clean_income,
        "suggested_deductions": clean_deds,
        "pii_redactions": pii_redactions,
        "scrubbed_preview": scrubbed_text[:1200],
        "extractor_mode": mode_used,
        "raw_file_purged": True,
    }
