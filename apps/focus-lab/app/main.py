from __future__ import annotations

import csv
import io
import json
import logging
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.agent_runner import DockerCoachRunner
from app.analytics import (
    CONTEXT_TAG_LABELS,
    ENERGY_LABELS,
    FOCUS_LABELS,
    MED_FEEL_LABELS,
    MOOD_LABELS,
    build_analytics_bundle,
    build_prescriber_summary_markdown,
    suggest_tags_from_history,
)
from app.auth import SESSION_COOKIE, SESSION_MAX_AGE, AuthError, TokenSigner, verify_google_credential
from app.catalog import CATALOG_BY_KEY, EFFORTS, EXPERIMENT_CATALOG, GOALS, deal_experiments, normalize_effort
from app.config import Settings, get_suite_apps_for_user, load_settings
from app.db import VALID_MED_EVENTS, FocusDB, new_id, utc_now_iso
from app.prompts import StreamingProposalSanitizer, build_advisor_prompt, extract_proposals_from_response
from app.tz import resolve_request_tz, today_in_tz, today_iso_in_tz, validate_tz

logger = logging.getLogger("focus.main")

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class GoogleAuthRequest(BaseModel):
    credential: str = Field(min_length=10)


class ProfilePatchRequest(BaseModel):
    timezone: str | None = None
    med_name: str | None = None
    med_typical_dose: str | None = None
    notes: str | None = None


class DailyLogRequest(BaseModel):
    focus: int | None = None
    mood: int | None = None
    energy: int | None = None
    med_status: str = ""
    med_time_slot: str = ""
    med_feel_tags: list[str] = Field(default_factory=list)
    context_tags: list[str] = Field(default_factory=list)
    note: str = ""


class PulseMedEvent(BaseModel):
    med_id: str = ""
    med_name: str = ""
    med_type: str = ""
    event: str = ""


class PulseCreateRequest(BaseModel):
    local_date: str = ""
    occurred_at: str = ""
    time_label: str = ""
    tz: str = ""
    focus: int | None = None
    mood: int | None = None
    energy: int | None = None
    med_event: str = ""
    med_id: str = ""
    med_name: str = ""
    med_events: list[PulseMedEvent] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    activity: str = ""
    note: str = ""
    client_id: str = ""


class PulsePatchRequest(BaseModel):
    local_date: str | None = None
    occurred_at: str | None = None
    time_label: str | None = None
    focus: int | None = None
    mood: int | None = None
    energy: int | None = None
    med_event: str | None = None
    med_id: str | None = None
    med_name: str | None = None
    med_events: list[PulseMedEvent] | None = None
    tags: list[str] | None = None
    activity: str | None = None
    note: str | None = None


class TagCreateRequest(BaseModel):
    label: str = Field(min_length=1, max_length=40)
    slug: str = ""
    category: str = "context"


class TagPatchRequest(BaseModel):
    label: str = Field(min_length=1, max_length=40)
    category: str | None = None


class FacetsPatchRequest(BaseModel):
    facets: dict[str, Any] = Field(default_factory=dict)
    show_meds: bool | None = None
    continuity: str = "mapped"
    value_maps: dict[str, Any] | None = None


class MedicationCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    dose: str = ""
    med_type: str = "stimulant"
    notes: str = ""


class MedicationPatchRequest(BaseModel):
    name: str | None = None
    dose: str | None = None
    med_type: str | None = None
    active: bool | None = None
    notes: str | None = None


class CatalogIdeaCreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=140)
    rule_text: str = ""
    why_it_helps: str = ""
    goal: str = "custom"
    effort: str = "low"
    target_days: int = 7


class ExperimentCreateRequest(BaseModel):
    catalog_key: str = ""
    title: str = ""
    rule_text: str = ""
    why_it_helps: str = ""
    goal: str = "custom"
    effort: str = ""
    lift: str = ""
    status: str = "active"
    start_date: str = ""
    target_days: int = 7


class ExperimentPatchRequest(BaseModel):
    title: str | None = None
    rule_text: str | None = None
    why_it_helps: str | None = None
    goal: str | None = None
    effort: str | None = None
    lift: str | None = None
    status: str | None = None
    start_date: str | None = None
    target_days: int | None = None
    verdict_helped: str | None = None
    verdict_effort: str | None = None
    verdict_note: str | None = None
    rotate_days: int | None = None
    rotate_after_date: str | None = None


class ExperimentCheckinRequest(BaseModel):
    local_date: str = ""
    status: str = "done"
    note: str = ""


class OfflineSyncItem(BaseModel):
    kind: str
    client_id: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)


class OfflineSyncRequest(BaseModel):
    items: list[OfflineSyncItem] = Field(default_factory=list)


class AdvisorThreadCreateRequest(BaseModel):
    title: str = "Advisor"


class AdvisorChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=3000)
    today: str = ""
    model: str = "auto"


