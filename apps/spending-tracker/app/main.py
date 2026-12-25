from __future__ import annotations

import asyncio
import csv
import hmac
import io
import json
import logging
import re
import threading
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.agent_runner import DockerAgyRunner
from app.analytics import _detect_duplicate_candidates, compute_overview, find_cross_account_transfer_matches
from app.auth import SESSION_COOKIE, SESSION_MAX_AGE, AuthError, TokenSigner, verify_google_credential
from app.config import Settings, get_suite_apps_for_user, load_settings
from app.db import Database, new_id
from app.duplicate_reviewer import DuplicateReviewError, GeminiDuplicateReviewer
from app.extractor import HELIUM_MODEL, MAX_EXTRACT_BYTES, ExtractionError, GeminiReceiptExtractor
from app.parsers import (
    classify_transaction,
    is_generic_rule_pattern,
    normalize_merchant,
    parse_transactions_csv,
    scrub_text,
)
from app.portfolio_bridge import fetch_portfolio_context
from app.prompts import (
    StreamingProposalSanitizer,
    build_advisor_prompt,
    extract_proposals_from_response,
)
from app.tz import resolve_request_tz, today_in_tz, today_iso_in_tz

logger = logging.getLogger("spending_tracker.main")

STATIC_DIR = Path(__file__).resolve().parent / "static"
MAX_UPLOAD_BYTES = 20 * 1024 * 1024


# ── Pydantic Request Models ───────────────────────────────────────────────────


class GoogleAuthRequest(BaseModel):
    credential: str


class DevLoginRequest(BaseModel):
    email: str = ""


class AccountCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    institution: str = Field(default="Chase", max_length=80)
    account_mask: str = Field(default="", max_length=24)
    account_type: str = Field(default="checking")
    entity_scope: str = Field(default="personal")
    notes: str = Field(default="", max_length=400)


class AccountUpdateRequest(BaseModel):
    name: str | None = None
    institution: str | None = None
    account_mask: str | None = None
    account_type: str | None = None
    entity_scope: str | None = None
    notes: str | None = None
    archived: bool | None = None


class CategoryCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    entity_scope: str = Field(default="personal")
    color: str = Field(default="#64748b", max_length=24)


class CategoryUpdateRequest(BaseModel):
    name: str | None = None
    entity_scope: str | None = None
    color: str | None = None
    sort_order: int | None = None


class RuleUpsertRequest(BaseModel):
    pattern: str = Field(..., min_length=2, max_length=120)
    match_type: str = Field(default="contains")
    account_scope: str = Field(default="any")
    clean_merchant: str = Field(default="", max_length=120)
    category_id: str | None = None
    category_slug: str = ""
    flow_kind: str = ""
    entity_scope: str = ""
    is_one_off: bool | None = None
    priority: int = 100
    apply_to_existing: bool = True


class TransactionCreateRequest(BaseModel):
    account_id: str = Field(..., min_length=1)
    tx_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    merchant_name: str = Field(..., min_length=1, max_length=140)
    amount_usd: float
    flow_kind: str = Field(default="expense")
    entity_scope: str = Field(default="")
    category_id: str | None = None
    is_one_off: bool = False
    memo: str = Field(default="", max_length=400)
    raw_description: str = Field(default="", max_length=300)


class TransactionUpdateRequest(BaseModel):
    category_id: str | None = None
    merchant_name: str | None = None
    flow_kind: str | None = None
    transfer_subtype: str | None = None
    entity_scope: str | None = None
    is_one_off: bool | None = None
    triage_reviewed: bool | None = None
    memo: str | None = None
    save_as_rule: bool = False
    rule_pattern: str = ""


class TransactionBulkUpdateRequest(BaseModel):
    tx_ids: list[str] = Field(..., min_length=1)
    category_id: str | None = None
    flow_kind: str | None = None
    entity_scope: str | None = None
    is_one_off: bool | None = None
    triage_reviewed: bool | None = None
    memo: str | None = None


class TriageDismissRequest(BaseModel):
    tx_ids: list[str] = Field(default_factory=list)
    pair_key: str = ""
    kind: str = ""


class SettingsUpdateRequest(BaseModel):
    opaque_threshold_usd: float | None = Field(default=None, ge=0.0, le=100000.0)
    llc_label: str | None = Field(default=None, max_length=40)
    life_notes: str | None = Field(default=None, max_length=16000)


class CategorizeApplyItem(BaseModel):
    merchant_key: str
    clean_name: str = ""
    flow_kind: str = "expense"
    category_slug: str = ""
    entity_scope: str = "personal"
    rule_pattern: str = ""
    save_rule: bool = True


class CategorizeApplyRequest(BaseModel):
    items: list[CategorizeApplyItem]


class ChatStreamRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=32000)
    thread_id: str = ""
    scope: str = "combined"
    timeframe: str = "12m"
    year: int | None = None
    month: str = ""
    context: dict[str, Any] = Field(default_factory=dict)


class ClearDataRequest(BaseModel):
    scope: str = "sample"  # "sample" | "all"


# ── Helpers ───────────────────────────────────────────────────────────────────


def _touch_activity(settings: Settings) -> None:
    try:
        p = settings.activity_touch_path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.touch(exist_ok=True)
    except OSError:
        pass


def _sse(event_type: str, payload: dict[str, Any]) -> str:
    return f"event: {event_type}\ndata: {json.dumps(payload)}\n\n"


def _reconcile_user_transfers(db: Database, user_id: str) -> dict[str, int]:
    """Automatically match cross-account transfers (e.g. Schwab Electronic Withdrawal <-> Chase) 1-to-1."""
    accounts = db.list_accounts(user_id, include_archived=True)
    all_txs = db.list_transactions(user_id, limit=25000)
    pairs = find_cross_account_transfer_matches(all_transactions=all_txs, accounts=accounts)
    pairs_updated = 0
    txs_updated = 0

    for m in pairs:
        out_tx = m["out_tx"]
        in_tx = m["in_tx"]
        out_acc = m["out_account"]
        in_acc = m["in_account"]
        subtype = m["subtype"]
        pair_changed = False

        for tx, note in (
            (out_tx, f"Matched transfer -> {in_acc['name']}"),
            (in_tx, f"Matched transfer <- {out_acc['name']}"),
        ):
            needs_update = (
                tx.get("flow_kind") != "transfer"
                or (tx.get("transfer_subtype") or "") != subtype
                or tx.get("category_id") is not None
            )
            if needs_update:
                patch: dict[str, Any] = {
                    "flow_kind": "transfer",
                    "transfer_subtype": subtype,
                    "category_id": None,
                    "triage_reviewed": True,
                }
                if not (tx.get("memo") or "").strip():
                    patch["memo"] = note
                txs_updated += db.bulk_update_transactions(
                    user_id,
                    [tx["id"]],
                    patch,
                    mark_manual=False,
                    categorized_by="transfer_match",
                )
                pair_changed = True
        if pair_changed:
            pairs_updated += 1

    if txs_updated > 0:
        db.prune_resolved_ai_suggestions(user_id)
    return {
        "total_pairs_found": len(pairs),
        "pairs_newly_matched": pairs_updated,
        "transactions_updated": txs_updated,
    }


def _reapply_rules_to_user_transactions(db: Database, user_id: str, *, include_locked: bool = False) -> int:
    accounts_by_id = {a["id"]: a for a in db.list_accounts(user_id, include_archived=True)}
    categories = db.list_categories(user_id)
    cat_by_slug = {c["slug"]: c for c in categories}
    cat_by_id = {c["id"]: c for c in categories}
    rules = db.list_rules(user_id)
    txs = db.list_transactions(user_id, limit=25000)
    updated = 0
    for t in txs:
        if t.get("manual_lock") and not include_locked:
            continue
        acct = accounts_by_id.get(t["account_id"])
        if not acct:
            continue
        res = classify_transaction(
            raw_description=t["raw_description"],
            merchant_name=t["merchant_name"],
            merchant_key=t["merchant_key"],
            amount_usd=float(t["amount_usd"]),
            source_category=t.get("source_category") or "",
            source_type=t.get("source_type") or "",
            check_number=t.get("check_number") or "",
            account=acct,
            rules=rules,
            cat_by_slug=cat_by_slug,
            cat_by_id=cat_by_id,
        )
        # Never let single-row heuristics overwrite cross-account transfer matches
        # (unless an explicit merchant rule matched), and never downgrade AI-approved rows to uncategorized.
        if t.get("categorized_by") == "transfer_match" and res["categorized_by"] != "rule":
            continue
        if t.get("categorized_by") == "ai" and res["categorized_by"] == "uncategorized":
            continue
        changed = (
            res["category_id"] != t.get("category_id")
            or res["flow_kind"] != t.get("flow_kind")
            or res["transfer_subtype"] != (t.get("transfer_subtype") or "")
            or res["entity_scope"] != t.get("entity_scope")
            or res["merchant_name"] != t.get("merchant_name")
            or res["is_one_off"] != bool(t.get("is_one_off"))
        )
        if changed:
            db.bulk_update_transactions(
                user_id,
                [t["id"]],
                {
                    "category_id": res["category_id"],
                    "flow_kind": res["flow_kind"],
                    "transfer_subtype": res["transfer_subtype"],
                    "entity_scope": res["entity_scope"],
                    "merchant_name": res["merchant_name"],
                    "is_one_off": res["is_one_off"],
                },
                mark_manual=False,
                categorized_by=res["categorized_by"],
            )
            updated += 1
    return updated


def _collect_uncategorized_merchant_groups(db: Database, user_id: str) -> list[dict[str, Any]]:
    """Group all uncategorized expense/refund transactions into scrubbed unique merchant entries."""
    txs = db.list_transactions(user_id, only_uncategorized=True, limit=10000)
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    for t in txs:
        mkey = t.get("merchant_key") or t.get("merchant_name") or "UNKNOWN"
        scope = t.get("entity_scope") or "personal"
        gkey = (mkey, scope)
        entry = groups.get(gkey)
        if not entry:
            entry = {
                "merchant_key": mkey,
                "entity_scope": scope,
                "sample_description": scrub_text(t["raw_description"])[:140],
                "current_name": scrub_text(t.get("merchant_name") or "")[:80],
                "source_type": t.get("source_type") or "",
                "source_category": t.get("source_category") or "",
                "account_type": t.get("account_type") or "checking",
                "tx_count": 0,
                "total_usd": 0.0,
                "sample_amounts": [],
                "is_opaque": bool(t.get("is_opaque")),
            }
            groups[gkey] = entry
        entry["tx_count"] += 1
        entry["total_usd"] = round(entry["total_usd"] + abs(float(t["amount_usd"])), 2)
        if len(entry["sample_amounts"]) < 4:
            entry["sample_amounts"].append(round(float(t["amount_usd"]), 2))

    # Prioritize highest dollar volume first
    return sorted(groups.values(), key=lambda g: (g["total_usd"], g["tx_count"]), reverse=True)


