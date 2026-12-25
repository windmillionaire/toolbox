from __future__ import annotations

import json
import logging
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.agent_runner import DockerAgyRunner
from app.auth import SESSION_COOKIE, SESSION_MAX_AGE, AuthError, TokenSigner, verify_google_credential
from app.bridges import fetch_all_bridges
from app.config import Settings, get_suite_apps_for_user, load_settings
from app.db import Database, new_id
from app.extractor import ExtractionError, extract_tax_document
from app.privacy import scrub_text
from app.prompts import (
    StreamingProposalSanitizer,
    build_advisor_prompt,
    export_advisor_workspace,
    extract_proposals_from_response,
)
from app.tax_engine import compute_tax_return, run_what_if_scenario, simulate_daf_bunching

logger = logging.getLogger("tax_checkup.main")

STATIC_DIR = Path(__file__).resolve().parent / "static"


# ── Pydantic Request Models ──────────────────────────────────────────────────


class GoogleAuthRequest(BaseModel):
    credential: str


class DevLoginRequest(BaseModel):
    email: str = ""


class ProfileUpdateRequest(BaseModel):
    filing_status: str | None = None
    residency_mode: str | None = None
    nyc_resident: bool | None = None
    move_date: str | None = None
    ca_days: int | None = Field(default=None, ge=0, le=366)
    ny_days: int | None = Field(default=None, ge=0, le=366)
    prior_year_fed_agi: float | None = Field(default=None, ge=0.0)
    prior_year_fed_tax: float | None = Field(default=None, ge=0.0)
    prior_year_ca_tax: float | None = Field(default=None, ge=0.0)
    prior_year_ny_tax: float | None = Field(default=None, ge=0.0)
    capital_loss_carryforward_usd: float | None = Field(default=None, ge=0.0)
    charitable_carryforward_usd: float | None = Field(default=None, ge=0.0)
    nyc_pied_a_terre_enabled: bool | None = None
    nyc_property_class: str | None = None
    nyc_dof_market_value_usd: float | None = Field(default=None, ge=0.0)
    nyc_exempt_reason: str | None = None
    tax_notes: str | None = Field(default=None, max_length=16000)


class IncomeCreateRequest(BaseModel):
    tax_year: int = Field(default=2026, ge=2024, le=2030)
    category: str = "w2"
    label: str = Field(..., min_length=1, max_length=140)
    payer: str = Field(default="", max_length=100)
    amount_usd: float = 0.0
    fed_withheld_usd: float = Field(default=0.0, ge=0.0)
    ca_withheld_usd: float = Field(default=0.0, ge=0.0)
    ny_withheld_usd: float = Field(default=0.0, ge=0.0)
    nyc_withheld_usd: float = Field(default=0.0, ge=0.0)
    state_source: str = "auto"
    event_date: str = ""
    memo: str = Field(default="", max_length=400)


class IncomeUpdateRequest(BaseModel):
    category: str | None = None
    label: str | None = Field(default=None, max_length=140)
    payer: str | None = Field(default=None, max_length=100)
    amount_usd: float | None = None
    fed_withheld_usd: float | None = Field(default=None, ge=0.0)
    ca_withheld_usd: float | None = Field(default=None, ge=0.0)
    ny_withheld_usd: float | None = Field(default=None, ge=0.0)
    nyc_withheld_usd: float | None = Field(default=None, ge=0.0)
    state_source: str | None = None
    event_date: str | None = None
    memo: str | None = Field(default=None, max_length=400)


class DeductionCreateRequest(BaseModel):
    tax_year: int = Field(default=2026, ge=2024, le=2030)
    category: str = "charity_cash"
    label: str = Field(..., min_length=1, max_length=140)
    recipient: str = Field(default="", max_length=100)
    amount_usd: float = Field(..., ge=0.0)
    cost_basis_usd: float | None = Field(default=None, ge=0.0)
    event_date: str = ""
    receipt_verified: bool = False
    memo: str = Field(default="", max_length=400)


class DeductionUpdateRequest(BaseModel):
    category: str | None = None
    label: str | None = Field(default=None, max_length=140)
    recipient: str | None = Field(default=None, max_length=100)
    amount_usd: float | None = Field(default=None, ge=0.0)
    cost_basis_usd: float | None = Field(default=None, ge=0.0)
    event_date: str | None = None
    receipt_verified: bool | None = None
    memo: str | None = Field(default=None, max_length=400)


class PaymentCreateRequest(BaseModel):
    tax_year: int = Field(default=2026, ge=2024, le=2030)
    jurisdiction: str = "federal"
    payment_type: str = "estimated_q1"
    pay_date: str = ""
    amount_usd: float = Field(..., ge=0.0)
    memo: str = Field(default="", max_length=300)


class DocumentCreateRequest(BaseModel):
    tax_year: int = Field(default=2026, ge=2024, le=2030)
    form_type: str = "Other"
    issuer: str = Field(..., min_length=1, max_length=120)
    account_mask: str = Field(default="", max_length=24)
    status: str = "expected"
    received_date: str = ""
    notes: str = Field(default="", max_length=400)


class DocumentUpdateRequest(BaseModel):
    form_type: str | None = None
    issuer: str | None = Field(default=None, max_length=120)
    account_mask: str | None = Field(default=None, max_length=24)
    status: str | None = None
    received_date: str | None = None
    notes: str | None = Field(default=None, max_length=400)


class SideEntityCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    entity_type: str = "single_member_llc"
    formation_state: str = Field(default="CA", max_length=20)
    ca_nexus: bool = True
    ny_nexus: bool = False
    tax_treatment: str = "hobby_unreported"
    gross_revenue_usd: float = Field(default=0.0, ge=0.0)
    expenses_usd: float = Field(default=0.0, ge=0.0)
    ca_568_status: str = "pending"
    ca_sos_cancelled_date: str = ""
    renewal_due_date: str = ""
    notes: str = Field(default="", max_length=600)


class SideEntityUpdateRequest(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    entity_type: str | None = None
    formation_state: str | None = Field(default=None, max_length=20)
    ca_nexus: bool | None = None
    ny_nexus: bool | None = None
    tax_treatment: str | None = None
    gross_revenue_usd: float | None = Field(default=None, ge=0.0)
    expenses_usd: float | None = Field(default=None, ge=0.0)
    ca_568_status: str | None = None
    ca_sos_cancelled_date: str | None = None
    renewal_due_date: str | None = None
    notes: str | None = Field(default=None, max_length=600)


class MoveStepUpdateRequest(BaseModel):
    completed: bool | None = None
    completed_date: str | None = None
    notes: str | None = Field(default=None, max_length=400)


class BunchingRequest(BaseModel):
    tax_year: int = Field(default=2026, ge=2024, le=2030)
    annual_giving_usd: float = Field(default=25000.0, ge=0.0, le=5_000_000.0)
    bunch_years: int = Field(default=3, ge=2, le=5)
    stock_basis_ratio: float = Field(default=0.25, ge=0.0, le=1.0)


class WhatIfRequest(BaseModel):
    tax_year: int = Field(default=2026, ge=2024, le=2030)
    residency_mode: str | None = None
    nyc_resident: bool | None = None
    move_date: str | None = None
    nyc_exempt_reason: str | None = None
    extra_ltcg_usd: float = 0.0
    extra_ltcg_source: str = "auto"
    roth_conversion_usd: float = Field(default=0.0, ge=0.0)
    roth_source: str = "auto"
    extra_daf_stock_usd: float = Field(default=0.0, ge=0.0)
    extra_charity_cash_usd: float = Field(default=0.0, ge=0.0)


class ScenarioCreateRequest(BaseModel):
    tax_year: int = Field(default=2026, ge=2024, le=2030)
    name: str = Field(..., min_length=1, max_length=120)
    params: dict[str, Any] = Field(default_factory=dict)
    notes: str = Field(default="", max_length=400)


class BridgeSyncRequest(BaseModel):
    tax_year: int = Field(default=2026, ge=2024, le=2030)
    source: str = "all"  # "giving" | "spending" | "portfolio" | "all"


class ClearDataRequest(BaseModel):
    scope: str = "sample"  # "sample" | "all"


class ChatStreamRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=24000)
    thread_id: str = ""
    tax_year: int = Field(default=2026, ge=2024, le=2030)
    context: dict[str, Any] = Field(default_factory=dict)


# ── Helpers ──────────────────────────────────────────────────────────────────


def _touch_activity(settings: Settings) -> None:
    try:
        p = settings.activity_touch_path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.touch(exist_ok=True)
    except OSError:
        pass


def _sse(event_type: str, payload: dict[str, Any]) -> str:
    return f"event: {event_type}\ndata: {json.dumps(payload)}\n\n"


def _build_ics_reminders(tax_year: int, origin: str, has_ca_llc: bool, nyc_pied_active: bool) -> str:
    """Generate RFC 5545 .ics calendar reminders for Federal/CA/NY quarterly estimated taxes & CA/NYC deadlines."""
    now_stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    next_yr = tax_year + 1
    events = [
        (f"{tax_year}0415", f"Q1 Estimated Taxes — Fed + CA (30%) + NY ({tax_year})", "Federal 1040-ES Q1, CA Form 540-ES Q1 (30%), NY IT-2105 Q1 (25%)."),
        (f"{tax_year}0615", f"Q2 Estimated Taxes — Fed + CA (40%) + NY ({tax_year})", "Federal 1040-ES Q2, CA Form 540-ES Q2 (40%), NY IT-2105 Q2 (25%)."),
        (f"{tax_year}0915", f"Q3 Estimated Taxes — Fed + NY ({tax_year})", "Federal 1040-ES Q3 and NY IT-2105 Q3 (CA has 0% Q3 installment)."),
        (f"{tax_year}1115", f"Year-End Tax & DAF Bunching Checkup ({tax_year})", "Check SALT $505k cliff, 0.5% AGI charitable floor, DAF appreciated stock gift deadline, and CA vs. NYC timing."),
        (f"{next_yr}0115", f"Q4 Estimated Taxes — Fed + CA (30%) + NY ({tax_year})", "Final Q4 estimated payment for prior tax year."),
        (f"{next_yr}0415", f"Tax Filing Deadline — Fed 1040 + CA + NY ({tax_year})", "File Federal Form 1040, CA 540/540NR, and NY IT-201/IT-203 (or extensions)."),
    ]
    if has_ca_llc:
        events.append(
            (f"{tax_year}0415", f"CA LLC Form 3522 / Form 568 ($800 Annual Tax) — {tax_year}", "CA minimum $800 annual LLC tax due even at $0 gross revenue.")
        )
        events.append(
            (f"{tax_year}1215", f"CA SOS LLC Cancellation Cutoff Check ({tax_year})", "File Form LLC-4/7 before Dec 31 if winding down CA nexus to avoid next year's $800 CA minimum tax.")
        )
    if nyc_pied_active:
        events.append(
            (f"{next_yr}0315", "NYC DOF Primary Residence Exemption Check (Pied-à-Terre)", "Confirm NYC DOF primary-residence exemption filing once NYC domicile is established.")
        )

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Personal Toolbox//Tax Checkup//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
    ]
    for idx, (dt_str, summary, desc) in enumerate(events, start=1):
        uid = f"tax-checkup-{tax_year}-{idx}@toolbox.local"
        full_desc = f"{desc} Open Tax Checkup: {origin}"
        lines.extend(
            [
                "BEGIN:VEVENT",
                f"UID:{uid}",
                f"DTSTAMP:{now_stamp}",
                f"DTSTART;VALUE=DATE:{dt_str}",
                f"SUMMARY:{summary}",
                f"DESCRIPTION:{full_desc}",
                "END:VEVENT",
            ]
        )
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


