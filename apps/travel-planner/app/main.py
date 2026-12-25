from __future__ import annotations

import asyncio
import json
import mimetypes
import shutil
from collections.abc import AsyncIterator
from datetime import date, timedelta
from pathlib import Path
from typing import Annotated, Any

import sentry_sdk
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.agent_runner import DockerAgyRunner
from app.auth import (
    SESSION_COOKIE,
    SESSION_MAX_AGE,
    AuthError,
    TokenSigner,
    verify_google_credential,
)
from app.config import Settings, get_suite_apps_for_user, load_settings
from app.db import STAGES, Database
from app.events import TripEventHub
from app.exports import (
    build_ics_calendar,
    build_offline_plan_payload,
    compute_cost_rollup,
    resolve_trip_days,
)
from app.extractor import (
    SUPPORTED_EXTRACT_MIMES,
    ExtractionError,
    GeminiBookingExtractor,
)
from app.prompts import (
    build_generate_artifact_prompts,
    build_turn_prompt,
    ensure_trip_workspace,
)
from app.templates import (
    TEMPLATE_CATALOG,
    apply_plan_updates_to_db,
    consume_workspace_plan_updates,
    list_templates_metadata,
    next_artifact_slug,
    normalize_artifact_payload,
    snapshot_artifact_mtimes,
    sync_workspace_artifacts_to_db,
)
from app.tz import resolve_request_tz, today_iso_in_tz, validate_tz
from app.uploads import UploadError, save_upload

ADMIN_MODELS: tuple[tuple[str, str], ...] = (
    ("gemini-4-neon-low", "Gemini Neon (Low)"),
    ("gemini-4-neon-medium", "Gemini Neon (Medium)"),
    ("gemini-4-neon-high", "Gemini Neon (High)"),
    ("gemini-4-neon-xhigh", "Gemini Neon (Extra High)"),
    ("gemini-helium-low", "Gemini Helium (Low)"),
    ("gemini-helium-medium", "Gemini Helium (Medium)"),
    ("gemini-helium-high", "Gemini Helium (High)"),
    ("gemini-helium-xhigh", "Gemini Helium (Extra High)"),
)

MEMBER_MODELS: tuple[tuple[str, str], ...] = (
    ("gemini-helium-low", "Gemini Helium (Low)"),
    ("gemini-helium-medium", "Gemini Helium (Medium)"),
    ("gemini-helium-high", "Gemini Helium (High)"),
    ("gemini-helium-xhigh", "Gemini Helium (Extra High)"),
    ("gemini-4-neon-low", "Gemini Neon (Low)"),
    ("gemini-4-neon-medium", "Gemini Neon (Medium)"),
    ("gemini-4-neon-high", "Gemini Neon (High)"),
    ("gemini-4-neon-xhigh", "Gemini Neon (Extra High)"),
)


class GoogleAuthRequest(BaseModel):
    credential: str


class LegInput(BaseModel):
    name: str
    region: str = ""
    country: str = ""
    start_date: str = ""
    end_date: str = ""
    nights: int = 0
    lat: float | None = None
    lng: float | None = None
    timezone: str = ""
    notes: str = ""


class LegUpdateRequest(BaseModel):
    position: int | None = None
    name: str | None = None
    region: str | None = None
    country: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    nights: int | None = None
    lat: float | None = None
    lng: float | None = None
    timezone: str | None = None
    notes: str | None = None


class ShiftDatesRequest(BaseModel):
    start_date: str
    shift_schedule_items: bool = False


class LegReorderRequest(BaseModel):
    leg_ids: list[str]


class ScheduleReorderRequest(BaseModel):
    item_ids: list[str]


class ChecklistToggleRequest(BaseModel):
    group_id: str
    item_id: str
    checked: bool


class TripCreateRequest(BaseModel):
    title: str
    description: str = ""
    home_origin: str = ""
    budget_notes: str = ""
    current_stage: str = "destinations"
    model: str = ""
    effort: str = ""
    member_emails: list[str] = []
    legs: list[LegInput] = []


class TripUpdateRequest(BaseModel):
    title: str | None = None
    description: str | None = None
    home_origin: str | None = None
    budget_notes: str | None = None
    current_stage: str | None = None
    model: str | None = None
    effort: str | None = None
    member_emails: list[str] | None = None


class TurnCreateRequest(BaseModel):
    prompt: str
    attachments: list[str] = []
    stage_context: str = ""
    viewing_context: str = ""
    model: str | None = None
    effort: str | None = None


class ArtifactGenerateRequest(BaseModel):
    template_type: str = "destination_comparison"
    stage: str = ""
    leg_id: str = ""
    artifact_id: str = ""  # When set, refines existing artifact in place
    option_count: int = 4
    focus: str = ""
    model: str | None = None
    effort: str | None = None


class ArtifactManualCreateRequest(BaseModel):
    template_type: str = "destination_comparison"
    stage: str = ""
    title: str
    summary: str = ""
    leg_id: str = ""
    data: dict[str, Any] = {}


class ArtifactUpdateRequest(BaseModel):
    title: str | None = None
    summary: str | None = None
    leg_id: str | None = None
    data: dict[str, Any] | None = None


class CommentCreateRequest(BaseModel):
    option_id: str = ""
    body: str


class ApprovalToggleRequest(BaseModel):
    option_id: str = ""
    vote: str = "yes"


class DecisionCreateRequest(BaseModel):
    stage: str
    leg_id: str = ""
    artifact_id: str = ""
    option_id: str = ""
    title: str = ""
    summary: str = ""
    details: dict[str, Any] = {}
    booking_status: str = "decided"
    booking_url: str = ""
    confirmation_code: str = ""
    estimated_cost: float | None = None
    currency: str = "USD"
    attachment_filename: str = ""
    replace_existing: bool = True
    apply_legs: bool = False
    trip_start_date: str = ""


class DecisionUpdateRequest(BaseModel):
    leg_id: str | None = None
    title: str | None = None
    summary: str | None = None
    details: dict[str, Any] | None = None
    booking_status: str | None = None
    booking_url: str | None = None
    confirmation_code: str | None = None
    estimated_cost: float | None = None
    currency: str | None = None
    attachment_filename: str | None = None


class DecisionPrefillRequest(BaseModel):
    stage: str = "destinations"
    artifact_id: str = ""
    option_id: str = ""
    decision_id: str = ""
    title_hint: str = ""
    summary_hint: str = ""


class ScheduleItemCreateRequest(BaseModel):
    title: str
    leg_id: str = ""
    day_date: str = ""
    day_index: int | None = None
    time_slot: str = "anytime"
    start_time: str = ""
    end_time: str = ""
    category: str = "sight"
    location_name: str = ""
    address: str = ""
    lat: float | None = None
    lng: float | None = None
    notes: str = ""
    booking_status: str = "idea"
    booking_url: str = ""
    confirmation_code: str = ""
    estimated_cost: float | None = None
    currency: str = "USD"
    attachment_filename: str = ""
    source_artifact_id: str = ""
    source_option_id: str = ""


class ScheduleItemUpdateRequest(BaseModel):
    leg_id: str | None = None
    day_date: str | None = None
    day_index: int | None = None
    clear_day: bool = False
    time_slot: str | None = None
    start_time: str | None = None
    end_time: str | None = None
    title: str | None = None
    category: str | None = None
    location_name: str | None = None
    address: str | None = None
    lat: float | None = None
    lng: float | None = None
    notes: str | None = None
    booking_status: str | None = None
    booking_url: str | None = None
    confirmation_code: str | None = None
    estimated_cost: float | None = None
    currency: str | None = None
    attachment_filename: str | None = None
    position: int | None = None


class ApplyProposalRequest(BaseModel):
    artifact_id: str
    day_id: str = ""
    replace_unbooked: bool = False


class UploadOfflineToggleRequest(BaseModel):
    offline_include: bool


def _touch_activity(settings: Settings) -> None:
    for path in (settings.activity_touch_path, settings.data_dir / ".last-active"):
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
            return
        except OSError:
            continue


