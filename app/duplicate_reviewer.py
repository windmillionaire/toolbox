from __future__ import annotations

import json
import logging
import time
from typing import Any

import requests

from app.config import Settings
from app.parsers import scrub_text

logger = logging.getLogger("spending_tracker.duplicate_reviewer")

HELIUM_MODEL = "gemini-helium"
GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
MAX_BATCH_SIZE = 25

VALID_VERDICTS: frozenset[str] = frozenset({"likely_duplicate", "not_duplicate"})
VALID_CONFIDENCES: frozenset[str] = frozenset({"high", "medium", "low"})

DUPLICATE_REVIEW_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "decisions": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "pair_key": {
                        "type": "STRING",
                        "description": "Exact pair_key string copied from the input candidate.",
                    },
                    "verdict": {
                        "type": "STRING",
                        "enum": ["likely_duplicate", "not_duplicate"],
                    },
                    "confidence": {
                        "type": "STRING",
                        "enum": ["high", "medium", "low"],
                    },
                    "reason": {
                        "type": "STRING",
                        "description": "Concise 1-sentence factual explanation (under 110 chars) citing concrete evidence.",
                    },
                },
                "required": ["pair_key", "verdict", "confidence", "reason"],
            },
        },
    },
    "required": ["decisions"],
}


class DuplicateReviewError(RuntimeError):
    """Raised when Gemini Helium duplicate screening fails transiently or returns invalid output."""


def _is_manual_tx(tx: dict[str, Any]) -> bool:
    if str(tx.get("source_type") or "").upper() == "MANUAL":
        return True
    return str(tx.get("tx_fingerprint") or "").startswith("manual:")


def _serialize_tx_for_helium(tx: dict[str, Any]) -> dict[str, Any]:
    return {
        "tx_date": str(tx.get("tx_date") or ""),
        "account_name": str(tx.get("account_name") or ""),
        "merchant_name": scrub_text(str(tx.get("merchant_name") or ""))[:120],
        "raw_description": scrub_text(str(tx.get("raw_description") or ""))[:220],
        "amount_usd": round(float(tx.get("amount_usd") or 0.0), 2),
        "category_name": str(tx.get("category_name") or ""),
        "memo": scrub_text(str(tx.get("memo") or ""))[:200],
        "is_manual": _is_manual_tx(tx),
        "check_number": str(tx.get("check_number") or ""),
    }


