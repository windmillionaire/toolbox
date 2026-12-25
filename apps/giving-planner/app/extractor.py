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
from app.db import normalize_ein
from app.parsers import scrub_text

logger = logging.getLogger("giving_planner.extractor")

GEMINI_MODEL = "gemini-helium"
GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
MAX_EXTRACT_BYTES = 12 * 1024 * 1024
MAX_IMAGE_EDGE = 2400

SUPPORTED_MIMES: frozenset[str] = frozenset(
    {"image/png", "image/jpeg", "image/webp", "image/gif", "application/pdf"}
)
HEIC_MIMES: frozenset[str] = frozenset({"image/heic", "image/heif"})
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
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

RECEIPT_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "entry_kind": {"type": "STRING", "enum": ["grant", "contribution"]},
        "tx_date": {"type": "STRING", "description": "YYYY-MM-DD date of donation/grant/transfer, or empty string."},
        "org_name": {"type": "STRING", "description": "Charity legal/display name (for grants), or empty string."},
        "ein": {"type": "STRING", "description": "9-digit EIN if printed on receipt, or empty string."},
        "amount_usd": {"type": "NUMBER", "nullable": True, "description": "Positive USD amount or FMV."},
        "channel": {"type": "STRING", "enum": ["daf", "direct", "employer_match"]},
        "designation": {"type": "STRING", "description": "Fund/purpose designation if listed."},
        "symbol": {"type": "STRING", "description": "Ticker symbol if stock contribution, else empty."},
        "shares": {"type": "NUMBER", "nullable": True, "description": "Share count if stock contribution."},
        "memo": {"type": "STRING", "description": "Concise non-PII summary from receipt."},
    },
    "required": ["entry_kind", "tx_date", "org_name", "ein", "channel", "designation", "symbol", "memo"],
}


class ExtractionError(RuntimeError):
    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def _resolve_mime(mime_type: str, filename: str) -> str:
    clean = (mime_type or "").split(";")[0].strip().lower()
    if clean == "image/jpg":
        clean = "image/jpeg"
    if clean in SUPPORTED_MIMES or clean in HEIC_MIMES:
        return clean
    ext = Path(filename or "").suffix.lower()
    if ext in EXT_TO_MIME:
        return EXT_TO_MIME[ext]
    guessed = (mimetypes.guess_type(filename or "")[0] or "").lower()
    return "image/jpeg" if guessed == "image/jpg" else (guessed or clean)


def _prepare_bytes(raw_bytes: bytes, mime_type: str, filename: str = "") -> tuple[bytes, str]:
    if not raw_bytes:
        raise ExtractionError("Uploaded file is empty.", status_code=400)
    if len(raw_bytes) > MAX_EXTRACT_BYTES:
        raise ExtractionError("File exceeds 12 MiB limit.", status_code=413)
    resolved = _resolve_mime(mime_type, filename)

    if resolved in HEIC_MIMES:
        try:
            import pillow_heif
            from PIL import Image, ImageOps

            pillow_heif.register_heif_opener()
            with Image.open(BytesIO(raw_bytes)) as img:
                img = ImageOps.exif_transpose(img)
                if max(img.size) > MAX_IMAGE_EDGE:
                    img.thumbnail((MAX_IMAGE_EDGE, MAX_IMAGE_EDGE), Image.Resampling.LANCZOS)
                buf = BytesIO()
                img.convert("RGB").save(buf, format="JPEG", quality=88, optimize=True)
                return buf.getvalue(), "image/jpeg"
        except Exception as exc:
            raise ExtractionError("Could not decode HEIC/HEIF image.", status_code=400) from exc

    if resolved not in SUPPORTED_MIMES:
        raise ExtractionError(
            f"Unsupported file type '{resolved or 'unknown'}'. Use PNG, JPEG, WebP, GIF, HEIC, or PDF.",
            status_code=400,
        )

    if resolved in {"image/jpeg", "image/png", "image/webp"} and len(raw_bytes) > 4 * 1024 * 1024:
        try:
            from PIL import Image, ImageOps

            with Image.open(BytesIO(raw_bytes)) as img:
                img = ImageOps.exif_transpose(img)
                if max(img.size) > MAX_IMAGE_EDGE:
                    img.thumbnail((MAX_IMAGE_EDGE, MAX_IMAGE_EDGE), Image.Resampling.LANCZOS)
                    buf = BytesIO()
                    fmt = "PNG" if resolved == "image/png" else ("WEBP" if resolved == "image/webp" else "JPEG")
                    if fmt == "JPEG":
                        img.convert("RGB").save(buf, format="JPEG", quality=88, optimize=True)
                    else:
                        img.save(buf, format=fmt)
                    return buf.getvalue(), resolved
        except Exception:
            pass
    return raw_bytes, resolved


