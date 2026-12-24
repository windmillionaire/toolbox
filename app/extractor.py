from __future__ import annotations

import base64
import io
import json
import logging
import math
import re
from typing import Any

import requests

from app.config import Settings
from app.privacy import mask_account_number

logger = logging.getLogger("portfolio_planner.extractor")

HELIUM_MODEL = "gemini-helium"
MAX_EXTRACT_BYTES = 12 * 1024 * 1024  # 12 MB
SUPPORTED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".heic", ".heif"}

_EXT_TO_MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".heic": "image/heic",
    ".heif": "image/heif",
}

_CASH_TICKERS = {
    "CASH",
    "SPAXX",
    "FDRXX",
    "FZFXX",
    "VMFXX",
    "VMMXX",
    "SWVXX",
    "SNAXX",
    "TTTXX",
    "CORE",
    "USD",
    "MMF",
}


class ExtractionError(RuntimeError):
    """Raised when screenshot extraction cannot complete."""

    def __init__(self, message: str, *, status_code: int = 502) -> None:
        super().__init__(message)
        self.status_code = status_code


def normalize_screenshot_bytes(
    raw_bytes: bytes,
    filename: str = "screenshot.png",
    content_type: str = "",
) -> tuple[bytes, str]:
    """Validate screenshot upload and transcode HEIC/HEIF to PNG for Gemini vision."""
    if not raw_bytes:
        raise ExtractionError("Uploaded screenshot is empty.", status_code=400)
    if len(raw_bytes) > MAX_EXTRACT_BYTES:
        raise ExtractionError("Screenshot exceeds 12 MB limit.", status_code=413)

    ext = ""
    if filename and "." in filename:
        ext = "." + filename.rsplit(".", 1)[-1].lower()
    ct = (content_type or "").split(";")[0].strip().lower()

    if ext in _EXT_TO_MIME:
        mime = _EXT_TO_MIME[ext]
    elif ct.startswith("image/"):
        mime = ct
    else:
        raise ExtractionError(
            f"Unsupported image format ({ext or ct or 'unknown'}). Use PNG, JPG, WebP, GIF, or HEIC.",
            status_code=400,
        )

    if mime in {"image/heic", "image/heif"} or ext in {".heic", ".heif"}:
        try:
            import pillow_heif
            from PIL import Image, ImageOps

            pillow_heif.register_heif_opener()
            with Image.open(io.BytesIO(raw_bytes)) as img:
                converted = ImageOps.exif_transpose(img).convert("RGB")
                buf = io.BytesIO()
                converted.save(buf, format="PNG")
                return buf.getvalue(), "image/png"
        except Exception as exc:
            logger.warning("HEIC conversion failed: %s", exc)
            raise ExtractionError("Failed to decode HEIC/HEIF screenshot.", status_code=400) from exc

    return raw_bytes, mime


_EXTRACTION_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "account_name": {"type": "STRING"},
        "institution": {"type": "STRING"},
        "account_mask": {"type": "STRING"},
        "as_of_date": {"type": "STRING"},
        "notes": {"type": "STRING"},
        "holdings": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "ticker": {"type": "STRING"},
                    "name": {"type": "STRING"},
                    "shares": {"type": "NUMBER", "nullable": True},
                    "price_usd": {"type": "NUMBER", "nullable": True},
                    "market_value_usd": {"type": "NUMBER", "nullable": True},
                    "cost_basis_usd": {"type": "NUMBER", "nullable": True},
                    "is_cash": {"type": "BOOLEAN"},
                    "has_short_term_lots": {"type": "BOOLEAN"},
                },
            },
        },
    },
    "required": ["holdings"],
}


_SYSTEM_PROMPT = """You are a financial document & brokerage screenshot extractor.
Extract portfolio holdings visible in the provided brokerage screenshot or position detail image.

Rules:
- Extract EVERY visible holding row (stocks, ETFs, mutual funds, bonds, money market, cash sweep).
- Omit summary/total rows (e.g. "Account Total", "Total Portfolio", "Pending Activity").
- ticker: uppercase symbol (e.g. "VTI", "MSFT", "SPAXX", or "" if cash/unnamed). Strip trailing "**" markers.
- name: clean security description (if only a ticker is shown, repeat the ticker as name).
- shares: quantity/shares as a decimal number if visible, else null.
- price_usd: per-share price in USD if visible, else null.
- market_value_usd: current market value / balance in USD (positive number; omit commas/currency signs).
- cost_basis_usd: total cost basis in USD (NOT per-share average cost; if only avg cost per share and shares are shown, multiply shares * avg cost). Use null if cost basis is not shown.
- is_cash: true for cash balances, settlement funds, or money-market funds (e.g. SPAXX, VMFXX, SWVXX, Core Cash).
- has_short_term_lots: true only if explicitly labeled as short-term (<1 year).
- account_name / institution / as_of_date (YYYY-MM-DD): include if clearly shown, otherwise "".
- account_mask: include ONLY the last 4 digits masked as "****1234" if shown, NEVER full account numbers or SSNs.
- NEVER fabricate numbers that are not visible or directly computable from visible fields.
"""


def _safe_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    if isinstance(val, (int, float)):
        f = float(val)
        return f if math.isfinite(f) else None
    cleaned = re.sub(r"[^0-9.\-]", "", str(val))
    if not cleaned or cleaned in {"-", ".", "-."}:
        return None
    try:
        f = float(cleaned)
        return f if math.isfinite(f) else None
    except ValueError:
        return None


def _normalize_date(raw: Any) -> str:
    s = str(raw or "").strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}$", s):
        return s
    return ""