def _write_sanitized_advisor_workspace(
    ws_dir: Path,
    *,
    all_transactions: list[dict[str, Any]],
    overview: dict[str, Any],
    accounts: list[dict[str, Any]],
    categories: list[dict[str, Any]],
    rules: list[dict[str, Any]],
    user_settings: dict[str, Any],
    portfolio_context: dict[str, Any] | None,
) -> None:
    ws_dir.mkdir(parents=True, exist_ok=True)
    # 1. Sanitized transactions CSV for exact Python/pandas/csv queries
    csv_buf = io.StringIO()
    writer = csv.writer(csv_buf)
    writer.writerow(
        [
            "id",
            "tx_date",
            "account_name",
            "entity_scope",
            "flow_kind",
            "transfer_subtype",
            "amount_usd",
            "merchant_name",
            "merchant_key",
            "category_slug",
            "category_name",
            "is_one_off",
            "is_opaque",
            "memo",
            "raw_description",
        ]
    )
    for t in all_transactions:
        writer.writerow(
            [
                t["id"],
                t["tx_date"],
                t.get("account_name", ""),
                t.get("entity_scope", "personal"),
                t.get("flow_kind", "expense"),
                t.get("transfer_subtype", ""),
                f"{float(t.get('amount_usd') or 0.0):.2f}",
                scrub_text(t.get("merchant_name") or ""),
                t.get("merchant_key", ""),
                t.get("category_slug") or "",
                t.get("category_name") or "",
                "1" if t.get("is_one_off") else "0",
                "1" if t.get("is_opaque") else "0",
                scrub_text(t.get("memo") or ""),
                scrub_text(t.get("raw_description") or ""),
            ]
        )
    (ws_dir / "transactions.csv").write_text(csv_buf.getvalue(), encoding="utf-8")

    # 2. Structured spending + portfolio state JSON
    state = {
        "overview": overview,
        "accounts": [
            {
                "id": a["id"],
                "name": a["name"],
                "institution": a["institution"],
                "account_type": a["account_type"],
                "entity_scope": a["entity_scope"],
                "tx_count": a.get("tx_count", 0),
            }
            for a in accounts
        ],
        "categories": [
            {"id": c["id"], "slug": c["slug"], "name": c["name"], "entity_scope": c["entity_scope"]}
            for c in categories
        ],
        "rules_count": len(rules),
        "user_settings": user_settings,
        "portfolio_context": portfolio_context or {},
    }
    (ws_dir / "spending_state.json").write_text(json.dumps(state, indent=2), encoding="utf-8")


class DuplicateReviewManager:
    """Per-user non-blocking Gemini Helium duplicate screening manager with transient cooldown."""

    def __init__(
        self,
        db: Database,
        settings: Settings,
        reviewer: Any,
        *,
        enabled: bool,
        failure_cooldown_seconds: float = 60.0,
    ) -> None:
        self.db = db
        self.settings = settings
        self.reviewer = reviewer
        self.enabled = enabled
        self.failure_cooldown_seconds = max(1.0, float(failure_cooldown_seconds))
        self._state_lock = threading.Lock()
        self._user_locks: dict[str, threading.Lock] = {}
        self._scanning_counts: dict[str, int] = {}
        self._cooldown_until: dict[str, float] = {}

    def _get_user_lock(self, user_id: str) -> threading.Lock:
        with self._state_lock:
            lock = self._user_locks.get(user_id)
            if lock is None:
                lock = threading.Lock()
                self._user_locks[user_id] = lock
            return lock

    def is_scanning(self, user_id: str) -> bool:
        with self._state_lock:
            return self._scanning_counts.get(user_id, 0) > 0

    def _inc_scanning(self, user_id: str) -> None:
        self._scanning_counts[user_id] = self._scanning_counts.get(user_id, 0) + 1

    def _dec_scanning(self, user_id: str) -> None:
        cur = self._scanning_counts.get(user_id, 0)
        if cur <= 1:
            self._scanning_counts.pop(user_id, None)
        else:
            self._scanning_counts[user_id] = cur - 1

    def _set_cooldown(self, user_id: str) -> None:
        with self._state_lock:
            self._cooldown_until[user_id] = time.monotonic() + self.failure_cooldown_seconds

    def _clear_cooldown(self, user_id: str) -> None:
        with self._state_lock:
            self._cooldown_until.pop(user_id, None)

    def _find_unreviewed(
        self,
        user_id: str,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, dict[str, Any]]]:
        all_txs = self.db.list_transactions(user_id, limit=25000)
        candidates = _detect_duplicate_candidates(all_txs)
        existing = self.db.list_duplicate_reviews(user_id)
        unreviewed: list[dict[str, Any]] = []
        for cand in candidates:
            rev = existing.get(cand["pair_key"])
            if rev and str(rev.get("verdict") or "").lower() == "dismissed":
                continue
            if rev and str(rev.get("content_hash") or "") == cand["content_hash"]:
                continue
            unreviewed.append(cand)
        return candidates, unreviewed, existing

    def _screen_locked(self, user: dict[str, Any], *, raise_on_error: bool) -> dict[str, int]:
        user_id = user["id"]
        limits = self.settings.effective_limits()
        if user.get("role") != "admin" and limits["member_monthly_token_limit"] > 0:
            if self.db.monthly_token_usage(user_id) >= limits["member_monthly_token_limit"]:
                return {"reviewed": 0, "likely_duplicates": 0, "dismissed_or_cleared": 0}

        candidates, unreviewed, existing = self._find_unreviewed(user_id)
        newly_reviewed = 0
        if unreviewed:
            try:
                result = self.reviewer.review_candidates(unreviewed)
            except Exception as exc:
                logger.warning("Gemini Helium duplicate screening failed for user %s: %s", user_id, exc)
                self._set_cooldown(user_id)
                if raise_on_error:
                    raise DuplicateReviewError(str(exc)) from exc
                return {"reviewed": 0, "likely_duplicates": 0, "dismissed_or_cleared": 0}

            self._clear_cooldown(user_id)
            reviews = list(result.get("reviews") or [])
            if reviews:
                self.db.upsert_duplicate_reviews(user_id, reviews)
                newly_reviewed = len(reviews)
                existing = self.db.list_duplicate_reviews(user_id)

            usage = result.get("usage") or {}
            if usage.get("input_tokens") or usage.get("output_tokens"):
                self.db.record_usage(
                    user_id=user_id,
                    email=str(user.get("email") or ""),
                    user_role=str(user.get("role") or "member"),
                    auth_mode="api_key",
                    workflow="duplicate_screen",
                    model=str(result.get("model") or HELIUM_MODEL),
                    input_tokens=int(usage.get("input_tokens") or 0),
                    output_tokens=int(usage.get("output_tokens") or 0),
                    cached_tokens=0,
                    duration_seconds=float(result.get("duration_seconds") or 0.0),
                )

        likely_cnt = 0
        cleared_cnt = 0
        for cand in candidates:
            rev = existing.get(cand["pair_key"])
            if not rev:
                continue
            verdict = str(rev.get("verdict") or "").lower()
            conf = str(rev.get("confidence") or "").lower()
            if verdict == "dismissed":
                cleared_cnt += 1
            elif str(rev.get("content_hash") or "") == cand["content_hash"]:
                if verdict == "likely_duplicate" and conf in {"high", "medium"}:
                    likely_cnt += 1
                else:
                    cleared_cnt += 1
        return {
            "reviewed": newly_reviewed,
            "likely_duplicates": likely_cnt,
            "dismissed_or_cleared": cleared_cnt,
        }

    def schedule_screen(self, user: dict[str, Any]) -> bool:
        if not self.enabled:
            return False
        user_id = user["id"]
        with self._state_lock:
            if self._scanning_counts.get(user_id, 0) > 0:
                return True
            if time.monotonic() < self._cooldown_until.get(user_id, 0.0):
                return False
            self._inc_scanning(user_id)

        user_snap = dict(user)

        def _worker() -> None:
            lock = self._get_user_lock(user_id)
            try:
                with lock:
                    self._screen_locked(user_snap, raise_on_error=False)
            finally:
                with self._state_lock:
                    self._dec_scanning(user_id)

        threading.Thread(
            target=_worker,
            name=f"dup-screen-{user_id}",
            daemon=True,
        ).start()
        return True

    def screen_user_now(self, user: dict[str, Any]) -> dict[str, int]:
        if not self.enabled:
            return {"reviewed": 0, "likely_duplicates": 0, "dismissed_or_cleared": 0}
        user_id = user["id"]
        lock = self._get_user_lock(user_id)
        with self._state_lock:
            self._inc_scanning(user_id)
        try:
            with lock:
                return self._screen_locked(dict(user), raise_on_error=True)
        finally:
            with self._state_lock:
                self._dec_scanning(user_id)


# ── App Factory ───────────────────────────────────────────────────────────────