def extract_pdf_text_local(raw_bytes: bytes, *, max_pages: int = 40, max_chars: int = 100_000) -> str:
    """Extract readable text from an uploaded charity Annual Report or Form 990 PDF 100% locally."""
    try:
        from pypdf import PdfReader

        reader = PdfReader(BytesIO(raw_bytes))
        chunks: list[str] = []
        total = 0
        for idx, page in enumerate(reader.pages[:max_pages]):
            txt = (page.extract_text() or "").strip()
            if not txt:
                continue
            header = f"\n--- Page {idx + 1} ---\n"
            chunks.append(header + txt)
            total += len(header) + len(txt)
            if total >= max_chars:
                break
        return scrub_text("\n".join(chunks))[:max_chars]
    except Exception as exc:
        logger.warning("Local PDF text extraction failed: %s", exc)
        return ""


def extract_donation_receipt(
    settings: Settings,
    raw_bytes: bytes,
    *,
    mime_type: str = "",
    filename: str = "",
) -> dict[str, Any]:
    """Use Gemini multimodal API to parse a charity tax receipt or DAF confirmation screenshot/PDF."""
    if not settings.gemini_api_key:
        raise ExtractionError("GEMINI_API_KEY is not configured for multimodal receipt extraction.", status_code=503)

    prepared, resolved_mime = _prepare_bytes(raw_bytes, mime_type, filename)
    b64 = base64.b64encode(prepared).decode("ascii")
    prompt = (
        "Extract charitable donation or DAF contribution fields from this receipt or confirmation. "
        "Do NOT include personal street addresses, account numbers, emails, or phone numbers in memo. "
        "Return strict JSON matching the schema."
    )
    body = {
        "contents": [
            {
                "parts": [
                    {"text": prompt},
                    {"inline_data": {"mime_type": resolved_mime, "data": b64}},
                ]
            }
        ],
        "generationConfig": {
            "temperature": 0.1,
            "responseMimeType": "application/json",
            "responseSchema": RECEIPT_SCHEMA,
        },
    }
    try:
        resp = requests.post(
            f"{GEMINI_API_BASE}/{GEMINI_MODEL}:generateContent",
            params={"key": settings.gemini_api_key},
            json=body,
            timeout=35.0,
        )
    except requests.RequestException as exc:
        raise ExtractionError("Failed to contact Gemini API for receipt extraction.", status_code=503) from exc

    if resp.status_code != 200:
        raise ExtractionError(f"Gemini extraction returned HTTP {resp.status_code}.", status_code=502)

    try:
        data = resp.json()
        text = data["candidates"][0]["content"]["parts"][0]["text"]
        parsed = json.loads(text)
    except Exception as exc:
        raise ExtractionError("Could not parse structured receipt response.", status_code=502) from exc

    tx_dt = str(parsed.get("tx_date") or "").strip()[:10]
    if tx_dt and not _ISO_DATE_RE.match(tx_dt):
        tx_dt = ""
    elif tx_dt:
        try:
            date.fromisoformat(tx_dt)
        except ValueError:
            tx_dt = ""

    amt_raw = parsed.get("amount_usd")
    amt = round(abs(float(amt_raw)), 2) if amt_raw not in (None, "") else None
    sh_raw = parsed.get("shares")
    shares = round(abs(float(sh_raw)), 6) if sh_raw not in (None, "") else None

    return {
        "entry_kind": "contribution" if parsed.get("entry_kind") == "contribution" else "grant",
        "tx_date": tx_dt,
        "org_name": scrub_text(str(parsed.get("org_name") or ""))[:160],
        "ein": normalize_ein(parsed.get("ein")),
        "amount_usd": amt,
        "channel": parsed.get("channel") if parsed.get("channel") in {"daf", "direct", "employer_match"} else "daf",
        "designation": scrub_text(str(parsed.get("designation") or ""))[:300],
        "symbol": str(parsed.get("symbol") or "").strip().upper()[:20],
        "shares": shares,
        "memo": scrub_text(str(parsed.get("memo") or ""))[:400],
    }