def _sse(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _compute_dated_legs(legs_specs: list[dict[str, Any]], start_date_str: str) -> list[dict[str, Any]]:
    raw = (start_date_str or "").strip()
    start_dt: date | None = None
    if len(raw) == 10:
        try:
            start_dt = date.fromisoformat(raw)
        except ValueError:
            start_dt = None

    cur = start_dt
    out: list[dict[str, Any]] = []
    for spec in legs_specs:
        entry = dict(spec)
        nights = max(0, int(entry.get("nights") or 0))
        if cur is not None:
            entry["start_date"] = cur.isoformat()
            end_dt = cur + timedelta(days=nights)
            entry["end_date"] = end_dt.isoformat()
            cur = end_dt
        out.append(entry)
    return out


def create_travel_app(
    settings: Settings | None = None,
    runner: Any | None = None,
    extractor: Any | None = None,
) -> FastAPI:
    cfg = settings or load_settings()
    db = Database(cfg.db_path)
    signer = TokenSigner(cfg.app_secret_key)
    agent_runner = runner or DockerAgyRunner(cfg)
    booking_extractor = extractor or GeminiBookingExtractor(cfg)
    event_hub = TripEventHub()

    app = FastAPI(title="Travel Planner", docs_url=None, redoc_url=None)
    static_dir = Path(__file__).resolve().parent / "static"
    static_dir.mkdir(parents=True, exist_ok=True)
    app.mount("/static", StaticFiles(directory=static_dir), name="static")

    @app.middleware("http")
    async def security_headers(request: Request, call_next: Any) -> Response:
        response: Response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        return response

    def require_csrf(request: Request) -> None:
        if request.headers.get("X-Requested-With") == "TravelPlanner":
            return
        origin = (request.headers.get("Origin") or "").rstrip("/")
        if origin and origin in {cfg.travel_origin, "http://127.0.0.1:8090", "http://localhost:8090"}:
            return
        raise HTTPException(status_code=403, detail="Missing required request origin header.")

    def _resolve_user(request: Request, *, touch: bool = True) -> dict[str, Any]:
        raw = request.cookies.get(SESSION_COOKIE)
        if raw:
            claims = signer.verify_session(raw)
            if claims:
                user = db.get_user(claims["uid"])
                if user:
                    role = cfg.role_for_email(user["email"])
                    if role:
                        if user["role"] != role:
                            user = db.upsert_user(
                                email=user["email"],
                                name=user["name"],
                                role=role,
                                picture=user.get("picture", ""),
                            )
                        if touch:
                            _touch_activity(cfg)
                        sentry_sdk.set_user({"id": user["id"], "username": user["role"]})
                        return user
        if cfg.dev_bypass_email:
            role = cfg.role_for_email(cfg.dev_bypass_email)
            if role:
                user = db.upsert_user(
                    email=cfg.dev_bypass_email,
                    name=cfg.dev_bypass_email.split("@")[0],
                    role=role,
                )
                if touch:
                    _touch_activity(cfg)
                sentry_sdk.set_user({"id": user["id"], "username": user["role"]})
                return user
        raise HTTPException(status_code=401, detail="Sign in required.")

    def current_user(request: Request) -> dict[str, Any]:
        return _resolve_user(request, touch=True)

    def require_admin(user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
        if user["role"] != "admin":
            raise HTTPException(status_code=403, detail="Admin access required.")
        return user

    def require_trip(trip_id: str, user: dict[str, Any]) -> dict[str, Any]:
        if not db.user_can_access_trip(trip_id, email=user["email"], role=user["role"]):
            raise HTTPException(status_code=404, detail="Trip not found.")
        trip = db.get_trip(trip_id)
        if not trip:
            raise HTTPException(status_code=404, detail="Trip not found.")
        return trip

    def _resolve_model(user: dict[str, Any], requested: str | None, trip_model: str, workflow: str) -> str:
        chosen = (requested if requested is not None else trip_model) or ""
        chosen = chosen.strip()
        if chosen:
            return chosen
        return cfg.resolve_auto_model(user["role"], workflow)

    def _check_member_budget(user: dict[str, Any]) -> None:
        if user["role"] != "member":
            return
        limits = cfg.effective_limits()
        mem_tok_lim = int(limits["member_monthly_token_limit"])
        mem_usd_lim = float(limits["member_monthly_usd_limit"])
        app_tok_lim = int(limits["app_monthly_token_limit"])
        app_usd_lim = float(limits["app_monthly_usd_limit"])

        if mem_tok_lim > 0 or mem_usd_lim > 0:
            usage = db.user_monthly_usage(user["id"])
            used_tok = int(usage["input_tokens"]) + int(usage["output_tokens"])
            used_usd = float(usage["estimated_cost_usd"])
            if mem_tok_lim > 0 and used_tok >= mem_tok_lim:
                raise HTTPException(
                    status_code=429,
                    detail="Monthly token limit reached for this account. Ask your admin to raise the limit.",
                )
            if mem_usd_lim > 0 and used_usd >= mem_usd_lim:
                raise HTTPException(
                    status_code=429,
                    detail=f"Monthly API budget (${mem_usd_lim:.2f}) reached for this account. Ask your admin to raise the limit.",
                )

        if app_tok_lim > 0 or app_usd_lim > 0:
            app_usage = db.app_monthly_api_usage()
            app_tok = int(app_usage["input_tokens"]) + int(app_usage["output_tokens"])
            app_usd = float(app_usage["estimated_cost_usd"])
            if app_tok_lim > 0 and app_tok >= app_tok_lim:
                raise HTTPException(
                    status_code=429,
                    detail="App-wide monthly API token limit reached. Ask your admin to raise the limit in Wake Hub.",
                )
            if app_usd_lim > 0 and app_usd >= app_usd_lim:
                raise HTTPException(
                    status_code=429,
                    detail=f"App-wide monthly API budget (${app_usd_lim:.2f}) reached. Ask your admin to raise the limit in Wake Hub.",
                )

    def _boot_payload() -> str:
        return json.dumps({
            "googleClientId": cfg.google_oauth_client_id,
            "travelOrigin": cfg.travel_origin,
            "wakeOrigin": cfg.wake_origin,
            "adminAuthMode": cfg.admin_auth_mode,
            "memberDefaultModel": cfg.member_default_model,
            "memberDefaultEffort": cfg.member_default_effort,
            "adminDefaultModel": cfg.admin_default_model,
            "adminDefaultEffort": cfg.admin_default_effort,
            "sentryDsn": cfg.sentry_frontend_dsn,
            "sentryEnvironment": cfg.sentry_environment,
            "sentryRelease": cfg.sentry_release,
        }).replace("</", "<\\/")

    # ── Health, Pages & PWA Assets ───────────────────────────────────────

    @app.get("/healthz")
    def healthz(response: Response) -> dict[str, bool]:
        if cfg.wake_origin:
            response.headers["Access-Control-Allow-Origin"] = cfg.wake_origin
        return {"ok": True}

    @app.get("/", response_class=HTMLResponse)
    def index() -> HTMLResponse:
        index_file = static_dir / "index.html"
        if not index_file.is_file():
            return HTMLResponse("<h1>Travel Planner</h1><p>UI not built yet.</p>")
        html = index_file.read_text(encoding="utf-8").replace("__TRAVEL_BOOT_JSON__", _boot_payload())
        return HTMLResponse(html, headers={"Cache-Control": "no-store"})

    @app.get("/plan", response_class=HTMLResponse)
    @app.get("/plan/{trip_id}", response_class=HTMLResponse)
    def offline_plan_page(trip_id: str = "") -> HTMLResponse:
        plan_file = static_dir / "plan.html"
        if not plan_file.is_file():
            return HTMLResponse("<h1>Offline Travel Plan</h1><p>UI not built yet.</p>")
        boot = json.dumps({
            "wakeOrigin": cfg.wake_origin,
            "travelOrigin": cfg.travel_origin,
        }).replace("</", "<\\/")
        html = plan_file.read_text(encoding="utf-8").replace("__PLAN_BOOT_JSON__", boot)
        return HTMLResponse(html, headers={"Cache-Control": "no-cache"})

    @app.get("/sw.js")
    def service_worker() -> Response:
        sw_file = static_dir / "sw.js"
        if not sw_file.is_file():
            raise HTTPException(status_code=404, detail="Service worker missing.")
        return FileResponse(
            sw_file,
            media_type="application/javascript",
            headers={
                "Cache-Control": "no-cache",
                "Service-Worker-Allowed": "/",
            },
        )

    @app.get("/manifest.json")
    def web_manifest() -> Response:
        mf = static_dir / "manifest.json"
        if not mf.is_file():
            raise HTTPException(status_code=404, detail="Manifest missing.")
        return FileResponse(mf, media_type="application/manifest+json")

    # ── Auth & Allowlist ─────────────────────────────────────────────────

    @app.post("/api/auth/google")
    def auth_google(body: GoogleAuthRequest, response: Response) -> dict[str, Any]:
        try:
            profile = verify_google_credential(body.credential, cfg)
        except AuthError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

        user = db.upsert_user(
            email=profile["email"],
            name=profile["name"],
            role=profile["role"],
            picture=profile["picture"],
        )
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
        _touch_activity(cfg)
        return {"user": user}

    @app.post("/api/auth/logout", dependencies=[Depends(require_csrf)])
    def auth_logout(response: Response) -> dict[str, bool]:
        response.delete_cookie(SESSION_COOKIE, path="/")
        return {"ok": True}

    @app.get("/api/me")
    def get_me(user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
        usage = db.user_monthly_usage(user["id"])
        limits = cfg.effective_limits()
        model_defaults = {
            k: v for k, v in cfg.effective_model_defaults().items() if not k.startswith("_")
        }
        use_admin_models = user["role"] == "admin" and cfg.admin_auth_mode != "api_key"
        suite = get_suite_apps_for_user(
            email=user["email"],
            allowlist_file=cfg.allowlist_file,
            wake_origin=cfg.wake_origin,
            current_app_key="travel",
        )
        suite["is_admin"] = bool(suite["is_admin"] or user.get("role") == "admin")
        return {
            "user": user,
            "suite": suite,
            "usage": usage,
            "monthly_limit": limits["member_monthly_token_limit"] if user["role"] == "member" else 0,
            "limits": limits,
            "model_defaults": model_defaults,
            "default_model": "",
            "default_effort": cfg.admin_default_effort if user["role"] == "admin" else cfg.member_default_effort,
            "available_models": [
                {"id": mid, "label": label}
                for mid, label in (ADMIN_MODELS if use_admin_models else MEMBER_MODELS)
            ],
            "templates": list_templates_metadata(),
            "stages": list(STAGES),
        }

    @app.get("/api/allowlist")
    def get_allowlist(admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
        admins, members = cfg.effective_allowlists()
        known = db.list_users_by_email()
        entries = []
        for email in sorted(admins):
            prof = known.get(email) or {}
            entries.append({
                "email": email,
                "role": "admin",
                "name": prof.get("name", ""),
                "picture": prof.get("picture", ""),
                "signed_in": bool(prof),
            })
        for email in sorted(members):
            prof = known.get(email) or {}
            entries.append({
                "email": email,
                "role": "member",
                "name": prof.get("name", ""),
                "picture": prof.get("picture", ""),
                "signed_in": bool(prof),
            })
        return {"entries": entries}

    @app.get("/api/admin/usage")
    @app.get("/api/usage/summary")
    def admin_usage(admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
        return {
            "users": db.all_users_monthly_usage(),
            "app_api_usage": db.app_monthly_api_usage(),
            "limits": cfg.effective_limits(),
            "model_defaults": {
                k: v for k, v in cfg.effective_model_defaults().items() if not k.startswith("_")
            },
        }

    # ── Trips & Per-Trip Participant Access ──────────────────────────────

    @app.get("/api/trips")
    def list_trips(user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
        return {"trips": db.list_trips_for_user(email=user["email"], role=user["role"])}

    @app.post("/api/trips", dependencies=[Depends(require_csrf)])
    def create_trip(
        body: TripCreateRequest,
        admin: dict[str, Any] = Depends(require_admin),
    ) -> dict[str, Any]:
        admins, members = cfg.effective_allowlists()
        valid_emails = admins | members
        cleaned_members = [
            e.strip().lower()
            for e in body.member_emails
            if e.strip().lower() in valid_emails
        ]
        default_effort = cfg.admin_default_effort
        trip = db.create_trip(
            title=body.title,
            description=body.description,
            home_origin=body.home_origin,
            budget_notes=body.budget_notes,
            current_stage=body.current_stage,
            model=body.model or "",
            effort=body.effort or default_effort,
            created_by_email=admin["email"],
            member_emails=cleaned_members,
        )
        if body.legs:
            db.replace_legs(trip["id"], [leg.model_dump() for leg in body.legs])
            trip = db.get_trip(trip["id"]) or trip
        ensure_trip_workspace(cfg.trips_dir, db, trip["id"])
        return {"trip": trip}

    @app.get("/api/trips/{trip_id}")
    def get_trip_detail(
        trip_id: str,
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, Any]:
        trip = require_trip(trip_id, user)
        ensure_trip_workspace(cfg.trips_dir, db, trip_id)
        legs = db.list_legs(trip_id)
        decisions = db.list_decisions(trip_id)
        artifacts = db.list_artifacts(trip_id)
        schedule_items = db.list_schedule_items(trip_id)
        days = resolve_trip_days(legs, decisions, schedule_items)
        ideas_pool = [it for it in schedule_items if not it.get("day_date") and it.get("day_index") is None]
        return {
            "trip": trip,
            "legs": legs,
            "decisions": decisions,
            "artifacts": artifacts,
            "schedule_items": schedule_items,
            "days": days,
            "ideas_pool": ideas_pool,
            "cost_rollup": compute_cost_rollup(decisions, schedule_items),
            "pending_plan_updates": db.list_pending_plan_updates(trip_id),
            "turns": db.list_turns(trip_id),
            "uploads": db.list_uploads(trip_id),
            "running": agent_runner.is_running(trip_id),
            "active_turn": agent_runner.active_turn_info(trip_id),
        }

    @app.patch("/api/trips/{trip_id}", dependencies=[Depends(require_csrf)])
    def patch_trip(
        trip_id: str,
        body: TripUpdateRequest,
        admin: dict[str, Any] = Depends(require_admin),
    ) -> dict[str, Any]:
        require_trip(trip_id, admin)
        member_emails = None
        if body.member_emails is not None:
            admins, members = cfg.effective_allowlists()
            valid = admins | members
            member_emails = [e.strip().lower() for e in body.member_emails if e.strip().lower() in valid]
        updated = db.update_trip(
            trip_id,
            title=body.title,
            description=body.description,
            home_origin=body.home_origin,
            budget_notes=body.budget_notes,
            current_stage=body.current_stage,
            model=body.model,
            effort=body.effort,
            member_emails=member_emails,
            updated_by_email=admin["email"],
        )
        if not updated:
            raise HTTPException(status_code=404, detail="Trip not found.")
        ensure_trip_workspace(cfg.trips_dir, db, trip_id)
        event_hub.publish(trip_id, "trip_updated", {"trip": updated})
        return {"trip": updated}

    @app.delete("/api/trips/{trip_id}", dependencies=[Depends(require_csrf)])
    async def delete_trip(
        trip_id: str,
        admin: dict[str, Any] = Depends(require_admin),
    ) -> dict[str, bool]:
        require_trip(trip_id, admin)
        if agent_runner.is_running(trip_id):
            await agent_runner.cancel(trip_id)
        if not db.delete_trip(trip_id):
            raise HTTPException(status_code=404, detail="Trip not found.")
        trip_dir = (cfg.trips_dir / trip_id).resolve()
        if trip_dir.is_dir():
            shutil.rmtree(trip_dir, ignore_errors=True)
        return {"ok": True}

    @app.get("/api/trips/{trip_id}/events")
    async def trip_events_stream(trip_id: str, request: Request) -> StreamingResponse:
        # Resolve user WITHOUT touching activity on keepalive loop
        user = _resolve_user(request, touch=True)
        require_trip(trip_id, user)
        queue = event_hub.subscribe(trip_id)

        async def _stream() -> AsyncIterator[str]:
            try:
                yield _sse("connected", {"trip_id": trip_id, "active_turn": agent_runner.active_turn_info(trip_id)})
                while True:
                    if await request.is_disconnected():
                        break
                    # Periodically re-verify allowlist & trip access without touching idle timer
                    role = cfg.role_for_email(user["email"])
                    if not role or not db.user_can_access_trip(trip_id, email=user["email"], role=role):
                        yield _sse("access_revoked", {"reason": "Access removed"})
                        break
                    try:
                        etype, payload = await asyncio.wait_for(queue.get(), timeout=25.0)
                        yield _sse(etype, payload)
                    except TimeoutError:
                        # Passive keepalive comment: intentionally does NOT touch last-active
                        yield ": keepalive\n\n"
            finally:
                event_hub.unsubscribe(trip_id, queue)

        return StreamingResponse(
            _stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # ── Legs (Multi-City Stops) ──────────────────────────────────────────

    def _schedule_bundle(trip_id: str) -> dict[str, Any]:
        legs = db.list_legs(trip_id)
        decisions = db.list_decisions(trip_id)
        items = db.list_schedule_items(trip_id)
        days = resolve_trip_days(legs, decisions, items)
        ideas_pool = [it for it in items if not it.get("day_date") and it.get("day_index") is None]
        return {
            "legs": legs,
            "decisions": decisions,
            "schedule_items": items,
            "days": days,
            "ideas_pool": ideas_pool,
            "cost_rollup": compute_cost_rollup(decisions, items),
        }

    @app.post("/api/trips/{trip_id}/legs", dependencies=[Depends(require_csrf)])
    def create_leg(
        trip_id: str,
        body: LegInput,
        admin: dict[str, Any] = Depends(require_admin),
    ) -> dict[str, Any]:
        require_trip(trip_id, admin)
        if body.timezone.strip() and not validate_tz(body.timezone):
            raise HTTPException(status_code=400, detail=f"Invalid IANA timezone: {body.timezone!r}")
        leg = db.create_leg(trip_id, **body.model_dump())
        bundle = _schedule_bundle(trip_id)
        event_hub.publish(trip_id, "schedule_updated", bundle)
        return {"leg": leg, **bundle}

    @app.patch("/api/trips/{trip_id}/legs/{leg_id}", dependencies=[Depends(require_csrf)])
    def update_leg(
        trip_id: str,
        leg_id: str,
        body: LegUpdateRequest,
        admin: dict[str, Any] = Depends(require_admin),
    ) -> dict[str, Any]:
        require_trip(trip_id, admin)
        if body.timezone is not None and body.timezone.strip() and not validate_tz(body.timezone):
            raise HTTPException(status_code=400, detail=f"Invalid IANA timezone: {body.timezone!r}")
        leg = db.update_leg(trip_id, leg_id, **body.model_dump(exclude_none=True))
        if not leg:
            raise HTTPException(status_code=404, detail="Leg not found.")
        bundle = _schedule_bundle(trip_id)
        event_hub.publish(trip_id, "schedule_updated", bundle)
        return {"leg": leg, **bundle}

    @app.delete("/api/trips/{trip_id}/legs/{leg_id}", dependencies=[Depends(require_csrf)])
    def delete_leg(
        trip_id: str,
        leg_id: str,
        admin: dict[str, Any] = Depends(require_admin),
    ) -> dict[str, Any]:
        require_trip(trip_id, admin)
        if not db.delete_leg(trip_id, leg_id):
            raise HTTPException(status_code=404, detail="Leg not found.")
        bundle = _schedule_bundle(trip_id)
        event_hub.publish(trip_id, "schedule_updated", bundle)
        return {"ok": True, **bundle}

    @app.post("/api/trips/{trip_id}/legs/reorder", dependencies=[Depends(require_csrf)])
    def reorder_legs(
        trip_id: str,
        body: LegReorderRequest,
        admin: dict[str, Any] = Depends(require_admin),
    ) -> dict[str, Any]:
        require_trip(trip_id, admin)
        db.reorder_legs(trip_id, body.leg_ids)
        bundle = _schedule_bundle(trip_id)
        event_hub.publish(trip_id, "schedule_updated", bundle)
        return bundle

    @app.post("/api/trips/{trip_id}/legs/shift-dates", dependencies=[Depends(require_csrf)])
    def shift_leg_dates(
        trip_id: str,
        body: ShiftDatesRequest,
        admin: dict[str, Any] = Depends(require_admin),
    ) -> dict[str, Any]:
        require_trip(trip_id, admin)
        legs = db.list_legs(trip_id)
        if not legs:
            raise HTTPException(status_code=400, detail="Add at least one trip stop first.")

        old_first_start: date | None = None
        for leg in legs:
            raw_old = (leg.get("start_date") or "").strip()
            if len(raw_old) == 10:
                try:
                    old_first_start = date.fromisoformat(raw_old)
                    break
                except ValueError:
                    continue

        new_first_start: date | None = None
        raw_new = (body.start_date or "").strip()
        if len(raw_new) == 10:
            try:
                new_first_start = date.fromisoformat(raw_new)
            except ValueError:
                new_first_start = None
        if new_first_start is None:
            raise HTTPException(status_code=400, detail="Valid YYYY-MM-DD start_date required.")

        dated = _compute_dated_legs(legs, raw_new)
        for leg in dated:
            db.update_leg(trip_id, leg["id"], start_date=leg["start_date"], end_date=leg["end_date"])

        shifted_items_count = 0
        if body.shift_schedule_items and old_first_start is not None:
            delta_days = (new_first_start - old_first_start).days
            if delta_days != 0:
                shifted_items_count = db.shift_schedule_item_dates(trip_id, delta_days)

        bundle = _schedule_bundle(trip_id)
        event_hub.publish(trip_id, "schedule_updated", bundle)
        return {"shifted_items_count": shifted_items_count, **bundle}

    # ── Canonical Decisions (Admin Lock / Unlock) ────────────────────────

    @app.post("/api/trips/{trip_id}/decisions/prefill", dependencies=[Depends(require_csrf)])
    async def prefill_decision_with_helium(
        trip_id: str,
        body: DecisionPrefillRequest,
        admin: dict[str, Any] = Depends(require_admin),
    ) -> dict[str, Any]:
        trip = require_trip(trip_id, admin)
        stage = body.stage.strip().lower()
        if stage not in STAGES:
            stage = "destinations"

        artifact: dict[str, Any] | None = None
        option_obj: dict[str, Any] | None = None
        if body.artifact_id.strip():
            artifact = db.get_artifact(trip_id, body.artifact_id.strip())
            if artifact and body.option_id.strip():
                for opt in (artifact.get("data") or {}).get("options") or []:
                    if opt.get("id") == body.option_id.strip():
                        option_obj = opt
                        break

        legs = db.list_legs(trip_id)
        decisions = db.list_decisions(trip_id)
        uploads = db.list_uploads(trip_id)
        turns = db.list_turns(trip_id)[-10:]

        title_hint = body.title_hint.strip()[:160]
        summary_hint = body.summary_hint.strip()[:300]
        if body.decision_id.strip():
            existing = next((d for d in decisions if d.get("id") == body.decision_id.strip()), None)
            if existing:
                if not title_hint:
                    title_hint = str(existing.get("title") or "")[:160]
                if not summary_hint:
                    summary_hint = str(existing.get("summary") or "")[:300]
                if not artifact and existing.get("artifact_id"):
                    artifact = db.get_artifact(trip_id, str(existing["artifact_id"]))
                    if artifact and existing.get("option_id"):
                        for opt in (artifact.get("data") or {}).get("options") or []:
                            if opt.get("id") == existing["option_id"]:
                                option_obj = opt
                                break

        trip_context = {
            "trip_title": trip.get("title", ""),
            "home_origin": trip.get("home_origin", ""),
            "budget_notes": trip.get("budget_notes", ""),
            "description": trip.get("description", ""),
            "legs": legs,
            "decisions": decisions,
            "uploads": uploads,
            "recent_turns": turns,
        }

        try:
            result = await asyncio.to_thread(
                booking_extractor.prefill_decision,
                stage=stage,
                option=option_obj,
                artifact=artifact,
                trip_context=trip_context,
                title_hint=title_hint,
                summary_hint=summary_hint,
            )
        except ExtractionError as exc:
            status_code = 503 if "GEMINI_API_KEY" in str(exc) else 422
            raise HTTPException(status_code=status_code, detail=str(exc)) from exc

        return {
            "prefill": result["prefill"],
            "model": result.get("model", "gemini-helium"),
            "usage": result.get("usage", {}),
        }

    @app.post("/api/trips/{trip_id}/decisions", dependencies=[Depends(require_csrf)])
    def create_decision(
        trip_id: str,
        body: DecisionCreateRequest,
        admin: dict[str, Any] = Depends(require_admin),
    ) -> dict[str, Any]:
        require_trip(trip_id, admin)
        title = body.title.strip()
        summary = body.summary.strip()
        details = dict(body.details or {})
        booking_url = body.booking_url.strip()
        estimated_cost = body.estimated_cost
        currency = body.currency
        leg_id = body.leg_id.strip()
        option_obj: dict[str, Any] | None = None
        art_tpl = ""

        if body.artifact_id and body.option_id:
            art = db.get_artifact(trip_id, body.artifact_id)
            if art:
                art_tpl = art["template_type"]
                if not leg_id and art.get("leg_id"):
                    leg_id = art["leg_id"]
                for opt in (art.get("data") or {}).get("options") or []:
                    if opt.get("id") == body.option_id:
                        option_obj = opt
                        break

        if option_obj:
            details = {**option_obj, **details}
            if not title:
                title = str(option_obj.get("name") or option_obj.get("title") or option_obj.get("route_label") or "Selection")
            if not summary:
                summary = str(
                    option_obj.get("tagline")
                    or option_obj.get("summary")
                    or option_obj.get("neighborhood")
                    or option_obj.get("carrier")
                    or ""
                )
            if not booking_url and option_obj.get("booking_url"):
                booking_url = str(option_obj["booking_url"])
            if estimated_cost is None:
                for cost_key in ("total_estimate", "estimated_price", "nightly_rate"):
                    if option_obj.get(cost_key) is not None:
                        estimated_cost = float(option_obj[cost_key])
                        break
            if option_obj.get("currency"):
                currency = str(option_obj["currency"])

            # Optionally populate trip legs when locking a destination or multi-leg route!
            if body.apply_legs and body.stage == "destinations":
                if art_tpl == "route_options" and option_obj.get("legs"):
                    dated = _compute_dated_legs(option_obj["legs"], body.trip_start_date)
                    db.replace_legs(trip_id, dated)
                elif art_tpl == "destination_comparison":
                    single_leg = [{
                        "name": option_obj.get("name") or title,
                        "country": option_obj.get("country") or "",
                        "nights": max(1, int(option_obj.get("suggested_days") or 5)),
                        "lat": option_obj.get("lat"),
                        "lng": option_obj.get("lng"),
                        "notes": option_obj.get("tagline") or "",
                    }]
                    dated = _compute_dated_legs(single_leg, body.trip_start_date)
                    db.replace_legs(trip_id, dated)

        dec = db.create_decision(
            trip_id=trip_id,
            stage=body.stage,
            title=title or "Locked Decision",
            summary=summary,
            leg_id=leg_id,
            artifact_id=body.artifact_id,
            option_id=body.option_id,
            details=details,
            booking_status=body.booking_status,
            booking_url=booking_url,
            confirmation_code=body.confirmation_code,
            estimated_cost=estimated_cost,
            currency=currency,
            attachment_filename=body.attachment_filename,
            locked_by_email=admin["email"],
            locked_by_name=admin["name"],
            replace_same_leg_stage=body.replace_existing,
        )
        bundle = _schedule_bundle(trip_id)
        event_hub.publish(trip_id, "decision_updated", {"decision": dec, **bundle})
        return {"decision": dec, **bundle}

    @app.patch("/api/trips/{trip_id}/decisions/{decision_id}", dependencies=[Depends(require_csrf)])
    def patch_decision(
        trip_id: str,
        decision_id: str,
        body: DecisionUpdateRequest,
        admin: dict[str, Any] = Depends(require_admin),
    ) -> dict[str, Any]:
        require_trip(trip_id, admin)
        updated = db.update_decision(trip_id, decision_id, **body.model_dump(exclude_none=True))
        if not updated:
            raise HTTPException(status_code=404, detail="Decision not found.")
        bundle = _schedule_bundle(trip_id)
        event_hub.publish(trip_id, "decision_updated", {"decision": updated, **bundle})
        return {"decision": updated, **bundle}

    @app.delete("/api/trips/{trip_id}/decisions/{decision_id}", dependencies=[Depends(require_csrf)])
    def delete_decision(
        trip_id: str,
        decision_id: str,
        admin: dict[str, Any] = Depends(require_admin),
    ) -> dict[str, Any]:
        require_trip(trip_id, admin)
        if not db.delete_decision(trip_id, decision_id):
            raise HTTPException(status_code=404, detail="Decision not found.")
        bundle = _schedule_bundle(trip_id)
        event_hub.publish(trip_id, "decision_updated", bundle)
        return {"ok": True, **bundle}

    # ── Structured Artifacts, Comments & Approvals ───────────────────────

    @app.post("/api/trips/{trip_id}/artifacts", dependencies=[Depends(require_csrf)])
    def create_manual_artifact(
        trip_id: str,
        body: ArtifactManualCreateRequest,
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, Any]:
        require_trip(trip_id, user)
        existing_slugs = {a["slug"] for a in db.list_artifacts(trip_id)}
        slug = next_artifact_slug(existing_slugs, body.template_type, body.title)
        raw_payload = dict(body.data or {})
        raw_payload.setdefault("template_type", body.template_type)
        raw_payload.setdefault("stage", body.stage)
        raw_payload.setdefault("title", body.title)
        raw_payload.setdefault("summary", body.summary)
        tpl, stage, title, summary, normalized = normalize_artifact_payload(
            raw_payload,
            default_template=body.template_type,
            default_stage=body.stage,
            fallback_title=body.title,
        )
        art = db.upsert_artifact(
            trip_id=trip_id,
            slug=slug,
            stage=stage,
            template_type=tpl,
            title=title,
            summary=summary,
            data=normalized,
            leg_id=body.leg_id,
            created_by_email=user["email"],
            created_by_name=user["name"],
        )
        ensure_trip_workspace(cfg.trips_dir, db, trip_id)
        event_hub.publish(trip_id, "artifact_updated", {"artifact": art})
        return {"artifact": art}

    @app.patch("/api/trips/{trip_id}/artifacts/{artifact_id}", dependencies=[Depends(require_csrf)])
    def patch_artifact(
        trip_id: str,
        artifact_id: str,
        body: ArtifactUpdateRequest,
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, Any]:
        require_trip(trip_id, user)
        existing = db.get_artifact(trip_id, artifact_id)
        if not existing:
            raise HTTPException(status_code=404, detail="Artifact not found.")

        new_data = None
        new_title = body.title
        new_summary = body.summary
        if body.data is not None:
            merged = dict(body.data)
            merged.setdefault("template_type", existing["template_type"])
            merged.setdefault("stage", existing["stage"])
            merged.setdefault("title", body.title if body.title is not None else existing["title"])
            merged.setdefault("summary", body.summary if body.summary is not None else existing["summary"])
            _, _, norm_title, norm_summary, new_data = normalize_artifact_payload(
                merged,
                default_template=existing["template_type"],
                default_stage=existing["stage"],
                fallback_title=existing["title"],
            )
            if new_title is None:
                new_title = norm_title
            if new_summary is None:
                new_summary = norm_summary

        updated = db.update_artifact_data(
            trip_id,
            artifact_id,
            title=new_title,
            summary=new_summary,
            leg_id=body.leg_id,
            data=new_data,
        )
        if not updated:
            raise HTTPException(status_code=404, detail="Artifact not found.")
        ensure_trip_workspace(cfg.trips_dir, db, trip_id)
        event_hub.publish(trip_id, "artifact_updated", {"artifact": updated})
        return {"artifact": updated}

    @app.patch(
        "/api/trips/{trip_id}/artifacts/{artifact_id}/checklist-item",
        dependencies=[Depends(require_csrf)],
    )
    def toggle_checklist_item_atomic(
        trip_id: str,
        artifact_id: str,
        body: ChecklistToggleRequest,
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, Any]:
        require_trip(trip_id, user)
        existing = db.get_artifact(trip_id, artifact_id)
        if not existing or existing["template_type"] != "prep_checklist":
            raise HTTPException(status_code=404, detail="Checklist board not found.")
        next_data = json.loads(json.dumps(existing.get("data") or {}))
        found = False
        for grp in next_data.get("groups") or []:
            if grp.get("id") == body.group_id:
                for it in grp.get("items") or []:
                    if it.get("id") == body.item_id:
                        it["checked"] = bool(body.checked)
                        found = True
                        break
        if not found:
            raise HTTPException(status_code=404, detail="Checklist item not found.")
        updated = db.update_artifact_data(trip_id, artifact_id, data=next_data)
        if not updated:
            raise HTTPException(status_code=404, detail="Checklist board not found.")
        ensure_trip_workspace(cfg.trips_dir, db, trip_id)
        event_hub.publish(trip_id, "artifact_updated", {"artifact": updated})
        return {"artifact": updated}

    @app.delete("/api/trips/{trip_id}/artifacts/{artifact_id}", dependencies=[Depends(require_csrf)])
    def delete_artifact(
        trip_id: str,
        artifact_id: str,
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, bool]:
        require_trip(trip_id, user)
        existing = db.get_artifact(trip_id, artifact_id)
        if not existing:
            raise HTTPException(status_code=404, detail="Artifact not found.")
        if user["role"] != "admin" and existing.get("created_by_email") != user["email"]:
            raise HTTPException(status_code=403, detail="Only the admin or creator can delete this board.")
        deleted = db.delete_artifact(trip_id, artifact_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Artifact not found.")
        art_dir = (cfg.trips_dir / trip_id / "artifacts" / deleted["slug"]).resolve()
        if art_dir.is_dir():
            shutil.rmtree(art_dir, ignore_errors=True)
        event_hub.publish(trip_id, "artifact_deleted", {"artifact_id": artifact_id})
        return {"ok": True}

    @app.post("/api/trips/{trip_id}/artifacts/{artifact_id}/comments", dependencies=[Depends(require_csrf)])
    def add_artifact_comment(
        trip_id: str,
        artifact_id: str,
        body: CommentCreateRequest,
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, Any]:
        require_trip(trip_id, user)
        if not db.get_artifact(trip_id, artifact_id):
            raise HTTPException(status_code=404, detail="Artifact not found.")
        text = body.body.strip()
        if not text:
            raise HTTPException(status_code=400, detail="Comment cannot be empty.")
        comment = db.add_artifact_comment(
            artifact_id=artifact_id,
            option_id=body.option_id,
            user_email=user["email"],
            user_name=user["name"],
            body=text[:1500],
        )
        event_hub.publish(trip_id, "comment_added", {"artifact_id": artifact_id, "comment": comment})
        return {"comment": comment}

    @app.delete(
        "/api/trips/{trip_id}/artifacts/{artifact_id}/comments/{comment_id}",
        dependencies=[Depends(require_csrf)],
    )
    def delete_artifact_comment(
        trip_id: str,
        artifact_id: str,
        comment_id: str,
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, bool]:
        require_trip(trip_id, user)
        if not db.get_artifact(trip_id, artifact_id):
            raise HTTPException(status_code=404, detail="Artifact not found.")
        ok = db.delete_artifact_comment(
            artifact_id=artifact_id,
            comment_id=comment_id,
            requester_email=user["email"],
            requester_role=user["role"],
        )
        if not ok:
            raise HTTPException(status_code=404, detail="Comment not found or not permitted.")
        event_hub.publish(trip_id, "comment_deleted", {"artifact_id": artifact_id, "comment_id": comment_id})
        return {"ok": True}

    @app.post("/api/trips/{trip_id}/artifacts/{artifact_id}/approvals/toggle", dependencies=[Depends(require_csrf)])
    def toggle_artifact_approval(
        trip_id: str,
        artifact_id: str,
        body: ApprovalToggleRequest,
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, Any]:
        require_trip(trip_id, user)
        if not db.get_artifact(trip_id, artifact_id):
            raise HTTPException(status_code=404, detail="Artifact not found.")
        active_vote, approvals = db.toggle_artifact_approval(
            artifact_id=artifact_id,
            option_id=body.option_id,
            user_email=user["email"],
            user_name=user["name"],
            vote=body.vote,
        )
        event_hub.publish(
            trip_id,
            "approval_toggled",
            {"artifact_id": artifact_id, "option_id": body.option_id, "approvals": approvals},
        )
        return {"approved": bool(active_vote), "vote": active_vote, "approvals": approvals}

    # ── Schedule, Ideas Pool, Exports & Offline /plan ────────────────────

    @app.post("/api/trips/{trip_id}/schedule/items", dependencies=[Depends(require_csrf)])
    def create_schedule_item(
        trip_id: str,
        body: ScheduleItemCreateRequest,
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, Any]:
        require_trip(trip_id, user)
        # If promoting an option that is already sitting unscheduled in Ideas Pool, update in place
        existing_pool_match: dict[str, Any] | None = None
        if body.source_artifact_id and body.source_option_id and (body.day_date or body.day_index is not None):
            for candidate in db.list_schedule_items(trip_id):
                if (
                    candidate.get("source_artifact_id") == body.source_artifact_id
                    and candidate.get("source_option_id") == body.source_option_id
                    and not candidate.get("day_date")
                    and candidate.get("day_index") is None
                ):
                    existing_pool_match = candidate
                    break

        if existing_pool_match:
            item = db.update_schedule_item(
                trip_id,
                existing_pool_match["id"],
                **body.model_dump(exclude={"source_artifact_id", "source_option_id"}),
            )
            assert item is not None
        else:
            item = db.create_schedule_item(
                trip_id=trip_id,
                created_by_email=user["email"],
                created_by_name=user["name"],
                **body.model_dump(),
            )
        bundle = _schedule_bundle(trip_id)
        event_hub.publish(trip_id, "schedule_updated", bundle)
        return {"item": item, **bundle}

    @app.patch("/api/trips/{trip_id}/schedule/items/{item_id}", dependencies=[Depends(require_csrf)])
    def update_schedule_item(
        trip_id: str,
        item_id: str,
        body: ScheduleItemUpdateRequest,
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, Any]:
        require_trip(trip_id, user)
        fields = body.model_dump(exclude_none=True, exclude={"clear_day"})
        if body.clear_day:
            fields["day_date"] = ""
            fields["day_index"] = None
        updated = db.update_schedule_item(trip_id, item_id, **fields)
        if not updated:
            raise HTTPException(status_code=404, detail="Schedule item not found.")
        bundle = _schedule_bundle(trip_id)
        event_hub.publish(trip_id, "schedule_updated", bundle)
        return {"item": updated, **bundle}

    @app.delete("/api/trips/{trip_id}/schedule/items/{item_id}", dependencies=[Depends(require_csrf)])
    def delete_schedule_item(
        trip_id: str,
        item_id: str,
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, Any]:
        require_trip(trip_id, user)
        existing = db.get_schedule_item(trip_id, item_id)
        if not existing:
            raise HTTPException(status_code=404, detail="Schedule item not found.")
        if user["role"] != "admin" and existing.get("created_by_email") != user["email"]:
            raise HTTPException(status_code=403, detail="Only the admin or item creator can remove this item.")
        db.delete_schedule_item(trip_id, item_id)
        bundle = _schedule_bundle(trip_id)
        event_hub.publish(trip_id, "schedule_updated", bundle)
        return {"ok": True, **bundle}

    @app.post("/api/trips/{trip_id}/schedule/reorder", dependencies=[Depends(require_csrf)])
    def reorder_schedule_items_route(
        trip_id: str,
        body: ScheduleReorderRequest,
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, Any]:
        require_trip(trip_id, user)
        db.reorder_schedule_items(trip_id, body.item_ids)
        bundle = _schedule_bundle(trip_id)
        event_hub.publish(trip_id, "schedule_updated", bundle)
        return bundle

    @app.post("/api/trips/{trip_id}/schedule/items/{item_id}/comments", dependencies=[Depends(require_csrf)])
    def add_schedule_comment(
        trip_id: str,
        item_id: str,
        body: CommentCreateRequest,
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, Any]:
        require_trip(trip_id, user)
        if not db.get_schedule_item(trip_id, item_id):
            raise HTTPException(status_code=404, detail="Schedule item not found.")
        text = body.body.strip()
        if not text:
            raise HTTPException(status_code=400, detail="Comment cannot be empty.")
        comment = db.add_schedule_comment(
            item_id=item_id,
            user_email=user["email"],
            user_name=user["name"],
            body=text[:1500],
        )
        bundle = _schedule_bundle(trip_id)
        event_hub.publish(trip_id, "schedule_updated", bundle)
        return {"comment": comment, **bundle}

    @app.delete(
        "/api/trips/{trip_id}/schedule/items/{item_id}/comments/{comment_id}",
        dependencies=[Depends(require_csrf)],
    )
    def delete_schedule_comment(
        trip_id: str,
        item_id: str,
        comment_id: str,
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, Any]:
        require_trip(trip_id, user)
        if not db.get_schedule_item(trip_id, item_id):
            raise HTTPException(status_code=404, detail="Schedule item not found.")
        ok = db.delete_schedule_comment(
            item_id=item_id,
            comment_id=comment_id,
            requester_email=user["email"],
            requester_role=user["role"],
        )
        if not ok:
            raise HTTPException(status_code=404, detail="Comment not found or not permitted.")
        bundle = _schedule_bundle(trip_id)
        event_hub.publish(trip_id, "schedule_updated", bundle)
        return {"ok": True, **bundle}

    @app.post("/api/trips/{trip_id}/schedule/items/{item_id}/approvals/toggle", dependencies=[Depends(require_csrf)])
    def toggle_schedule_approval(
        trip_id: str,
        item_id: str,
        body: ApprovalToggleRequest | None = None,
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, Any]:
        require_trip(trip_id, user)
        if not db.get_schedule_item(trip_id, item_id):
            raise HTTPException(status_code=404, detail="Schedule item not found.")
        active_vote, approvals = db.toggle_schedule_approval(
            item_id=item_id,
            user_email=user["email"],
            user_name=user["name"],
            vote=(body.vote if body else "yes"),
        )
        bundle = _schedule_bundle(trip_id)
        event_hub.publish(trip_id, "schedule_updated", bundle)
        return {"approved": bool(active_vote), "vote": active_vote, "approvals": approvals, **bundle}

    @app.post(
        "/api/trips/{trip_id}/pending-updates/{update_id}/approve",
        dependencies=[Depends(require_csrf)],
    )
    def approve_pending_plan_update(
        trip_id: str,
        update_id: str,
        admin: dict[str, Any] = Depends(require_admin),
    ) -> dict[str, Any]:
        require_trip(trip_id, admin)
        pending = db.get_pending_plan_update(trip_id, update_id)
        if not pending or pending.get("status") != "pending":
            raise HTTPException(status_code=404, detail="Pending plan update not found.")
        applied = apply_plan_updates_to_db(
            db,
            trip_id,
            pending["payload"],
            actor_email=admin["email"],
            actor_name=admin["name"],
        )
        db.resolve_pending_plan_update(
            trip_id,
            update_id,
            status="approved",
            resolved_by_email=admin["email"],
        )
        ensure_trip_workspace(cfg.trips_dir, db, trip_id)
        bundle = _schedule_bundle(trip_id)
        fresh_trip = db.get_trip(trip_id)
        pending_list = db.list_pending_plan_updates(trip_id)
        event_hub.publish(trip_id, "decision_updated", bundle)
        event_hub.publish(trip_id, "pending_updates_changed", {"pending_plan_updates": pending_list})
        if fresh_trip and applied.get("current_stage"):
            event_hub.publish(trip_id, "trip_updated", {"trip": fresh_trip})
        return {
            "ok": True,
            "applied": applied,
            "trip": fresh_trip,
            "pending_plan_updates": pending_list,
            **bundle,
        }

    @app.post(
        "/api/trips/{trip_id}/pending-updates/{update_id}/dismiss",
        dependencies=[Depends(require_csrf)],
    )
    def dismiss_pending_plan_update(
        trip_id: str,
        update_id: str,
        admin: dict[str, Any] = Depends(require_admin),
    ) -> dict[str, Any]:
        require_trip(trip_id, admin)
        ok = db.resolve_pending_plan_update(
            trip_id,
            update_id,
            status="dismissed",
            resolved_by_email=admin["email"],
        )
        if not ok:
            raise HTTPException(status_code=404, detail="Pending plan update not found.")
        pending_list = db.list_pending_plan_updates(trip_id)
        event_hub.publish(trip_id, "pending_updates_changed", {"pending_plan_updates": pending_list})
        return {"ok": True, "pending_plan_updates": pending_list}

    @app.post("/api/trips/{trip_id}/schedule/apply-proposal", dependencies=[Depends(require_csrf)])
    def apply_day_plan_proposal(
        trip_id: str,
        body: ApplyProposalRequest,
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, Any]:
        require_trip(trip_id, user)
        art = db.get_artifact(trip_id, body.artifact_id)
        if not art or art["template_type"] != "day_plan_proposal":
            raise HTTPException(status_code=404, detail="Day plan proposal artifact not found.")

        legs = db.list_legs(trip_id)
        legs_by_name = {leg["name"].strip().lower(): leg["id"] for leg in legs}
        days_data = (art.get("data") or {}).get("days") or []
        created_count = 0

        for day in days_data:
            if body.day_id and day.get("id") != body.day_id:
                continue
            day_date = str(day.get("day_date") or "").strip()
            day_index = day.get("day_index")
            leg_id = legs_by_name.get(str(day.get("leg_name") or "").strip().lower(), "")
            if body.replace_unbooked:
                db.clear_unbooked_day_items(
                    trip_id,
                    day_date=day_date,
                    day_index=int(day_index) if day_index is not None else None,
                )
            for blk in day.get("blocks") or []:
                db.create_schedule_item(
                    trip_id=trip_id,
                    leg_id=leg_id,
                    day_date=day_date,
                    day_index=int(day_index) if day_index is not None else None,
                    time_slot=str(blk.get("time_slot") or "anytime"),
                    start_time=str(blk.get("start_time") or ""),
                    title=str(blk.get("title") or "Activity"),
                    category=str(blk.get("category") or "sight"),
                    location_name=str(blk.get("location_name") or ""),
                    address=str(blk.get("address") or ""),
                    lat=blk.get("lat"),
                    lng=blk.get("lng"),
                    notes=str(blk.get("notes") or ""),
                    booking_status="to_book" if blk.get("reservation_needed") else "idea",
                    booking_url=str(blk.get("booking_url") or ""),
                    estimated_cost=blk.get("estimated_cost"),
                    currency=str(blk.get("currency") or "USD"),
                    source_artifact_id=art["id"],
                    source_option_id=str(blk.get("id") or ""),
                    created_by_email=user["email"],
                    created_by_name=user["name"],
                )
                created_count += 1

        bundle = _schedule_bundle(trip_id)
        event_hub.publish(trip_id, "schedule_updated", bundle)
        return {"added_count": created_count, **bundle}

    @app.get("/api/plan/index")
    def offline_plan_index(user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
        trips = db.list_trips_for_user(email=user["email"], role=user["role"])
        return {
            "user": {"email": user["email"], "name": user["name"], "role": user["role"]},
            "trips": [
                {
                    "id": t["id"],
                    "title": t["title"],
                    "description": t["description"],
                    "current_stage": t["current_stage"],
                    "updated_at": t["updated_at"],
                    "legs_preview": t.get("legs_preview", []),
                    "decision_counts": t.get("decision_counts", {}),
                }
                for t in trips
            ],
        }

    @app.get("/api/trips/{trip_id}/plan")
    def get_offline_plan(
        trip_id: str,
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, Any]:
        require_trip(trip_id, user)
        plan = build_offline_plan_payload(db, trip_id)
        if not plan:
            raise HTTPException(status_code=404, detail="Trip not found.")
        return plan

    @app.get("/api/trips/{trip_id}/export.ics")
    def export_trip_ics(
        trip_id: str,
        user: dict[str, Any] = Depends(current_user),
    ) -> Response:
        require_trip(trip_id, user)
        plan = build_offline_plan_payload(db, trip_id)
        if not plan:
            raise HTTPException(status_code=404, detail="Trip not found.")
        ics_body = build_ics_calendar(plan)
        safe_slug = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in plan["trip"]["title"].lower()).strip("-") or "trip"
        return Response(
            content=ics_body,
            media_type="text/calendar; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{safe_slug}.ics"'},
        )

    # ── Uploads ──────────────────────────────────────────────────────────

    @app.post("/api/trips/{trip_id}/uploads", dependencies=[Depends(require_csrf)])
    async def upload_files(
        trip_id: str,
        files: list[UploadFile] = File(...),
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, Any]:
        require_trip(trip_id, user)
        trip_dir = ensure_trip_workspace(cfg.trips_dir, db, trip_id)
        saved = []
        for up in files:
            raw = await up.read()
            try:
                filename, mime, size = save_upload(trip_dir, up.filename or "upload", raw)
            except UploadError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            rec = db.add_upload(
                trip_id=trip_id,
                uploaded_by_email=user["email"],
                uploaded_by_name=user["name"],
                filename=filename,
                original_name=up.filename or filename,
                mime_type=mime,
                size_bytes=size,
                offline_include=mime == "application/pdf",
            )
            saved.append(rec)
        event_hub.publish(trip_id, "uploads_updated", {"uploads": db.list_uploads(trip_id)})
        return {"uploads": saved}

    @app.get("/api/trips/{trip_id}/uploads/{filename}")
    def get_upload_file(
        trip_id: str,
        filename: str,
        user: dict[str, Any] = Depends(current_user),
    ) -> Response:
        require_trip(trip_id, user)
        if "/" in filename or "\\" in filename or ".." in filename or filename.startswith("."):
            raise HTTPException(status_code=400, detail="Invalid filename.")
        uploads_root = (cfg.trips_dir / trip_id / "uploads").resolve()
        candidate = (uploads_root / filename).resolve()
        try:
            candidate.relative_to(uploads_root)
        except ValueError as exc:
            raise HTTPException(status_code=403, detail="Invalid path.") from exc
        if not candidate.is_file():
            raise HTTPException(status_code=404, detail="File not found.")
        return FileResponse(
            candidate,
            headers={
                "Cache-Control": "private, max-age=300",
                "Content-Security-Policy": "default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline';",
            },
        )

    @app.patch("/api/trips/{trip_id}/uploads/{upload_id}", dependencies=[Depends(require_csrf)])
    def toggle_upload_offline(
        trip_id: str,
        upload_id: str,
        body: UploadOfflineToggleRequest,
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, Any]:
        require_trip(trip_id, user)
        updated = db.set_upload_offline(trip_id, upload_id, body.offline_include)
        if not updated:
            raise HTTPException(status_code=404, detail="Upload not found.")
        event_hub.publish(trip_id, "uploads_updated", {"uploads": db.list_uploads(trip_id)})
        return {"upload": updated}

    @app.delete("/api/trips/{trip_id}/uploads/{upload_id}", dependencies=[Depends(require_csrf)])
    def delete_upload(
        trip_id: str,
        upload_id: str,
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, bool]:
        require_trip(trip_id, user)
        deleted = db.delete_upload(upload_id, trip_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Upload not found.")
        (cfg.trips_dir / trip_id / "uploads" / deleted["filename"]).unlink(missing_ok=True)
        event_hub.publish(trip_id, "uploads_updated", {"uploads": db.list_uploads(trip_id)})
        return {"ok": True}

    @app.post("/api/trips/{trip_id}/extract-booking", dependencies=[Depends(require_csrf)])
    async def extract_booking_from_screenshot(
        trip_id: str,
        file: Annotated[UploadFile | None, File()] = None,
        existing_filename: Annotated[str, Form()] = "",
        snippet_text: Annotated[str, Form()] = "",
        target: Annotated[str, Form()] = "schedule",
        stage: Annotated[str, Form()] = "",
        template_type: Annotated[str, Form()] = "",
        existing_title: Annotated[str, Form()] = "",
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, Any]:
        trip = require_trip(trip_id, user)
        _check_member_budget(user)
        trip_dir = ensure_trip_workspace(cfg.trips_dir, db, trip_id)

        upload_record: dict[str, Any] | None = None
        file_bytes = b""
        mime = ""
        clean_snippet = snippet_text.strip()[:8000]
        if file is not None and file.filename is not None:
            raw = await file.read()
            try:
                saved_name, mime, size = save_upload(trip_dir, file.filename or "screenshot.png", raw)
            except UploadError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if mime not in SUPPORTED_EXTRACT_MIMES:
                (trip_dir / "uploads" / saved_name).unlink(missing_ok=True)
                raise HTTPException(
                    status_code=400,
                    detail="Please paste or select an image (PNG, JPEG, WebP, GIF, HEIC) or PDF confirmation.",
                )
            saved_path = (trip_dir / "uploads" / saved_name).resolve()
            file_bytes = saved_path.read_bytes()
            upload_record = db.add_upload(
                trip_id=trip_id,
                uploaded_by_email=user["email"],
                uploaded_by_name=user["name"],
                filename=saved_name,
                original_name=file.filename or saved_name,
                mime_type=mime,
                size_bytes=size,
                offline_include=True,
            )
            all_uploads = db.list_uploads(trip_id)
            event_hub.publish(trip_id, "uploads_updated", {"uploads": all_uploads})
        elif existing_filename.strip():
            clean_name = existing_filename.strip()
            if "/" in clean_name or "\\" in clean_name or ".." in clean_name or clean_name.startswith("."):
                raise HTTPException(status_code=400, detail="Invalid filename.")
            uploads_root = (cfg.trips_dir / trip_id / "uploads").resolve()
            candidate = (uploads_root / clean_name).resolve()
            try:
                candidate.relative_to(uploads_root)
            except ValueError as exc:
                raise HTTPException(status_code=403, detail="Invalid path.") from exc
            if not candidate.is_file():
                raise HTTPException(status_code=404, detail="Attached file not found.")
            all_uploads = db.list_uploads(trip_id)
            upload_record = next((u for u in all_uploads if u["filename"] == clean_name), None)
            mime = (
                upload_record["mime_type"]
                if upload_record and upload_record.get("mime_type")
                else (mimetypes.guess_type(candidate.name)[0] or "application/octet-stream")
            )
            if mime not in SUPPORTED_EXTRACT_MIMES:
                raise HTTPException(
                    status_code=400,
                    detail="Selected attachment is not an image or PDF that Helium can read.",
                )
            file_bytes = candidate.read_bytes()
        elif clean_snippet:
            all_uploads = db.list_uploads(trip_id)
        else:
            raise HTTPException(status_code=400, detail="Paste or choose a screenshot, PDF, or text snippet first.")

        legs = db.list_legs(trip_id)
        decisions = db.list_decisions(trip_id)
        schedule_items = db.list_schedule_items(trip_id)
        days = resolve_trip_days(legs, decisions, schedule_items)
        trip_context = {
            "trip_title": trip.get("title", ""),
            "legs": legs,
            "days": days,
            "stage": stage.strip(),
            "template_type": template_type.strip(),
            "existing_title": existing_title.strip()[:160],
        }

        extract_kwargs: dict[str, Any] = {
            "raw_bytes": file_bytes,
            "mime_type": mime,
            "target": target.strip().lower(),
            "trip_context": trip_context,
        }
        if clean_snippet and not file_bytes:
            extract_kwargs["snippet_text"] = clean_snippet

        try:
            result = await asyncio.to_thread(
                booking_extractor.extract,
                **extract_kwargs,
            )
        except ExtractionError as exc:
            status_code = 503 if "GEMINI_API_KEY" in str(exc) else 422
            raise HTTPException(status_code=status_code, detail=str(exc)) from exc

        return {
            "extracted": result["extracted"],
            "model": result.get("model", "gemini-helium"),
            "usage": result.get("usage", {}),
            "upload": upload_record,
            "uploads": all_uploads,
        }

    # ── Shared Multi-Speaker AI Chat & Artifact Generation ───────────────

    def _stream_trip_turn(
        *,
        user: dict[str, Any],
        trip: dict[str, Any],
        stage_context: str,
        display_prompt: str,
        effective_prompt: str,
        attachments: list[str],
        model: str,
        effort: str,
        preferred_slug: str = "",
        preferred_leg_id: str = "",
    ) -> StreamingResponse:
        trip_id = trip["id"]
        trip_dir = ensure_trip_workspace(cfg.trips_dir, db, trip_id)
        before_mtimes = snapshot_artifact_mtimes(trip_dir)
        auth_mode = agent_runner.auth_mode_for_role(user["role"])

        session = db.get_agent_session(trip_id, user["id"])
        existing_conv_id = session["agy_conversation_id"] if session else ""

        turn = db.create_turn(
            trip_id=trip_id,
            user_id=user["id"],
            user_email=user["email"],
            user_name=user["name"],
            auth_mode=auth_mode,
            stage_context=stage_context,
            user_prompt=display_prompt,
            attachments=attachments,
            model=model,
            effort=effort,
        )

        async def event_stream() -> AsyncIterator[str]:
            started_payload = {
                "turn_id": turn["id"],
                "seq": turn["seq"],
                "user_email": user["email"],
                "user_name": user["name"],
                "auth_mode": auth_mode,
                "stage_context": stage_context,
                "display_prompt": display_prompt,
                "attachments": attachments,
                "created_at": turn["created_at"],
            }
            yield _sse("turn_started", started_payload)
            event_hub.publish(trip_id, "turn_started", started_payload)

            deltas: list[str] = []
            steps: list[dict[str, Any]] = []
            conv_id = existing_conv_id
            final_status = "ERROR"
            final_response = ""
            final_error = ""
            usage_obj: dict[str, Any] = {}
            duration_s = 0.0

            try:
                async for ev in agent_runner.run_turn(
                    turn_id=turn["id"],
                    user_id=user["id"],
                    user_email=user["email"],
                    user_name=user["name"],
                    user_role=user["role"],
                    trip_id=trip_id,
                    trip_dir=trip_dir,
                    prompt=effective_prompt,
                    conversation_id=conv_id,
                    model=model,
                    effort=effort,
                ):
                    _touch_activity(cfg)
                    etype = ev.get("type")
                    if etype == "init":
                        if ev.get("conversation_id"):
                            conv_id = ev["conversation_id"]
                            db.upsert_agent_session(
                                trip_id,
                                user["id"],
                                agy_conversation_id=conv_id,
                                last_synced_seq=turn["seq"],
                            )
                        init_payload = {"turn_id": turn["id"], "conversation_id": conv_id, "model": ev.get("model", model)}
                        yield _sse("init", init_payload)
                    elif etype == "delta":
                        text = str(ev.get("text") or "")
                        deltas.append(text)
                        delta_payload = {"turn_id": turn["id"], "text": text}
                        yield _sse("delta", delta_payload)
                        event_hub.publish(trip_id, "turn_delta", delta_payload)
                    elif etype == "step":
                        step = ev["step"]
                        idx = step.get("index")
                        replaced = False
                        if idx is not None:
                            for pos, existing in enumerate(steps):
                                if existing.get("index") == idx:
                                    steps[pos] = step
                                    replaced = True
                                    break
                        if not replaced:
                            steps.append(step)
                        step_payload = {"turn_id": turn["id"], "step": step}
                        yield _sse("step", step_payload)
                        event_hub.publish(trip_id, "turn_step", step_payload)
                    elif etype == "error":
                        final_error = str(ev.get("error") or "Agent error.")
                        final_status = "ERROR"
                        yield _sse("error", {"turn_id": turn["id"], "error": final_error})
                    elif etype == "result":
                        if ev.get("conversation_id"):
                            conv_id = ev["conversation_id"]
                            db.upsert_agent_session(
                                trip_id,
                                user["id"],
                                agy_conversation_id=conv_id,
                                last_synced_seq=turn["seq"],
                            )
                        final_status = str(ev.get("status") or "SUCCESS")
                        final_response = str(ev.get("response") or "".join(deltas))
                        final_error = str(ev.get("error") or "")
                        raw_usage = ev.get("usage") or {}
                        if ev.get("usage_is_cumulative"):
                            prior = db.session_token_totals(trip_id, user["id"], exclude_turn_id=turn["id"])
                            usage_obj = {
                                k: (
                                    int(raw_usage.get(k) or 0) - prior[k]
                                    if int(raw_usage.get(k) or 0) >= prior[k]
                                    else int(raw_usage.get(k) or 0)
                                )
                                for k in ("input_tokens", "output_tokens", "thinking_tokens", "cache_read_tokens")
                            }
                        else:
                            usage_obj = raw_usage
                        duration_s = float(ev.get("duration_seconds") or 0.0)
            except Exception as exc:  # noqa: BLE001
                sentry_sdk.capture_exception(exc)
                final_status = "ERROR"
                final_error = str(exc)
                yield _sse("error", {"turn_id": turn["id"], "error": final_error})
            finally:
                db.finish_turn(
                    turn["id"],
                    status=final_status,
                    response_md=final_response or "".join(deltas),
                    steps=steps,
                    error=final_error,
                    input_tokens=int(usage_obj.get("input_tokens") or 0),
                    output_tokens=int(usage_obj.get("output_tokens") or 0),
                    thinking_tokens=int(usage_obj.get("thinking_tokens") or 0),
                    cache_read_tokens=int(usage_obj.get("cache_read_tokens") or 0),
                    duration_seconds=duration_s,
                )
                if conv_id:
                    db.upsert_agent_session(
                        trip_id,
                        user["id"],
                        agy_conversation_id=conv_id,
                        last_synced_seq=turn["seq"],
                    )

            artifacts, open_artifact_id = sync_workspace_artifacts_to_db(
                db,
                trip_id,
                trip_dir,
                actor_email=user["email"],
                actor_name=user["name"],
                before_mtimes=before_mtimes,
                preferred_slug=preferred_slug,
                preferred_leg_id=preferred_leg_id,
            )

            plan_result = consume_workspace_plan_updates(
                db,
                trip_id,
                trip_dir,
                turn_id=turn["id"],
                actor_email=user["email"],
                actor_name=user["name"],
                actor_role=user["role"],
            )

            done_payload: dict[str, Any] = {
                "turn_id": turn["id"],
                "seq": turn["seq"],
                "user_email": user["email"],
                "user_name": user["name"],
                "auth_mode": auth_mode,
                "model": model,
                "status": final_status,
                "response": final_response or "".join(deltas),
                "error": final_error,
                "steps": steps,
                "usage": usage_obj,
                "duration_seconds": duration_s,
                "artifacts": artifacts,
                "open_artifact_id": open_artifact_id,
            }

            if plan_result:
                ensure_trip_workspace(cfg.trips_dir, db, trip_id)
                if plan_result["mode"] == "applied":
                    bundle = _schedule_bundle(trip_id)
                    fresh_trip = db.get_trip(trip_id)
                    done_payload["plan_applied"] = plan_result
                    done_payload["schedule_bundle"] = bundle
                    if fresh_trip:
                        done_payload["trip"] = fresh_trip
                    event_hub.publish(trip_id, "decision_updated", bundle)
                    if fresh_trip and plan_result.get("current_stage"):
                        event_hub.publish(trip_id, "trip_updated", {"trip": fresh_trip})
                elif plan_result["mode"] == "pending":
                    pending_list = db.list_pending_plan_updates(trip_id)
                    done_payload["pending_plan_updates"] = pending_list
                    done_payload["pending_update_created"] = plan_result["pending_update"]
                    event_hub.publish(
                        trip_id,
                        "pending_updates_changed",
                        {"pending_plan_updates": pending_list},
                    )

            yield _sse("done", done_payload)
            event_hub.publish(trip_id, "turn_done", done_payload)

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/trips/{trip_id}/turns", dependencies=[Depends(require_csrf)])
    async def create_turn_stream(
        request: Request,
        trip_id: str,
        body: TurnCreateRequest,
        user: dict[str, Any] = Depends(current_user),
    ) -> StreamingResponse:
        prompt_text = body.prompt.strip()
        if not prompt_text:
            raise HTTPException(status_code=400, detail="Prompt cannot be empty.")

        trip = require_trip(trip_id, user)
        if agent_runner.is_running(trip_id):
            raise HTTPException(status_code=409, detail="Another participant's AI turn is currently running.")

        _check_member_budget(user)

        known_files = {u["filename"] for u in db.list_uploads(trip_id)}
        attachments = [name for name in body.attachments if name in known_files]
        stage = body.stage_context if body.stage_context in STAGES else trip["current_stage"]
        model = _resolve_model(user, body.model, trip["model"], "chat")
        effort = (body.effort if body.effort is not None else trip["effort"]) or "high"

        session = db.get_agent_session(trip_id, user["id"])
        last_seq = session["last_synced_seq"] if session else 0
        intervening = db.turns_after_seq(trip_id, last_seq)
        viewer_tz = resolve_request_tz(request)

        effective_prompt = build_turn_prompt(
            speaker_name=user["name"],
            speaker_role=user["role"],
            stage_context=stage,
            user_prompt=prompt_text,
            attachments=attachments,
            viewing_context=body.viewing_context,
            intervening_turns=intervening,
            is_first_for_speaker=session is None,
            viewer_date=today_iso_in_tz(viewer_tz),
            viewer_tz=viewer_tz,
        )

        return _stream_trip_turn(
            user=user,
            trip=trip,
            stage_context=stage,
            display_prompt=prompt_text,
            effective_prompt=effective_prompt,
            attachments=attachments,
            model=model,
            effort=effort,
        )

    @app.post("/api/trips/{trip_id}/artifacts/generate", dependencies=[Depends(require_csrf)])
    async def generate_artifact_stream(
        request: Request,
        trip_id: str,
        body: ArtifactGenerateRequest,
        user: dict[str, Any] = Depends(current_user),
    ) -> StreamingResponse:
        trip = require_trip(trip_id, user)
        if agent_runner.is_running(trip_id):
            raise HTTPException(status_code=409, detail="Another participant's AI turn is currently running.")

        _check_member_budget(user)

        existing = db.get_artifact(trip_id, body.artifact_id) if body.artifact_id else None
        if body.artifact_id and not existing:
            raise HTTPException(status_code=404, detail="Artifact to refine not found.")

        tpl = existing["template_type"] if existing else body.template_type
        if tpl not in TEMPLATE_CATALOG:
            raise HTTPException(status_code=400, detail=f"Unknown template '{tpl}'.")

        stage = body.stage if body.stage in STAGES else (existing["stage"] if existing else TEMPLATE_CATALOG[tpl]["stage"])
        leg_id = body.leg_id or (existing["leg_id"] if existing else "")
        leg_name = ""
        if leg_id:
            for leg in db.list_legs(trip_id):
                if leg["id"] == leg_id:
                    leg_name = leg["name"]
                    break

        if existing:
            slug = existing["slug"]
        else:
            existing_slugs = {a["slug"] for a in db.list_artifacts(trip_id)}
            hint = f"{leg_name}-{tpl.replace('_', '-')}" if leg_name else tpl.replace("_", "-")
            slug = next_artifact_slug(existing_slugs, tpl, hint)

        option_count = max(2, min(10, int(body.option_count or 4)))
        display_prompt, gen_instructions = build_generate_artifact_prompts(
            template_type=tpl,
            slug=slug,
            stage=stage,
            focus=body.focus,
            option_count=option_count,
            leg_name=leg_name,
            existing_artifact=existing,
        )

        session = db.get_agent_session(trip_id, user["id"])
        last_seq = session["last_synced_seq"] if session else 0
        intervening = db.turns_after_seq(trip_id, last_seq)
        viewer_tz = resolve_request_tz(request)

        effective_prompt = build_turn_prompt(
            speaker_name=user["name"],
            speaker_role=user["role"],
            stage_context=stage,
            user_prompt=gen_instructions,
            attachments=[],
            intervening_turns=intervening,
            is_first_for_speaker=session is None,
            viewer_date=today_iso_in_tz(viewer_tz),
            viewer_tz=viewer_tz,
        )

        workflow = "board_refine" if existing else ("day_plan" if tpl == "day_plan_proposal" else "board_generate")
        model = _resolve_model(user, body.model, trip["model"], workflow)
        effort = (body.effort if body.effort is not None else trip["effort"]) or "high"

        return _stream_trip_turn(
            user=user,
            trip=trip,
            stage_context=stage,
            display_prompt=display_prompt,
            effective_prompt=effective_prompt,
            attachments=[],
            model=model,
            effort=effort,
            preferred_slug=slug,
            preferred_leg_id=leg_id,
        )

    @app.post("/api/trips/{trip_id}/cancel", dependencies=[Depends(require_csrf)])
    async def cancel_turn(
        trip_id: str,
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, bool]:
        require_trip(trip_id, user)
        active = agent_runner.active_turn_info(trip_id)
        if not active:
            return {"canceled": False}
        if user["role"] != "admin" and active.get("user_email") != user["email"]:
            raise HTTPException(status_code=403, detail="Only the admin or active speaker can cancel this turn.")
        canceled = await agent_runner.cancel(trip_id)
        return {"canceled": canceled}

    return app