def _normalize_extracted_payload(raw: dict[str, Any]) -> dict[str, Any]:
    raw_holdings = raw.get("holdings")
    if not isinstance(raw_holdings, list):
        raw_holdings = []

    holdings: list[dict[str, Any]] = []
    for item in raw_holdings:
        if not isinstance(item, dict):
            continue
        raw_ticker = re.sub(r"[^A-Za-z0-9.\-]", "", str(item.get("ticker") or "").strip()).upper()[:16]
        name = str(item.get("name") or "").strip()[:160]
        shares = _safe_float(item.get("shares"))
        price = _safe_float(item.get("price_usd"))
        value = _safe_float(item.get("market_value_usd"))
        basis = _safe_float(item.get("cost_basis_usd"))

        if value is None and shares is not None and price is not None:
            value = round(shares * price, 2)
        if price is None and value is not None and shares is not None and shares > 0:
            price = round(value / shares, 4)

        if not raw_ticker and not name and value is None:
            continue

        is_cash = bool(item.get("is_cash"))
        lower_name = name.lower()
        if raw_ticker in _CASH_TICKERS or any(
            kw in lower_name for kw in ("money market", "cash sweep", "settlement fund", "core account")
        ):
            is_cash = True
        if is_cash and not name:
            name = raw_ticker or "Cash / Money Market"
        if not name:
            name = raw_ticker or "Holding"

        holdings.append(
            {
                "ticker": raw_ticker,
                "name": name,
                "shares": round(shares, 6) if shares is not None else None,
                "price_usd": round(price, 4) if price is not None else None,
                "market_value_usd": round(value, 2) if value is not None else 0.0,
                "cost_basis_usd": round(basis, 2) if basis is not None else None,
                "is_cash": is_cash,
                "has_short_term_lots": bool(item.get("has_short_term_lots")),
            }
        )

    raw_mask = str(raw.get("account_mask") or "").strip()
    masked = mask_account_number(raw_mask) if raw_mask else ""

    return {
        "account_name": str(raw.get("account_name") or "").strip()[:120],
        "institution": str(raw.get("institution") or "").strip()[:80],
        "account_mask": masked,
        "as_of_date": _normalize_date(raw.get("as_of_date")),
        "notes": str(raw.get("notes") or "").strip()[:400],
        "holdings": holdings,
    }


def _extract_json_text(text: str) -> dict[str, Any]:
    cleaned = (text or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(cleaned[start : end + 1])
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    raise ExtractionError("Could not parse structured holdings JSON from Gemini response.", status_code=502)


class GeminiHoldingExtractor:
    """Fast multimodal brokerage screenshot extractor backed by Gemini Helium."""

    def __init__(self, settings: Settings, *, model: str = HELIUM_MODEL, timeout: int = 60) -> None:
        self.settings = settings
        self.model = model
        self.timeout = timeout

    def extract(
        self,
        *,
        raw_bytes: bytes,
        mime_type: str,
        mode: str = "table",
    ) -> dict[str, Any]:
        api_key = (self.settings.gemini_api_key or "").strip()
        if not api_key:
            raise ExtractionError(
                "Screenshot extraction is unavailable because GEMINI_API_KEY is not configured on this server.",
                status_code=503,
            )

        hint = (
            "Extract the primary holding shown in this screenshot for prefilling a single holding form (if multiple holdings are visible, include all of them in order with the most prominent first)."
            if mode == "single"
            else "Extract all brokerage holding rows visible in this screenshot."
        )

        body: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": _SYSTEM_PROMPT}]},
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"text": hint},
                        {
                            "inline_data": {
                                "mime_type": mime_type,
                                "data": base64.b64encode(raw_bytes).decode("ascii"),
                            }
                        },
                    ],
                }
            ],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseSchema": _EXTRACTION_SCHEMA,
                "temperature": 0.1,
                "thinkingConfig": {"thinkingLevel": "LOW"},
            },
        }

        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        try:
            resp = requests.post(
                url,
                headers={
                    "x-goog-api-key": api_key,
                    "Content-Type": "application/json",
                },
                json=body,
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            logger.warning("Gemini screenshot extraction request error: %s", exc)
            raise ExtractionError(f"Could not reach Gemini API: {exc}", status_code=502) from exc

        if resp.status_code >= 400:
            err_msg = ""
            try:
                err_msg = str(resp.json().get("error", {}).get("message") or "")
            except Exception:
                err_msg = resp.text[:240]
            logger.warning("Gemini screenshot extraction HTTP %s: %s", resp.status_code, err_msg)
            raise ExtractionError(
                f"Screenshot extraction failed (HTTP {resp.status_code}): {err_msg or 'upstream error'}",
                status_code=502,
            )

        data = resp.json()
        candidates = data.get("candidates") or []
        text_parts: list[str] = []
        if candidates and isinstance(candidates[0], dict):
            content = candidates[0].get("content") or {}
            for part in content.get("parts") or []:
                if isinstance(part, dict) and part.get("text"):
                    text_parts.append(str(part["text"]))

        raw_text = "\n".join(text_parts).strip()
        if not raw_text:
            raise ExtractionError("Gemini returned an empty response for this screenshot.", status_code=502)

        parsed = _extract_json_text(raw_text)
        normalized = _normalize_extracted_payload(parsed)

        meta = data.get("usageMetadata") or {}
        usage = {
            "input_tokens": int(meta.get("promptTokenCount") or 0),
            "output_tokens": int(meta.get("candidatesTokenCount") or 0),
            "cached_tokens": int(meta.get("cachedContentTokenCount") or 0),
            "total_tokens": int(meta.get("totalTokenCount") or 0),
        }
        return {
            "extracted": normalized,
            "model": self.model,
            "usage": usage,
        }
