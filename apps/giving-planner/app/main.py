from __future__ import annotations

import asyncio
import csv
import hmac
import io
import json
import logging
import re
import time
import uuid
from collections.abc import AsyncIterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from fastapi import (
    Depends,
    FastAPI,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
)
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.agent_runner import DockerAgyRunner
from app.analytics import compute_overview
from app.auth import (
    SESSION_COOKIE,
    SESSION_MAX_AGE,
    AuthError,
    TokenSigner,
    verify_google_credential,
)
from app.config import Settings, get_suite_apps_for_user, load_settings
from app.db import Database, normalize_ein, normalize_org_key
from app.extractor import ExtractionError, extract_donation_receipt, extract_pdf_text_local
from app.parsers import parse_giving_csv
from app.portfolio_bridge import fetch_portfolio_context
from app.prompts import (
    StreamingProposalSanitizer,
    build_advisor_prompt,
    export_advisor_workspace,
    extract_proposals_from_response,
)
from app.propublica import ProPublicaError, fetch_org_990, search_nonprofits

logger = logging.getLogger("giving_planner.main")
STATIC_DIR = Path(__file__).resolve().parent / "static"
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


# ── Pydantic Request Schemas ─────────────────────────────────────────────────


class GoogleAuthRequest(BaseModel):
    credential: str


class SettingsUpdateRequest(BaseModel):
    daf_provider: str | None = None
    annual_giving_target_usd: float | None = None
    target_pct_of_portfolio: float | None = None
    review_cadence_months: int | None = None
    marginal_fed_state_rate_pct: float | None = None
    ltcg_rate_pct: float | None = None
    thesis_notes: str | None = None


class CauseCreateRequest(BaseModel):
    name: str
    target_pct: float = 0.0
    color: str = "#4a6318"
    description: str = ""
    slug: str = ""


class CauseUpdateRequest(BaseModel):
    name: str | None = None
    target_pct: float | None = None
    color: str | None = None
    description: str | None = None
    sort_order: int | None = None


class OrgCreateRequest(BaseModel):
    name: str
    ein: str = ""
    cause_bucket_id: str | None = None
    status: str = "active"
    verdict: str = "unreviewed"
    city: str = ""
    state: str = ""
    website: str = ""
    summary_notes: str = ""


class OrgUpdateRequest(BaseModel):
    name: str | None = None
    ein: str | None = None
    cause_bucket_id: str | None = None
    status: str | None = None
    verdict: str | None = None
    city: str | None = None
    state: str | None = None
    website: str | None = None
    summary_notes: str | None = None
    last_reviewed_at: str | None = None


class OrgEnrichRequest(BaseModel):
    ein: str = ""
    force_refresh: bool = False


class OrgAuditRequest(BaseModel):
    verdict: str = "keep"
    reviewed_at: str = ""
    score_evidence: int | None = None
    score_cost_effectiveness: int | None = None
    score_room_for_funding: int | None = None
    score_transparency: int | None = None
    score_alignment: int | None = None
    external_ratings: dict[str, Any] | None = None
    rationale_md: str = ""


class GrantCreateRequest(BaseModel):
    org_id: str | None = None
    org_name: str = ""
    ein: str = ""
    cause_bucket_id: str | None = None
    grant_date: str
    paid_date: str = ""
    amount_usd: float
    channel: str = "daf"
    status: str = "approved"
    designation: str = ""
    is_recurring: bool = False
    memo: str = ""


class GrantUpdateRequest(BaseModel):
    org_id: str | None = None
    grant_date: str | None = None
    paid_date: str | None = None
    amount_usd: float | None = None
    channel: str | None = None
    status: str | None = None
    designation: str | None = None
    is_recurring: bool | None = None
    memo: str | None = None


class ContributionCreateRequest(BaseModel):
    contrib_date: str
    fmv_usd: float
    asset_kind: str = "stock"
    asset_source: str = ""
    symbol: str = ""
    asset_description: str = ""
    shares: float | None = None
    cost_basis_usd: float | None = None
    status: str = "complete"
    memo: str = ""


class ContributionUpdateRequest(BaseModel):
    contrib_date: str | None = None
    date_estimated: bool | None = None
    asset_kind: str | None = None
    symbol: str | None = None
    asset_description: str | None = None
    shares: float | None = None
    fmv_usd: float | None = None
    cost_basis_usd: float | None = None
    status: str | None = None
    memo: str | None = None


class DafCheckpointRequest(BaseModel):
    as_of_date: str
    balance_usd: float
    notes: str = ""
    holdings: list[dict[str, Any]] | None = None


class SlateItemInput(BaseModel):
    org_id: str
    amount_usd: float
    designation: str = ""
    rationale: str = ""


class SlateUpsertRequest(BaseModel):
    title: str
    target_budget_usd: float = 0.0
    notes: str = ""
    items: list[SlateItemInput] = []


class SlateExecuteRequest(BaseModel):
    grant_date: str = ""
    channel: str = "daf"
    item_ids: list[str] | None = None


class AdvisorThreadCreateRequest(BaseModel):
    title: str = "New Giving Audit"


class AdvisorMessageRequest(BaseModel):
    message: str
    timeframe: str = "12m"
    year: int | None = None
    channel: str = "all"
    custom_from: str = ""
    custom_to: str = ""
    client_context: dict[str, Any] | None = None


def _touch_activity(settings: Settings) -> None:
    try:
        settings.activity_touch_path.parent.mkdir(parents=True, exist_ok=True)
        settings.activity_touch_path.write_text(str(int(time.time())), encoding="utf-8")
    except OSError:
        pass


def _estimate_cost_usd(usage: dict[str, int], model: str) -> float:
    inp = int(usage.get("input_tokens") or 0)
    out = int(usage.get("output_tokens") or 0)
    cached = int(usage.get("cached_tokens") or 0)
    uncached = max(0, inp - cached)
    low_m = (model or "").lower()
    if "neon" in low_m or "pro" in low_m:
        return round((uncached * 1.25 + cached * 0.3125 + out * 10.0) / 1_000_000.0, 5)
    return round((uncached * 0.30 + cached * 0.075 + out * 2.50) / 1_000_000.0, 5)