def _sse_event(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _validate_date(raw: str | None, fallback: str | None = None) -> str:
    val = (raw or "").strip()[:10]
    if val and DATE_RE.match(val):
        try:
            date.fromisoformat(val)
            return val
        except ValueError:
            pass
    return fallback or date.today().isoformat()


def _touch_activity(settings: Settings) -> None:
    try:
        settings.activity_touch_path.parent.mkdir(parents=True, exist_ok=True)
        settings.activity_touch_path.touch()
    except OSError:
        pass


def _check_origin(request: Request, settings: Settings) -> None:
    origin = request.headers.get("origin")
    if not origin:
        return
    req_host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").lower()
    origin_parsed = urlparse(origin)
    origin_host = origin_parsed.netloc.lower()
    cfg_host = urlparse(settings.app_origin).netloc.lower()
    if origin_host and origin_host not in {req_host, cfg_host}:
        raise HTTPException(status_code=403, detail="Cross-origin request rejected.")


def _check_usage_limits(db: FocusDB, cfg: Settings, user: dict[str, Any], auth_mode: str) -> None:
    if auth_mode != "api_key":
        return
    limits = cfg.effective_limits()
    member_limit = int(limits.get("member_monthly_token_limit") or 0)
    app_limit = int(limits.get("app_monthly_token_limit") or 0)
    if member_limit > 0 and db.monthly_token_usage(user["id"]) >= member_limit:
        raise HTTPException(status_code=429, detail="Monthly Advisor token budget reached for your account.")
    if app_limit > 0 and db.monthly_token_usage(None) >= app_limit:
        raise HTTPException(status_code=429, detail="Monthly Advisor token budget reached for this app.")


def _export_user_workspace(
    db: FocusDB,
    cfg: Settings,
    user_id: str,
    today_str: str,
    window_days: int = 30,
    tz_name: str = "UTC",
) -> tuple[Path, dict[str, Any]]:
    ws = cfg.user_workspace_dir(user_id)
    since = (date.fromisoformat(today_str) - timedelta(days=max(60, window_days))).isoformat()
    daily_logs = db.list_daily_logs(user_id, since_date=since, limit=120)
    pulses = db.list_pulses(user_id, since_date=since, limit=1000)
    experiments = db.list_experiments(user_id)
    checkins = db.list_experiment_checkins(user_id, since_date=since)
    profile = db.get_profile(user_id)
    facet_config = db.get_facet_config(user_id)
    user_tags = db.list_user_tags(user_id)
    medications = db.list_medications(user_id)
    custom_ideas = db.list_custom_ideas(user_id)
    analytics = build_analytics_bundle(
        daily_logs=daily_logs,
        pulses=pulses,
        experiments=experiments,
        checkins=checkins,
        today_str=today_str,
        window_days=window_days,
        user_tags=user_tags,
        medications=medications,
        facet_config=facet_config,
        tz_name=tz_name,
    )
    dismissed_slugs = db.list_dismissed_tag_suggestions(user_id)
    tag_suggestions = suggest_tags_from_history(
        pulses=pulses,
        existing_tag_slugs={t["slug"] for t in user_tags} | dismissed_slugs,
    )
    snapshot = {
        "exported_today": today_str,
        "effective_timezone": tz_name,
        "profile": {
            "timezone": profile["timezone"] or tz_name,
            "pinned_timezone": profile["timezone"],
            "med_name": profile["med_name"],
            "med_typical_dose": profile["med_typical_dose"],
            "notes": profile["notes"],
        },
        "facet_config": facet_config,
        "medications": medications,
        "user_tags": user_tags,
        "tag_suggestions": tag_suggestions,
        "custom_ideas": custom_ideas,
        "analytics": analytics,
        "entries": pulses[:200],
        "experiment_checkins": checkins[:200],
        "legacy_daily_logs": daily_logs[:60],
        "available_catalog_keys": [item["key"] for item in EXPERIMENT_CATALOG] + [i["key"] for i in custom_ideas],
    }
    (ws / "focus_snapshot.json").write_text(json.dumps(snapshot, indent=2), encoding="utf-8")
    return ws, analytics


def create_focus_app(
    settings: Settings | None = None,
    *,
    coach_runner: DockerCoachRunner | None = None,
) -> FastAPI:
    cfg = settings or load_settings()
    db = FocusDB(cfg.db_path)
    signer = TokenSigner(cfg.app_secret_key)
    coach = coach_runner or DockerCoachRunner(cfg)

    app = FastAPI(title="Focus Lab", docs_url=None, redoc_url=None)
    static_dir = Path(__file__).resolve().parent / "static"
    app.mount("/static", StaticFiles(directory=static_dir), name="static")

    def _public_config() -> dict[str, Any]:
        return {
            "google_oauth_client_id": cfg.google_oauth_client_id,
            "wake_origin": cfg.wake_origin,
            "dev_bypass_enabled": bool(cfg.dev_bypass_email and not cfg.secure_cookies),
            "sentry_frontend_dsn": cfg.sentry_frontend_dsn,
            "sentry_environment": cfg.sentry_environment,
            "sentry_release": cfg.sentry_release,
            "advisor_enabled": bool(cfg.gemini_api_key or cfg.admin_auth_mode == "antigravity"),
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

    def _resolve_session_user(request: Request) -> dict[str, Any] | None:
        token = request.cookies.get(SESSION_COOKIE)
        if not token:
            return None
        payload = signer.verify_session(token)
        if not payload:
            return None
        user = db.get_user(str(payload["uid"]))
        if not user:
            return None
        live_role = cfg.role_for_email(user["email"])
        if not live_role:
            return None
        if live_role != user["role"]:
            user = db.upsert_user(
                email=user["email"],
                name=user["name"],
                picture=user["picture"],
                role=live_role,
            )
        return user

    def _current_user(request: Request) -> dict[str, Any]:
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            _check_origin(request, cfg)
        user = _resolve_session_user(request)
        if not user:
            raise HTTPException(status_code=401, detail="Sign in required.")
        _touch_activity(cfg)
        return user

    # ── Health & App Shell ───────────────────────────────────────────────────

    @app.get("/healthz")
    def healthz() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(
            static_dir / "index.html",
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/manifest.json")
    def manifest() -> FileResponse:
        return FileResponse(
            static_dir / "manifest.json",
            media_type="application/manifest+json",
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/sw.js")
    def service_worker() -> FileResponse:
        return FileResponse(
            static_dir / "sw.js",
            media_type="application/javascript",
            headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"},
        )

    # ── Auth ─────────────────────────────────────────────────────────────────

    def _suite_for_user(user: dict[str, Any]) -> dict[str, Any]:
        suite = get_suite_apps_for_user(
            email=user["email"],
            allowlist_file=cfg.allowlist_file,
            wake_origin=cfg.wake_origin,
            current_app_key="focus",
        )
        suite["is_admin"] = bool(suite["is_admin"] or user.get("role") == "admin")
        return suite

    @app.get("/api/auth/me")
    def auth_me(request: Request) -> dict[str, Any]:
        user = _resolve_session_user(request)
        if user:
            _touch_activity(cfg)
            return {
                "authenticated": True,
                "user": {
                    "id": user["id"],
                    "email": user["email"],
                    "name": user["name"],
                    "picture": user["picture"],
                    "role": user["role"],
                },
                "config": _public_config(),
                "suite": _suite_for_user(user),
            }
        return {"authenticated": False, "user": None, "config": _public_config()}

    @app.post("/api/auth/google")
    def auth_google(req: GoogleAuthRequest) -> JSONResponse:
        try:
            info = verify_google_credential(req.credential, cfg)
        except AuthError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        user = db.upsert_user(
            email=info["email"],
            name=info["name"],
            picture=info["picture"],
            role=info["role"],
        )
        _touch_activity(cfg)
        resp = JSONResponse(
            {
                "ok": True,
                "user": {
                    "id": user["id"],
                    "email": user["email"],
                    "name": user["name"],
                    "picture": user["picture"],
                    "role": user["role"],
                },
                "suite": _suite_for_user(user),
            }
        )
        _set_session_cookie(resp, user)
        return resp

    @app.post("/api/auth/dev-login")
    def auth_dev_login(request: Request) -> JSONResponse:
        _check_origin(request, cfg)
        if cfg.secure_cookies or not cfg.dev_bypass_email:
            raise HTTPException(status_code=404, detail="Dev bypass is disabled.")
        role = cfg.role_for_email(cfg.dev_bypass_email) or "admin"
        user = db.upsert_user(
            email=cfg.dev_bypass_email,
            name="Local Dev",
            picture="",
            role=role,
        )
        resp = JSONResponse(
            {
                "ok": True,
                "user": {
                    "id": user["id"],
                    "email": user["email"],
                    "name": user["name"],
                    "picture": user["picture"],
                    "role": user["role"],
                },
                "suite": _suite_for_user(user),
            }
        )
        _set_session_cookie(resp, user)
        return resp

    @app.post("/api/auth/logout")
    def auth_logout(request: Request) -> JSONResponse:
        _check_origin(request, cfg)
        resp = JSONResponse({"ok": True})
        resp.delete_cookie(SESSION_COOKIE, path="/")
        return resp

    # ── Profile ──────────────────────────────────────────────────────────────

    def _user_tz(request: Request, uid: str, profile: dict[str, Any] | None = None) -> str:
        prof = profile if profile is not None else db.get_profile(uid)
        return resolve_request_tz(request, pinned_tz=prof.get("timezone"))

    @app.get("/api/profile")
    def get_profile(request: Request, user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        prof = db.get_profile(user["id"])
        return {"profile": {**prof, "effective_timezone": _user_tz(request, user["id"], prof)}}

    @app.patch("/api/profile")
    def patch_profile(
        request: Request,
        req: ProfilePatchRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        updates = req.model_dump(exclude_none=True)
        if "timezone" in updates:
            raw_tz = str(updates["timezone"]).strip()
            if raw_tz == "" or raw_tz.lower() == "auto":
                updates["timezone"] = ""
            else:
                valid_tz = validate_tz(raw_tz)
                if not valid_tz:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Invalid IANA timezone: {raw_tz!r} (leave blank for Auto).",
                    )
                updates["timezone"] = valid_tz
        prof = db.update_profile(user["id"], updates)
        return {"profile": {**prof, "effective_timezone": _user_tz(request, user["id"], prof)}}

    @app.get("/api/facets")
    def get_facets(user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        return {"facet_config": db.get_facet_config(user["id"])}

    @app.patch("/api/facets")
    def patch_facets(
        req: FacetsPatchRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        raw = req.model_dump(exclude_unset=True)
        updates: dict[str, Any] = {}
        if "facets" in raw:
            updates["facets"] = raw["facets"]
        if "show_meds" in raw:
            updates["show_meds"] = raw["show_meds"]
        updated = db.update_facet_config(
            user["id"],
            updates,
            continuity=req.continuity,
            value_maps=req.value_maps,
        )
        return {"facet_config": updated}

    @app.post("/api/facets/reset")
    def reset_facets(user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        return {"facet_config": db.reset_facet_config(user["id"])}

    # ── Dashboard & Daily Check-In ───────────────────────────────────────────

    @app.get("/api/dashboard")
    def get_dashboard(
        request: Request,
        today: str = Query(default=""),
        window_days: int = Query(default=30, ge=7, le=90),
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        profile = db.get_profile(uid)
        tz = _user_tz(request, uid, profile)
        today_str = _validate_date(today, fallback=today_iso_in_tz(tz))
        since = (date.fromisoformat(today_str) - timedelta(days=max(60, window_days))).isoformat()

        daily_logs = db.list_daily_logs(uid, since_date=since, limit=120)
        pulses = db.list_pulses(uid, since_date=since, limit=1000)
        experiments = db.list_experiments(uid)
        checkins = db.list_experiment_checkins(uid, since_date=since)

        today_log = db.get_daily_log(uid, today_str)
        today_pulses = db.list_pulses(uid, local_date=today_str, limit=50)
        all_user_tags = db.list_user_tags(uid, include_inactive=True)
        active_tags = [t for t in all_user_tags if int(t.get("active") or 0) == 1]
        has_hidden_defaults = any(
            t.get("source") == "default" and int(t.get("active") or 0) == 0 for t in all_user_tags
        )
        medications = db.list_medications(uid)
        facet_config = db.get_facet_config(uid)
        dismissed_slugs = db.list_dismissed_tag_suggestions(uid)
        tag_suggestions = suggest_tags_from_history(
            pulses=pulses,
            existing_tag_slugs={t["slug"] for t in active_tags} | dismissed_slugs,
        )
        recent_activities = db.list_recent_activities(uid, limit=24)
        analytics = build_analytics_bundle(
            daily_logs=daily_logs,
            pulses=pulses,
            experiments=experiments,
            checkins=checkins,
            today_str=today_str,
            window_days=window_days,
            user_tags=active_tags,
            medications=medications,
            facet_config=facet_config,
            tz_name=tz,
        )

        f_cfg = facet_config["facets"]
        return {
            "today": today_str,
            "effective_timezone": tz,
            "today_log": today_log,
            "today_pulses": today_pulses,
            "recent_daily_logs": daily_logs[:14],
            "recent_activities": recent_activities,
            "user_tags": active_tags,
            "tag_suggestions": tag_suggestions,
            "has_hidden_defaults": has_hidden_defaults,
            "medications": medications,
            "facet_config": facet_config,
            "analytics": analytics,
            "profile": {**profile, "effective_timezone": tz},
            "meta": {
                "goals": GOALS,
                "efforts": EFFORTS,
                "focus_labels": {int(k): v for k, v in f_cfg["focus"]["options"].items()} if f_cfg.get("focus") else FOCUS_LABELS,
                "mood_labels": {int(k): v for k, v in f_cfg["mood"]["options"].items()} if f_cfg.get("mood") else MOOD_LABELS,
                "energy_labels": {int(k): v for k, v in f_cfg["energy"]["options"].items()} if f_cfg.get("energy") else ENERGY_LABELS,
                "context_tags": CONTEXT_TAG_LABELS,
                "med_feel_tags": MED_FEEL_LABELS,
            },
        }

    @app.put("/api/daily/{local_date}")
    def put_daily_log(
        request: Request,
        local_date: str,
        req: DailyLogRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        tz = _user_tz(request, user["id"])
        day = _validate_date(local_date, fallback=today_iso_in_tz(tz))
        saved = db.upsert_daily_log(user["id"], day, req.model_dump())
        return {"daily_log": saved}

    # ── Anytime Moment Pulses ────────────────────────────────────────────────

    @app.get("/api/pulses")
    def list_pulses(
        request: Request,
        local_date: str = Query(default=""),
        days: int = Query(default=14, ge=1, le=90),
        today: str = Query(default=""),
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        tz = _user_tz(request, uid)
        today_fb = today_iso_in_tz(tz)
        if local_date:
            items = db.list_pulses(uid, local_date=_validate_date(local_date, fallback=today_fb))
        else:
            ref_today = date.fromisoformat(_validate_date(today, fallback=today_fb))
            since = (ref_today - timedelta(days=days - 1)).isoformat()
            items = db.list_pulses(uid, since_date=since, limit=1000)
        return {"pulses": items}

    @app.post("/api/pulses")
    def create_pulse(
        request: Request,
        req: PulseCreateRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        tz = _user_tz(request, user["id"])
        data = req.model_dump()
        data["local_date"] = _validate_date(req.local_date, fallback=today_iso_in_tz(tz))
        data["tz"] = validate_tz(req.tz) or tz
        # Server assigns authoritative timestamp unless supplied by an offline queued capture
        if not str(data.get("occurred_at") or "").strip():
            data.pop("occurred_at", None)
        has_valid_med_events = any(
            str(ev.get("event") or "").strip().lower() in (VALID_MED_EVENTS - {""})
            for ev in (data.get("med_events") or [])
            if isinstance(ev, dict)
        )
        has_valid_med_event = str(data.get("med_event") or "").strip().lower() in (VALID_MED_EVENTS - {""})
        if (
            data["focus"] is None
            and data["mood"] is None
            and data["energy"] is None
            and not has_valid_med_event
            and not has_valid_med_events
            and not data["tags"]
            and not str(data["activity"]).strip()
            and not str(data["note"]).strip()
        ):
            raise HTTPException(status_code=400, detail="Select at least one facet, tag, activity, or note.")
        saved = db.create_pulse(user["id"], data)
        return {"pulse": saved}

    @app.patch("/api/pulses/{pulse_id}")
    def patch_pulse(
        pulse_id: str,
        req: PulsePatchRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        updates = req.model_dump(exclude_unset=True)
        if "local_date" in updates and updates["local_date"] is not None:
            updates["local_date"] = _validate_date(str(updates["local_date"]))
        try:
            updated = db.update_pulse(user["id"], pulse_id, updates)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not updated:
            raise HTTPException(status_code=404, detail="Moment not found.")
        return {"pulse": updated}

    @app.delete("/api/pulses/{pulse_id}")
    def delete_pulse(
        pulse_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, bool]:
        if not db.delete_pulse(user["id"], pulse_id):
            raise HTTPException(status_code=404, detail="Moment not found.")
        return {"ok": True}

    # ── Custom Context Tags & Suggestions ────────────────────────────────────

    @app.get("/api/tags")
    def get_tags(user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        uid = user["id"]
        all_tags = db.list_user_tags(uid, include_inactive=True)
        active_tags = [t for t in all_tags if int(t.get("active") or 0) == 1]
        has_hidden = any(t.get("source") == "default" and int(t.get("active") or 0) == 0 for t in all_tags)
        pulses = db.list_pulses(uid, limit=250)
        dismissed_slugs = db.list_dismissed_tag_suggestions(uid)
        suggestions = suggest_tags_from_history(
            pulses=pulses,
            existing_tag_slugs={t["slug"] for t in active_tags} | dismissed_slugs,
        )
        return {
            "tags": active_tags,
            "suggestions": suggestions,
            "dismissed_suggestions": sorted(dismissed_slugs),
            "has_hidden_defaults": has_hidden,
        }

    @app.post("/api/tags")
    def create_tag(
        req: TagCreateRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        try:
            tag = db.add_user_tag(
                user["id"],
                label=req.label,
                slug=req.slug,
                category=req.category,
                source="user",
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"tag": tag}

    @app.patch("/api/tags/{slug}")
    def patch_tag(
        slug: str,
        req: TagPatchRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        try:
            updated = db.rename_user_tag(
                user["id"],
                old_slug=slug,
                new_label=req.label,
                category=req.category,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not updated:
            raise HTTPException(status_code=404, detail="Tag not found.")
        return {"tag": updated}

    @app.delete("/api/tags/{slug}")
    def delete_tag(
        slug: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, bool]:
        if not db.remove_user_tag(user["id"], slug):
            raise HTTPException(status_code=404, detail="Tag not found.")
        return {"ok": True}

    @app.post("/api/tags/restore")
    def restore_tags(user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        return {"tags": db.restore_default_tags(user["id"])}

    @app.post("/api/tags/suggestions/{slug}/dismiss")
    def dismiss_tag_suggestion(
        slug: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        try:
            clean = db.dismiss_tag_suggestion(user["id"], slug)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, "slug": clean}

    @app.delete("/api/tags/suggestions/{slug}/dismiss")
    def undismiss_tag_suggestion(
        slug: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, bool]:
        db.undismiss_tag_suggestion(user["id"], slug)
        return {"ok": True}

    # ── Medications ──────────────────────────────────────────────────────────

    @app.get("/api/medications")
    def list_medications(user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        return {"medications": db.list_medications(user["id"])}

    @app.post("/api/medications")
    def create_medication(
        req: MedicationCreateRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        try:
            med = db.create_medication(user["id"], req.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"medication": med}

    @app.patch("/api/medications/{med_id}")
    def patch_medication(
        med_id: str,
        req: MedicationPatchRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        updated = db.update_medication(user["id"], med_id, req.model_dump(exclude_none=True))
        if not updated:
            raise HTTPException(status_code=404, detail="Medication not found.")
        return {"medication": updated}

    @app.delete("/api/medications/{med_id}")
    def delete_medication(
        med_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, bool]:
        if not db.delete_medication(user["id"], med_id):
            raise HTTPException(status_code=404, detail="Medication not found.")
        return {"ok": True}

    # ── Offline Queue Batch Sync ─────────────────────────────────────────────

    @app.post("/api/offline/sync")
    def sync_offline(
        request: Request,
        req: OfflineSyncRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        tz = _user_tz(request, uid)
        today_fb = today_iso_in_tz(tz)
        synced: list[str] = []
        errors: list[dict[str, str]] = []
        for item in req.items[:50]:
            try:
                p = item.payload
                if item.kind == "daily_log":
                    day = _validate_date(str(p.get("local_date") or ""), fallback=today_fb)
                    db.upsert_daily_log(uid, day, p)
                elif item.kind == "pulse":
                    pulse_payload = dict(p)
                    pulse_payload["local_date"] = _validate_date(
                        str(p.get("local_date") or ""), fallback=today_fb
                    )
                    pulse_payload["tz"] = validate_tz(str(p.get("tz") or "")) or tz
                    if item.client_id and not pulse_payload.get("client_id"):
                        pulse_payload["client_id"] = item.client_id
                    db.create_pulse(uid, pulse_payload)
                elif item.kind == "experiment_checkin":
                    eid = str(p.get("experiment_id") or "")
                    day = _validate_date(str(p.get("local_date") or ""), fallback=today_fb)
                    status = str(p.get("status") or "done")
                    if status == "clear":
                        db.delete_experiment_checkin(uid, eid, day)
                    else:
                        db.upsert_experiment_checkin(uid, eid, day, status, str(p.get("note") or ""))
                synced.append(item.client_id)
            except Exception as exc:
                errors.append({"client_id": item.client_id, "error": str(exc)})
        return {"synced": synced, "errors": errors}

    # ── Experiment Catalog Dealer & CRUD ─────────────────────────────────────

    @app.get("/api/catalog/deal")
    def get_catalog_deal(
        request: Request,
        goal: str = Query(default="all"),
        effort: str = Query(default=""),
        lift: str = Query(default=""),
        exclude: str = Query(default=""),
        count: int = Query(default=3, ge=1, le=6),
        today: str = Query(default=""),
        window_days: int = Query(default=30, ge=7, le=90),
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        tz = _user_tz(request, uid)
        experiments = db.list_experiments(uid)
        existing = {
            str(e["catalog_key"])
            for e in experiments
            if e.get("catalog_key")
        }
        custom_ideas = db.list_custom_ideas(uid)
        today_str = _validate_date(today, fallback=today_iso_in_tz(tz))
        since = (date.fromisoformat(today_str) - timedelta(days=max(60, window_days))).isoformat()
        analytics = build_analytics_bundle(
            daily_logs=db.list_daily_logs(uid, since_date=since, limit=120),
            pulses=db.list_pulses(uid, since_date=since, limit=1000),
            experiments=experiments,
            checkins=db.list_experiment_checkins(uid, since_date=since),
            today_str=today_str,
            window_days=window_days,
            user_tags=db.list_user_tags(uid),
            medications=db.list_medications(uid),
            facet_config=db.get_facet_config(uid),
            tz_name=tz,
        )
        excluded = {k.strip() for k in exclude.split(",") if k.strip()}
        chosen_effort = (effort or lift or "low_medium").strip().lower()
        result = deal_experiments(
            existing_catalog_keys=existing,
            goal=goal.strip().lower(),
            effort=chosen_effort,
            exclude_keys=excluded,
            count=count,
            custom_ideas=custom_ideas,
            analytics=analytics,
        )
        return {**result, "goals": GOALS, "efforts": EFFORTS}

    @app.get("/api/catalog/all")
    def get_catalog_all(user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        uid = user["id"]
        existing = {
            str(e["catalog_key"]): e["status"]
            for e in db.list_experiments(uid)
            if e.get("catalog_key")
        }
        custom_ideas = db.list_custom_ideas(uid)
        items = [
            {
                **idea,
                "effort": normalize_effort(idea.get("effort")),
                "is_custom": True,
                "user_status": existing.get(idea["key"], ""),
            }
            for idea in custom_ideas
        ] + [
            {**item, "is_custom": False, "source": "builtin", "user_status": existing.get(item["key"], "")}
            for item in EXPERIMENT_CATALOG
        ]
        return {"items": items, "goals": GOALS, "efforts": EFFORTS}

    @app.post("/api/catalog/ideas")
    def create_catalog_idea(
        req: CatalogIdeaCreateRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        try:
            idea = db.create_custom_idea(user["id"], {**req.model_dump(), "source": "user"})
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"idea": idea}

    @app.delete("/api/catalog/ideas/{idea_id}")
    def delete_catalog_idea(
        idea_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, bool]:
        if not db.delete_custom_idea(user["id"], idea_id):
            raise HTTPException(status_code=404, detail="Idea not found.")
        return {"ok": True}

    @app.get("/api/experiments")
    def list_experiments(user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        return {"experiments": db.list_experiments(user["id"])}

    @app.post("/api/experiments")
    def create_experiment(
        request: Request,
        req: ExperimentCreateRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        tz = _user_tz(request, uid)
        data = req.model_dump()
        tpl: dict[str, Any] | None = None
        if req.catalog_key:
            if req.catalog_key in CATALOG_BY_KEY:
                tpl = CATALOG_BY_KEY[req.catalog_key]
            else:
                tpl = next((i for i in db.list_custom_ideas(uid) if i["key"] == req.catalog_key), None)
        if tpl:
            data["title"] = req.title.strip() or tpl["title"]
            data["rule_text"] = req.rule_text.strip() or tpl["rule_text"]
            data["why_it_helps"] = req.why_it_helps.strip() or tpl.get("why_it_helps", "")
            data["goal"] = tpl["goal"]
            data["effort"] = normalize_effort(tpl.get("effort"))
            data["target_days"] = req.target_days or tpl.get("target_days", 7)
        else:
            data["effort"] = normalize_effort(req.effort or req.lift or "low")
        if not str(data.get("title") or "").strip():
            raise HTTPException(status_code=400, detail="Experiment title is required.")
        data["start_date"] = _validate_date(req.start_date, fallback=today_iso_in_tz(tz))
        created = db.create_experiment(uid, data)
        return {"experiment": created}

    @app.patch("/api/experiments/{experiment_id}")
    def patch_experiment(
        request: Request,
        experiment_id: str,
        req: ExperimentPatchRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        tz = _user_tz(request, user["id"])
        today_dt = today_in_tz(tz)
        updates = req.model_dump(exclude_none=True)
        if "start_date" in updates:
            updates["start_date"] = _validate_date(updates["start_date"], fallback=today_dt.isoformat())
        updated = db.update_experiment(user["id"], experiment_id, updates, today_date=today_dt)
        if not updated:
            raise HTTPException(status_code=404, detail="Experiment not found.")
        return {"experiment": updated}

    @app.delete("/api/experiments/{experiment_id}")
    def delete_experiment(
        experiment_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, bool]:
        if not db.delete_experiment(user["id"], experiment_id):
            raise HTTPException(status_code=404, detail="Experiment not found.")
        return {"ok": True}

    @app.put("/api/experiments/{experiment_id}/checkin")
    def put_experiment_checkin(
        request: Request,
        experiment_id: str,
        req: ExperimentCheckinRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        tz = _user_tz(request, user["id"])
        day = _validate_date(req.local_date, fallback=today_iso_in_tz(tz))
        saved = db.upsert_experiment_checkin(user["id"], experiment_id, day, req.status, req.note)
        if not saved:
            raise HTTPException(status_code=404, detail="Experiment not found.")
        return {"checkin": saved}

    @app.delete("/api/experiments/{experiment_id}/checkin/{local_date}")
    def delete_experiment_checkin(
        request: Request,
        experiment_id: str,
        local_date: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, bool]:
        tz = _user_tz(request, user["id"])
        db.delete_experiment_checkin(
            user["id"], experiment_id, _validate_date(local_date, fallback=today_iso_in_tz(tz))
        )
        return {"ok": True}

    # ── Prescriber / Doctor Visit Summary ────────────────────────────────────

    @app.get("/api/summary/prescriber")
    def get_prescriber_summary(
        request: Request,
        today: str = Query(default=""),
        window_days: int = Query(default=30, ge=7, le=90),
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        profile = db.get_profile(uid)
        tz = _user_tz(request, uid, profile)
        today_str = _validate_date(today, fallback=today_iso_in_tz(tz))
        since = (date.fromisoformat(today_str) - timedelta(days=max(60, window_days))).isoformat()
        daily_logs = db.list_daily_logs(uid, since_date=since, limit=120)
        pulses = db.list_pulses(uid, since_date=since, limit=1000)
        experiments = db.list_experiments(uid)
        checkins = db.list_experiment_checkins(uid, since_date=since)
        facet_config = db.get_facet_config(uid)
        user_tags = db.list_user_tags(uid)
        medications = db.list_medications(uid)
        analytics = build_analytics_bundle(
            daily_logs=daily_logs,
            pulses=pulses,
            experiments=experiments,
            checkins=checkins,
            today_str=today_str,
            window_days=window_days,
            user_tags=user_tags,
            medications=medications,
            facet_config=facet_config,
            tz_name=tz,
        )
        markdown = build_prescriber_summary_markdown(
            profile=profile,
            analytics=analytics,
            daily_logs=daily_logs,
            pulses=pulses,
            medications=medications,
            facet_config=facet_config,
        )
        return {
            "today": today_str,
            "window_days": window_days,
            "markdown": markdown,
            "mood_watch": analytics["mood_watch"],
        }

    # ── Data Portability Export (§5.10) ──────────────────────────────────────

    @app.get("/api/export")
    def export_user_data(
        request: Request,
        format: str = Query(default="json"),
        user: dict[str, Any] = Depends(_current_user),
    ) -> Response:
        uid = user["id"]
        fmt = (format or "json").strip().lower()
        if fmt not in {"json", "csv"}:
            raise HTTPException(status_code=400, detail="Unsupported export format. Use 'json' or 'csv'.")

        tz = _user_tz(request, uid)
        today_local = today_iso_in_tz(tz)
        pulses = db.list_pulses(uid, limit=10000)

        if fmt == "csv":
            buf = io.StringIO()
            writer = csv.writer(buf)
            writer.writerow(
                [
                    "id",
                    "local_date",
                    "occurred_at",
                    "time_label",
                    "tz",
                    "focus",
                    "mood",
                    "energy",
                    "med_event",
                    "med_name",
                    "med_events",
                    "tags",
                    "activity",
                    "note",
                ]
            )
            for p in pulses:
                med_events_csv = "; ".join(
                    f"{e['med_name']}:{e['event']}" if e.get("med_name") else str(e.get("event") or "")
                    for e in (p.get("med_events") or [])
                    if isinstance(e, dict) and e.get("event")
                )
                writer.writerow(
                    [
                        p.get("id", ""),
                        p.get("local_date", ""),
                        p.get("occurred_at", ""),
                        p.get("time_label", ""),
                        p.get("tz", ""),
                        "" if p.get("focus") is None else p["focus"],
                        "" if p.get("mood") is None else p["mood"],
                        "" if p.get("energy") is None else p["energy"],
                        p.get("med_event", ""),
                        p.get("med_name", ""),
                        med_events_csv,
                        ",".join(p.get("tags") or []),
                        p.get("activity", ""),
                        p.get("note", ""),
                    ]
                )
            return Response(
                content=buf.getvalue().encode("utf-8"),
                media_type="text/csv; charset=utf-8",
                headers={
                    "Content-Disposition": f'attachment; filename="focus-export-{today_local}.csv"',
                    "Cache-Control": "no-store",
                    "X-Content-Type-Options": "nosniff",
                },
            )

        profile = db.get_profile(uid)
        payload = {
            "schema_version": 1,
            "app": "focus",
            "exported_at": utc_now_iso(),
            "user": {"id": uid, "email": user["email"]},
            "data": {
                "profile": {
                    "timezone": profile.get("timezone", ""),
                    "effective_timezone": tz,
                    "med_name": profile.get("med_name", ""),
                    "med_typical_dose": profile.get("med_typical_dose", ""),
                    "notes": profile.get("notes", ""),
                },
                "facet_config": db.get_facet_config(uid),
                "medications": db.list_medications(uid),
                "tags": db.list_user_tags(uid, include_inactive=True),
                "dismissed_tag_suggestions": sorted(db.list_dismissed_tag_suggestions(uid)),
                "pulses": pulses,
                "daily_logs": db.list_daily_logs(uid, limit=10000),
                "experiments": db.list_experiments(uid),
                "experiment_checkins": db.list_experiment_checkins(uid),
                "custom_ideas": db.list_custom_ideas(uid, include_archived=True),
            },
        }
        return Response(
            content=json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8"),
            media_type="application/json; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="focus-export-{today_local}.json"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    # ── Optional AI Advisor ──────────────────────────────────────────────────

    @app.get("/api/advisor/threads")
    def list_advisor_threads(user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        return {"threads": db.list_threads(user["id"])}

    @app.post("/api/advisor/threads")
    def create_advisor_thread(
        req: AdvisorThreadCreateRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        return {"thread": db.create_thread(user["id"], req.title)}

    @app.get("/api/advisor/threads/{thread_id}")
    def get_advisor_thread(
        thread_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        th = db.get_thread(uid, thread_id)
        if not th:
            raise HTTPException(status_code=404, detail="Thread not found.")
        return {
            "thread": th,
            "messages": db.list_messages(uid, thread_id),
            "proposals": db.list_proposals(uid, thread_id),
        }

    @app.delete("/api/advisor/threads/{thread_id}")
    def delete_advisor_thread(
        thread_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, bool]:
        if not db.delete_thread(user["id"], thread_id):
            raise HTTPException(status_code=404, detail="Thread not found.")
        return {"ok": True}

    @app.post("/api/advisor/cancel")
    async def cancel_advisor(user: dict[str, Any] = Depends(_current_user)) -> dict[str, bool]:
        cancelled = await coach.cancel(user["id"])
        return {"ok": True, "cancelled": cancelled}

    @app.post("/api/advisor/threads/{thread_id}/chat")
    async def chat_advisor(
        request: Request,
        thread_id: str,
        req: AdvisorChatRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> StreamingResponse:
        uid = user["id"]
        th = db.get_thread(uid, thread_id)
        if not th:
            raise HTTPException(status_code=404, detail="Thread not found.")
        auth_mode = coach.auth_mode_for_role(user["role"])
        _check_usage_limits(db, cfg, user, auth_mode)

        profile = db.get_profile(uid)
        tz = _user_tz(request, uid, profile)
        today_str = _validate_date(req.today, fallback=today_iso_in_tz(tz))
        prior_msgs = db.list_messages(uid, thread_id)
        is_followup = bool(th.get("conversation_id") and prior_msgs)
        if not prior_msgs:
            short_title = req.message.strip().splitlines()[0][:64]
            db.update_thread(uid, thread_id, title=short_title or "Advisor")

        db.add_message(uid, thread_id, role="user", content=req.message.strip())
        ws, analytics = _export_user_workspace(db, cfg, uid, today_str, tz_name=tz)
        facet_config = db.get_facet_config(uid)
        user_tags = db.list_user_tags(uid)
        medications = db.list_medications(uid)
        prompt = build_advisor_prompt(
            user_message=req.message.strip(),
            profile=profile,
            analytics=analytics,
            user_tags=user_tags,
            medications=medications,
            facet_config=facet_config,
            is_followup=is_followup,
        )
        model = cfg.resolve_auto_model(user["role"], "chat") if req.model in {"", "auto"} else req.model
        effort = cfg.admin_default_effort if user["role"] == "admin" else cfg.member_default_effort
        turn_id = new_id("trn")

        async def _stream():
            sanitizer = StreamingProposalSanitizer("focus-proposal")
            async for ev in coach.run_turn(
                scope_key=uid,
                turn_id=turn_id,
                user_id=uid,
                user_role=user["role"],
                workspace_dir=ws,
                prompt=prompt,
                conversation_id=str(th.get("conversation_id") or ""),
                model=model,
                effort=effort,
            ):
                if ev["type"] == "delta":
                    safe_content, prop_ev = sanitizer.feed_snapshot(ev.get("content") or "")
                    yield _sse_event({"type": "delta", "content": safe_content})
                    if prop_ev:
                        yield _sse_event({"type": "proposal_building", **prop_ev})
                elif ev["type"] == "cancelled":
                    safe_partial, _ = sanitizer.feed_snapshot(ev.get("content") or "")
                    yield _sse_event(
                        {
                            "type": "cancelled",
                            "content": safe_partial.strip(),
                            "duration_seconds": ev.get("duration_seconds", 0),
                        }
                    )
                elif ev["type"] == "done":
                    clean_md, raw_proposals = extract_proposals_from_response(ev.get("content") or "")
                    msg = db.add_message(
                        uid,
                        thread_id,
                        role="assistant",
                        content=clean_md,
                        steps=ev.get("steps") or [],
                        model=str(ev.get("model") or model),
                    )
                    db.update_thread(uid, thread_id, conversation_id=str(ev.get("conversation_id") or ""))
                    saved_props = (
                        db.create_proposals(uid, thread_id, msg["id"], raw_proposals) if raw_proposals else []
                    )
                    db.record_usage(
                        uid,
                        workflow="advisor_chat",
                        model=str(ev.get("model") or model),
                        auth_mode=str(ev.get("auth_mode") or auth_mode),
                        usage=ev.get("usage"),
                    )
                    yield _sse_event(
                        {
                            "type": "done",
                            "message": msg,
                            "proposals": saved_props,
                            "duration_seconds": ev.get("duration_seconds", 0),
                        }
                    )
                else:
                    yield _sse_event(ev)

        return StreamingResponse(_stream(), media_type="text/event-stream")

    @app.post("/api/advisor/proposals/{proposal_id}/apply")
    def apply_proposal(
        request: Request,
        proposal_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        prop = db.get_proposal(uid, proposal_id)
        if not prop:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        if prop["status"] == "applied":
            return {"ok": True, "proposal": prop, "result": prop.get("applied_result", {})}

        tz = _user_tz(request, uid)
        today_fb = today_iso_in_tz(tz)
        action = prop["action_type"]
        payload = prop.get("payload") or {}
        result: dict[str, Any] = {}

        if action == "start_experiment":
            ckey = str(payload.get("catalog_key") or "").strip()
            tpl = CATALOG_BY_KEY.get(ckey) or next(
                (i for i in db.list_custom_ideas(uid) if i["key"] == ckey),
                {},
            )
            exp = db.create_experiment(
                uid,
                {
                    "catalog_key": ckey if tpl else "",
                    "title": str(payload.get("title") or tpl.get("title") or prop["title"]),
                    "rule_text": str(payload.get("rule_text") or tpl.get("rule_text") or prop["summary"]),
                    "why_it_helps": str(payload.get("why_it_helps") or tpl.get("why_it_helps") or ""),
                    "goal": str(payload.get("goal") or tpl.get("goal") or "custom"),
                    "effort": normalize_effort(payload.get("effort") or payload.get("lift") or tpl.get("effort") or "low"),
                    "start_date": _validate_date(str(payload.get("start_date") or ""), fallback=today_fb),
                    "target_days": int(payload.get("target_days") or 7),
                },
            )
            result = {"experiment": exp}
        elif action == "add_context_tag":
            raw_list = payload.get("tags") if isinstance(payload.get("tags"), list) else [payload]
            added_tags: list[dict[str, Any]] = []
            for item in raw_list:
                if isinstance(item, str):
                    lbl, slg, cat = item, "", "context"
                elif isinstance(item, dict):
                    lbl = str(item.get("label") or item.get("tag") or item.get("slug") or prop["title"])
                    slg = str(item.get("slug") or "")
                    cat = str(item.get("category") or "context")
                else:
                    continue
                if lbl.strip():
                    added_tags.append(
                        db.add_user_tag(uid, label=lbl, slug=slg, category=cat, source="advisor")
                    )
            if not added_tags:
                raise HTTPException(status_code=400, detail="No valid tag found in proposal.")
            result = {"tags": added_tags}
        elif action == "manage_tags":
            added: list[dict[str, Any]] = []
            renamed: list[dict[str, Any]] = []
            removed: list[str] = []

            for item in payload.get("add") or payload.get("tags") or []:
                if isinstance(item, str):
                    lbl, slg, cat = item, "", "context"
                elif isinstance(item, dict):
                    lbl = str(item.get("label") or item.get("tag") or item.get("slug") or "")
                    slg = str(item.get("slug") or "")
                    cat = str(item.get("category") or "context")
                else:
                    continue
                if lbl.strip():
                    added.append(db.add_user_tag(uid, label=lbl, slug=slg, category=cat, source="advisor"))

            for item in payload.get("rename") or []:
                if not isinstance(item, dict):
                    continue
                old_s = str(item.get("from_slug") or item.get("from") or item.get("old_slug") or "").strip()
                new_l = str(item.get("to_label") or item.get("to") or item.get("label") or "").strip()
                cat = item.get("category")
                if old_s and new_l:
                    try:
                        upd = db.rename_user_tag(uid, old_s, new_l, category=cat)
                        if upd:
                            renamed.append(upd)
                    except ValueError:
                        pass

            for item in payload.get("remove") or []:
                slg = item if isinstance(item, str) else (str(item.get("slug") or item.get("label") or "") if isinstance(item, dict) else "")
                if slg.strip() and db.remove_user_tag(uid, slg):
                    removed.append(slg.strip())

            if not (added or renamed or removed):
                raise HTTPException(status_code=400, detail="No valid tag changes found in proposal.")
            result = {"added": added, "renamed": renamed, "removed": removed}
        elif action == "update_facets":
            updated_cfg = db.update_facet_config(
                uid,
                payload,
                continuity=str(payload.get("continuity") or "mapped"),
                value_maps=payload.get("value_maps") if isinstance(payload.get("value_maps"), dict) else None,
            )
            result = {"facet_config": updated_cfg}
        elif action == "add_catalog_idea":
            idea = db.create_custom_idea(
                uid,
                {
                    "key": str(payload.get("key") or ""),
                    "title": str(payload.get("title") or prop["title"]),
                    "rule_text": str(payload.get("rule_text") or prop["summary"] or prop["title"]),
                    "why_it_helps": str(payload.get("why_it_helps") or ""),
                    "goal": str(payload.get("goal") or "custom"),
                    "effort": normalize_effort(payload.get("effort") or payload.get("lift") or "low"),
                    "target_days": int(payload.get("target_days") or 7),
                    "source": "advisor",
                },
            )
            result = {"idea": idea}
        elif action in {"graduate_experiment", "shelve_experiment", "archive_experiment"}:
            status_map = {
                "graduate_experiment": "playbook",
                "shelve_experiment": "shelved",
                "archive_experiment": "archived",
            }
            eid = str(payload.get("experiment_id") or "")
            updated = db.update_experiment(
                uid,
                eid,
                {
                    "status": status_map[action],
                    "verdict_note": str(payload.get("verdict_note") or prop.get("summary") or ""),
                },
            )
            if not updated:
                raise HTTPException(status_code=404, detail="Target experiment not found.")
            result = {"experiment": updated}
        else:
            raise HTTPException(status_code=400, detail=f"Unsupported proposal action: {action}")

        marked = db.mark_proposal(uid, proposal_id, "applied", result)
        return {"ok": True, "proposal": marked, "result": result}

    @app.post("/api/advisor/proposals/{proposal_id}/dismiss")
    def dismiss_proposal(
        proposal_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        marked = db.mark_proposal(user["id"], proposal_id, "dismissed", {})
        if not marked:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        return {"ok": True, "proposal": marked}

    return app