def _candidate_tx_pair(candidate: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    if candidate.get("kind") == "manual_vs_csv":
        return candidate.get("manual_tx") or {}, candidate.get("imported_tx") or {}
    return candidate.get("first_tx") or {}, candidate.get("second_tx") or {}


def _build_duplicate_prompt(batch: list[dict[str, Any]]) -> str:
    payload_items: list[dict[str, Any]] = []
    for cand in batch:
        tx_a, tx_b = _candidate_tx_pair(cand)
        payload_items.append(
            {
                "pair_key": cand["pair_key"],
                "kind": cand.get("kind") or "double_charge",
                "amount_usd": round(float(cand.get("amount_usd") or 0.0), 2),
                "day_diff": int(cand.get("day_diff") or 0),
                "merchant_tx_count": int(cand.get("merchant_tx_count") or 0),
                "same_amount_count": int(cand.get("same_amount_count") or 0),
                "tx_a": _serialize_tx_for_helium(tx_a),
                "tx_b": _serialize_tx_for_helium(tx_b),
            }
        )

    candidates_json = json.dumps(payload_items, indent=2)
    return f"""You are a conservative, precision-first financial ledger auditor screening candidate duplicate transactions before they are shown to a user in Quick Triage.

Your job is to PREVENT false positives and ONLY flag genuine accidental double billings or true manual-vs-CSV purchase collisions.

Strict rules:
1. NEVER return `likely_duplicate` if the two rows have different transaction/ticket/confirmation/trace/ACH/order/check IDs, different account masks, or different recipients/payees/locations.
2. NEVER return `likely_duplicate` for habitual repeat spending at local corner markets, grocery/liquor/convenience stores, cafes, restaurants, bars, bakeries, or pharmacies — especially when `merchant_tx_count` is high (frequent merchant) or the two purchases are on consecutive days (`day_diff == 1`) for an ordinary retail/food/drink amount.
3. NEVER return `likely_duplicate` for digital rentals/ebooks/app-store purchases, transit/toll/parking auto-reloads, cloud/API credit top-ups, multi-ticket travel bookings, or contractor/payroll batch payouts.
4. For `double_charge` (two imported rows): ONLY return `likely_duplicate` with `high` or `medium` confidence when the evidence strongly points to an accidental billing error (e.g., identical rare/non-habitual merchant, substantial or unusual non-habitual charge, same day or unmistakable duplicate invoice/subscription/service billing).
5. For `manual_vs_csv` (one manual entry vs one imported bank row): return `likely_duplicate` with `high` or `medium` confidence when the manual entry clearly represents the same real-world purchase that later posted on the bank/card CSV (matching amount, merchant/context, and plausible settlement delay). Return `not_duplicate` if they appear to be distinct purchases.
6. When uncertain or borderline, ALWAYS return `verdict: "not_duplicate"`. Precision beats recall.
7. Return exactly one decision per input `pair_key` (copy `pair_key` verbatim). Keep `reason` under 110 characters and cite concrete evidence (e.g. "Frequent corner market (168 txs), likely separate next-day visit").

Candidates to screen:
{candidates_json}

Return strictly valid JSON matching the schema."""


class GeminiDuplicateReviewer:
    """Direct Gemini Helium REST screener for Quick Triage duplicate candidates."""

    def __init__(
        self,
        settings: Settings,
        *,
        model: str = HELIUM_MODEL,
        timeout_seconds: float = 25.0,
        batch_size: int = MAX_BATCH_SIZE,
    ) -> None:
        self.settings = settings
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.batch_size = max(1, min(MAX_BATCH_SIZE, int(batch_size)))

    @property
    def is_configured(self) -> bool:
        return bool(self.settings.gemini_api_key.strip())

    def review_candidates(self, candidates: list[dict[str, Any]]) -> dict[str, Any]:
        if not candidates:
            return {
                "reviews": [],
                "model": self.model,
                "usage": {"input_tokens": 0, "output_tokens": 0, "thinking_tokens": 0},
                "duration_seconds": 0.0,
            }

        api_key = self.settings.gemini_api_key.strip()
        if not api_key:
            raise DuplicateReviewError("GEMINI_API_KEY is not configured.")

        started = time.monotonic()
        all_reviews: list[dict[str, Any]] = []
        total_in = 0
        total_out = 0
        total_think = 0

        for idx in range(0, len(candidates), self.batch_size):
            batch = candidates[idx : idx + self.batch_size]
            batch_reviews, batch_usage = self._review_batch(batch, api_key=api_key)
            all_reviews.extend(batch_reviews)
            total_in += batch_usage["input_tokens"]
            total_out += batch_usage["output_tokens"]
            total_think += batch_usage["thinking_tokens"]

        elapsed = round(max(0.0, time.monotonic() - started), 2)
        return {
            "reviews": all_reviews,
            "model": self.model,
            "usage": {
                "input_tokens": total_in,
                "output_tokens": total_out,
                "thinking_tokens": total_think,
            },
            "duration_seconds": elapsed,
        }

    def _review_batch(
        self,
        batch: list[dict[str, Any]],
        *,
        api_key: str,
    ) -> tuple[list[dict[str, Any]], dict[str, int]]:
        prompt = _build_duplicate_prompt(batch)
        payload = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseSchema": DUPLICATE_REVIEW_RESPONSE_SCHEMA,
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
            logger.warning("Gemini Helium duplicate screening request failed: %s", exc)
            raise DuplicateReviewError(f"Could not reach Gemini Helium: {exc}") from exc

        if not resp.ok:
            detail = ""
            try:
                err_obj = resp.json().get("error") or {}
                detail = str(err_obj.get("message") or "").strip()
            except ValueError:
                detail = resp.text.strip()[:200]
            logger.warning("Gemini Helium duplicate screening returned %s: %s", resp.status_code, detail)
            raise DuplicateReviewError(
                detail or f"Gemini Helium duplicate screening failed (HTTP {resp.status_code})."
            )

        try:
            body = resp.json()
            cand_list = body.get("candidates") or []
            parts = ((cand_list[0].get("content") or {}).get("parts") or []) if cand_list else []
            text_part = ""
            for part in parts:
                if not isinstance(part, dict) or part.get("thought"):
                    continue
                if isinstance(part.get("text"), str) and part["text"].strip():
                    text_part = part["text"].strip()
                    break
            if not text_part:
                raise DuplicateReviewError("Gemini Helium returned an empty duplicate-screening response.")
            parsed = json.loads(text_part)
        except DuplicateReviewError:
            raise
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            logger.warning("Failed to parse Gemini Helium duplicate JSON: %s", exc)
            raise DuplicateReviewError("Could not parse structured duplicate verdicts from Gemini Helium.") from exc

        raw_decisions = parsed.get("decisions") if isinstance(parsed, dict) else None
        if not isinstance(raw_decisions, list):
            raise DuplicateReviewError("Gemini Helium response missing 'decisions' array.")

        by_key = {c["pair_key"]: c for c in batch}
        seen: set[str] = set()
        reviews: list[dict[str, Any]] = []
        for dec in raw_decisions:
            if not isinstance(dec, dict):
                continue
            pkey = str(dec.get("pair_key") or "").strip()
            if not pkey or pkey in seen or pkey not in by_key:
                continue
            seen.add(pkey)
            cand = by_key[pkey]
            verdict = str(dec.get("verdict") or "not_duplicate").strip().lower()
            if verdict not in VALID_VERDICTS:
                verdict = "not_duplicate"
            confidence = str(dec.get("confidence") or "low").strip().lower()
            if confidence not in VALID_CONFIDENCES:
                confidence = "low"
            reason = " ".join(str(dec.get("reason") or "").strip().split())[:220]
            tx_ids = cand.get("tx_ids") or []
            tx_a_id = str(tx_ids[0]) if len(tx_ids) >= 1 else ""
            tx_b_id = str(tx_ids[1]) if len(tx_ids) >= 2 else ""
            reviews.append(
                {
                    "pair_key": pkey,
                    "kind": str(cand.get("kind") or "double_charge"),
                    "tx_a_id": tx_a_id,
                    "tx_b_id": tx_b_id,
                    "content_hash": str(cand.get("content_hash") or ""),
                    "verdict": verdict,
                    "confidence": confidence,
                    "reason": reason,
                    "model": self.model,
                }
            )

        if not reviews:
            raise DuplicateReviewError("Gemini Helium returned no matching duplicate decisions for batch.")

        raw_usage = body.get("usageMetadata") or {}
        usage = {
            "input_tokens": int(raw_usage.get("promptTokenCount") or 0),
            "output_tokens": int(raw_usage.get("candidatesTokenCount") or 0),
            "thinking_tokens": int(raw_usage.get("thoughtsTokenCount") or 0),
        }
        return reviews, usage