def create_giving_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or load_settings()
    db = Database(cfg.db_path)
    signer = TokenSigner(cfg.app_secret_key)
    runner = DockerAgyRunner(cfg)

    app = FastAPI(title="Giving Planner", docs_url=None, redoc_url=None)
    app.state.settings = cfg
    app.state.db = db
    app.state.runner = runner

    def _public_boot_config() -> dict[str, Any]:
        return {
            "app_key": "giving",
            "app_name": "Giving Planner",
            "google_oauth_client_id": cfg.google_oauth_client_id,
            "dev_bypass_enabled": bool(cfg.dev_bypass_email),
            "wake_origin": cfg.wake_origin,
            "sentry_frontend_dsn": cfg.sentry_frontend_dsn,
            "sentry_environment": cfg.sentry_environment,
            "sentry_release": cfg.sentry_release,
        }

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

    def _suite_for_user(user: dict[str, Any]) -> dict[str, Any]:
        suite = get_suite_apps_for_user(
            email=user["email"],
            allowlist_file=cfg.allowlist_file,
            wake_origin=cfg.wake_origin,
            current_app_key="giving",
        )
        suite["is_admin"] = bool(suite["is_admin"] or user.get("role") == "admin")
        return suite

    def get_current_user(request: Request) -> dict[str, Any]:
        token = request.cookies.get(SESSION_COOKIE, "")
        if not token:
            raise HTTPException(status_code=401, detail="Not authenticated.")
        data = signer.verify_session(token)
        if not data:
            raise HTTPException(status_code=401, detail="Session expired or invalid.")
        user = db.get_user(str(data["uid"]))
        if not user:
            raise HTTPException(status_code=401, detail="User not found.")
        # Enforce live-reloading allowlist on every request (except active dev bypass match)
        if cfg.dev_bypass_email and user["email"] == cfg.dev_bypass_email:
            role = "admin"
        else:
            role = cfg.role_for_email(user["email"])
            if not role:
                raise HTTPException(status_code=403, detail="Account is no longer on the allowlist.")
        if role != user.get("role"):
            user = db.upsert_user(
                email=user["email"],
                name=user.get("name", ""),
                picture=user.get("picture", ""),
                role=role,
            )
        _touch_activity(cfg)
        return user

    def _build_user_overview(
        user: dict[str, Any],
        *,
        timeframe: str = "12m",
        year: int | None = None,
        channel: str = "all",
        custom_from: str = "",
        custom_to: str = "",
        include_portfolio: bool = True,
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        uid = user["id"]
        orgs = db.list_orgs(uid)
        causes = db.list_causes(uid)
        grants = db.list_grants(uid)
        contribs = db.list_contributions(uid)
        ckpts = db.list_daf_checkpoints(uid)
        slates = db.list_slates(uid)
        user_settings = db.get_user_settings(uid)
        p_ctx = fetch_portfolio_context(cfg, user["email"]) if include_portfolio else None
        overview = compute_overview(
            orgs=orgs,
            causes=causes,
            all_grants=grants,
            all_contributions=contribs,
            checkpoints=ckpts,
            slates=slates,
            settings=user_settings,
            portfolio_context=p_ctx,
            timeframe=timeframe,
            year=year,
            channel=channel,
            custom_from=custom_from,
            custom_to=custom_to,
        )
        return overview, p_ctx

    # ── Static, Health & PWA Shell ───────────────────────────────────────────

    @app.get("/healthz")
    def healthz() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/favicon.ico")
    def favicon() -> Response:
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
            '<rect width="32" height="32" rx="8" fill="#4a6318"/>'
            '<text x="16" y="22" text-anchor="middle" fill="#ffffff" '
            'font-family="system-ui,sans-serif" font-size="18" font-weight="700">G</text>'
            "</svg>"
        )
        return Response(content=svg, media_type="image/svg+xml")

    @app.get("/manifest.json")
    def manifest() -> FileResponse:
        return FileResponse(STATIC_DIR / "manifest.json", media_type="application/manifest+json")

    @app.get("/sw.js")
    def service_worker() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "sw.js",
            media_type="application/javascript",
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/", response_class=HTMLResponse)
    def index_page() -> HTMLResponse:
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        boot_json = json.dumps(_public_boot_config()).replace("</", "<\\/")
        rendered = html.replace("__BOOT_CONFIG_JSON__", boot_json)
        return HTMLResponse(content=rendered, headers={"Cache-Control": "no-store"})

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    # ── Internal Bridge (for future lightweight Tax app) ─────────────────────

    @app.get("/internal/context")
    def internal_giving_context(
        request: Request,
        email: str = Query(..., min_length=3, max_length=254),
        tax_year: int | None = Query(default=None),
    ) -> dict[str, Any]:
        """Read-only localhost charitable giving summary bridge for sibling apps (e.g., Tax Checkup)."""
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

        yr = tax_year or date.today().year
        ov, _ = _build_user_overview(
            user,
            timeframe="full_year",
            year=yr,
            channel="all",
            include_portfolio=False,
        )
        kpis = ov["kpis"]
        return {
            "found": True,
            "email": norm_email,
            "tax_year": yr,
            "is_sample_data": ov["is_sample_data"],
            "daf_contributions_fmv_usd": kpis["total_contributed_usd"],
            "daf_stock_contributions_fmv_usd": kpis["stock_contributed_usd"],
            "daf_cash_contributions_fmv_usd": kpis["cash_contributed_usd"],
            "direct_charitable_grants_usd": kpis["direct_granted_usd"],
            "total_deductible_giving_usd": round(
                float(kpis["total_contributed_usd"]) + float(kpis["direct_granted_usd"]), 2
            ),
            "daf_grants_distributed_usd": kpis["daf_granted_usd"],
            "avoided_capital_gains_usd": kpis["avoided_gain_usd"],
            "daf_balance_usd": kpis["daf_balance_usd"],
            "daf_balance_as_of": kpis["daf_balance_as_of"],
        }

    # ── Auth & Session ───────────────────────────────────────────────────────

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
        return {"user": user, "suite": _suite_for_user(user)}

    @app.post("/api/auth/dev-login")
    def auth_dev_login(response: Response) -> dict[str, Any]:
        if not cfg.dev_bypass_email:
            raise HTTPException(status_code=403, detail="Local dev bypass login is disabled.")
        user = db.upsert_user(
            email=cfg.dev_bypass_email,
            name="Local Developer",
            picture="",
            role="admin",
        )
        _set_session_cookie(response, user)
        _touch_activity(cfg)
        return {"user": user, "suite": _suite_for_user(user)}

    @app.post("/api/auth/logout")
    def auth_logout(response: Response) -> dict[str, bool]:
        response.delete_cookie(key=SESSION_COOKIE, path="/")
        return {"ok": True}

    @app.get("/api/me")
    def api_me(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        usage = db.get_monthly_usage(user["id"])
        return {
            "user": user,
            "suite": _suite_for_user(user),
            "settings": db.get_user_settings(user["id"]),
            "usage": usage,
            "limits": cfg.effective_limits(),
        }

    # ── Overview, Settings, Sample & Export ──────────────────────────────────

    @app.get("/api/overview")
    def api_overview(
        timeframe: str = Query(default="12m"),
        year: int | None = Query(default=None),
        channel: str = Query(default="all"),
        custom_from: str = Query(default=""),
        custom_to: str = Query(default=""),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        ov, _ = _build_user_overview(
            user,
            timeframe=timeframe,
            year=year,
            channel=channel,
            custom_from=custom_from,
            custom_to=custom_to,
        )
        ov["settings"] = db.get_user_settings(user["id"])
        ov["causes"] = db.list_causes(user["id"])
        ov["checkpoints"] = db.list_daf_checkpoints(user["id"])[:10]
        ov["slates"] = db.list_slates(user["id"])
        ov["import_batches"] = db.list_import_batches(user["id"], limit=15)
        return ov

    @app.patch("/api/settings")
    def api_update_settings(
        body: SettingsUpdateRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        return db.update_user_settings(user["id"], body.model_dump(exclude_none=True))

    @app.post("/api/sample/seed")
    def api_seed_sample(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        return db.seed_sample_data(user["id"])

    @app.post("/api/sample/clear")
    def api_clear_sample(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        db.clear_all_user_data(user["id"])
        return {"cleared": True}

    @app.get("/api/export")
    def api_export(
        format: str = Query(default="json"),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> Response:
        fmt = format.strip().lower()
        if fmt == "csv":
            grants = db.list_grants(user["id"])
            buf = io.StringIO()
            w = csv.writer(buf)
            w.writerow(
                ["grant_date", "org_name", "ein", "cause", "amount_usd", "channel", "status", "designation", "memo"]
            )
            for g in grants:
                w.writerow(
                    [
                        g["grant_date"],
                        g["org_name"],
                        g.get("org_ein_formatted", ""),
                        g.get("cause_name") or "",
                        f"{float(g['amount_usd']):.2f}",
                        g["channel"],
                        g["status"],
                        g.get("designation", ""),
                        g.get("memo", ""),
                    ]
                )
            return Response(
                content=buf.getvalue(),
                media_type="text/csv",
                headers={"Content-Disposition": 'attachment; filename="giving-grants-export.csv"'},
            )
        payload = db.export_all_user_data(user["id"])
        return JSONResponse(
            content=payload,
            headers={"Content-Disposition": 'attachment; filename="giving-planner-export.json"'},
        )

    # ── Causes ───────────────────────────────────────────────────────────────

    @app.get("/api/causes")
    def api_list_causes(user: dict[str, Any] = Depends(get_current_user)) -> list[dict[str, Any]]:
        return db.list_causes(user["id"])

    @app.post("/api/causes", status_code=201)
    def api_create_cause(
        body: CauseCreateRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        try:
            return db.create_cause(user["id"], **body.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.patch("/api/causes/{cause_id}")
    def api_update_cause(
        cause_id: str,
        body: CauseUpdateRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        updated = db.update_cause(user["id"], cause_id, body.model_dump(exclude_none=True))
        if not updated:
            raise HTTPException(status_code=404, detail="Cause bucket not found.")
        return updated

    @app.delete("/api/causes/{cause_id}")
    def api_delete_cause(
        cause_id: str,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, bool]:
        if not db.delete_cause(user["id"], cause_id):
            raise HTTPException(status_code=404, detail="Cause bucket not found.")
        return {"deleted": True}

    # ── Organizations, ProPublica 990 Enrichment, Audits & Docs ──────────────

    @app.get("/api/orgs")
    def api_list_orgs(user: dict[str, Any] = Depends(get_current_user)) -> list[dict[str, Any]]:
        ov, _ = _build_user_overview(user, timeframe="12m", include_portfolio=False)
        return ov["organizations"]

    @app.post("/api/orgs", status_code=201)
    def api_create_org(
        body: OrgCreateRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        try:
            org, created = db.find_or_create_org(user["id"], **body.model_dump())
            return {**org, "created": created}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/orgs/{org_id}")
    def api_get_org(org_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        org = db.get_org(user["id"], org_id)
        if not org:
            raise HTTPException(status_code=404, detail="Organization not found.")
        org["grants"] = db.list_grants(user["id"], org_id=org_id)
        return org

    @app.patch("/api/orgs/{org_id}")
    def api_update_org(
        org_id: str,
        body: OrgUpdateRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        payload = body.model_dump(exclude_unset=True)
        updated = db.update_org(user["id"], org_id, payload)
        if not updated:
            raise HTTPException(status_code=404, detail="Organization not found.")
        return updated

    @app.delete("/api/orgs/{org_id}")
    def api_delete_org(org_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
        if not db.delete_org(user["id"], org_id):
            raise HTTPException(status_code=404, detail="Organization not found.")
        return {"deleted": True}

    @app.get("/api/propublica/search")
    def api_propublica_search(
        q: str = Query(..., min_length=2, max_length=120),
        state: str = Query(default="", max_length=2),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        try:
            results = search_nonprofits(q, state=state, limit=12)
            return {"query": q, "results": results}
        except ProPublicaError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @app.post("/api/orgs/{org_id}/enrich-990")
    def api_enrich_org_990(
        org_id: str,
        body: OrgEnrichRequest | None = None,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        org = db.get_org(user["id"], org_id)
        if not org:
            raise HTTPException(status_code=404, detail="Organization not found.")
        req = body or OrgEnrichRequest()
        target_ein = normalize_ein(req.ein) or normalize_ein(org.get("ein"))
        candidates: list[dict[str, Any]] = []

        if not target_ein:
            try:
                candidates = search_nonprofits(org["name"], limit=8)
            except ProPublicaError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
            if not candidates:
                raise HTTPException(
                    status_code=404,
                    detail=f"No ProPublica matches found for '{org['name']}'. Search manually or enter its 9-digit EIN.",
                )
            # Pick exact canonical match if available, otherwise top high-confidence match if unambiguous
            org_ckey = normalize_org_key(org["name"])
            exact = [c for c in candidates if normalize_org_key(c["name"]) == org_ckey]
            if exact:
                target_ein = exact[0]["ein"]
            elif len(candidates) == 1:
                target_ein = candidates[0]["ein"]
            else:
                return {
                    "matched": False,
                    "needs_selection": True,
                    "org": org,
                    "candidates": candidates,
                }

        # Check 7-day SQLite cache unless force_refresh or EIN changed
        if (
            not req.force_refresh
            and org.get("ein") == target_ein
            and org.get("propublica_synced_at")
            and org.get("filings_990")
        ):
            try:
                synced_dt = date.fromisoformat(org["propublica_synced_at"][:10])
                if date.today() - synced_dt < timedelta(days=7):
                    return {"matched": True, "cached": True, "org": org}
            except ValueError:
                pass

        try:
            res = fetch_org_990(target_ein)
        except ProPublicaError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        updated = db.save_org_propublica(
            user["id"],
            org_id,
            ein=res["ein"],
            org_meta=res["org_meta"],
            filings=res["filings"],
        )
        return {"matched": True, "cached": False, "org": updated}

    @app.post("/api/orgs/enrich-missing")
    def api_enrich_missing_orgs(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        orgs = db.list_orgs(user["id"])
        targets = [o for o in orgs if o.get("status") != "sunset" and not o.get("filings_990")]
        enriched: list[str] = []
        needs_review: list[dict[str, Any]] = []
        errors: list[dict[str, str]] = []

        for idx, org in enumerate(targets[:15]):
            if idx > 0:
                time.sleep(0.25)
            ein = normalize_ein(org.get("ein"))
            try:
                if not ein:
                    cands = search_nonprofits(org["name"], limit=5)
                    if not cands:
                        needs_review.append({"org_id": org["id"], "name": org["name"], "reason": "No ProPublica match"})
                        continue
                    ckey = normalize_org_key(org["name"])
                    exact = [c for c in cands if normalize_org_key(c["name"]) == ckey]
                    if exact:
                        ein = exact[0]["ein"]
                    elif len(cands) == 1:
                        ein = cands[0]["ein"]
                    else:
                        needs_review.append(
                            {
                                "org_id": org["id"],
                                "name": org["name"],
                                "reason": f"{len(cands)} matches — pick EIN in org detail",
                                "candidates": cands[:4],
                            }
                        )
                        continue
                res = fetch_org_990(ein)
                db.save_org_propublica(
                    user["id"],
                    org["id"],
                    ein=res["ein"],
                    org_meta=res["org_meta"],
                    filings=res["filings"],
                )
                enriched.append(org["name"])
            except ProPublicaError as exc:
                errors.append({"org_id": org["id"], "name": org["name"], "error": str(exc)})

        return {
            "checked": len(targets[:15]),
            "enriched": enriched,
            "needs_review": needs_review,
            "errors": errors,
        }

    @app.post("/api/orgs/{org_id}/audits", status_code=201)
    def api_add_org_audit(
        org_id: str,
        body: OrgAuditRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        updated = db.add_org_audit(user["id"], org_id, **body.model_dump(), created_by="user")
        if not updated:
            raise HTTPException(status_code=404, detail="Organization not found.")
        return updated

    @app.post("/api/orgs/{org_id}/documents", status_code=201)
    async def api_upload_org_doc(
        org_id: str,
        file: UploadFile = File(...),
        doc_kind: str = Form(default="impact_report"),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        org = db.get_org(user["id"], org_id)
        if not org:
            raise HTTPException(status_code=404, detail="Organization not found.")
        raw = await file.read()
        if not raw:
            raise HTTPException(status_code=400, detail="Uploaded document is empty.")
        if len(raw) > 20 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="Document exceeds 20 MiB limit.")

        orig_name = Path(file.filename or "report.pdf").name
        safe_name = _SAFE_FILENAME_RE.sub("_", orig_name)[:120] or "report.pdf"
        docs_dir = cfg.user_org_docs_dir(user["id"])
        stored = docs_dir / f"{uuid.uuid4().hex[:8]}_{safe_name}"
        stored.write_bytes(raw)

        mime = (file.content_type or "application/pdf").split(";")[0].strip().lower()
        if mime == "application/pdf" or safe_name.lower().endswith(".pdf"):
            extracted = extract_pdf_text_local(raw)
        elif mime.startswith("text/") or safe_name.lower().endswith((".txt", ".md")):
            extracted = raw.decode("utf-8", errors="replace")[:100_000]
        else:
            extracted = ""

        doc = db.add_org_document(
            user["id"],
            org_id,
            filename=orig_name,
            stored_path=str(stored),
            mime_type=mime,
            extracted_text=extracted,
            doc_kind=doc_kind,
        )
        return {
            "id": doc["id"],
            "filename": doc["filename"],
            "doc_kind": doc["doc_kind"],
            "text_length": len(doc["extracted_text"]),
            "uploaded_at": doc["uploaded_at"],
        }

    @app.delete("/api/orgs/{org_id}/documents/{doc_id}")
    def api_delete_org_doc(
        org_id: str,
        doc_id: str,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, bool]:
        deleted = db.delete_org_document(user["id"], doc_id)
        if not deleted or deleted["org_id"] != org_id:
            raise HTTPException(status_code=404, detail="Document not found.")
        try:
            Path(deleted["stored_path"]).unlink(missing_ok=True)
        except OSError:
            pass
        return {"deleted": True}

    # ── CSV Import (Multi-file Schwab Grants / Contributions / Positions / Brokerage) ──

    def _parse_column_map(raw_map: str) -> dict[str, str] | None:
        if not raw_map.strip():
            return None
        try:
            obj = json.loads(raw_map)
            return obj if isinstance(obj, dict) else None
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=400, detail="Invalid column_map JSON.") from exc

    @app.post("/api/import/preview")
    async def api_import_preview(
        files: list[UploadFile] = File(...),
        column_map: str = Form(default=""),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        cmap = _parse_column_map(column_map)
        existing_g_fps = db.existing_grant_fingerprints(user["id"])
        existing_c_fps = db.existing_contribution_fingerprints(user["id"])
        existing_orgs = db.list_orgs(user["id"])
        known_eins = {o["ein"] for o in existing_orgs if o.get("ein")}
        known_keys = {o["canonical_key"] for o in existing_orgs}

        previews: list[dict[str, Any]] = []
        for f in files[:10]:
            raw = await f.read()
            if not raw:
                continue
            text = raw.decode("utf-8-sig", errors="replace")
            try:
                parsed = parse_giving_csv(text, filename=f.filename or "upload.csv", column_map=cmap)
            except ValueError as exc:
                previews.append({"filename": f.filename or "upload.csv", "error": str(exc)})
                continue

            new_grants = [g for g in parsed["grants"] if g["fingerprint"] not in existing_g_fps]
            dup_grants = len(parsed["grants"]) - len(new_grants)

            backfill_preview = 0
            new_contribs = []
            dup_contribs = 0
            est_pool = [c for c in db.list_contributions(user["id"]) if c.get("date_estimated")]
            used_est_ids: set[str] = set()
            for c in parsed["contributions"]:
                if (
                    parsed["detected_format"] == "schwab_brokerage_daf_transfers"
                    and c.get("symbol")
                    and c.get("shares")
                    and not c.get("date_estimated")
                ):
                    sym_u = str(c["symbol"]).upper()
                    sh_f = float(c["shares"])
                    fmv_f = float(c.get("fmv_usd") or 0.0)
                    cands = [
                        e
                        for e in est_pool
                        if e["id"] not in used_est_ids
                        and str(e.get("symbol") or "").upper() == sym_u
                        and e.get("shares") is not None
                        and abs(float(e["shares"]) - sh_f) < 0.001
                    ]
                    if cands:
                        cands.sort(key=lambda e: abs(float(e["fmv_usd"]) - fmv_f))
                        used_est_ids.add(cands[0]["id"])
                        backfill_preview += 1
                        continue
                    if db.has_dated_contribution(
                        user["id"], contrib_date=c["contrib_date"], symbol=sym_u, shares=sh_f
                    ):
                        dup_contribs += 1
                        continue
                if c["fingerprint"] in existing_c_fps:
                    dup_contribs += 1
                else:
                    new_contribs.append(c)

            discovered_orgs: list[str] = []
            seen_new = set()
            for g in new_grants:
                ein = g.get("ein") or ""
                ck = g["canonical_key"]
                if (ein and ein in known_eins) or ck in known_keys or ck in seen_new:
                    continue
                seen_new.add(ck)
                discovered_orgs.append(g["org_name"])

            previews.append(
                {
                    "filename": f.filename or "upload.csv",
                    "detected_format": parsed["detected_format"],
                    "needs_mapping": parsed.get("needs_mapping", False),
                    "headers": parsed.get("headers", []),
                    "as_of_date": parsed.get("as_of_date", ""),
                    "rows_total": parsed["rows_total"],
                    "rows_skipped": parsed["rows_skipped"],
                    "new_grants_count": len(new_grants),
                    "duplicate_grants_count": dup_grants,
                    "new_contributions_count": len(new_contribs),
                    "duplicate_contributions_count": dup_contribs,
                    "backfill_dates_count": backfill_preview,
                    "estimated_date_count": parsed.get("estimated_date_count", 0),
                    "discovered_orgs": discovered_orgs[:25],
                    "checkpoint": parsed.get("checkpoint"),
                    "sample_grants": new_grants[:5],
                    "sample_contributions": new_contribs[:5],
                    "warnings": parsed.get("warnings", []),
                }
            )
        return {"files": previews}

    @app.post("/api/import/commit")
    async def api_import_commit(
        files: list[UploadFile] = File(...),
        column_map: str = Form(default=""),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        cmap = _parse_column_map(column_map)
        uid = user["id"]
        # Clear sample flag once real data is imported
        if db.get_user_settings(uid).get("is_sample_data"):
            db.update_user_settings(uid, {"is_sample_data": False})

        existing_g_fps = db.existing_grant_fingerprints(uid)
        existing_c_fps = db.existing_contribution_fingerprints(uid)
        results: list[dict[str, Any]] = []
        created_org_ids: list[str] = []

        for f in files[:10]:
            fname = f.filename or "upload.csv"
            raw = await f.read()
            if not raw:
                continue
            text = raw.decode("utf-8-sig", errors="replace")
            try:
                parsed = parse_giving_csv(text, filename=fname, column_map=cmap)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=f"{fname}: {exc}") from exc

            if parsed.get("needs_mapping"):
                raise HTTPException(
                    status_code=400,
                    detail=f"{fname}: unrecognized CSV dialect — provide column mapping in preview first.",
                )

            g_ins = g_dup = c_ins = c_dup = backfilled = 0
            ckpt_saved = False

            batch = db.record_import_batch(
                uid,
                filename=fname,
                detected_format=parsed["detected_format"],
                rows_total=parsed["rows_total"],
                rows_inserted=0,
                rows_duplicate=0,
                rows_skipped=parsed["rows_skipped"],
                summary={},
            )

            for g in parsed["grants"]:
                fp = g["fingerprint"]
                if fp in existing_g_fps:
                    g_dup += 1
                    continue
                org, was_new = db.find_or_create_org(uid, name=g["org_name"], ein=g.get("ein", ""))
                if was_new:
                    created_org_ids.append(org["id"])
                db.create_grant(
                    uid,
                    org_id=org["id"],
                    grant_date=g["grant_date"],
                    paid_date=g.get("paid_date", ""),
                    amount_usd=g["amount_usd"],
                    channel=g.get("channel", "daf"),
                    status=g.get("status", "approved"),
                    designation=g.get("designation", ""),
                    external_ref=g.get("external_ref", ""),
                    fingerprint=fp,
                    memo=g.get("memo", ""),
                    raw_org_name=g["org_name"],
                    import_batch_id=batch["id"],
                )
                existing_g_fps.add(fp)
                g_ins += 1

            for c in parsed["contributions"]:
                # If this is a Schwab Brokerage transfer with real date, try backfilling an estimated 01/01/2001 DAF row first
                if (
                    parsed["detected_format"] == "schwab_brokerage_daf_transfers"
                    and c.get("symbol")
                    and c.get("shares")
                    and not c.get("date_estimated")
                ):
                    matched_id = db.backfill_estimated_contribution_date(
                        uid,
                        symbol=c["symbol"],
                        shares=float(c["shares"]),
                        real_date=c["contrib_date"],
                        fmv_hint=float(c["fmv_usd"]) if c.get("fmv_usd") else None,
                    )
                    if matched_id:
                        backfilled += 1
                        continue
                    if db.has_dated_contribution(
                        uid,
                        contrib_date=c["contrib_date"],
                        symbol=c["symbol"],
                        shares=float(c["shares"]),
                    ):
                        c_dup += 1
                        continue
                if c.get("backfill_only") or float(c.get("fmv_usd") or 0.0) <= 0:
                    continue
                fp = c["fingerprint"]
                if fp in existing_c_fps:
                    c_dup += 1
                    continue
                db.create_contribution(
                    uid,
                    contrib_date=c["contrib_date"],
                    raw_date=c.get("raw_date", c["contrib_date"]),
                    date_estimated=bool(c.get("date_estimated")),
                    asset_kind=c.get("asset_kind", "stock"),
                    asset_source=c.get("asset_source", ""),
                    symbol=c.get("symbol", ""),
                    asset_description=c.get("asset_description", ""),
                    shares=c.get("shares"),
                    fmv_usd=c["fmv_usd"],
                    cost_basis_usd=c.get("cost_basis_usd"),
                    status=c.get("status", "complete"),
                    external_ref=c.get("external_ref", ""),
                    fingerprint=fp,
                    memo=c.get("memo", ""),
                    import_batch_id=batch["id"],
                )
                existing_c_fps.add(fp)
                c_ins += 1

            ckpt = parsed.get("checkpoint")
            if ckpt:
                db.upsert_daf_checkpoint(
                    uid,
                    as_of_date=ckpt["as_of_date"],
                    balance_usd=ckpt["balance_usd"],
                    source="csv",
                    holdings=ckpt.get("holdings"),
                    notes=ckpt.get("notes", ""),
                )
                ckpt_saved = True

            # Update batch record counts
            with db._conn() as conn:
                conn.execute(
                    "UPDATE import_batches SET rows_inserted = ?, rows_duplicate = ?, summary_json = ? WHERE id = ?",
                    (
                        g_ins + c_ins + (1 if ckpt_saved else 0),
                        g_dup + c_dup,
                        json.dumps(
                            {
                                "grants_inserted": g_ins,
                                "grants_duplicate": g_dup,
                                "contributions_inserted": c_ins,
                                "contributions_duplicate": c_dup,
                                "dates_backfilled": backfilled,
                                "checkpoint_saved": ckpt_saved,
                            }
                        ),
                        batch["id"],
                    ),
                )

            results.append(
                {
                    "filename": fname,
                    "detected_format": parsed["detected_format"],
                    "grants_inserted": g_ins,
                    "grants_duplicate": g_dup,
                    "contributions_inserted": c_ins,
                    "contributions_duplicate": c_dup,
                    "dates_backfilled": backfilled,
                    "checkpoint_saved": ckpt_saved,
                    "warnings": parsed.get("warnings", []),
                }
            )

        return {"files": results, "created_org_ids": created_org_ids}

    @app.post("/api/extract-receipt")
    async def api_extract_receipt(
        file: UploadFile = File(...),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        raw = await file.read()
        try:
            return extract_donation_receipt(
                cfg, raw, mime_type=file.content_type or "", filename=file.filename or ""
            )
        except ExtractionError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    # ── Grants, Contributions & DAF Checkpoints CRUD ─────────────────────────

    @app.get("/api/grants")
    def api_list_grants(
        date_from: str = Query(default=""),
        date_to: str = Query(default=""),
        channel: str = Query(default="all"),
        org_id: str = Query(default=""),
        cause_id: str = Query(default=""),
        search: str = Query(default=""),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> list[dict[str, Any]]:
        return db.list_grants(
            user["id"],
            date_from=date_from,
            date_to=date_to,
            channel=channel,
            org_id=org_id,
            cause_id=cause_id,
            search=search,
        )

    @app.post("/api/grants", status_code=201)
    def api_create_grant(
        body: GrantCreateRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        oid = body.org_id
        if not oid:
            if not body.org_name.strip():
                raise HTTPException(status_code=400, detail="Either org_id or org_name is required.")
            org, _ = db.find_or_create_org(
                uid, name=body.org_name, ein=body.ein, cause_bucket_id=body.cause_bucket_id
            )
            oid = org["id"]
        elif not db.get_org(uid, oid):
            raise HTTPException(status_code=404, detail="Organization not found.")
        return db.create_grant(
            uid,
            org_id=oid,
            grant_date=body.grant_date,
            paid_date=body.paid_date,
            amount_usd=body.amount_usd,
            channel=body.channel,
            status=body.status,
            designation=body.designation,
            is_recurring=body.is_recurring,
            memo=body.memo,
            raw_org_name=body.org_name,
        )

    @app.patch("/api/grants/{grant_id}")
    def api_update_grant(
        grant_id: str,
        body: GrantUpdateRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        updated = db.update_grant(user["id"], grant_id, body.model_dump(exclude_none=True))
        if not updated:
            raise HTTPException(status_code=404, detail="Grant not found.")
        return updated

    @app.delete("/api/grants/{grant_id}")
    def api_delete_grant(grant_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
        if not db.delete_grant(user["id"], grant_id):
            raise HTTPException(status_code=404, detail="Grant not found.")
        return {"deleted": True}

    @app.get("/api/contributions")
    def api_list_contributions(
        date_from: str = Query(default=""),
        date_to: str = Query(default=""),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> list[dict[str, Any]]:
        return db.list_contributions(user["id"], date_from=date_from, date_to=date_to)

    @app.post("/api/contributions", status_code=201)
    def api_create_contribution(
        body: ContributionCreateRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        return db.create_contribution(user["id"], **body.model_dump())

    @app.patch("/api/contributions/{contrib_id}")
    def api_update_contribution(
        contrib_id: str,
        body: ContributionUpdateRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        updated = db.update_contribution(user["id"], contrib_id, body.model_dump(exclude_unset=True))
        if not updated:
            raise HTTPException(status_code=404, detail="Contribution not found.")
        return updated

    @app.delete("/api/contributions/{contrib_id}")
    def api_delete_contribution(
        contrib_id: str, user: dict[str, Any] = Depends(get_current_user)
    ) -> dict[str, bool]:
        if not db.delete_contribution(user["id"], contrib_id):
            raise HTTPException(status_code=404, detail="Contribution not found.")
        return {"deleted": True}

    @app.get("/api/daf-checkpoints")
    def api_list_checkpoints(user: dict[str, Any] = Depends(get_current_user)) -> list[dict[str, Any]]:
        return db.list_daf_checkpoints(user["id"])

    @app.post("/api/daf-checkpoints", status_code=201)
    def api_upsert_checkpoint(
        body: DafCheckpointRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        return db.upsert_daf_checkpoint(
            user["id"],
            as_of_date=body.as_of_date,
            balance_usd=body.balance_usd,
            source="manual",
            holdings=body.holdings,
            notes=body.notes,
        )

    @app.delete("/api/daf-checkpoints/{checkpoint_id}")
    def api_delete_checkpoint(
        checkpoint_id: str, user: dict[str, Any] = Depends(get_current_user)
    ) -> dict[str, bool]:
        if not db.delete_daf_checkpoint(user["id"], checkpoint_id):
            raise HTTPException(status_code=404, detail="DAF checkpoint not found.")
        return {"deleted": True}

    # ── Grant Slates ─────────────────────────────────────────────────────────

    @app.get("/api/slates")
    def api_list_slates(user: dict[str, Any] = Depends(get_current_user)) -> list[dict[str, Any]]:
        return db.list_slates(user["id"])

    @app.post("/api/slates", status_code=201)
    def api_create_slate(
        body: SlateUpsertRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        return db.create_or_replace_slate(
            user["id"],
            title=body.title,
            target_budget_usd=body.target_budget_usd,
            notes=body.notes,
            items=[it.model_dump() for it in body.items],
        )

    @app.put("/api/slates/{slate_id}")
    def api_update_slate(
        slate_id: str,
        body: SlateUpsertRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        try:
            return db.create_or_replace_slate(
                user["id"],
                slate_id=slate_id,
                title=body.title,
                target_budget_usd=body.target_budget_usd,
                notes=body.notes,
                items=[it.model_dump() for it in body.items],
            )
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.delete("/api/slates/{slate_id}")
    def api_delete_slate(slate_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
        if not db.delete_slate(user["id"], slate_id):
            raise HTTPException(status_code=404, detail="Grant slate not found.")
        return {"deleted": True}

    @app.post("/api/slates/{slate_id}/execute")
    def api_execute_slate(
        slate_id: str,
        body: SlateExecuteRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        try:
            return db.execute_slate(
                user["id"],
                slate_id,
                grant_date=body.grant_date,
                channel=body.channel,
                item_ids=body.item_ids,
            )
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    # ── AI Giving Advisor (SSE + Zero-Leak Proposals) ────────────────────────

    def _apply_proposal(user_id: str, prop: dict[str, Any]) -> str:
        ptype = prop.get("proposal_type", "")
        payload = prop.get("payload") or {}
        causes = db.list_causes(user_id)
        cause_by_slug = {c["slug"]: c["id"] for c in causes}

        if ptype == "upsert_org_audit":
            oid = str(payload.get("org_id") or "").strip()
            org = db.get_org(user_id, oid) if oid else None
            if not org and payload.get("org_name"):
                org, _ = db.find_or_create_org(
                    user_id,
                    name=str(payload["org_name"]),
                    ein=str(payload.get("ein") or ""),
                    cause_bucket_id=cause_by_slug.get(str(payload.get("cause_slug") or "")),
                )
            if not org:
                raise ValueError("Target organization not found.")
            org_updates: dict[str, Any] = {}
            if payload.get("ein"):
                org_updates["ein"] = payload["ein"]
            c_slug = str(payload.get("cause_slug") or "").strip()
            if c_slug and c_slug in cause_by_slug:
                org_updates["cause_bucket_id"] = cause_by_slug[c_slug]
            if org_updates:
                db.update_org(user_id, org["id"], org_updates)
            db.add_org_audit(
                user_id,
                org["id"],
                verdict=str(payload.get("verdict") or "keep"),
                score_evidence=payload.get("score_evidence"),
                score_cost_effectiveness=payload.get("score_cost_effectiveness"),
                score_room_for_funding=payload.get("score_room_for_funding"),
                score_transparency=payload.get("score_transparency"),
                score_alignment=payload.get("score_alignment"),
                external_ratings=payload.get("external_ratings") if isinstance(payload.get("external_ratings"), dict) else {},
                rationale_md=str(payload.get("rationale_md") or ""),
                created_by="advisor",
            )
            return f"Saved audit for {org['name']} (verdict: {payload.get('verdict', 'keep')})."

        if ptype == "add_candidate_org":
            nm = str(payload.get("name") or "").strip()
            if not nm:
                raise ValueError("Candidate organization name is required.")
            c_slug = str(payload.get("cause_slug") or "").strip()
            org, created = db.find_or_create_org(
                user_id,
                name=nm,
                ein=str(payload.get("ein") or ""),
                cause_bucket_id=cause_by_slug.get(c_slug),
                status=str(payload.get("status") or "candidate"),
                verdict=str(payload.get("verdict") or "unreviewed"),
                website=str(payload.get("website") or ""),
                summary_notes=str(payload.get("summary_notes") or ""),
            )
            return f"{'Added' if created else 'Updated'} {org['name']} in roster."

        if ptype == "propose_grant_slate":
            items_in = payload.get("items") or []
            resolved_items = []
            for it in items_in:
                if not isinstance(it, dict):
                    continue
                oid = str(it.get("org_id") or "").strip()
                if not oid or not db.get_org(user_id, oid):
                    nm = str(it.get("org_name") or "").strip()
                    if not nm:
                        continue
                    org, _ = db.find_or_create_org(user_id, name=nm, status="active")
                    oid = org["id"]
                amt = float(it.get("amount_usd") or 0.0)
                if amt <= 0:
                    continue
                resolved_items.append(
                    {
                        "org_id": oid,
                        "amount_usd": amt,
                        "designation": str(it.get("designation") or ""),
                        "rationale": str(it.get("rationale") or ""),
                    }
                )
            if not resolved_items:
                raise ValueError("Grant slate proposal contains no valid items.")
            slate = db.create_or_replace_slate(
                user_id,
                title=str(payload.get("title") or "AI Draft Grant Slate"),
                target_budget_usd=float(
                    payload.get("target_budget_usd")
                    or sum(i["amount_usd"] for i in resolved_items)
                ),
                notes=str(payload.get("notes") or ""),
                items=resolved_items,
            )
            return f"Created draft slate '{slate['title']}' (${slate['total_planned_usd']:,.0f} across {len(resolved_items)} orgs)."

        if ptype == "update_cause_targets":
            palette = ["#4a6318", "#11645c", "#1e663b", "#1e4e79", "#a84624", "#7d2e5c", "#8f510c", "#4a3b96"]
            updated_cnt = 0
            deleted_cnt = 0
            assigned_cnt = 0
            for c_item in payload.get("causes") or []:
                if not isinstance(c_item, dict):
                    continue
                slug = str(c_item.get("slug") or "").strip()
                if slug in cause_by_slug:
                    upd: dict[str, Any] = {}
                    if c_item.get("target_pct") is not None:
                        upd["target_pct"] = float(c_item["target_pct"])
                    if c_item.get("name"):
                        upd["name"] = str(c_item["name"])
                    if c_item.get("color"):
                        upd["color"] = str(c_item["color"])
                    if c_item.get("description") is not None:
                        upd["description"] = str(c_item["description"])
                    db.update_cause(user_id, cause_by_slug[slug], upd)
                    updated_cnt += 1
                elif c_item.get("name"):
                    color = str(c_item.get("color") or palette[len(cause_by_slug) % len(palette)])
                    created = db.create_cause(
                        user_id,
                        name=str(c_item["name"]),
                        target_pct=float(c_item.get("target_pct") or 0.0),
                        color=color,
                        description=str(c_item.get("description") or ""),
                        slug=slug,
                    )
                    cause_by_slug[created["slug"]] = created["id"]
                    updated_cnt += 1

            for del_slug in payload.get("delete_slugs") or []:
                ds = str(del_slug or "").strip()
                if ds and ds in cause_by_slug:
                    if db.delete_cause(user_id, cause_by_slug[ds]):
                        cause_by_slug.pop(ds, None)
                        deleted_cnt += 1

            if payload.get("assignments"):
                all_orgs = db.list_orgs(user_id)
                org_by_key = {o["canonical_key"]: o["id"] for o in all_orgs}
                for a in payload.get("assignments") or []:
                    if not isinstance(a, dict):
                        continue
                    oid = str(a.get("org_id") or "").strip()
                    if not oid and a.get("org_name"):
                        oid = org_by_key.get(normalize_org_key(str(a["org_name"])), "")
                    slug = str(a.get("cause_slug") or "").strip()
                    if oid and slug in cause_by_slug:
                        if db.update_org(user_id, oid, {"cause_bucket_id": cause_by_slug[slug]}):
                            assigned_cnt += 1

            parts = [f"Updated {updated_cnt} cause bucket(s)"]
            if deleted_cnt:
                parts.append(f"removed {deleted_cnt}")
            if assigned_cnt:
                parts.append(f"assigned {assigned_cnt} org(s)")
            return ", ".join(parts) + "."

        if ptype == "assign_org_causes":
            cnt = 0
            all_orgs = db.list_orgs(user_id)
            org_by_key = {o["canonical_key"]: o["id"] for o in all_orgs}
            for a in payload.get("assignments") or []:
                if not isinstance(a, dict):
                    continue
                oid = str(a.get("org_id") or "").strip()
                if not oid and a.get("org_name"):
                    oid = org_by_key.get(normalize_org_key(str(a["org_name"])), "")
                slug = str(a.get("cause_slug") or "").strip()
                if slug and slug not in cause_by_slug and a.get("cause_name"):
                    created = db.create_cause(user_id, name=str(a["cause_name"]), target_pct=0.0, slug=slug)
                    cause_by_slug[created["slug"]] = created["id"]
                if oid and slug in cause_by_slug:
                    if db.update_org(user_id, oid, {"cause_bucket_id": cause_by_slug[slug]}):
                        cnt += 1
            return f"Assigned cause bucket for {cnt} organization(s)."

        if ptype == "update_giving_thesis":
            cur = db.get_user_settings(user_id)
            mode = str(payload.get("mode") or "append").lower()
            new_txt = str(payload.get("thesis_notes") or "").strip()
            upd: dict[str, Any] = {}
            if new_txt:
                if mode == "replace" or not (cur.get("thesis_notes") or "").strip():
                    upd["thesis_notes"] = new_txt
                else:
                    upd["thesis_notes"] = cur["thesis_notes"].rstrip() + "\n" + new_txt
            if payload.get("annual_giving_target_usd") is not None:
                upd["annual_giving_target_usd"] = max(0.0, float(payload["annual_giving_target_usd"]))
            db.update_user_settings(user_id, upd)
            return "Updated Giving Thesis & targets."

        raise ValueError(f"Unsupported proposal type: {ptype}")

    @app.get("/api/advisor/threads")
    def api_list_threads(user: dict[str, Any] = Depends(get_current_user)) -> list[dict[str, Any]]:
        return db.list_advisor_threads(user["id"])

    @app.post("/api/advisor/threads", status_code=201)
    def api_create_thread(
        body: AdvisorThreadCreateRequest | None = None,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        req = body or AdvisorThreadCreateRequest()
        return db.create_advisor_thread(user["id"], title=req.title)

    @app.get("/api/advisor/threads/{thread_id}")
    def api_get_thread(thread_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        thread = db.get_advisor_thread(user["id"], thread_id)
        if not thread:
            raise HTTPException(status_code=404, detail="Advisor thread not found.")
        return thread

    @app.delete("/api/advisor/threads/{thread_id}")
    def api_delete_thread(thread_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
        if not db.delete_advisor_thread(user["id"], thread_id):
            raise HTTPException(status_code=404, detail="Advisor thread not found.")
        return {"deleted": True}

    @app.post("/api/advisor/cancel")
    async def api_advisor_cancel(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
        cancelled = await runner.cancel(user["id"])
        return {"cancelled": cancelled}

    @app.post("/api/advisor/proposals/{proposal_id}/apply")
    def api_apply_proposal(
        proposal_id: str, user: dict[str, Any] = Depends(get_current_user)
    ) -> dict[str, Any]:
        found = db.find_proposal(user["id"], proposal_id)
        if not found:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        _, prop = found
        if prop.get("status") == "applied":
            return {"ok": True, "already_applied": True, "note": prop.get("result_note", "Already applied.")}
        try:
            note = _apply_proposal(user["id"], prop)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        db.set_proposal_status(user["id"], proposal_id, "applied", note)
        return {"ok": True, "note": note}

    @app.post("/api/advisor/proposals/{proposal_id}/dismiss")
    def api_dismiss_proposal(
        proposal_id: str, user: dict[str, Any] = Depends(get_current_user)
    ) -> dict[str, bool]:
        if not db.set_proposal_status(user["id"], proposal_id, "dismissed"):
            raise HTTPException(status_code=404, detail="Proposal not found.")
        return {"ok": True}

    @app.post("/api/advisor/threads/{thread_id}/messages")
    async def api_send_advisor_message(
        thread_id: str,
        body: AdvisorMessageRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> StreamingResponse:
        uid = user["id"]
        thread = db.get_advisor_thread(uid, thread_id)
        if not thread:
            raise HTTPException(status_code=404, detail="Advisor thread not found.")
        user_msg = body.message.strip()
        if not user_msg:
            raise HTTPException(status_code=400, detail="Message cannot be empty.")

        # Enforce monthly token/USD limits for non-admin API-key users (or global app caps)
        limits = cfg.effective_limits()
        auth_mode = runner.auth_mode_for_role(user["role"])
        if auth_mode == "api_key":
            u_usage = db.get_monthly_usage(uid)
            a_usage = db.get_monthly_usage(None)
            if user["role"] != "admin":
                if limits["member_monthly_token_limit"] > 0 and u_usage["total_tokens"] >= limits["member_monthly_token_limit"]:
                    raise HTTPException(status_code=429, detail="Monthly member AI token limit reached.")
                if limits["member_monthly_usd_limit"] > 0 and u_usage["total_cost_usd"] >= limits["member_monthly_usd_limit"]:
                    raise HTTPException(status_code=429, detail="Monthly member AI budget limit reached.")
            if limits["app_monthly_token_limit"] > 0 and a_usage["total_tokens"] >= limits["app_monthly_token_limit"]:
                raise HTTPException(status_code=429, detail="Monthly app AI token limit reached.")
            if limits["app_monthly_usd_limit"] > 0 and a_usage["total_cost_usd"] >= limits["app_monthly_usd_limit"]:
                raise HTTPException(status_code=429, detail="Monthly app AI budget limit reached.")

        # Auto-title new thread from first user prompt
        if not thread.get("messages"):
            auto_title = " ".join(user_msg.split())[:68]
            db.update_advisor_thread(uid, thread_id, title=auto_title)
        db.add_advisor_message(thread_id, role="user", content=user_msg)

        ov, p_ctx = _build_user_overview(
            user,
            timeframe=body.timeframe,
            year=body.year,
            channel=body.channel,
            custom_from=body.custom_from,
            custom_to=body.custom_to,
        )
        causes = db.list_causes(uid)
        user_settings = db.get_user_settings(uid)
        ws_dir = cfg.user_workspace_dir(uid)
        export_advisor_workspace(
            workspace_dir=ws_dir,
            overview=ov,
            grants=db.list_grants(uid),
            contributions=db.list_contributions(uid),
            orgs=ov["organizations"],
            causes=causes,
            slates=db.list_slates(uid),
            settings=user_settings,
            org_docs=db.list_org_documents_for_user(uid),
            portfolio_context=p_ctx,
        )

        prompt = build_advisor_prompt(
            user_message=user_msg,
            overview=ov,
            causes=causes,
            settings=user_settings,
            portfolio_context=p_ctx,
            client_context=body.client_context,
        )
        model, effort = cfg.effective_models_for_role(user["role"])
        turn_id = uuid.uuid4().hex[:10]

        def _sse(event_name: str, data: dict[str, Any]) -> str:
            return f"event: {event_name}\ndata: {json.dumps(data)}\n\n"

        async def _stream() -> AsyncIterator[str]:
            sanitizer = StreamingProposalSanitizer("giving-proposal")
            yield _sse("start", {"thread_id": thread_id, "model": model, "effort": effort})
            try:
                async for ev in runner.run_turn(
                    scope_key=uid,
                    turn_id=turn_id,
                    user_id=uid,
                    user_role=user["role"],
                    workspace_dir=ws_dir,
                    prompt=prompt,
                    conversation_id=thread.get("conversation_id") or "",
                    model=model,
                    effort=effort,
                ):
                    etype = ev.get("type")
                    if etype == "delta":
                        safe_text, prop_ev = sanitizer.feed_snapshot(str(ev.get("content") or ""))
                        yield _sse("delta", {"content": safe_text})
                        if prop_ev:
                            yield _sse("proposal_building", prop_ev)
                    elif etype == "step":
                        yield _sse("step", ev["step"])
                    elif etype == "error":
                        yield _sse("error", {"error": ev.get("error", "Advisor error")})
                        return
                    elif etype == "done":
                        raw_final = str(ev.get("content") or "")
                        cleaned_md, proposals = extract_proposals_from_response(raw_final)
                        usage = ev.get("usage") or {}
                        resolved_m = str(ev.get("model") or model)
                        cost = _estimate_cost_usd(usage, resolved_m)
                        if ev.get("conversation_id"):
                            db.update_advisor_thread(uid, thread_id, conversation_id=str(ev["conversation_id"]))
                        saved_msg = db.add_advisor_message(
                            thread_id,
                            role="assistant",
                            content=cleaned_md,
                            model=resolved_m,
                            effort=effort,
                            tool_steps=ev.get("steps") or [],
                            proposals=proposals,
                            input_tokens=int(usage.get("input_tokens") or 0),
                            output_tokens=int(usage.get("output_tokens") or 0),
                            cached_tokens=int(usage.get("cached_tokens") or 0),
                            cost_usd=cost,
                        )
                        db.record_usage(
                            uid,
                            model=resolved_m,
                            auth_mode=str(ev.get("auth_mode") or auth_mode),
                            input_tokens=int(usage.get("input_tokens") or 0),
                            output_tokens=int(usage.get("output_tokens") or 0),
                            cached_tokens=int(usage.get("cached_tokens") or 0),
                            cost_usd=cost,
                        )
                        yield _sse(
                            "done",
                            {
                                "message": saved_msg,
                                "duration_seconds": ev.get("duration_seconds", 0),
                            },
                        )
            except asyncio.CancelledError:
                await runner.cancel(uid)
                raise

        return StreamingResponse(
            _stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    return app