# ── App Factory ──────────────────────────────────────────────────────────────


def create_tax_app(
    settings: Settings | None = None,
    runner: DockerAgyRunner | None = None,
    bridge_fetcher: Any | None = None,
) -> FastAPI:
    cfg = settings or load_settings()
    db = Database(cfg.db_path)
    signer = TokenSigner(cfg.app_secret_key)
    agy_runner = runner or DockerAgyRunner(cfg)
    get_bridges = bridge_fetcher or (lambda email, yr: fetch_all_bridges(cfg, email, yr))

    app = FastAPI(title="Tax Checkup", version="0.1.0")
    app.state.settings = cfg
    app.state.db = db
    app.state.runner = agy_runner

    allowed_origin_parsed = urlparse(cfg.tax_origin)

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

    def _suite_for_user(user: dict[str, Any]) -> dict[str, Any]:
        return get_suite_apps_for_user(
            email=user["email"],
            allowlist_file=cfg.allowlist_file,
            wake_origin=cfg.wake_origin,
            current_app_key="tax",
        )

    def _public_boot_config() -> dict[str, Any]:
        return {
            "app_name": "Tax Checkup",
            "google_oauth_client_id": cfg.google_oauth_client_id,
            "wake_origin": cfg.wake_origin,
            "dev_bypass_enabled": bool(cfg.dev_bypass_email and not cfg.secure_cookies),
            "dev_bypass_email": cfg.dev_bypass_email if (cfg.dev_bypass_email and not cfg.secure_cookies) else "",
            "bridges_configured": {
                "portfolio": bool(cfg.portfolio_bridge_url and cfg.portfolio_bridge_token),
                "giving": bool(cfg.giving_bridge_url and cfg.giving_bridge_token),
                "spending": bool(cfg.spending_bridge_url and cfg.spending_bridge_token),
            },
            "sentry_frontend_dsn": cfg.sentry_frontend_dsn,
            "sentry_environment": cfg.sentry_environment,
            "sentry_release": cfg.sentry_release,
        }

    def _build_full_state(user: dict[str, Any], tax_year: int, *, include_bridges: bool = True) -> dict[str, Any]:
        uid = user["id"]
        profile = db.get_or_create_profile(uid, tax_year)
        income_items = db.list_income(uid, tax_year)
        deduction_items = db.list_deductions(uid, tax_year)
        payments = db.list_payments(uid, tax_year)
        documents = db.list_documents(uid, tax_year)
        entities = db.list_side_entities(uid)
        move_steps = db.list_move_checklist(uid)
        scenarios = db.list_scenarios(uid, tax_year)
        bridges = get_bridges(user["email"], tax_year) if include_bridges else {}

        comp = compute_tax_return(
            profile=profile,
            income_items=income_items,
            deduction_items=deduction_items,
            tax_payments=payments,
            giving_bridge=bridges.get("giving"),
            spending_bridge=bridges.get("spending"),
            side_entities=entities,
        )

        # Prior year comparison (if prior year has income entries)
        prior_income = db.list_income(uid, tax_year - 1)
        yoy_diff: dict[str, Any] | None = None
        if prior_income:
            prior_comp = compute_tax_return(
                profile=db.get_or_create_profile(uid, tax_year - 1),
                income_items=prior_income,
                deduction_items=db.list_deductions(uid, tax_year - 1),
                tax_payments=db.list_payments(uid, tax_year - 1),
            )
            yoy_diff = {
                "prior_year": tax_year - 1,
                "fed_agi_delta_usd": round(comp["income"]["fed_agi_usd"] - prior_comp["income"]["fed_agi_usd"], 2),
                "fed_tax_delta_usd": round(comp["federal"]["total_tax_usd"] - prior_comp["federal"]["total_tax_usd"], 2),
                "ca_tax_delta_usd": round(comp["california"]["total_tax_usd"] - prior_comp["california"]["total_tax_usd"], 2),
                "ny_tax_delta_usd": round(comp["new_york"]["total_tax_usd"] - prior_comp["new_york"]["total_tax_usd"], 2),
                "pied_delta_usd": round(
                    comp["new_york"]["pied_a_terre"]["calendar_year_owed_usd"]
                    - prior_comp["new_york"]["pied_a_terre"]["calendar_year_owed_usd"],
                    2,
                ),
                "total_tax_delta_usd": round(
                    comp["summary"]["grand_total_tax_incl_pied_usd"]
                    - prior_comp["summary"]["grand_total_tax_incl_pied_usd"],
                    2,
                ),
            }

        # Default bunching simulation seeded from actual charity total (or $25k)
        default_ann_giving = max(
            10000.0,
            float(comp["deductions"]["charity_cash"]) + float(comp["deductions"]["charity_stock"]),
        )
        bunching = simulate_daf_bunching(
            profile=profile,
            income_items=income_items,
            deduction_items=deduction_items,
            tax_payments=payments,
            annual_giving_usd=default_ann_giving,
            bunch_years=3,
            stock_basis_ratio=0.25,
        )

        # Evaluate saved scenarios deterministically
        evaluated_scenarios = []
        for sc in scenarios:
            res = run_what_if_scenario(
                profile=profile,
                income_items=income_items,
                deduction_items=deduction_items,
                tax_payments=payments,
                params=sc["params"],
            )
            evaluated_scenarios.append({**sc, "deltas": res["deltas"]})

        return {
            "tax_year": tax_year,
            "available_years": db.list_available_years(uid),
            "is_sample_data": db.is_sample_active(uid, tax_year),
            "has_any_income": len(income_items) > 0,
            "profile": profile,
            "computation": comp,
            "income_items": income_items,
            "deduction_items": deduction_items,
            "tax_payments": payments,
            "documents": documents,
            "side_entities": entities,
            "move_checklist": move_steps,
            "scenarios": evaluated_scenarios,
            "bunching": bunching,
            "yoy_diff": yoy_diff,
            "bridges": bridges,
        }

    # ── Health & Static Frontend ─────────────────────────────────────────────

    @app.get("/healthz")
    def healthz() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/favicon.ico")
    def favicon() -> Response:
        return FileResponse(STATIC_DIR / "icon.svg", media_type="image/svg+xml")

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
            headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"},
        )

    @app.get("/", response_class=HTMLResponse)
    def index() -> HTMLResponse:
        return HTMLResponse(
            (STATIC_DIR / "index.html").read_text(encoding="utf-8"),
            headers={"Cache-Control": "no-store"},
        )

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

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
    def auth_dev_login(body: DevLoginRequest, response: Response) -> dict[str, Any]:
        if cfg.secure_cookies or not cfg.dev_bypass_email:
            raise HTTPException(status_code=403, detail="Local dev bypass login is disabled.")
        email = (body.email or cfg.dev_bypass_email).strip().lower()
        role = cfg.role_for_email(email) or ("admin" if email == cfg.dev_bypass_email else None)
        if not role:
            raise HTTPException(status_code=403, detail="Email is not allowed for dev bypass.")
        user = db.upsert_user(email=email, name=email.split("@")[0].title(), picture="", role=role)
        _set_session_cookie(response, user)
        _touch_activity(cfg)
        return {"user": user, "suite": _suite_for_user(user)}

    @app.post("/api/auth/logout")
    def auth_logout(response: Response) -> dict[str, bool]:
        response.delete_cookie(key=SESSION_COOKIE, path="/")
        return {"ok": True}

    @app.get("/api/me")
    def get_me(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        return {
            "user": {
                "id": user["id"],
                "email": user["email"],
                "name": user["name"],
                "picture": user["picture"],
                "role": user["role"],
            },
            "suite": _suite_for_user(user),
            "config": _public_boot_config(),
        }

    # ── Overview, Profile & Bridges ──────────────────────────────────────────

    @app.get("/api/overview")
    def get_overview(
        tax_year: int = Query(default=2026, ge=2024, le=2030),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        return _build_full_state(user, tax_year, include_bridges=True)

    @app.patch("/api/profile/{tax_year}")
    def patch_profile(
        tax_year: int,
        body: ProfileUpdateRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        db.update_profile(user["id"], tax_year, body.model_dump(exclude_none=True))
        return _build_full_state(user, tax_year, include_bridges=True)

    @app.post("/api/bridges/sync")
    def sync_bridges(
        body: BridgeSyncRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        """Pull live data from Giving Planner, Spending Tracker, and Portfolio Planner into Tax Checkup."""
        uid = user["id"]
        yr = body.tax_year
        bridges = get_bridges(user["email"], yr)
        summary: dict[str, int] = {"giving_items": 0, "spending_payments": 0, "expected_docs_added": 0}

        if body.source in {"giving", "all"}:
            gb = bridges.get("giving") or {}
            if gb.get("found"):
                deds: list[dict[str, Any]] = []
                stock_fmv = float(gb.get("daf_stock_contributions_fmv_usd") or 0.0)
                cash_daf = float(gb.get("daf_cash_contributions_fmv_usd") or 0.0)
                direct_cash = float(gb.get("direct_charitable_grants_usd") or 0.0)
                avoided_gain = float(gb.get("avoided_capital_gains_usd") or 0.0)
                if stock_fmv > 0:
                    basis = max(0.0, round(stock_fmv - avoided_gain, 2)) if avoided_gain > 0 else None
                    deds.append(
                        {
                            "category": "charity_stock",
                            "label": f"DAF Stock Contributions ({yr} via Giving Planner)",
                            "recipient": "Donor-Advised Fund",
                            "amount_usd": stock_fmv,
                            "cost_basis_usd": basis,
                            "receipt_verified": True,
                        }
                    )
                if cash_daf > 0:
                    deds.append(
                        {
                            "category": "charity_cash",
                            "label": f"DAF Cash Contributions ({yr} via Giving Planner)",
                            "recipient": "Donor-Advised Fund",
                            "amount_usd": cash_daf,
                            "receipt_verified": True,
                        }
                    )
                if direct_cash > 0:
                    deds.append(
                        {
                            "category": "charity_cash",
                            "label": f"Direct Charitable Grants ({yr} via Giving Planner)",
                            "recipient": "501(c)(3) Charities",
                            "amount_usd": direct_cash,
                            "receipt_verified": False,
                        }
                    )
                summary["giving_items"] = db.replace_bridge_deductions(uid, yr, "giving_bridge", deds)

        if body.source in {"spending", "all"}:
            sb = bridges.get("spending") or {}
            if sb.get("found"):
                pays: list[dict[str, Any]] = []
                for p in sb.get("tax_payments") or []:
                    jur = str(p.get("jurisdiction") or "other")
                    if jur not in {"federal", "ca", "ny", "nyc"}:
                        continue
                    ptype = "refund" if p.get("kind") == "refund" else "estimated_q1"
                    dt = str(p.get("tx_date") or "")
                    if ptype != "refund" and len(dt) >= 7:
                        mo = int(dt[5:7]) if dt[5:7].isdigit() else 4
                        ptype = (
                            "estimated_q1" if mo <= 4 else "estimated_q2" if mo <= 6 else "estimated_q3" if mo <= 9 else "estimated_q4"
                        )
                    pays.append(
                        {
                            "jurisdiction": jur,
                            "payment_type": ptype,
                            "pay_date": dt,
                            "amount_usd": float(p.get("amount_usd") or 0.0),
                            "memo": f"Synced from Spending: {p.get('merchant_name') or ''}",
                        }
                    )
                summary["spending_payments"] = db.replace_bridge_payments(uid, yr, "spending_bridge", pays)
                prop_tax = float(sb.get("property_tax_usd") or 0.0)
                if prop_tax > 0:
                    db.replace_bridge_deductions(
                        uid,
                        yr,
                        "spending_bridge",
                        [
                            {
                                "category": "property_tax",
                                "label": f"Property Tax Payments ({yr} via Spending Tracker)",
                                "recipient": "Local Tax Collector",
                                "amount_usd": prop_tax,
                                "receipt_verified": True,
                            }
                        ],
                    )
                # Update first side entity expenses/inflows if present
                llc_info = sb.get("llc") or {}
                ents = db.list_side_entities(uid)
                if ents and llc_info.get("tx_count", 0) > 0:
                    db.update_side_entity(
                        uid,
                        ents[0]["id"],
                        {
                            "gross_revenue_usd": float(llc_info.get("gross_inflows_usd") or 0.0),
                            "expenses_usd": float(llc_info.get("gross_expenses_usd") or 0.0),
                        },
                    )

        if body.source in {"portfolio", "all"}:
            pb = bridges.get("portfolio") or {}
            if pb.get("found"):
                existing_docs = db.list_documents(uid, yr)
                existing_keys = {(d["form_type"], d["issuer"].lower()) for d in existing_docs}
                for acct in pb.get("accounts") or []:
                    if str(acct.get("tax_bucket") or "") != "taxable":
                        continue
                    issuer = str(acct.get("name") or acct.get("institution") or "Brokerage").strip()
                    for ft in ("1099-DIV", "1099-B"):
                        if (ft, issuer.lower()) not in existing_keys:
                            db.create_document(
                                uid,
                                yr,
                                {
                                    "form_type": ft,
                                    "issuer": issuer,
                                    "status": "expected",
                                    "notes": "Auto-added from Portfolio Planner taxable account",
                                },
                            )
                            existing_keys.add((ft, issuer.lower()))
                            summary["expected_docs_added"] += 1

        return {"summary": summary, "state": _build_full_state(user, yr, include_bridges=True)}

    # ── Income CRUD ──────────────────────────────────────────────────────────

    @app.post("/api/income")
    def create_income(body: IncomeCreateRequest, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        item = db.create_income(user["id"], body.tax_year, body.model_dump())
        return {"item": item, "state": _build_full_state(user, body.tax_year, include_bridges=False)}

    @app.patch("/api/income/{item_id}")
    def update_income(
        item_id: str,
        body: IncomeUpdateRequest,
        tax_year: int = Query(default=2026),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        item = db.update_income(user["id"], item_id, body.model_dump(exclude_none=True))
        if not item:
            raise HTTPException(status_code=404, detail="Income item not found.")
        return {"item": item, "state": _build_full_state(user, int(item["tax_year"]), include_bridges=False)}

    @app.delete("/api/income/{item_id}")
    def delete_income(item_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
        if not db.delete_income(user["id"], item_id):
            raise HTTPException(status_code=404, detail="Income item not found.")
        return {"ok": True}

    # ── Deductions CRUD ──────────────────────────────────────────────────────

    @app.post("/api/deductions")
    def create_deduction(body: DeductionCreateRequest, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        item = db.create_deduction(user["id"], body.tax_year, body.model_dump())
        return {"item": item, "state": _build_full_state(user, body.tax_year, include_bridges=False)}

    @app.patch("/api/deductions/{item_id}")
    def update_deduction(
        item_id: str,
        body: DeductionUpdateRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        item = db.update_deduction(user["id"], item_id, body.model_dump(exclude_unset=True))
        if not item:
            raise HTTPException(status_code=404, detail="Deduction item not found.")
        return {"item": item, "state": _build_full_state(user, int(item["tax_year"]), include_bridges=False)}

    @app.delete("/api/deductions/{item_id}")
    def delete_deduction(item_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
        if not db.delete_deduction(user["id"], item_id):
            raise HTTPException(status_code=404, detail="Deduction item not found.")
        return {"ok": True}

    # ── Tax Payments CRUD ────────────────────────────────────────────────────

    @app.post("/api/payments")
    def create_payment(body: PaymentCreateRequest, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        item = db.create_payment(user["id"], body.tax_year, body.model_dump())
        return {"item": item, "state": _build_full_state(user, body.tax_year, include_bridges=False)}

    @app.delete("/api/payments/{payment_id}")
    def delete_payment(payment_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
        if not db.delete_payment(user["id"], payment_id):
            raise HTTPException(status_code=404, detail="Tax payment not found.")
        return {"ok": True}

    # ── Documents & PII-Safe Extraction ──────────────────────────────────────

    @app.post("/api/documents")
    def create_document(body: DocumentCreateRequest, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        doc = db.create_document(user["id"], body.tax_year, body.model_dump())
        return {"document": doc}

    @app.patch("/api/documents/{doc_id}")
    def update_document(
        doc_id: str,
        body: DocumentUpdateRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        doc = db.update_document(user["id"], doc_id, body.model_dump(exclude_none=True))
        if not doc:
            raise HTTPException(status_code=404, detail="Document not found.")
        return {"document": doc}

    @app.delete("/api/documents/{doc_id}")
    def delete_document(doc_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
        if not db.delete_document(user["id"], doc_id):
            raise HTTPException(status_code=404, detail="Document not found.")
        return {"ok": True}

    @app.post("/api/documents/extract")
    async def extract_document_upload(
        file: UploadFile = File(...),
        tax_year: int = Form(default=2026),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        raw = await file.read()
        try:
            extracted = extract_tax_document(
                cfg,
                raw,
                mime_type=file.content_type or "",
                filename=file.filename or "document.pdf",
            )
        except ExtractionError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        yr = int(extracted.get("tax_year") or tax_year)
        if yr < 2024 or yr > 2030:
            yr = tax_year
        doc = db.create_document(
            user["id"],
            yr,
            {
                "form_type": extracted["form_type"],
                "issuer": extracted["issuer"],
                "account_mask": extracted.get("account_mask", ""),
                "status": "received",
                "received_date": date.today().isoformat(),
                "extracted": {
                    "suggested_income": extracted["suggested_income"],
                    "suggested_deductions": extracted["suggested_deductions"],
                    "extractor_mode": extracted["extractor_mode"],
                },
                "pii_redactions": extracted["pii_redactions"],
                "notes": extracted.get("notes", ""),
            },
        )
        return {"document": doc, "extraction": extracted}

    # ── Side Entities (Hobby LLC Shield) & Move Checklist ────────────────────

    @app.post("/api/entities")
    def create_entity(body: SideEntityCreateRequest, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        ent = db.create_side_entity(user["id"], body.model_dump())
        return {"entity": ent}

    @app.patch("/api/entities/{entity_id}")
    def update_entity(
        entity_id: str,
        body: SideEntityUpdateRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        ent = db.update_side_entity(user["id"], entity_id, body.model_dump(exclude_none=True))
        if not ent:
            raise HTTPException(status_code=404, detail="Entity not found.")
        return {"entity": ent}

    @app.delete("/api/entities/{entity_id}")
    def delete_entity(entity_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
        if not db.delete_side_entity(user["id"], entity_id):
            raise HTTPException(status_code=404, detail="Entity not found.")
        return {"ok": True}

    @app.patch("/api/move-checklist/{step_id}")
    def update_move_step(
        step_id: str,
        body: MoveStepUpdateRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        step = db.update_move_step(user["id"], step_id, body.model_dump(exclude_none=True))
        if not step:
            raise HTTPException(status_code=404, detail="Checklist step not found.")
        return {"step": step}

    # ── Bunching Lab, What-If & Saved Scenarios ──────────────────────────────

    @app.post("/api/bunching")
    def post_bunching(body: BunchingRequest, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        uid = user["id"]
        return simulate_daf_bunching(
            profile=db.get_or_create_profile(uid, body.tax_year),
            income_items=db.list_income(uid, body.tax_year),
            deduction_items=db.list_deductions(uid, body.tax_year),
            tax_payments=db.list_payments(uid, body.tax_year),
            annual_giving_usd=body.annual_giving_usd,
            bunch_years=body.bunch_years,
            stock_basis_ratio=body.stock_basis_ratio,
        )

    @app.post("/api/what-if")
    def post_what_if(body: WhatIfRequest, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        uid = user["id"]
        return run_what_if_scenario(
            profile=db.get_or_create_profile(uid, body.tax_year),
            income_items=db.list_income(uid, body.tax_year),
            deduction_items=db.list_deductions(uid, body.tax_year),
            tax_payments=db.list_payments(uid, body.tax_year),
            params=body.model_dump(),
        )

    @app.post("/api/scenarios")
    def create_scenario(body: ScenarioCreateRequest, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        sc = db.create_scenario(user["id"], body.tax_year, body.name, body.params, body.notes)
        return {"scenario": sc}

    @app.delete("/api/scenarios/{scenario_id}")
    def delete_scenario(scenario_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
        if not db.delete_scenario(user["id"], scenario_id):
            raise HTTPException(status_code=404, detail="Scenario not found.")
        return {"ok": True}

    # ── Calendar Reminders (.ics), Export, Sample Data ───────────────────────

    @app.get("/api/reminders.ics")
    def download_reminders_ics(
        tax_year: int = Query(default=2026, ge=2024, le=2030),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> Response:
        uid = user["id"]
        profile = db.get_or_create_profile(uid, tax_year)
        ents = db.list_side_entities(uid)
        has_ca_llc = any(e["ca_nexus"] and e["ca_568_status"] not in {"cancelled", "na"} for e in ents)
        ics = _build_ics_reminders(
            tax_year,
            cfg.tax_origin,
            has_ca_llc=has_ca_llc,
            nyc_pied_active=bool(profile.get("nyc_pied_a_terre_enabled")),
        )
        return Response(
            content=ics,
            media_type="text/calendar; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="tax-checkup-{tax_year}-reminders.ics"'},
        )

    @app.get("/api/export")
    def export_json(
        tax_year: int = Query(default=2026, ge=2024, le=2030),
        format: str = Query(default="json"),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> Response:
        state = _build_full_state(user, tax_year, include_bridges=True)
        # Strip user email from bridge blocks for clean export
        for b in (state.get("bridges") or {}).values():
            b.pop("email", None)
        payload = {
            "exported_at": datetime.now(UTC).isoformat(),
            "app": "Tax Checkup",
            **state,
        }
        return Response(
            content=json.dumps(payload, indent=2),
            media_type="application/json",
            headers={
                "Content-Disposition": f'attachment; filename="tax-checkup-{tax_year}-packet.json"',
                "Cache-Control": "no-store",
            },
        )

    @app.post("/api/demo/seed")
    def seed_demo(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        db.seed_sample_data(user["id"])
        return _build_full_state(user, 2026, include_bridges=True)

    @app.post("/api/data/clear")
    def clear_data(body: ClearDataRequest, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        db.clear_data(user["id"], scope=body.scope)
        return _build_full_state(user, 2026, include_bridges=True)

    # ── AI Tax Advisor Threads, SSE Streaming & Proposals ────────────────────

    @app.get("/api/chat/threads")
    def list_chat_threads(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        threads = db.list_threads(user["id"])
        if not threads:
            threads = [db.create_thread(user["id"], "Tax Advisor")]
        return {"threads": threads}

    @app.post("/api/chat/threads")
    def create_chat_thread(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        return {"thread": db.create_thread(user["id"], "New Tax Thread")}

    @app.get("/api/chat/threads/{thread_id}")
    def get_chat_thread(thread_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        thr = db.get_thread(user["id"], thread_id)
        if not thr:
            raise HTTPException(status_code=404, detail="Thread not found.")
        return {"thread": thr, "messages": db.list_thread_messages(user["id"], thread_id)}

    @app.delete("/api/chat/threads/{thread_id}")
    def delete_chat_thread(thread_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
        if not db.delete_thread(user["id"], thread_id):
            raise HTTPException(status_code=404, detail="Thread not found.")
        return {"ok": True}

    @app.post("/api/chat/cancel")
    async def cancel_chat(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
        return {"cancelled": await agy_runner.cancel(f"tax:{user['id']}")}

    @app.post("/api/chat/stream")
    async def chat_stream(body: ChatStreamRequest, user: dict[str, Any] = Depends(get_current_user)) -> StreamingResponse:
        uid = user["id"]
        role = user["role"]
        limits = cfg.effective_limits()
        if role != "admin" and limits["member_monthly_token_limit"] > 0:
            if db.monthly_token_usage(uid) >= limits["member_monthly_token_limit"]:
                raise HTTPException(status_code=429, detail="Monthly AI Advisor token limit reached.")
        if limits["app_monthly_token_limit"] > 0:
            if db.monthly_token_usage() >= limits["app_monthly_token_limit"]:
                raise HTTPException(status_code=429, detail="App monthly AI token cap reached.")

        thr = db.get_thread(uid, body.thread_id) if body.thread_id else db.get_or_create_active_thread(uid)
        if not thr:
            thr = db.create_thread(uid, "Tax Advisor")
        tid = thr["id"]

        user_msg = scrub_text(body.message)
        if thr["title"] in {"Tax Advisor", "New Tax Thread"}:
            db.update_thread(uid, tid, title=user_msg[:56])
        db.add_chat_message(uid, tid, role="user", content=user_msg)

        yr = body.tax_year
        state = _build_full_state(user, yr, include_bridges=True)
        ws_dir = cfg.user_workspace_dir(uid)
        export_advisor_workspace(
            workspace_dir=ws_dir,
            tax_year=yr,
            profile=state["profile"],
            computation=state["computation"],
            income_items=state["income_items"],
            deduction_items=state["deduction_items"],
            tax_payments=state["tax_payments"],
            documents=state["documents"],
            side_entities=state["side_entities"],
            move_checklist=state["move_checklist"],
            bridges=state["bridges"],
            bunching=state["bunching"],
        )

        prompt = build_advisor_prompt(
            user_message=user_msg,
            tax_year=yr,
            computation=state["computation"],
            profile=state["profile"],
            side_entities=state["side_entities"],
            bridges=state["bridges"],
            client_context=body.context,
        )
        model, effort = cfg.effective_models_for_role(role)
        turn_id = new_id("turn")[-8:]

        async def event_gen():
            yield _sse("meta", {"thread_id": tid, "model": model})
            sanitizer = StreamingProposalSanitizer("tax-proposal")
            async for ev in agy_runner.run_turn(
                scope_key=f"tax:{uid}",
                turn_id=turn_id,
                user_id=uid,
                user_role=role,
                workspace_dir=ws_dir,
                prompt=prompt,
                conversation_id=thr.get("agy_conversation_id") or "",
                model=model,
                effort=effort,
            ):
                etype = ev.get("type")
                if etype == "delta":
                    safe_md, prop_ev = sanitizer.feed_snapshot(ev.get("content") or "")
                    if prop_ev:
                        yield _sse("proposal_building", prop_ev)
                    yield _sse("delta", {"content": safe_md})
                elif etype == "step":
                    yield _sse("step", ev["step"])
                elif etype == "error":
                    yield _sse("error", {"error": ev.get("error") or "Advisor failed."})
                    return
                elif etype == "done":
                    raw_text = ev.get("content") or ""
                    clean_md, parsed_props = extract_proposals_from_response(raw_text)
                    if ev.get("conversation_id"):
                        db.update_thread(uid, tid, agy_conversation_id=ev["conversation_id"])
                    msg = db.add_chat_message(
                        uid,
                        tid,
                        role="assistant",
                        content=clean_md,
                        steps=ev.get("steps") or [],
                        model=ev.get("model") or model,
                        duration_seconds=float(ev.get("duration_seconds") or 0.0),
                    )
                    saved_props = [
                        db.create_chat_proposal(uid, tid, msg["id"], **p)
                        for p in parsed_props
                    ]
                    msg["proposals"] = saved_props
                    usage = ev.get("usage") or {}
                    db.record_usage(
                        user_id=uid,
                        email=user["email"],
                        user_role=role,
                        auth_mode=ev.get("auth_mode") or "api_key",
                        workflow="advisor",
                        model=ev.get("model") or model,
                        input_tokens=int(usage.get("input_tokens") or 0),
                        output_tokens=int(usage.get("output_tokens") or 0),
                        cached_tokens=int(usage.get("cached_tokens") or 0),
                        duration_seconds=float(ev.get("duration_seconds") or 0.0),
                    )
                    yield _sse("done", {"message": msg, "thread_id": tid})

        return StreamingResponse(
            event_gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/chat/proposals/{proposal_id}/apply")
    def apply_proposal(
        proposal_id: str,
        tax_year: int = Query(default=2026, ge=2024, le=2030),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        prop = db.get_proposal(uid, proposal_id)
        if not prop:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        if prop["status"] == "applied":
            return {"proposal": prop, "detail": "Already applied."}

        ptype = prop["proposal_type"]
        pl = prop["payload"]
        yr = int(pl.get("tax_year") or tax_year)
        detail = "Applied."

        if ptype == "add_income_item":
            db.create_income(uid, yr, pl)
            detail = f"Added income item for {yr}."
        elif ptype == "add_deduction_item":
            db.create_deduction(uid, yr, pl)
            detail = f"Added deduction item for {yr}."
        elif ptype == "add_tax_payment":
            db.create_payment(uid, yr, pl)
            detail = f"Logged tax payment for {yr}."
        elif ptype == "add_expected_document":
            db.create_document(uid, yr, {**pl, "status": pl.get("status") or "expected"})
            detail = f"Added expected form for {yr}."
        elif ptype == "update_profile":
            db.update_profile(uid, yr, pl)
            detail = f"Updated {yr} tax profile."
        elif ptype == "update_side_entity":
            eid = str(pl.get("entity_id") or "")
            ents = db.list_side_entities(uid)
            target_id = eid if any(e["id"] == eid for e in ents) else (ents[0]["id"] if ents else "")
            if target_id:
                db.update_side_entity(uid, target_id, pl)
                detail = "Updated side entity."
            else:
                db.create_side_entity(uid, pl)
                detail = "Created side entity."
        elif ptype == "save_scenario":
            db.create_scenario(uid, yr, str(pl.get("name") or prop["title"]), pl.get("params") or {}, str(pl.get("notes") or ""))
            detail = f"Saved scenario for {yr}."
        elif ptype == "update_tax_notes":
            prof = db.get_or_create_profile(uid, yr)
            existing = str(prof.get("tax_notes") or "").strip()
            incoming = str(pl.get("tax_notes") or "").strip()
            new_notes = f"{existing}\n\n{incoming}".strip() if (pl.get("mode") == "append" and existing) else incoming
            db.update_profile(uid, yr, {"tax_notes": new_notes})
            detail = f"Updated {yr} tax notes."
        else:
            raise HTTPException(status_code=400, detail=f"Unsupported proposal_type: {ptype}")

        updated = db.mark_proposal_status(uid, proposal_id, "applied")
        return {"proposal": updated, "detail": detail}

    @app.post("/api/chat/proposals/{proposal_id}/dismiss")
    def dismiss_proposal(proposal_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        updated = db.mark_proposal_status(user["id"], proposal_id, "dismissed")
        if not updated:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        return {"proposal": updated}

    return app