def create_spending_app(
    settings: Settings | None = None,
    extractor: Any | None = None,
    duplicate_reviewer: Any | None = None,
) -> FastAPI:
    cfg = settings or load_settings()
    db = Database(cfg.db_path)
    db.renormalize_all_users_merchant_keys(normalize_merchant)
    signer = TokenSigner(cfg.app_secret_key)
    runner = DockerAgyRunner(cfg)
    receipt_extractor = extractor if extractor is not None else GeminiReceiptExtractor(cfg)
    dup_reviewer = duplicate_reviewer if duplicate_reviewer is not None else GeminiDuplicateReviewer(cfg)
    dup_review_enabled = (duplicate_reviewer is not None) or bool(cfg.gemini_api_key.strip())
    dup_review_manager = DuplicateReviewManager(
        db,
        cfg,
        dup_reviewer,
        enabled=dup_review_enabled,
    )

    app = FastAPI(title="Spending Tracker", version="0.1.0")
    app.state.settings = cfg
    app.state.db = db
    app.state.runner = runner
    app.state.extractor = receipt_extractor
    app.state.duplicate_reviewer = dup_reviewer
    app.state.duplicate_review_manager = dup_review_manager

    allowed_origin_parsed = urlparse(cfg.spending_origin)

    @app.middleware("http")
    async def csrf_and_security_headers(request: Request, call_next):
        if request.method in {"POST", "PUT", "PATCH", "DELETE"} and request.url.path.startswith("/api/"):
            origin = request.headers.get("origin")
            if origin:
                parsed = urlparse(origin)
                req_host = request.headers.get("host", "")
                same_configured = (
                    parsed.scheme == allowed_origin_parsed.scheme
                    and parsed.netloc == allowed_origin_parsed.netloc
                )
                same_host = parsed.netloc == req_host
                if not (same_configured or same_host):
                    return PlainTextResponse("Cross-origin request blocked.", status_code=403)
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        return response

    def get_current_user(request: Request) -> dict[str, Any]:
        token = request.cookies.get(SESSION_COOKIE)
        if not token:
            raise HTTPException(status_code=401, detail="Authentication required.")
        data = signer.verify_session(token)
        if not data:
            raise HTTPException(status_code=401, detail="Session expired. Please sign in again.")
        email = str(data.get("email") or "").strip().lower()
        live_role = cfg.role_for_email(email)
        if not live_role and not (cfg.dev_bypass_email and email == cfg.dev_bypass_email):
            raise HTTPException(status_code=403, detail="Access removed from allowlist.")
        role = live_role or str(data.get("role") or "admin")
        user = db.get_user(str(data["uid"]))
        if not user:
            raise HTTPException(status_code=401, detail="User record not found.")
        if user["role"] != role:
            db.update_user_role(user["id"], role)
            user["role"] = role
        _touch_activity(cfg)
        return user

    def _set_session_cookie(response: Response, user: dict[str, Any]) -> None:
        token = signer.sign_session(user["id"], user["email"], user["role"])
        response.set_cookie(
            key=SESSION_COOKIE,
            value=token,
            max_age=SESSION_MAX_AGE,
            httponly=True,
            secure=cfg.secure_cookies,
            samesite="lax",
            path="/",
        )

    def _public_boot_config() -> dict[str, Any]:
        return {
            "app_name": "Spending Tracker",
            "google_oauth_client_id": cfg.google_oauth_client_id,
            "wake_origin": cfg.wake_origin,
            "dev_bypass_enabled": bool(cfg.dev_bypass_email and not cfg.secure_cookies),
            "dev_bypass_email": cfg.dev_bypass_email if (cfg.dev_bypass_email and not cfg.secure_cookies) else "",
            "categorize_model": cfg.categorize_model,
            "categorize_max_workers": cfg.categorize_max_workers,
            "portfolio_bridge_configured": bool(cfg.portfolio_bridge_url and cfg.portfolio_bridge_token),
            "sentry_frontend_dsn": cfg.sentry_frontend_dsn,
            "sentry_environment": cfg.sentry_environment,
            "sentry_release": cfg.sentry_release,
        }

    # ── Health & Static Frontend ──────────────────────────────────────────────

    @app.get("/healthz")
    def healthz() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/internal/context")
    def internal_spending_context(
        request: Request,
        email: str = Query(..., min_length=3, max_length=254),
        tax_year: int | None = Query(default=None),
    ) -> dict[str, Any]:
        """Read-only localhost tax/LLC cashflow bridge for sibling apps (e.g., Tax Checkup)."""
        if not cfg.internal_context_token:
            raise HTTPException(status_code=404, detail="Internal context bridge is disabled.")
        if request.headers.get("cf-connecting-ip") or request.headers.get("cf-ray"):
            raise HTTPException(status_code=403, detail="External proxy access forbidden.")
        auth_hdr = request.headers.get("authorization", "")
        token = (
            auth_hdr[7:].strip()
            if auth_hdr.lower().startswith("bearer ")
            else request.headers.get("x-internal-token", "").strip()
        )
        if not token or not hmac.compare_digest(token, cfg.internal_context_token):
            raise HTTPException(status_code=403, detail="Invalid internal bridge token.")

        norm_email = email.strip().lower()
        user = db.get_user_by_email(norm_email)
        if not user:
            return {"found": False, "email": norm_email}

        yr = int(tax_year or date.today().year)
        yr_prefix = f"{yr}-"
        user_id = user["id"]
        all_txs = db.list_transactions(user_id, limit=25000)
        yr_txs = [t for t in all_txs if str(t.get("tx_date") or "").startswith(yr_prefix)]
        user_settings = db.get_settings(user_id)
        is_sample = bool(yr_txs) and all(
            str(t.get("source_type") or "").lower() == "sample"
            or str(t.get("tx_fingerprint") or "").startswith("sample:")
            for t in yr_txs
        )

        def _infer_tax_jurisdiction(text: str) -> str:
            low = text.lower()
            if any(k in low for k in ("irs", "usataxpymt", "eftps", "u.s. treasury", "us treasury", "federal tax")):
                return "federal"
            if any(k in low for k in ("ftb", "franchise tax", "ca state", "california", "edd")):
                return "ca"
            if any(k in low for k in ("nyc", "new york city", "nyc dof", "dept of finance")):
                return "nyc"
            if any(k in low for k in ("nys", "ny dtf", "new york state", "nystax", "ny tax")):
                return "ny"
            if any(k in low for k in ("property tax", "county tax", "tax collector", "assessor")):
                return "property"
            return "other"

        tax_payments: list[dict[str, Any]] = []
        tax_paid_usd = 0.0
        tax_refunds_usd = 0.0
        property_tax_usd = 0.0
        charitable_cash_usd = 0.0
        llc_gross_inflows_usd = 0.0
        llc_gross_expenses_usd = 0.0
        llc_tx_count = 0

        for t in yr_txs:
            amt = float(t.get("amount_usd") or 0.0)
            flow = str(t.get("flow_kind") or "expense")
            scope = str(t.get("entity_scope") or "personal")
            cat_slug = str(t.get("category_slug") or "").lower()
            cat_name = str(t.get("category_name") or "").lower()
            merchant = scrub_text(str(t.get("merchant_name") or t.get("raw_description") or ""))[:120]
            haystack = f"{merchant} {cat_name} {t.get('memo') or ''}"

            if scope == "llc":
                llc_tx_count += 1
                if flow == "income" and amt > 0:
                    llc_gross_inflows_usd += amt
                elif flow == "expense" and amt < 0:
                    llc_gross_expenses_usd += abs(amt)

            is_prop_tax = "property_tax" in cat_slug or "property tax" in haystack.lower()
            if flow == "tax" or is_prop_tax:
                jurisdiction = "property" if is_prop_tax else _infer_tax_jurisdiction(haystack)
                kind = "refund" if amt > 0 else "payment"
                if kind == "payment":
                    tax_paid_usd += abs(amt)
                    if jurisdiction == "property":
                        property_tax_usd += abs(amt)
                else:
                    tax_refunds_usd += amt
                tax_payments.append(
                    {
                        "tx_date": str(t.get("tx_date") or ""),
                        "amount_usd": round(abs(amt), 2),
                        "kind": kind,
                        "jurisdiction": jurisdiction,
                        "merchant_name": merchant,
                        "entity_scope": scope,
                    }
                )
            elif flow == "expense" and amt < 0 and (
                re.search(r"\b(charit|donat|giving|philanthrop)\b", f"{cat_slug} {cat_name}")
            ):
                charitable_cash_usd += abs(amt)

        overview = compute_overview(
            all_transactions=all_txs,
            accounts=db.list_accounts(user_id, include_archived=True),
            categories=db.list_categories(user_id),
            user_settings=user_settings,
            scope="combined",
            timeframe="year",
            year=yr,
        )
        tflows = overview.get("transfer_flows") or {}
        kpis = overview.get("kpis") or {}
        return {
            "found": True,
            "email": norm_email,
            "tax_year": yr,
            "is_sample_data": is_sample,
            "llc_label": str(user_settings.get("llc_label") or "LLC"),
            "tax_paid_usd": round(tax_paid_usd, 2),
            "tax_refunds_usd": round(tax_refunds_usd, 2),
            "net_tax_outflow_usd": round(tax_paid_usd - tax_refunds_usd, 2),
            "property_tax_usd": round(property_tax_usd, 2),
            "charitable_cash_usd": round(charitable_cash_usd, 2),
            "tax_payments": tax_payments[:60],
            "llc": {
                "gross_inflows_usd": round(llc_gross_inflows_usd, 2),
                "gross_expenses_usd": round(llc_gross_expenses_usd, 2),
                "net_llc_funding_usd": round(float(tflows.get("net_llc_funding_usd") or 0.0), 2),
                "tx_count": llc_tx_count,
                "has_inflows": llc_gross_inflows_usd > 0.0,
            },
            "personal_baseline_spend_usd": round(float(kpis.get("baseline_spend_usd") or 0.0), 2),
        }

    @app.get("/favicon.ico")
    def favicon() -> Response:
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
            '<rect width="32" height="32" rx="8" fill="#7d2e5c"/>'
            '<text x="16" y="22" text-anchor="middle" fill="#ffffff" '
            'font-family="system-ui,sans-serif" font-size="18" font-weight="700">S</text>'
            "</svg>"
        )
        return Response(content=svg, media_type="image/svg+xml")

    @app.get("/manifest.json")
    def manifest_json() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "manifest.json",
            media_type="application/manifest+json",
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/sw.js")
    def service_worker_js() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "sw.js",
            media_type="application/javascript",
            headers={
                "Cache-Control": "no-cache",
                "Service-Worker-Allowed": "/",
            },
        )

    @app.get("/", response_class=HTMLResponse)
    def index_page() -> HTMLResponse:
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        boot_json = json.dumps(_public_boot_config()).replace("</", "<\\/")
        return HTMLResponse(
            content=html.replace("__BOOT_CONFIG_JSON__", boot_json),
            headers={"Cache-Control": "no-store"},
        )

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    # ── Auth & Config ─────────────────────────────────────────────────────────

    @app.get("/api/public-config")
    @app.get("/api/config")
    def public_config() -> dict[str, Any]:
        return _public_boot_config()

    @app.post("/api/auth/google")
    def auth_google(body: GoogleAuthRequest, response: Response) -> dict[str, Any]:
        try:
            info = verify_google_credential(body.credential, cfg)
        except AuthError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        user = db.upsert_user(
            email=info["email"],
            name=info["name"],
            picture=info["picture"],
            role=info["role"],
        )
        _set_session_cookie(response, user)
        _touch_activity(cfg)
        return {"user": user}

    @app.post("/api/auth/dev-login")
    def auth_dev_login(body: DevLoginRequest, response: Response) -> dict[str, Any]:
        if cfg.secure_cookies or not cfg.dev_bypass_email:
            raise HTTPException(status_code=404, detail="Dev login is disabled.")
        email = (body.email or cfg.dev_bypass_email).strip().lower()
        role = cfg.role_for_email(email) or "admin"
        user = db.upsert_user(email=email, name=email.split("@")[0].title(), picture="", role=role)
        _set_session_cookie(response, user)
        _touch_activity(cfg)
        return {"user": user}

    @app.post("/api/auth/logout")
    def auth_logout(response: Response) -> dict[str, bool]:
        response.delete_cookie(key=SESSION_COOKIE, path="/")
        return {"ok": True}

    @app.get("/api/me")
    def me(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        suite = get_suite_apps_for_user(
            email=user["email"],
            allowlist_file=cfg.allowlist_file,
            wake_origin=cfg.wake_origin,
            current_app_key="spending",
        )
        suite["is_admin"] = bool(suite["is_admin"] or user.get("role") == "admin")
        return {"user": user, "suite": suite}

    # ── Overview & Portfolio Context Bridge ───────────────────────────────────

    @app.get("/api/overview")
    def get_overview(
        request: Request,
        scope: str = Query(default="combined", pattern="^(combined|personal|llc)$"),
        timeframe: str = Query(default="12m", pattern="^(12m|ytd|full_year|month|all|custom)$"),
        year: int | None = Query(default=None),
        month: str = Query(default=""),
        date_from: str = Query(default=""),
        date_to: str = Query(default=""),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        all_txs = db.list_transactions(user["id"], limit=25000)
        accounts = db.list_accounts(user["id"])
        categories = db.list_categories(user["id"])
        user_settings = db.get_settings(user["id"])
        dup_reviews = db.list_duplicate_reviews(user["id"])
        ref_today = today_in_tz(resolve_request_tz(request))
        overview = compute_overview(
            all_transactions=all_txs,
            accounts=accounts,
            categories=categories,
            user_settings=user_settings,
            scope=scope,
            timeframe=timeframe,
            year=year,
            month=month,
            date_from=date_from,
            date_to=date_to,
            duplicate_reviews=dup_reviews,
            require_ai_review=dup_review_manager.enabled,
            today=ref_today,
        )
        unreviewed_dups = overview.pop("unreviewed_duplicate_candidates", [])
        if unreviewed_dups and dup_review_manager.enabled:
            overview["triage"]["duplicates_scanning"] = dup_review_manager.schedule_screen(user)
        else:
            overview["triage"]["duplicates_scanning"] = False
        overview["accounts"] = accounts
        overview["categories_master"] = categories
        overview["settings"] = user_settings
        overview["ai_suggestions"] = db.list_ai_suggestions(user["id"])
        return overview

    @app.get("/api/portfolio-context")
    async def get_portfolio_context(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        ctx = await asyncio.to_thread(fetch_portfolio_context, cfg, user["email"])
        return {"portfolio": ctx}

    # ── Accounts ──────────────────────────────────────────────────────────────

    @app.get("/api/accounts")
    def list_accounts(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        return {"accounts": db.list_accounts(user["id"])}

    @app.post("/api/accounts")
    def create_account(body: AccountCreateRequest, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        acc = db.create_account(
            user["id"],
            name=body.name,
            institution=body.institution,
            account_mask=body.account_mask,
            account_type=body.account_type,
            entity_scope=body.entity_scope,
            notes=body.notes,
        )
        return {"account": acc}

    @app.patch("/api/accounts/{account_id}")
    def update_account(
        account_id: str,
        body: AccountUpdateRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        acc = db.update_account(user["id"], account_id, body.model_dump(exclude_none=True))
        if not acc:
            raise HTTPException(status_code=404, detail="Account not found.")
        return {"account": acc}

    @app.delete("/api/accounts/{account_id}")
    def delete_account(account_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
        if not db.delete_account(user["id"], account_id):
            raise HTTPException(status_code=404, detail="Account not found.")
        db.prune_resolved_ai_suggestions(user["id"])
        return {"ok": True}

    # ── Categories ────────────────────────────────────────────────────────────

    @app.get("/api/categories")
    def list_categories(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        return {"categories": db.list_categories(user["id"])}

    @app.post("/api/categories")
    def create_category(body: CategoryCreateRequest, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        cat = db.create_category(
            user["id"],
            name=body.name,
            entity_scope=body.entity_scope,
            color=body.color,
        )
        return {"category": cat}

    @app.patch("/api/categories/{category_id}")
    def update_category(
        category_id: str,
        body: CategoryUpdateRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        cat = db.update_category(user["id"], category_id, body.model_dump(exclude_none=True))
        if not cat:
            raise HTTPException(status_code=404, detail="Category not found.")
        return {"category": cat}

    @app.delete("/api/categories/{category_id}")
    def delete_category(
        category_id: str,
        reassign_to_id: str | None = Query(default=None),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, bool]:
        if not db.delete_category(user["id"], category_id, reassign_to_id=reassign_to_id):
            raise HTTPException(status_code=404, detail="Category not found.")
        return {"ok": True}

    # ── Merchant Rules ────────────────────────────────────────────────────────

    @app.get("/api/rules")
    def list_rules(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        return {"rules": db.list_rules(user["id"])}

    @app.post("/api/rules")
    def upsert_rule(body: RuleUpsertRequest, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        if is_generic_rule_pattern(body.pattern):
            raise HTTPException(
                status_code=400,
                detail=f"Pattern '{body.pattern.strip()}' is too generic (e.g. checks or bare payment rails) and would match unrelated transactions.",
            )
        cat_id = body.category_id
        if not cat_id and body.category_slug:
            cats = {c["slug"]: c["id"] for c in db.list_categories(user["id"])}
            cat_id = cats.get(body.category_slug)
        rule = db.upsert_rule(
            user["id"],
            pattern=body.pattern,
            match_type=body.match_type,
            account_scope=body.account_scope,
            clean_merchant=body.clean_merchant,
            category_id=cat_id,
            flow_kind=body.flow_kind,
            entity_scope=body.entity_scope,
            is_one_off=body.is_one_off,
            priority=body.priority,
            source="user",
        )
        reapplied = _reapply_rules_to_user_transactions(db, user["id"]) if body.apply_to_existing else 0
        return {"rule": rule, "reapplied_count": reapplied}

    @app.post("/api/rules/reapply")
    def reapply_rules(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        count = _reapply_rules_to_user_transactions(db, user["id"])
        xfer = _reconcile_user_transfers(db, user["id"])
        return {"reapplied_count": count, "transfers": xfer}

    @app.post("/api/transfers/reconcile")
    def reconcile_transfers(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, int]:
        reclassified = _reapply_rules_to_user_transactions(db, user["id"])
        xfer = _reconcile_user_transfers(db, user["id"])
        xfer["reclassified_count"] = reclassified
        return xfer

    @app.patch("/api/rules/{rule_id}")
    def update_rule(
        rule_id: str,
        body: RuleUpsertRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        if is_generic_rule_pattern(body.pattern):
            raise HTTPException(
                status_code=400,
                detail=f"Pattern '{body.pattern.strip()}' is too generic (e.g. checks or bare payment rails) and would match unrelated transactions.",
            )
        cat_id = body.category_id
        if not cat_id and body.category_slug:
            cats = {c["slug"]: c["id"] for c in db.list_categories(user["id"])}
            cat_id = cats.get(body.category_slug)
        try:
            rule = db.update_rule(
                user["id"],
                rule_id,
                pattern=body.pattern,
                match_type=body.match_type,
                account_scope=body.account_scope,
                clean_merchant=body.clean_merchant,
                category_id=cat_id,
                flow_kind=body.flow_kind,
                entity_scope=body.entity_scope,
                is_one_off=body.is_one_off,
                priority=body.priority,
                source="user",
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if not rule:
            raise HTTPException(status_code=404, detail="Rule not found.")
        reapplied = _reapply_rules_to_user_transactions(db, user["id"]) if body.apply_to_existing else 0
        return {"rule": rule, "reapplied_count": reapplied}

    @app.delete("/api/rules/{rule_id}")
    def delete_rule(rule_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
        if not db.delete_rule(user["id"], rule_id):
            raise HTTPException(status_code=404, detail="Rule not found.")
        return {"ok": True}

    # ── CSV Imports (100% local, raw bytes discarded after commit) ────────────

    @app.get("/api/imports")
    def list_imports(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        return {"imports": db.list_imports(user["id"])}

    @app.post("/api/imports/csv")
    async def import_csv_files(
        account_id: str = Form(...),
        force: bool = Form(default=False),
        files: list[UploadFile] = File(...),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        account = db.get_account(user["id"], account_id)
        if not account:
            raise HTTPException(status_code=404, detail="Account not found.")
        categories = db.list_categories(user["id"])
        rules = db.list_rules(user["id"])

        results: list[dict[str, Any]] = []
        total_inserted = 0
        total_duplicates = 0
        total_skipped = 0

        inst_low = str(account.get("institution") or "").lower()
        name_low = str(account.get("name") or "").lower()
        acct_type = str(account.get("account_type") or "checking")

        for uf in files:
            raw_bytes = await uf.read()
            if len(raw_bytes) > MAX_UPLOAD_BYTES:
                raise HTTPException(status_code=413, detail=f"{uf.filename or 'CSV'} exceeds 20 MB limit.")
            try:
                text = raw_bytes.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = raw_bytes.decode("latin-1", errors="replace")

            try:
                parsed = parse_transactions_csv(text, account=account, categories=categories, rules=rules)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=f"{uf.filename or 'CSV'}: {exc}") from exc

            if not force:
                fmt = parsed["detected_format"]
                is_schwab_acct = "schwab" in inst_low or "schwab" in name_low
                is_chase_acct = "chase" in inst_low or "chase" in name_low
                if fmt == "chase_checking" and (is_schwab_acct or acct_type == "credit_card"):
                    raise HTTPException(
                        status_code=409,
                        detail=f"'{uf.filename or 'CSV'}' looks like a Chase Checking CSV, but Target Account is '{account['name']}'. Switch Target Account to a Chase Checking account first.",
                    )
                if fmt == "chase_credit_card" and (is_schwab_acct or acct_type != "credit_card"):
                    raise HTTPException(
                        status_code=409,
                        detail=f"'{uf.filename or 'CSV'}' looks like a Chase Credit Card CSV, but Target Account is '{account['name']}'. Switch Target Account to a Credit Card account first.",
                    )
                if fmt.startswith("schwab_") and (is_chase_acct or acct_type == "credit_card"):
                    raise HTTPException(
                        status_code=409,
                        detail=f"'{uf.filename or 'CSV'}' looks like a Schwab CSV, but Target Account is '{account['name']}'. Switch Target Account to a Schwab account first.",
                    )

            imp = db.create_import_and_insert_transactions(
                user["id"],
                account_id=account["id"],
                filename=uf.filename or "import.csv",
                detected_format=parsed["detected_format"],
                rows_total=parsed["rows_total"],
                rows_skipped=parsed["rows_skipped"],
                parsed_rows=parsed["parsed_rows"],
            )
            results.append(imp)
            total_inserted += int(imp["rows_inserted"])
            total_duplicates += int(imp["rows_duplicate"])
            total_skipped += int(imp["rows_skipped"])

        xfer = _reconcile_user_transfers(db, user["id"])
        if total_inserted > 0 and dup_review_manager.enabled:
            dup_review_manager.schedule_screen(user)
        unknown_groups = _collect_uncategorized_merchant_groups(db, user["id"])
        return {
            "imports": results,
            "summary": {
                "files_processed": len(results),
                "rows_inserted": total_inserted,
                "rows_duplicate": total_duplicates,
                "rows_skipped": total_skipped,
                "matched_transfer_pairs": xfer["pairs_newly_matched"],
                "matched_transfer_txs": xfer["transactions_updated"],
                "uncategorized_merchant_groups": len(unknown_groups),
            },
        }

    @app.delete("/api/imports/{import_id}")
    def delete_import(import_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, int]:
        res = db.delete_import(user["id"], import_id)
        if res["deleted_imports"] == 0:
            raise HTTPException(status_code=404, detail="Import batch not found.")
        db.prune_resolved_ai_suggestions(user["id"])
        return res

    # ── Transactions & Quick Triage ───────────────────────────────────────────

    @app.get("/api/transactions")
    def list_transactions(
        scope: str = Query(default="combined", pattern="^(combined|personal|llc)$"),
        account_id: str = Query(default=""),
        category_id: str = Query(default=""),
        flow_kind: str = Query(default=""),
        date_from: str = Query(default=""),
        date_to: str = Query(default=""),
        search: str = Query(default=""),
        merchant_key: str = Query(default=""),
        only_uncategorized: bool = Query(default=False),
        only_one_off: bool = Query(default=False),
        min_amount: float | None = Query(default=None, ge=0.0),
        max_amount: float | None = Query(default=None, ge=0.0),
        sort_by: str = Query(default="date", pattern="^(date|amount|merchant|account|category|flow)$"),
        sort_dir: str = Query(default="desc", pattern="^(asc|desc)$"),
        limit: int = Query(default=300, ge=1, le=2000),
        offset: int = Query(default=0, ge=0),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        filter_kwargs = dict(
            scope=scope,
            account_id=account_id,
            category_id=category_id,
            flow_kind=flow_kind,
            date_from=date_from,
            date_to=date_to,
            search=search,
            merchant_key=merchant_key,
            only_uncategorized=only_uncategorized,
            only_one_off=only_one_off,
            min_amount=min_amount,
            max_amount=max_amount,
        )
        rows = db.list_transactions(
            user["id"],
            **filter_kwargs,
            sort_by=sort_by,
            sort_dir=sort_dir,
            limit=limit,
            offset=offset,
        )
        summary = db.summarize_transactions(user["id"], **filter_kwargs)
        return {
            "transactions": rows,
            "count": len(rows),
            "total_count": summary["total_count"],
            "summary": summary,
        }

    @app.post("/api/transactions")
    def create_transaction(
        body: TransactionCreateRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        account = db.get_account(user["id"], body.account_id)
        if not account:
            raise HTTPException(status_code=404, detail="Account not found.")
        fkind = body.flow_kind if body.flow_kind in {"expense", "tax", "transfer", "income", "refund"} else "expense"
        escope = (
            body.entity_scope
            if body.entity_scope in {"personal", "llc"}
            else (account.get("entity_scope") or "personal")
        )
        raw_desc = (body.raw_description or body.merchant_name).strip()
        _, norm_key = normalize_merchant(raw_desc)
        mkey = norm_key or body.merchant_name.strip().upper()
        tx = db.create_manual_transaction(
            user["id"],
            account_id=account["id"],
            tx_date=body.tx_date,
            merchant_name=body.merchant_name,
            merchant_key=mkey,
            amount_usd=body.amount_usd,
            flow_kind=fkind,
            entity_scope=escope,
            category_id=body.category_id,
            is_one_off=body.is_one_off,
            memo=body.memo,
            raw_description=raw_desc,
        )
        if dup_review_manager.enabled:
            dup_review_manager.schedule_screen(user)
        return {"transaction": tx}

    @app.post("/api/transactions/extract-receipt")
    async def extract_receipt_transaction(
        request: Request,
        file: UploadFile = File(...),
        scope: str = Form(default=""),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        limits = cfg.effective_limits()
        if user["role"] != "admin" and limits["member_monthly_token_limit"] > 0:
            used = db.monthly_token_usage(user["id"])
            if used >= limits["member_monthly_token_limit"]:
                raise HTTPException(status_code=429, detail="Monthly AI token quota reached.")

        raw_bytes = await file.read()
        if not raw_bytes:
            raise HTTPException(status_code=400, detail="Uploaded receipt file is empty.")
        if len(raw_bytes) > MAX_EXTRACT_BYTES:
            raise HTTPException(
                status_code=413,
                detail="Receipt file is too large for instant extraction (12 MiB max).",
            )

        categories = db.list_categories(user["id"])
        user_settings = db.get_settings(user["id"])
        llc_lbl = (user_settings.get("llc_label") or "LLC").strip() or "LLC"
        default_scope = scope if scope in {"personal", "llc"} else "personal"

        today_local = today_iso_in_tz(resolve_request_tz(request))
        try:
            result = await asyncio.to_thread(
                receipt_extractor.extract,
                raw_bytes=raw_bytes,
                mime_type=file.content_type or "",
                filename=file.filename or "",
                categories=categories,
                llc_label=llc_lbl,
                default_scope=default_scope,
                today_iso=today_local,
            )
        except ExtractionError as exc:
            raise HTTPException(status_code=getattr(exc, "status_code", 400), detail=str(exc)) from exc

        usage = result.get("usage") or {}
        if usage.get("input_tokens") or usage.get("output_tokens"):
            db.record_usage(
                user_id=user["id"],
                email=user["email"],
                user_role=user["role"],
                auth_mode="api_key",
                workflow="receipt_extract",
                model=str(result.get("model") or HELIUM_MODEL),
                input_tokens=int(usage.get("input_tokens") or 0),
                output_tokens=int(usage.get("output_tokens") or 0),
                cached_tokens=0,
                duration_seconds=0.0,
            )

        return {
            "extracted": result.get("extracted") or {},
            "model": str(result.get("model") or HELIUM_MODEL),
        }

    @app.patch("/api/transactions/{tx_id}")
    def update_transaction(
        tx_id: str,
        body: TransactionUpdateRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        patch = body.model_dump(exclude_unset=True)
        save_as_rule = bool(patch.pop("save_as_rule", False))
        rule_pattern = str(patch.pop("rule_pattern", "") or "").strip()

        tx = db.update_transaction(user["id"], tx_id, patch, mark_manual=True)
        if not tx:
            raise HTTPException(status_code=404, detail="Transaction not found.")

        created_rule = None
        reapplied = 0
        if save_as_rule:
            pat = rule_pattern or tx.get("merchant_key") or tx.get("merchant_name") or ""
            if is_generic_rule_pattern(pat):
                raise HTTPException(
                    status_code=400,
                    detail=f"Cannot save a generic rule for '{pat}' — edit this transaction individually instead.",
                )
            if len(pat) >= 2:
                created_rule = db.upsert_rule(
                    user["id"],
                    pattern=pat,
                    match_type="contains",
                    account_scope=tx.get("entity_scope") or "any",
                    clean_merchant=tx.get("merchant_name") or "",
                    category_id=tx.get("category_id"),
                    flow_kind=tx.get("flow_kind") or "expense",
                    entity_scope=tx.get("entity_scope") or "",
                    is_one_off=tx.get("is_one_off") if "is_one_off" in patch else None,
                    source="user",
                )
                reapplied = _reapply_rules_to_user_transactions(db, user["id"])
        db.prune_resolved_ai_suggestions(user["id"])
        return {"transaction": tx, "rule": created_rule, "reapplied_count": reapplied}

    @app.post("/api/transactions/bulk-update")
    def bulk_update_transactions(
        body: TransactionBulkUpdateRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, int]:
        patch = body.model_dump(exclude={"tx_ids"}, exclude_unset=True)
        updated = db.bulk_update_transactions(user["id"], body.tx_ids, patch, mark_manual=True)
        db.prune_resolved_ai_suggestions(user["id"])
        return {"updated_count": updated}

    @app.get("/api/export")
    def export_data(
        request: Request,
        format: str = Query(default="json", pattern="^(json|csv|tax_csv)$"),
        scope: str = Query(default="combined", pattern="^(combined|personal|llc)$"),
        timeframe: str = Query(default="all", pattern="^(12m|ytd|full_year|month|all|custom)$"),
        year: int | None = Query(default=None),
        month: str = Query(default=""),
        account_id: str = Query(default=""),
        category_id: str = Query(default=""),
        flow_kind: str = Query(default=""),
        date_from: str = Query(default=""),
        date_to: str = Query(default=""),
        search: str = Query(default=""),
        only_uncategorized: bool = Query(default=False),
        only_one_off: bool = Query(default=False),
        min_amount: float | None = Query(default=None, ge=0.0),
        max_amount: float | None = Query(default=None, ge=0.0),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> Response:
        now_utc = datetime.now(UTC)
        ref_today = today_in_tz(resolve_request_tz(request))
        today_str = ref_today.isoformat()
        base_headers = {
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        }

        if format == "json":
            payload = {
                "schema_version": 1,
                "app": "spending",
                "exported_at": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "user": {"id": user["id"], "email": user["email"]},
                "data": {
                    "settings": db.get_settings(user["id"]),
                    "accounts": db.list_accounts(user["id"], include_archived=True),
                    "categories": db.list_categories(user["id"]),
                    "rules": db.list_rules(user["id"]),
                    "transactions": db.list_transactions(user["id"], limit=25000),
                },
            }
            return Response(
                content=json.dumps(payload, indent=2),
                media_type="application/json; charset=utf-8",
                headers={
                    **base_headers,
                    "Content-Disposition": f'attachment; filename="spending-export-{today_str}.json"',
                },
            )

        if format == "csv":
            rows = db.list_transactions(
                user["id"],
                scope=scope,
                account_id=account_id,
                category_id=category_id,
                flow_kind=flow_kind,
                date_from=date_from,
                date_to=date_to,
                search=search,
                only_uncategorized=only_uncategorized,
                only_one_off=only_one_off,
                min_amount=min_amount,
                max_amount=max_amount,
                limit=25000,
            )
            buf = io.StringIO()
            writer = csv.writer(buf)
            writer.writerow(
                [
                    "Date",
                    "Merchant",
                    "Account",
                    "Scope",
                    "Flow",
                    "Category",
                    "One-Off",
                    "Amount USD",
                    "Memo",
                    "Raw Description",
                ]
            )
            for t in rows:
                writer.writerow(
                    [
                        t["tx_date"],
                        t.get("merchant_name") or "",
                        t.get("account_name") or "",
                        t.get("entity_scope") or "personal",
                        t.get("flow_kind") or "expense",
                        t.get("category_name") or "",
                        "Yes" if t.get("is_one_off") else "No",
                        f"{float(t.get('amount_usd') or 0.0):.2f}",
                        t.get("memo") or "",
                        t.get("raw_description") or "",
                    ]
                )
            return Response(
                content=buf.getvalue(),
                media_type="text/csv; charset=utf-8",
                headers={
                    **base_headers,
                    "Content-Disposition": f'attachment; filename="spending-transactions-{today_str}.csv"',
                },
            )

        # format == "tax_csv": CPA-ready tax & business summary for the requested window
        all_txs = db.list_transactions(user["id"], limit=25000)
        accounts = db.list_accounts(user["id"])
        categories = db.list_categories(user["id"])
        user_settings = db.get_settings(user["id"])
        ov = compute_overview(
            all_transactions=all_txs,
            accounts=accounts,
            categories=categories,
            user_settings=user_settings,
            scope="combined",
            timeframe=timeframe,
            year=year,
            month=month,
            date_from=date_from,
            date_to=date_to,
            today=ref_today,
        )
        llc_lbl = (user_settings.get("llc_label") or "LLC").strip() or "LLC"
        win_from = ov.get("date_from") or ""
        win_to = ov.get("date_to") or ""
        in_win = [
            t
            for t in all_txs
            if (not win_from or t["tx_date"] >= win_from) and (not win_to or t["tx_date"] <= win_to)
        ]
        tax_rows = [t for t in in_win if t.get("flow_kind") == "tax"]
        llc_cats = [c for c in (ov.get("categories") or []) if c.get("entity_scope") == "llc" and c.get("total_usd", 0) > 0]
        k = ov.get("kpis") or {}

        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["Section", "Date", "Scope", "Category / Item", "Account", "Amount USD", "Notes"])
        writer.writerow(["SUMMARY", f"{win_from}..{win_to}", "combined", "Taxes Paid (Gross)", "", f"{float(k.get('taxes_paid_gross_usd') or 0.0):.2f}", ov.get("timeframe_label") or ""])
        writer.writerow(["SUMMARY", f"{win_from}..{win_to}", "combined", "Tax Refunds", "", f"{float(k.get('tax_refunds_usd') or 0.0):.2f}", ""])
        writer.writerow(["SUMMARY", f"{win_from}..{win_to}", "combined", "Taxes Paid (Net)", "", f"{float(k.get('taxes_usd') or 0.0):.2f}", ""])
        for c in llc_cats:
            writer.writerow(
                [
                    f"{llc_lbl.upper()}_CATEGORY",
                    f"{win_from}..{win_to}",
                    "llc",
                    c["name"],
                    "",
                    f"{float(c['total_usd']):.2f}",
                    f"Baseline ${float(c.get('baseline_usd') or 0.0):.2f}, One-offs ${float(c.get('one_off_usd') or 0.0):.2f}, {c.get('tx_count', 0)} txs",
                ]
            )
        for t in sorted(tax_rows, key=lambda x: x["tx_date"]):
            writer.writerow(
                [
                    "TAX_TX",
                    t["tx_date"],
                    t.get("entity_scope") or "personal",
                    t.get("merchant_name") or t.get("raw_description") or "",
                    t.get("account_name") or "",
                    f"{float(t.get('amount_usd') or 0.0):.2f}",
                    t.get("memo") or "",
                ]
            )
        return Response(
            content=buf.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={
                **base_headers,
                "Content-Disposition": f'attachment; filename="spending-tax-summary-{today_str}.csv"',
            },
        )

    @app.delete("/api/transactions/{tx_id}")
    def delete_transaction(tx_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
        if not db.delete_transaction(user["id"], tx_id):
            raise HTTPException(status_code=404, detail="Transaction not found.")
        return {"ok": True}

    @app.post("/api/triage/dismiss")
    def dismiss_triage(body: TriageDismissRequest, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, int]:
        count = db.dismiss_triage_items(
            user["id"],
            body.tx_ids or None,
            pair_key=body.pair_key,
            kind=body.kind,
        )
        return {"dismissed_count": count}

    @app.post("/api/triage/screen-duplicates")
    async def screen_duplicates(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, int]:
        try:
            return await asyncio.to_thread(dup_review_manager.screen_user_now, user)
        except DuplicateReviewError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    # ── Parallel Helium-Low AI Categorizer Swarm ──────────────────────────────

    @app.get("/api/categorize/unknowns")
    def preview_unknowns(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        groups = _collect_uncategorized_merchant_groups(db, user["id"])
        chunk_size = cfg.categorize_chunk_size
        total_chunks = (len(groups) + chunk_size - 1) // chunk_size if groups else 0
        return {
            "merchant_groups": groups,
            "total_groups": len(groups),
            "total_transactions": sum(g["tx_count"] for g in groups),
            "planned_chunks": total_chunks,
            "max_workers": min(cfg.categorize_max_workers, max(1, total_chunks)),
            "model": cfg.categorize_model,
        }

    @app.get("/api/categorize/suggestions")
    def list_categorize_suggestions(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        db.prune_resolved_ai_suggestions(user["id"])
        return {"suggestions": db.list_ai_suggestions(user["id"])}

    @app.delete("/api/categorize/suggestions/{suggestion_id}")
    def delete_categorize_suggestion(
        suggestion_id: str,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, bool]:
        if not db.delete_ai_suggestion(user["id"], suggestion_id):
            raise HTTPException(status_code=404, detail="Suggestion not found.")
        return {"ok": True}

    @app.post("/api/categorize/suggestions/clear")
    def clear_categorize_suggestions(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, int]:
        return {"cleared": db.clear_ai_suggestions(user["id"])}

    @app.post("/api/categorize/cancel")
    async def cancel_categorize_swarm(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, int]:
        killed = await runner.cancel_swarm(user["id"])
        return {"cancelled_workers": killed}

    @app.post("/api/categorize/swarm")
    async def run_categorize_swarm_stream(user: dict[str, Any] = Depends(get_current_user)) -> StreamingResponse:
        limits = cfg.effective_limits()
        if user["role"] != "admin" and limits["member_monthly_token_limit"] > 0:
            used = db.monthly_token_usage(user["id"])
            if used >= limits["member_monthly_token_limit"]:
                raise HTTPException(status_code=429, detail="Monthly AI token quota reached.")

        groups = _collect_uncategorized_merchant_groups(db, user["id"])
        categories = db.list_categories(user["id"])
        cat_by_slug = {c["slug"]: c for c in categories}
        group_by_key = {g["merchant_key"]: g for g in groups}
        job_id = new_id("catjob")

        async def event_gen():
            async for ev in runner.run_categorize_swarm(
                job_id=job_id,
                user_id=user["id"],
                user_role=user["role"],
                merchant_groups=groups,
                categories=categories,
            ):
                if ev["type"] == "done":
                    enriched: list[dict[str, Any]] = []
                    seen_keys: set[str] = set()
                    for item in ev.get("suggestions") or []:
                        mkey = str(item.get("merchant_key") or "").strip()
                        if not mkey or mkey in seen_keys:
                            continue
                        seen_keys.add(mkey)
                        meta = group_by_key.get(mkey)
                        if not meta:
                            continue
                        slug = str(item.get("category_slug") or "").strip()
                        cat = cat_by_slug.get(slug)
                        fkind = str(item.get("flow_kind") or "expense").strip()
                        if fkind not in {"expense", "tax", "transfer", "income", "refund"}:
                            fkind = "expense"
                        if fkind in {"expense", "refund"} and not cat:
                            fallback_slug = "llc_other" if meta["entity_scope"] == "llc" else "misc"
                            cat = cat_by_slug.get(fallback_slug)
                            slug = cat["slug"] if cat else ""
                        raw_pat = str(item.get("rule_pattern") or mkey).strip()[:100]
                        # Block generic rails / bare checks, while still allowing specific named payees (e.g. Zelle to Jane Doe)
                        unsafe_rule = is_generic_rule_pattern(raw_pat) or is_generic_rule_pattern(mkey)
                        enriched.append(
                            {
                                "merchant_key": mkey,
                                "sample_description": meta["sample_description"],
                                "entity_scope": meta["entity_scope"],
                                "tx_count": meta["tx_count"],
                                "total_usd": meta["total_usd"],
                                "clean_name": str(item.get("clean_name") or meta["current_name"]).strip()[:100],
                                "flow_kind": fkind,
                                "category_slug": slug if fkind in {"expense", "refund"} else "",
                                "category_name": cat["name"] if (cat and fkind in {"expense", "refund"}) else fkind.title(),
                                "rule_pattern": "" if unsafe_rule else raw_pat,
                                "save_rule": False if unsafe_rule else bool(item.get("save_rule", not meta.get("is_opaque"))),
                                "confidence": str(item.get("confidence") or "medium").lower(),
                                "reason": str(item.get("reason") or "").strip()[:160],
                            }
                        )
                    usage = ev.get("usage") or {}
                    if usage.get("input_tokens") or usage.get("output_tokens"):
                        db.record_usage(
                            user_id=user["id"],
                            email=user["email"],
                            user_role=user["role"],
                            auth_mode=ev.get("auth_mode") or "subscription",
                            workflow="categorize_swarm",
                            model=ev.get("model") or cfg.categorize_model,
                            input_tokens=int(usage.get("input_tokens") or 0),
                            output_tokens=int(usage.get("output_tokens") or 0),
                            cached_tokens=int(usage.get("cached_tokens") or 0),
                            duration_seconds=float(ev.get("duration_seconds") or 0.0),
                        )
                    persisted = db.upsert_ai_suggestions(user["id"], enriched)
                    yield _sse(
                        "done",
                        {
                            "suggestions": persisted,
                            "classified_now": len(enriched),
                            "errors": ev.get("errors") or [],
                            "duration_seconds": ev.get("duration_seconds") or 0.0,
                            "model": ev.get("model") or cfg.categorize_model,
                        },
                    )
                else:
                    yield _sse(ev["type"], ev)

        return StreamingResponse(
            event_gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/categorize/apply")
    def apply_categorize_suggestions(
        body: CategorizeApplyRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, int]:
        categories = db.list_categories(user["id"])
        cat_by_slug = {c["slug"]: c for c in categories}
        all_txs = db.list_transactions(user["id"], limit=25000)

        rules_saved = 0
        txs_updated = 0

        for item in body.items:
            cat = cat_by_slug.get(item.category_slug)
            fkind = item.flow_kind if item.flow_kind in {"expense", "tax", "transfer", "income", "refund"} else "expense"
            cat_id = cat["id"] if (cat and fkind in {"expense", "refund"}) else None

            if item.save_rule and len(item.rule_pattern.strip()) >= 2 and not is_generic_rule_pattern(item.rule_pattern):
                db.upsert_rule(
                    user["id"],
                    pattern=item.rule_pattern.strip(),
                    match_type="contains",
                    account_scope=item.entity_scope if item.entity_scope in {"personal", "llc"} else "any",
                    clean_merchant=item.clean_name.strip(),
                    category_id=cat_id,
                    flow_kind=fkind,
                    entity_scope=item.entity_scope if item.entity_scope in {"personal", "llc"} else "",
                    source="ai",
                )
                rules_saved += 1

            matching_ids = [
                t["id"]
                for t in all_txs
                if t.get("merchant_key") == item.merchant_key
                and t.get("entity_scope") == (item.entity_scope if item.entity_scope in {"personal", "llc"} else t.get("entity_scope"))
                and not t.get("manual_lock")
            ]
            if matching_ids:
                patch: dict[str, Any] = {
                    "category_id": cat_id,
                    "flow_kind": fkind,
                    "triage_reviewed": True,
                }
                if item.clean_name.strip():
                    patch["merchant_name"] = item.clean_name.strip()
                txs_updated += db.bulk_update_transactions(
                    user["id"],
                    matching_ids,
                    patch,
                    mark_manual=True,
                    categorized_by="ai",
                )

        db.delete_ai_suggestions_by_keys(
            user["id"],
            [(item.merchant_key, item.entity_scope) for item in body.items],
        )
        db.prune_resolved_ai_suggestions(user["id"])
        return {"rules_saved": rules_saved, "transactions_updated": txs_updated}

    # ── Settings & Life Notes ─────────────────────────────────────────────────

    @app.get("/api/settings")
    def get_settings(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        return {"settings": db.get_settings(user["id"])}

    @app.patch("/api/settings")
    def update_settings(
        body: SettingsUpdateRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        updated = db.update_settings(user["id"], body.model_dump(exclude_unset=True))
        return {"settings": updated}

    # ── AI Finance Advisor Sidebar ────────────────────────────────────────────

    @app.get("/api/chat/threads")
    def list_chat_threads(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        return {"threads": db.list_chat_threads(user["id"])}

    @app.get("/api/chat/thread")
    def get_chat_thread(
        thread_id: str = Query(default=""),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        thread = db.get_or_create_active_thread(user["id"], thread_id=thread_id)
        messages = db.list_chat_messages(user["id"], thread["id"])
        threads = db.list_chat_threads(user["id"])
        return {"thread": thread, "messages": messages, "threads": threads}

    @app.post("/api/chat/reset")
    def reset_chat_thread(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        thread = db.create_chat_thread(user["id"], title="Finance Advisor")
        return {"thread": thread, "messages": [], "threads": db.list_chat_threads(user["id"])}

    @app.delete("/api/chat/threads/{thread_id}")
    def delete_chat_thread(thread_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        db.delete_chat_thread(user["id"], thread_id)
        active = db.get_or_create_active_thread(user["id"])
        return {
            "thread": active,
            "messages": db.list_chat_messages(user["id"], active["id"]),
            "threads": db.list_chat_threads(user["id"]),
        }

    @app.post("/api/chat/cancel")
    async def cancel_chat(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
        ok = await runner.cancel(f"advisor:{user['id']}")
        return {"cancelled": ok}

    @app.post("/api/chat/stream")
    async def chat_stream(
        request: Request,
        body: ChatStreamRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> StreamingResponse:
        limits = cfg.effective_limits()
        if user["role"] != "admin" and limits["member_monthly_token_limit"] > 0:
            used = db.monthly_token_usage(user["id"])
            if used >= limits["member_monthly_token_limit"]:
                raise HTTPException(status_code=429, detail="Monthly AI token quota reached.")

        thread = db.get_or_create_active_thread(user["id"], thread_id=body.thread_id)
        existing_msgs = db.list_chat_messages(user["id"], thread["id"])
        if not existing_msgs and thread.get("title") in {"", "Finance Advisor"}:
            auto_title = " ".join(body.message.strip().split())[:64]
            if auto_title:
                db.update_chat_thread(user["id"], thread["id"], title=auto_title)
                thread["title"] = auto_title

        user_msg = db.add_chat_message(user["id"], thread["id"], role="user", content=body.message)

        all_txs = db.list_transactions(user["id"], limit=25000)
        accounts = db.list_accounts(user["id"])
        categories = db.list_categories(user["id"])
        rules = db.list_rules(user["id"])
        user_settings = db.get_settings(user["id"])

        dup_reviews = db.list_duplicate_reviews(user["id"])
        ref_today = today_in_tz(resolve_request_tz(request))
        overview = compute_overview(
            all_transactions=all_txs,
            accounts=accounts,
            categories=categories,
            user_settings=user_settings,
            scope=body.scope if body.scope in {"combined", "personal", "llc"} else "combined",
            timeframe=body.timeframe or "12m",
            year=body.year,
            month=body.month,
            duplicate_reviews=dup_reviews,
            require_ai_review=dup_review_manager.enabled,
            today=ref_today,
        )
        overview.pop("unreviewed_duplicate_candidates", None)
        all_time_ov = compute_overview(
            all_transactions=all_txs,
            accounts=accounts,
            categories=categories,
            user_settings=user_settings,
            scope="combined",
            timeframe="all",
            duplicate_reviews=dup_reviews,
            require_ai_review=dup_review_manager.enabled,
            today=ref_today,
        )
        all_time_ov.pop("unreviewed_duplicate_candidates", None)
        portfolio_ctx = await asyncio.to_thread(fetch_portfolio_context, cfg, user["email"])

        ws_dir = cfg.user_workspace_dir(user["id"])
        _write_sanitized_advisor_workspace(
            ws_dir,
            all_transactions=all_txs,
            overview=overview,
            accounts=accounts,
            categories=categories,
            rules=rules,
            user_settings=user_settings,
            portfolio_context=portfolio_ctx,
        )

        prompt = build_advisor_prompt(
            user_message=body.message,
            overview=overview,
            all_time_overview=all_time_ov,
            accounts=accounts,
            categories=categories,
            user_settings=user_settings,
            portfolio_context=portfolio_ctx,
            client_context=body.context,
        )
        model = cfg.resolve_auto_model(user["role"], workflow="chat")
        effort = cfg.admin_default_effort if user["role"] == "admin" else cfg.member_default_effort
        turn_id = new_id("trn")

        async def event_gen():
            sanitizer = StreamingProposalSanitizer("spending-proposal")
            yield _sse("meta", {"thread_id": thread["id"], "thread_title": thread["title"], "user_message_id": user_msg["id"], "model": model})
            async for ev in runner.run_turn(
                scope_key=f"advisor:{user['id']}",
                turn_id=turn_id,
                user_id=user["id"],
                user_role=user["role"],
                workspace_dir=ws_dir,
                prompt=prompt,
                conversation_id=thread.get("agy_conversation_id") or "",
                model=model,
                effort=effort,
            ):
                if ev["type"] == "delta":
                    safe_content, prop_ev = sanitizer.feed_snapshot(ev.get("content") or "")
                    yield _sse("delta", {"content": safe_content})
                    if prop_ev:
                        yield _sse("proposal_building", prop_ev)
                elif ev["type"] == "done":
                    raw_content = ev.get("content") or ""
                    clean_content, parsed_props = extract_proposals_from_response(raw_content)
                    if ev.get("conversation_id"):
                        db.update_chat_thread(user["id"], thread["id"], agy_conversation_id=ev["conversation_id"])
                    asst_msg = db.add_chat_message(
                        user["id"],
                        thread["id"],
                        role="assistant",
                        content=clean_content,
                        steps=ev.get("steps") or [],
                        context={"model": ev.get("model", model), "portfolio_connected": bool(portfolio_ctx.get("found"))},
                    )
                    saved_props = [
                        db.create_chat_proposal(
                            user["id"],
                            thread["id"],
                            asst_msg["id"],
                            proposal_type=p["proposal_type"],
                            title=p["title"],
                            summary=p["summary"],
                            payload=p["payload"],
                        )
                        for p in parsed_props
                    ]
                    asst_msg["proposals"] = saved_props
                    usage = ev.get("usage") or {}
                    db.record_usage(
                        user_id=user["id"],
                        email=user["email"],
                        user_role=user["role"],
                        auth_mode=ev.get("auth_mode") or "subscription",
                        workflow="chat",
                        model=ev.get("model") or model,
                        input_tokens=int(usage.get("input_tokens") or 0),
                        output_tokens=int(usage.get("output_tokens") or 0),
                        cached_tokens=int(usage.get("cached_tokens") or 0),
                        duration_seconds=float(ev.get("duration_seconds") or 0.0),
                    )
                    yield _sse("done", {"message": asst_msg, "usage": usage})
                else:
                    yield _sse(ev["type"], ev)

        return StreamingResponse(
            event_gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/chat/proposals/{proposal_id}/apply")
    def apply_chat_proposal(proposal_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        prop = db.get_chat_proposal(user["id"], proposal_id)
        if not prop:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        if prop["status"] == "applied":
            return {"proposal": prop, "detail": "Already applied."}

        ptype = prop["proposal_type"]
        payload = prop.get("payload") or {}
        all_cats = db.list_categories(user["id"])
        cat_by_slug = {c["slug"]: c for c in all_cats}
        cat_by_name = {c["name"].strip().lower(): c for c in all_cats}
        result_detail = ""

        def _resolve_cat(ref: str) -> dict[str, Any] | None:
            key = str(ref or "").strip()
            if not key:
                return None
            return cat_by_slug.get(key) or cat_by_name.get(key.lower())

        def _valid_hex_color(raw: Any, fallback: str = "#64748b") -> str:
            s = str(raw or "").strip()
            if len(s) == 7 and s.startswith("#") and all(ch in "0123456789abcdefABCDEF" for ch in s[1:]):
                return s.lower()
            return fallback

        if ptype == "create_category":
            name = str(payload.get("name") or "").strip()[:80]
            if len(name) < 2:
                raise HTTPException(status_code=400, detail="Proposal category name must be at least 2 characters.")
            scope = "llc" if str(payload.get("entity_scope") or "").strip().lower() == "llc" else "personal"
            req_slug = str(payload.get("slug") or "").strip()
            existing = (
                (cat_by_slug.get(req_slug) if req_slug else None)
                or next((c for c in all_cats if c["entity_scope"] == scope and c["name"].strip().lower() == name.lower()), None)
            )
            if existing:
                cat = existing
                created_verb = f"Using existing category '{cat['name']}'"
            else:
                cat = db.create_category(
                    user["id"],
                    name=name,
                    entity_scope=scope,
                    color=_valid_hex_color(payload.get("color")),
                    slug=req_slug,
                )
                created_verb = f"Created category '{cat['name']}'"

            tx_ids = [str(x) for x in (payload.get("tx_ids") or []) if str(x).strip()]
            mkeys = {str(x).strip().upper() for x in (payload.get("merchant_keys") or []) if str(x).strip()}
            if mkeys:
                all_txs = db.list_transactions(user["id"], limit=25000)
                tx_ids.extend(t["id"] for t in all_txs if (t.get("merchant_key") or "").upper() in mkeys)
            tx_ids = list(dict.fromkeys(tx_ids))
            moved = 0
            if tx_ids:
                moved = db.bulk_update_transactions(
                    user["id"],
                    tx_ids,
                    {"category_id": cat["id"], "entity_scope": scope, "triage_reviewed": True},
                    mark_manual=True,
                )
            result_detail = f"{created_verb} and moved {moved} transaction(s)." if moved else f"{created_verb}."

        elif ptype == "rename_category":
            ref = str(payload.get("category_slug") or payload.get("old_name") or "").strip()
            cat = _resolve_cat(ref)
            if not cat:
                raise HTTPException(status_code=404, detail=f"Category '{ref}' not found.")
            new_name = str(payload.get("new_name") or payload.get("name") or "").strip()[:80]
            if len(new_name) < 2:
                raise HTTPException(status_code=400, detail="New category name must be at least 2 characters.")
            cat_patch: dict[str, Any] = {"name": new_name}
            if str(payload.get("color") or "").strip():
                cat_patch["color"] = _valid_hex_color(payload.get("color"), fallback=cat.get("color") or "#64748b")
            old_name = cat["name"]
            db.update_category(user["id"], cat["id"], cat_patch)
            result_detail = f"Renamed category '{old_name}' to '{new_name}'."

        elif ptype == "create_rule":
            pat = str(payload.get("pattern") or "").strip()
            if len(pat) < 2 or is_generic_rule_pattern(pat):
                raise HTTPException(status_code=400, detail=f"Proposal pattern '{pat}' is missing or too generic.")
            req_slug = str(payload.get("category_slug") or "").strip()
            cat = _resolve_cat(req_slug)
            if req_slug and not cat:
                raise HTTPException(
                    status_code=400,
                    detail=f"Category '{req_slug}' does not exist yet — apply any 'Create Category' proposal first.",
                )
            db.upsert_rule(
                user["id"],
                pattern=pat,
                match_type=str(payload.get("match_type") or "contains"),
                account_scope=str(payload.get("account_scope") or "any"),
                clean_merchant=str(payload.get("clean_merchant") or ""),
                category_id=cat["id"] if cat else None,
                flow_kind=str(payload.get("flow_kind") or ""),
                entity_scope=str(payload.get("entity_scope") or ""),
                is_one_off=payload.get("is_one_off"),
                source="ai",
            )
            reapplied = _reapply_rules_to_user_transactions(db, user["id"]) if payload.get("apply_to_existing", True) else 0
            result_detail = f"Saved rule for '{pat}' (updated {reapplied} existing transactions)."

        elif ptype == "recategorize_transactions":
            tx_ids = [str(x) for x in (payload.get("tx_ids") or []) if str(x).strip()]
            mkeys = {str(x).strip().upper() for x in (payload.get("merchant_keys") or []) if str(x).strip()}
            if mkeys:
                all_txs = db.list_transactions(user["id"], limit=25000)
                tx_ids.extend(t["id"] for t in all_txs if (t.get("merchant_key") or "").upper() in mkeys)
            tx_ids = list(dict.fromkeys(tx_ids))
            patch: dict[str, Any] = {"triage_reviewed": True}
            if payload.get("category_slug"):
                req_slug = str(payload["category_slug"]).strip()
                cat = _resolve_cat(req_slug)
                if not cat:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Category '{req_slug}' does not exist yet — apply any 'Create Category' proposal first.",
                    )
                patch["category_id"] = cat["id"]
            if payload.get("flow_kind") in {"expense", "tax", "transfer", "income", "refund"}:
                patch["flow_kind"] = payload["flow_kind"]
            if payload.get("entity_scope") in {"personal", "llc"}:
                patch["entity_scope"] = payload["entity_scope"]
            if payload.get("is_one_off") is not None:
                patch["is_one_off"] = bool(payload["is_one_off"])
            if payload.get("memo"):
                patch["memo"] = str(payload["memo"])
            updated = db.bulk_update_transactions(user["id"], tx_ids, patch, mark_manual=True)
            result_detail = f"Updated {updated} transaction(s)."

        elif ptype == "flag_one_offs":
            tx_ids = [str(x) for x in (payload.get("tx_ids") or []) if str(x).strip()]
            patch = {"is_one_off": bool(payload.get("is_one_off", True))}
            if payload.get("memo"):
                patch["memo"] = str(payload["memo"])
            updated = db.bulk_update_transactions(user["id"], tx_ids, patch, mark_manual=True)
            result_detail = f"Flagged {updated} transaction(s)."

        elif ptype == "update_life_notes":
            cur = db.get_settings(user["id"]).get("life_notes") or ""
            new_text = str(payload.get("notes") or "").strip()
            mode = str(payload.get("mode") or "append").lower()
            merged = new_text if (mode == "replace" or not cur.strip()) else f"{cur.rstrip()}\n\n{new_text}"
            db.update_settings(user["id"], {"life_notes": merged})
            result_detail = "Updated Life & Planning Notes."

        else:
            raise HTTPException(status_code=400, detail=f"Unsupported proposal type: {ptype}")

        updated_prop = db.update_proposal_status(user["id"], proposal_id, "applied")
        return {"proposal": updated_prop, "detail": result_detail}

    @app.post("/api/chat/proposals/{proposal_id}/dismiss")
    def dismiss_chat_proposal(proposal_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        updated = db.update_proposal_status(user["id"], proposal_id, "dismissed")
        if not updated:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        return {"proposal": updated}

    # ── Sample Demo Data & Clear ──────────────────────────────────────────────

    @app.post("/api/demo/seed")
    def seed_demo_data(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        uid = user["id"]
        if db.list_accounts(uid):
            raise HTTPException(status_code=400, detail="Accounts already exist. Clear data first before loading demo.")

        acc_p_chk = db.create_account(uid, name="Chase Personal Checking", institution="Chase", account_mask="****4120", account_type="checking", entity_scope="personal", notes="[sample]")
        acc_p_cc = db.create_account(uid, name="Chase Sapphire Reserve", institution="Chase", account_mask="****8891", account_type="credit_card", entity_scope="personal", notes="[sample]")
        acc_llc = db.create_account(uid, name="Hobby LLC Business Checking", institution="Chase", account_mask="****7734", account_type="checking", entity_scope="llc", notes="[sample]")
        acc_schwab = db.create_account(uid, name="Schwab Investor Checking", institution="Schwab", account_mask="****3055", account_type="checking", entity_scope="personal", notes="[sample]")

        categories = db.list_categories(uid)
        rules = db.list_rules(uid)

        today = today_in_tz(resolve_request_tz(request))
        p_chk_lines = ["Details,Posting Date,Description,Amount,Type,Balance,Check or Slip #"]
        p_cc_lines = ["Transaction Date,Post Date,Description,Category,Type,Amount,Memo"]
        llc_lines = ["Details,Posting Date,Description,Amount,Type,Balance,Check or Slip #"]
        schwab_lines = ["Date,Status,Type,CheckNumber,Description,Withdrawal,Deposit,RunningBalance"]

        for m_offset in range(6):
            ref = (today.replace(day=15) - timedelta(days=30 * m_offset))
            ym = ref.strftime("%Y-%m")
            d05 = f"{ym}-05"
            d10 = f"{ym}-10"
            d14 = f"{ym}-14"
            d18 = f"{ym}-18"
            d22 = f"{ym}-22"

            # Brokerage -> Schwab Checking draw ($12,000/mo), then Schwab Checking -> Chase Personal Checking
            schwab_lines.append(f"{d05},Posted,TRANSFER,,Funds Transfer from Brokerage ...465,,$12000.00,$30500.00")
            schwab_lines.append(f"{d05},Posted,ACH,,Electronic Withdrawal,$12000.00,,$18500.00")
            p_chk_lines.append(f"CREDIT,{d05},CHARLES SCHWAB MONEYLINK TRANSFER,12000.00,ACH_CREDIT,24500.00,")
            # Personal Chase -> LLC funding ($4,200/mo) — appears in BOTH accounts
            p_chk_lines.append(f"DEBIT,{d10},ONLINE TRANSFER TO BUSINESS LLC CHK 7734,-4200.00,ACCT_XFER,20300.00,")
            llc_lines.append(f"CREDIT,{d10},ONLINE TRANSFER FROM PERSONAL CHK 4120,4200.00,ACCT_XFER,16200.00,")
            # Housing & Utilities on Personal Checking
            p_chk_lines.append(f"DEBIT,{d05},CHASE HOME LENDING MORTGAGE,-3450.00,ACH_DEBIT,21050.00,")
            p_chk_lines.append(f"DEBIT,{d14},DUKE ENERGY ELECTRIC CO,-215.40,ACH_DEBIT,20084.60,")
            # Chase CC payment from Personal Checking (excluded transfer!)
            p_chk_lines.append(f"DEBIT,{d22},PAYMENT TO CHASE CARD ENDING IN 8891,-3120.00,ACH_DEBIT,16964.60,")
            p_cc_lines.append(f"{d22},{d22},AUTOMATIC PAYMENT - THANK,,Payment,3120.00,")

            # Chase Credit Card everyday spending
            p_cc_lines.append(f"{d05},{d05},WHOLE FOODS MARKET 10244,Groceries,Sale,-685.30,")
            p_cc_lines.append(f"{d10},{d10},TRADER JOES #118,Groceries,Sale,-242.15,")
            p_cc_lines.append(f"{d14},{d14},SWEETGREEN & LOCAL BISTRO,Food & Drink,Sale,-465.80,")
            p_cc_lines.append(f"{d18},{d18},AMZN MKTP US*2K9P11,Shopping,Sale,-389.45,")
            p_cc_lines.append(f"{d18},{d18},DELTA AIR LINES,Travel,Sale,-620.00,")
            p_cc_lines.append(f"{d22},{d22},NETFLIX.COM,Entertainment,Sale,-22.99,")
            p_cc_lines.append(f"{d22},{d22},SHELL OIL 57442,Gas,Sale,-118.40,")

            # LLC monthly ACH & auto-debits (~$4,200/mo -> ~$50k/yr!)
            llc_lines.append(f"DEBIT,{d05},ORIG CO NAME:AMAZON WEB SERVICES,-1480.00,ACH_DEBIT,14720.00,")
            llc_lines.append(f"DEBIT,{d10},ORIG CO NAME:ANTHROPIC API,-620.00,ACH_DEBIT,14100.00,")
            llc_lines.append(f"DEBIT,{d14},ORIG CO NAME:NORTHSTAR LABS CONSULTING,-1650.00,ACH_DEBIT,12450.00,")
            llc_lines.append(f"DEBIT,{d18},ORIG CO NAME:MCMASTER-CARR SUPPLY,-395.00,ACH_DEBIT,12055.00,")

        # Quarterly estimated tax payment, one large check, and one big one-off home repair
        recent = (today - timedelta(days=20)).isoformat()
        p_chk_lines.append(f"DEBIT,{recent},IRS USATAXPYMT ESTIMATED TAX,-11500.00,ACH_DEBIT,9500.00,")
        p_chk_lines.append(f"CHECK,{recent},CHECK #1042,-850.00,CHECK_PAID,8650.00,1042")
        p_chk_lines.append(f"DEBIT,{recent},ZELLE PAYMENT TO ALEX RIVERA,-420.00,QUICKPAY_DEBIT,8230.00,")
        p_cc_lines.append(f"{recent},{recent},APEX ROOFING & SOLAR REPAIR,Home,Sale,-8400.00,")

        for acc, fname, lines in (
            (acc_p_chk, "sample_chase_personal_checking.csv", p_chk_lines),
            (acc_p_cc, "sample_chase_credit_card.csv", p_cc_lines),
            (acc_llc, "sample_chase_llc_checking.csv", llc_lines),
            (acc_schwab, "sample_schwab_checking.csv", schwab_lines),
        ):
            parsed = parse_transactions_csv("\n".join(lines), account=acc, categories=categories, rules=rules)
            db.create_import_and_insert_transactions(
                uid,
                account_id=acc["id"],
                filename=fname,
                detected_format=parsed["detected_format"],
                rows_total=parsed["rows_total"],
                rows_skipped=parsed["rows_skipped"],
                parsed_rows=parsed["parsed_rows"],
            )
        _reconcile_user_transfers(db, uid)

        # Mark the big roofing charge as a one-off sample
        for t in db.list_transactions(uid, search="APEX ROOFING", limit=5):
            db.update_transaction(uid, t["id"], {"is_one_off": True, "memo": "One-time roof repair"}, mark_manual=True)

        db.update_settings(
            uid,
            {
                "life_notes": (
                    "- Hobby LLC project runs ~$50k/yr via Chase Business Checking (mostly cloud/API + contractors).\n"
                    "- Quarterly federal estimated taxes are tracked separately from baseline living spend.\n"
                    "- Sample demo workspace: clear sample data whenever ready to upload real Chase/Schwab CSVs."
                ),
            },
        )
        return {"ok": True}

    @app.post("/api/data/clear")
    def clear_data(body: ClearDataRequest, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        deleted = db.clear_user_spending_data(user["id"], only_sample=(body.scope == "sample"))
        return {"ok": True, "deleted": deleted}

    return app
