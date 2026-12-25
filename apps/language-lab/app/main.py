from __future__ import annotations

import asyncio
import csv
import io
import json
import re
import time
import uuid
from collections.abc import AsyncIterator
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
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.agent_runner import DockerAgyRunner
from app.audio_coach import (
    MIME_TO_EXT,
    AudioCoachError,
    GeminiAudioCoach,
    GeminiTTSClient,
    normalize_audio_mime,
)
from app.auth import (
    SESSION_COOKIE,
    SESSION_MAX_AGE,
    AuthError,
    TokenSigner,
    verify_google_credential,
)
from app.config import Settings, get_suite_apps_for_user, load_settings
from app.db import Database, current_month_prefix
from app.fsrs import parse_iso_utc
from app.prompts import (
    StreamingProposalSanitizer,
    export_tutor_workspace,
    extract_proposals,
)
from app.starter_decks import PRESET_CATALOG, get_placement_items
from app.tz import resolve_request_tz, today_iso_in_tz
from app.youtube import YouTubeCurator, YouTubeError, extract_youtube_id

_SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,120}$")
_MONTH_RE = re.compile(r"^\d{4}-\d{2}$")
_RECORDING_RETENTION_SECONDS = 30 * 24 * 3600


class GoogleLoginPayload(BaseModel):
    credential: str


class CreateProfilePayload(BaseModel):
    preset_key: str = "barcelona_from_mx"
    name: str | None = None
    target_lang: str | None = None
    spoken_dialect: str | None = None
    listening_dialect: str | None = None
    secondary_lang: str | None = None
    cefr_level: str | None = None
    goal_title: str | None = None
    goal_date: str | None = None
    interests: list[str] | None = None
    notes: str | None = None
    daily_new_limit: int | None = None


class UpdateProfilePayload(BaseModel):
    name: str | None = None
    target_lang: str | None = None
    spoken_dialect: str | None = None
    listening_dialect: str | None = None
    secondary_lang: str | None = None
    cefr_level: str | None = None
    goal_title: str | None = None
    goal_date: str | None = None
    interests: list[str] | None = None
    notes: str | None = None
    daily_new_limit: int | None = None


class PreferencesPayload(BaseModel):
    accent_mode: str


class CardCreatePayload(BaseModel):
    deck: str = "General"
    card_type: str = "recall"
    front: str
    back: str
    example: str = ""
    notes: str = ""
    voice_dialect: str = ""
    video_id: str = ""
    clip_start_sec: int = 0
    clip_end_sec: int = 0


class CardUpdatePayload(BaseModel):
    deck: str | None = None
    card_type: str | None = None
    front: str | None = None
    back: str | None = None
    example: str | None = None
    notes: str | None = None
    voice_dialect: str | None = None
    suspended: bool | None = None


class CardImportPayload(BaseModel):
    cards: list[dict[str, Any]]


class ReviewGradePayload(BaseModel):
    card_id: str
    grade: int
    elapsed_ms: int = 0
    speaking_attempt_id: str = ""
    client_review_id: str = ""
    reviewed_at: str = ""


class ReviewSyncPayload(BaseModel):
    reviews: list[ReviewGradePayload]


class TTSPhrasePayload(BaseModel):
    text: str
    voice_dialect: str = "es-MX"
    speed: str = "normal"


class DrillCreatePayload(BaseModel):
    title: str
    category: str = "scenario"
    difficulty: str = "A2"
    prompt: str
    target_phrase: str = ""
    focus_sounds: list[str] = []


class TroubleUpdatePayload(BaseModel):
    resolved: bool


class PlacementEvalPayload(BaseModel):
    responses: list[dict[str, Any]]


class VideoCuratePayload(BaseModel):
    query: str = ""
    topic_tag: str = ""
    duration_bucket: str = "medium"
    max_results: int = 8


class VideoAddPayload(BaseModel):
    url: str
    topic_tag: str = "Custom"


class VideoStatusPayload(BaseModel):
    status: str


class MinePhrasePayload(BaseModel):
    phrase: str
    meaning: str
    note: str = ""
    card_type: str = "speak"
    deck: str = "YouTube Immersion"
    start_sec: int = 0
    end_sec: int = 0


class ThreadCreatePayload(BaseModel):
    title: str = "Language Tutor"


class TutorTurnPayload(BaseModel):
    message: str
    model: str = ""


class ProposalActionPayload(BaseModel):
    message_id: str
    proposal_id: str


def _touch_activity(settings: Settings) -> None:
    try:
        settings.activity_touch_path.parent.mkdir(parents=True, exist_ok=True)
        settings.activity_touch_path.touch()
    except OSError:
        pass


def _prune_old_recordings(rec_dir: Path) -> None:
    cutoff = time.time() - _RECORDING_RETENTION_SECONDS
    try:
        for p in rec_dir.iterdir():
            if p.is_file() and p.stat().st_mtime < cutoff:
                p.unlink(missing_ok=True)
    except OSError:
        pass


def create_language_app(
    settings: Settings | None = None,
    *,
    audio_coach: GeminiAudioCoach | None = None,
    tts_client: GeminiTTSClient | None = None,
    youtube_curator: YouTubeCurator | None = None,
    runner: DockerAgyRunner | None = None,
) -> FastAPI:
    cfg = settings or load_settings()
    db = Database(cfg.db_path)
    signer = TokenSigner(cfg.app_secret_key)
    coach = audio_coach or GeminiAudioCoach(cfg)
    tts = tts_client or GeminiTTSClient(cfg)
    yt = youtube_curator or YouTubeCurator(cfg)
    agy_runner = runner or DockerAgyRunner(cfg)

    app = FastAPI(title="Language Lab", docs_url=None, redoc_url=None)
    static_dir = Path(__file__).resolve().parent / "static"
    app.mount("/static", StaticFiles(directory=static_dir), name="static")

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

    def _require_csrf(request: Request) -> None:
        if request.method in {"GET", "HEAD", "OPTIONS"}:
            return
        origin = (request.headers.get("origin") or "").strip().rstrip("/")
        if origin and origin != cfg.language_origin:
            # Allow localhost aliases during local development
            if not (
                cfg.language_origin.startswith("http://127.0.0.1:")
                and origin.startswith(("http://127.0.0.1:", "http://localhost:"))
            ):
                raise HTTPException(status_code=403, detail="Cross-origin request rejected.")

    def _current_user(request: Request) -> dict[str, Any]:
        _require_csrf(request)
        token = request.cookies.get(SESSION_COOKIE) or ""
        payload = signer.verify_session(token) if token else None
        if not payload:
            raise HTTPException(status_code=401, detail="Not signed in.")
        user = db.get_user(str(payload["uid"]))
        if not user:
            raise HTTPException(status_code=401, detail="Session expired.")
        live_role = cfg.role_for_email(user["email"])
        if not live_role and not (
            not cfg.secure_cookies and cfg.dev_bypass_email and user["email"] == cfg.dev_bypass_email
        ):
            raise HTTPException(status_code=403, detail="Account is no longer on the allowlist.")
        if live_role and live_role != user["role"]:
            user = db.upsert_user(
                email=user["email"], name=user["name"], picture=user["picture"], role=live_role
            )
        _touch_activity(cfg)
        return user

    def _enforce_usage_caps(user: dict[str, Any]) -> None:
        limits = cfg.effective_limits()
        app_tok_lim = int(limits.get("app_monthly_token_limit") or 0)
        app_usd_lim = float(limits.get("app_monthly_usd_limit") or 0.0)
        if app_tok_lim > 0 or app_usd_lim > 0:
            app_usage = db.get_monthly_usage()
            if app_tok_lim > 0 and app_usage["total_tokens"] >= app_tok_lim:
                raise HTTPException(status_code=429, detail="Monthly app token limit reached.")
            if app_usd_lim > 0 and app_usage["estimated_usd"] >= app_usd_lim:
                raise HTTPException(status_code=429, detail="Monthly app spending limit reached.")

        if user["role"] != "admin":
            mem_tok_lim = int(limits.get("member_monthly_token_limit") or 0)
            mem_usd_lim = float(limits.get("member_monthly_usd_limit") or 0.0)
            if mem_tok_lim > 0 or mem_usd_lim > 0:
                u_usage = db.get_monthly_usage(user_id=user["id"])
                if mem_tok_lim > 0 and u_usage["total_tokens"] >= mem_tok_lim:
                    raise HTTPException(status_code=429, detail="Monthly member token limit reached.")
                if mem_usd_lim > 0 and u_usage["estimated_usd"] >= mem_usd_lim:
                    raise HTTPException(status_code=429, detail="Monthly member spending limit reached.")

    # ── Public Shell & Health ──

    @app.get("/healthz")
    def healthz() -> dict[str, Any]:
        return {"ok": True, "app": "language-lab"}

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(static_dir / "index.html", headers={"Cache-Control": "no-cache"})

    @app.get("/manifest.json")
    def manifest() -> FileResponse:
        return FileResponse(static_dir / "manifest.json", media_type="application/manifest+json")

    @app.get("/sw.js")
    def service_worker() -> FileResponse:
        return FileResponse(
            static_dir / "sw.js",
            media_type="application/javascript",
            headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"},
        )

    @app.get("/api/config")
    def public_config() -> dict[str, Any]:
        return {
            "app": "language-lab",
            "google_oauth_client_id": cfg.google_oauth_client_id,
            "dev_bypass_enabled": bool(not cfg.secure_cookies and cfg.dev_bypass_email),
            "sentry_frontend_dsn": cfg.sentry_frontend_dsn,
            "sentry_environment": cfg.sentry_environment,
            "sentry_release": cfg.sentry_release,
        }

    # ── Auth ──

    @app.post("/api/auth/google")
    def auth_google(body: GoogleLoginPayload, response: Response, request: Request) -> dict[str, Any]:
        _require_csrf(request)
        try:
            info = verify_google_credential(body.credential, cfg)
        except AuthError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        user = db.upsert_user(
            email=info["email"], name=info["name"], picture=info["picture"], role=info["role"]
        )
        _set_session_cookie(response, user)
        return {"ok": True, "user": user}

    @app.post("/api/auth/dev")
    def auth_dev(response: Response, request: Request) -> dict[str, Any]:
        _require_csrf(request)
        if cfg.secure_cookies or not cfg.dev_bypass_email:
            raise HTTPException(status_code=403, detail="Local dev bypass is disabled.")
        role = cfg.role_for_email(cfg.dev_bypass_email) or "admin"
        user = db.upsert_user(
            email=cfg.dev_bypass_email,
            name="Local Learner",
            picture="",
            role=role,
        )
        _set_session_cookie(response, user)
        return {"ok": True, "user": user}

    @app.post("/api/auth/logout")
    def auth_logout(response: Response, request: Request) -> dict[str, Any]:
        _require_csrf(request)
        response.delete_cookie(SESSION_COOKIE, path="/")
        return {"ok": True}

    @app.get("/api/auth/me")
    def auth_me(request: Request) -> dict[str, Any]:
        public_cfg = {
            "app": "language-lab",
            "google_oauth_client_id": cfg.google_oauth_client_id,
            "dev_bypass_enabled": bool(not cfg.secure_cookies and cfg.dev_bypass_email),
            "sentry_frontend_dsn": cfg.sentry_frontend_dsn,
            "sentry_environment": cfg.sentry_environment,
            "sentry_release": cfg.sentry_release,
        }
        token = request.cookies.get(SESSION_COOKIE) or ""
        payload = signer.verify_session(token) if token else None
        if not payload:
            return {"authenticated": False, "user": None, "config": public_cfg}
        user = db.get_user(str(payload["uid"]))
        if not user:
            return {"authenticated": False, "user": None, "config": public_cfg}
        live_role = cfg.role_for_email(user["email"])
        if not live_role and not (
            not cfg.secure_cookies and cfg.dev_bypass_email and user["email"] == cfg.dev_bypass_email
        ):
            return {"authenticated": False, "user": None, "config": public_cfg}
        if live_role and live_role != user["role"]:
            user = db.upsert_user(
                email=user["email"], name=user["name"], picture=user["picture"], role=live_role
            )
        _touch_activity(cfg)
        profile = db.get_active_profile(user["id"])
        profiles = db.list_profiles(user["id"])
        suite = get_suite_apps_for_user(
            user["email"], cfg.allowlist_file, cfg.wake_origin, "language"
        )
        return {
            "authenticated": True,
            "config": public_cfg,
            "user": {
                "id": user["id"],
                "email": user["email"],
                "name": user["name"],
                "role": user["role"],
                "accent_mode": user.get("accent_mode") or "neon",
            },
            "profile": profile,
            "profiles": profiles,
            "presets": list(PRESET_CATALOG.values()),
            "suite": suite,
            "capabilities": {
                "gemini_configured": bool(cfg.gemini_api_key),
                "youtube_search_configured": bool(cfg.youtube_api_key),
                "accent_model": cfg.accent_model,
                "fast_accent_model": cfg.fast_accent_model,
                "tts_model": cfg.tts_model,
            },
        }

    @app.patch("/api/preferences")
    def update_preferences(
        body: PreferencesPayload,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        mode = db.set_user_accent_mode(user["id"], body.accent_mode)
        return {"ok": True, "accent_mode": mode}

    # ── Profiles & Placement ──

    @app.get("/api/profiles")
    def list_profiles(user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        return {
            "active_profile": db.get_active_profile(user["id"]),
            "profiles": db.list_profiles(user["id"]),
            "presets": list(PRESET_CATALOG.values()),
        }

    @app.post("/api/profiles")
    def create_profile(
        body: CreateProfilePayload,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        overrides = body.model_dump(exclude={"preset_key"}, exclude_none=True)
        prof = db.create_profile_from_preset(user["id"], body.preset_key, overrides=overrides)
        return {"ok": True, "profile": prof, "profiles": db.list_profiles(user["id"])}

    @app.patch("/api/profiles/{profile_id}")
    def update_profile(
        profile_id: str,
        body: UpdateProfilePayload,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        prof = db.update_profile(user["id"], profile_id, body.model_dump(exclude_none=True))
        if not prof:
            raise HTTPException(status_code=404, detail="Profile not found.")
        return {"ok": True, "profile": prof}

    @app.post("/api/profiles/{profile_id}/activate")
    def activate_profile(
        profile_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        prof = db.get_profile(user["id"], profile_id)
        if not prof:
            raise HTTPException(status_code=404, detail="Profile not found.")
        db.set_active_profile(user["id"], profile_id)
        return {"ok": True, "profile": prof}

    @app.delete("/api/profiles/{profile_id}")
    def delete_profile(
        profile_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        if not db.delete_profile(user["id"], profile_id):
            raise HTTPException(
                status_code=400, detail="Cannot delete your only language profile."
            )
        return {
            "ok": True,
            "active_profile": db.get_active_profile(user["id"]),
            "profiles": db.list_profiles(user["id"]),
        }

    @app.get("/api/placement/items")
    def placement_items(user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        prof = db.get_active_profile(user["id"])
        return {"profile_id": prof["id"], "items": get_placement_items(prof["target_lang"])}

    @app.post("/api/placement/evaluate")
    def placement_evaluate(
        body: PlacementEvalPayload,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        _enforce_usage_caps(user)
        prof = db.get_active_profile(user["id"])
        if not body.responses:
            raise HTTPException(status_code=400, detail="Submit at least one diagnostic answer.")
        try:
            result = coach.evaluate_placement(profile=prof, responses=body.responses)
        except AudioCoachError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        usage = result.pop("usage", {})
        db.log_usage(
            user_id=user["id"],
            workflow="placement",
            model=str(result.get("model_used") or cfg.accent_model),
            input_tokens=usage.get("input_tokens", 0),
            output_tokens=usage.get("output_tokens", 0),
            cached_tokens=usage.get("cached_tokens", 0),
        )
        updated = db.update_profile(
            user["id"],
            prof["id"],
            {
                "cefr_level": result["cefr_level"],
                "daily_new_limit": result["recommended_daily_new"],
                "placement": result,
            },
        )
        return {"ok": True, "placement": result, "profile": updated}

    # ── FSRS Review Queue & Cards ──

    @app.get("/api/review/queue")
    def review_queue(
        request: Request,
        deck: str = Query(default=""),
        limit: int = Query(default=30, ge=1, le=100),
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        prof = db.get_active_profile(user["id"])
        tz = resolve_request_tz(request)
        queue = db.get_due_queue(user["id"], prof["id"], deck=deck, limit=limit, tz_name=tz)
        return {"profile": prof, "effective_timezone": tz, **queue}

    @app.post("/api/review/grade")
    def review_grade(
        body: ReviewGradePayload,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        if body.grade not in {1, 2, 3, 4}:
            raise HTTPException(status_code=400, detail="Grade must be 1, 2, 3, or 4.")
        res = db.record_review(
            user["id"],
            body.card_id,
            grade=body.grade,
            elapsed_ms=body.elapsed_ms,
            speaking_attempt_id=body.speaking_attempt_id,
            client_review_id=body.client_review_id,
            reviewed_at=parse_iso_utc(body.reviewed_at),
        )
        if not res:
            raise HTTPException(status_code=404, detail="Card not found.")
        return {"ok": True, **res}

    @app.post("/api/review/sync")
    def review_sync(
        body: ReviewSyncPayload,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        synced = 0
        deduped = 0
        for item in body.reviews[:200]:
            if item.grade not in {1, 2, 3, 4}:
                continue
            res = db.record_review(
                user["id"],
                item.card_id,
                grade=item.grade,
                elapsed_ms=item.elapsed_ms,
                speaking_attempt_id=item.speaking_attempt_id,
                client_review_id=item.client_review_id,
                reviewed_at=parse_iso_utc(item.reviewed_at),
            )
            if res:
                if res.get("deduped"):
                    deduped += 1
                else:
                    synced += 1
        return {"ok": True, "synced": synced, "deduped": deduped}

    @app.get("/api/cards")
    def list_cards(
        deck: str = Query(default=""),
        card_type: str = Query(default=""),
        search: str = Query(default=""),
        include_suspended: bool = Query(default=True),
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        prof = db.get_active_profile(user["id"])
        cards = db.list_cards(
            user["id"],
            prof["id"],
            deck=deck,
            card_type=card_type,
            search=search,
            include_suspended=include_suspended,
        )
        return {"profile_id": prof["id"], "cards": cards}

    @app.post("/api/cards")
    def create_card(
        body: CardCreatePayload,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        if not body.front.strip() or not body.back.strip():
            raise HTTPException(status_code=400, detail="Both front and back are required.")
        prof = db.get_active_profile(user["id"])
        card = db.add_card(
            user["id"],
            prof["id"],
            deck=body.deck,
            card_type=body.card_type,
            front=body.front,
            back=body.back,
            example=body.example,
            notes=body.notes,
            voice_dialect=body.voice_dialect or prof["spoken_dialect"],
            source="manual",
            video_id=body.video_id,
            clip_start_sec=body.clip_start_sec,
            clip_end_sec=body.clip_end_sec,
        )
        return {"ok": True, "card": card}

    @app.post("/api/cards/import")
    def import_cards(
        body: CardImportPayload,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        prof = db.get_active_profile(user["id"])
        created = db.add_cards_bulk(user["id"], prof["id"], body.cards[:250], source="import")
        return {"ok": True, "imported": len(created), "cards": created}

    @app.patch("/api/cards/{card_id}")
    def update_card(
        card_id: str,
        body: CardUpdatePayload,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        card = db.update_card(user["id"], card_id, body.model_dump(exclude_none=True))
        if not card:
            raise HTTPException(status_code=404, detail="Card not found.")
        return {"ok": True, "card": card}

    @app.delete("/api/cards/{card_id}")
    def delete_card(
        card_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        if not db.delete_card(user["id"], card_id):
            raise HTTPException(status_code=404, detail="Card not found.")
        return {"ok": True}

    # ── Cached Native TTS ──

    @app.get("/api/tts/card/{card_id}")
    def tts_card(
        card_id: str,
        speed: str = Query(default="normal"),
        user: dict[str, Any] = Depends(_current_user),
    ) -> FileResponse:
        card = db.get_card(user["id"], card_id)
        if not card:
            raise HTTPException(status_code=404, detail="Card not found.")
        # Pick the spoken phrase in target language: for listen/sign cards use front or example/back appropriately
        if card["card_type"] == "listen":
            # Extract quoted target text from front if present, else example
            quoted = re.search(r"«([^»]+)»", card["front"])
            spoken_text = quoted.group(1) if quoted else (card["example"] or card["front"])
        elif card["card_type"] == "sign":
            spoken_text = re.sub(r"^(?:SIGN|MENU):\s*", "", card["front"], flags=re.IGNORECASE)
        else:
            spoken_text = card["back"]

        _enforce_usage_caps(user)
        try:
            wav_path, cached, usage = tts.synthesize_or_get_cached(
                user_id=user["id"],
                text=spoken_text,
                voice_dialect=card.get("voice_dialect") or "es-MX",
                speed=speed,
            )
        except AudioCoachError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        if not cached and usage:
            db.log_usage(
                user_id=user["id"],
                workflow="tts",
                model=cfg.tts_model,
                input_tokens=usage.get("input_tokens", 0),
                output_tokens=usage.get("output_tokens", 0),
            )
        return FileResponse(
            wav_path,
            media_type="audio/wav",
            headers={"Cache-Control": "private, max-age=604800", "X-TTS-Cached": "1" if cached else "0"},
        )

    @app.post("/api/tts/phrase")
    def tts_phrase(
        body: TTSPhrasePayload,
        user: dict[str, Any] = Depends(_current_user),
    ) -> FileResponse:
        _enforce_usage_caps(user)
        try:
            wav_path, cached, usage = tts.synthesize_or_get_cached(
                user_id=user["id"],
                text=body.text,
                voice_dialect=body.voice_dialect,
                speed=body.speed,
            )
        except AudioCoachError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        if not cached and usage:
            db.log_usage(
                user_id=user["id"],
                workflow="tts",
                model=cfg.tts_model,
                input_tokens=usage.get("input_tokens", 0),
                output_tokens=usage.get("output_tokens", 0),
            )
        return FileResponse(
            wav_path,
            media_type="audio/wav",
            headers={"Cache-Control": "private, max-age=604800", "X-TTS-Cached": "1" if cached else "0"},
        )

    # ── Speaking Lab & Two-Pass Neon Accent Coach ──

    @app.post("/api/speak/evaluate")
    async def speak_evaluate(
        audio: UploadFile = File(...),
        prompt_text: str = Form(default=""),
        target_text: str = Form(default=""),
        card_id: str = Form(default=""),
        video_id: str = Form(default=""),
        drill_id: str = Form(default=""),
        duration_sec: float = Form(default=0.0),
        mode: str = Form(default=""),
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        _enforce_usage_caps(user)
        prof = db.get_active_profile(user["id"])
        raw_bytes = await audio.read()
        raw_mime = audio.content_type or "audio/webm"
        eval_mode = mode.strip().lower() or user.get("accent_mode") or "neon"

        try:
            result = await asyncio.to_thread(
                coach.evaluate_speech,
                raw_bytes=raw_bytes,
                mime_type=raw_mime,
                profile=prof,
                prompt_text=prompt_text,
                target_text=target_text,
                mode=eval_mode,
                duration_sec=duration_sec,
            )
        except AudioCoachError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        clean_mime = normalize_audio_mime(raw_mime)
        ext = MIME_TO_EXT.get(clean_mime, ".webm")
        rec_dir = cfg.user_recordings_dir(user["id"])
        _prune_old_recordings(rec_dir)
        rec_name = f"rec_{uuid.uuid4().hex[:12]}{ext}"
        (rec_dir / rec_name).write_bytes(raw_bytes)

        usage = result.pop("usage", {})
        db.log_usage(
            user_id=user["id"],
            workflow=f"accent_{result['eval_mode']}",
            model=str(result.get("model_used") or cfg.accent_model),
            input_tokens=usage.get("input_tokens", 0),
            output_tokens=usage.get("output_tokens", 0),
            cached_tokens=usage.get("cached_tokens", 0),
        )
        attempt = db.record_speaking_attempt(
            user["id"],
            prof["id"],
            card_id=card_id,
            video_id=video_id,
            drill_id=drill_id,
            prompt_text=prompt_text,
            target_text=target_text,
            audio_filename=rec_name,
            audio_mime=clean_mime,
            duration_sec=duration_sec,
            blind_heard=result["blind_heard"],
            intelligibility=result["intelligibility"],
            headline=result["headline"],
            fixes=result["fixes"],
            natural_alt=result["natural_alt"],
            trouble_tags=result["trouble_tags"],
            model_used=result["model_used"],
            eval_mode=result["eval_mode"],
        )
        return {
            "ok": True,
            "attempt": attempt,
            "suggested_fsrs_grade": result["suggested_fsrs_grade"],
            "passes": result.get("passes", 2),
            "audio_url": f"/api/speak/recording/{rec_name}",
        }

    @app.get("/api/speak/recording/{filename}")
    def get_recording(
        filename: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> FileResponse:
        if not _SAFE_FILENAME_RE.match(filename):
            raise HTTPException(status_code=400, detail="Invalid filename.")
        path = (cfg.user_recordings_dir(user["id"]) / filename).resolve()
        if not str(path).startswith(str(cfg.user_recordings_dir(user["id"]).resolve())) or not path.is_file():
            raise HTTPException(status_code=404, detail="Recording not found.")
        return FileResponse(path, headers={"Cache-Control": "private, max-age=3600"})

    @app.get("/api/speak/drills")
    def list_drills(user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        prof = db.get_active_profile(user["id"])
        return {
            "profile_id": prof["id"],
            "drills": db.list_speak_drills(user["id"], prof["id"]),
            "attempts": db.list_speaking_attempts(user["id"], prof["id"], limit=15),
            "trouble_spots": db.list_trouble_spots(user["id"], prof["id"]),
        }

    @app.post("/api/speak/drills")
    def create_drill(
        body: DrillCreatePayload,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        prof = db.get_active_profile(user["id"])
        drill = db.add_speak_drill(
            user["id"],
            prof["id"],
            title=body.title,
            category=body.category,
            difficulty=body.difficulty,
            prompt=body.prompt,
            target_phrase=body.target_phrase,
            focus_sounds=body.focus_sounds,
            source="manual",
        )
        return {"ok": True, "drill": drill}

    @app.patch("/api/trouble-spots/{trouble_id}")
    def update_trouble_spot(
        trouble_id: str,
        body: TroubleUpdatePayload,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        if not db.toggle_trouble_spot_resolved(user["id"], trouble_id, body.resolved):
            raise HTTPException(status_code=404, detail="Trouble spot not found.")
        return {"ok": True}

    # ── YouTube Immersion Watch Tab ──

    @app.get("/api/videos")
    def list_videos(
        status: str = Query(default="all"),
        topic_tag: str = Query(default=""),
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        prof = db.get_active_profile(user["id"])
        preset = PRESET_CATALOG.get(prof.get("preset_key") or "") or PRESET_CATALOG["barcelona_from_mx"]
        return {
            "profile_id": prof["id"],
            "youtube_search_configured": bool(cfg.youtube_api_key),
            "suggested_queries": preset.get("youtube_queries") or [],
            "videos": db.list_videos(user["id"], prof["id"], status=status, topic_tag=topic_tag),
        }

    @app.post("/api/videos/curate")
    def curate_videos(
        body: VideoCuratePayload,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        prof = db.get_active_profile(user["id"])
        preset = PRESET_CATALOG.get(prof.get("preset_key") or "") or PRESET_CATALOG["barcelona_from_mx"]
        queries = preset.get("youtube_queries") or []
        chosen_query = body.query.strip()
        topic = body.topic_tag.strip()
        region = (prof.get("listening_dialect") or "es-ES").split("-")[-1].upper()[:2]
        lang = (prof.get("target_lang") or "es").lower()[:2]

        if not chosen_query and queries:
            q0 = queries[0]
            chosen_query = q0["query"]
            topic = topic or q0.get("topic", "Curated")
            region = q0.get("region", region)
            lang = q0.get("lang", lang)

        try:
            found = yt.search_curated_videos(
                query=chosen_query,
                relevance_language=lang,
                region_code=region,
                duration_bucket=body.duration_bucket,
                max_results=body.max_results,
            )
        except YouTubeError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        saved = []
        for item in found:
            saved.append(
                db.upsert_video(
                    user["id"],
                    prof["id"],
                    youtube_id=item["youtube_id"],
                    title=item["title"],
                    channel=item["channel"],
                    duration_sec=item["duration_sec"],
                    thumbnail_url=item["thumbnail_url"],
                    topic_tag=topic or "Curated",
                    dialect_tag=prof.get("listening_dialect") or "",
                )
            )
        return {"ok": True, "added_count": len(saved), "videos": saved}

    @app.post("/api/videos/add")
    def add_video_url(
        body: VideoAddPayload,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        prof = db.get_active_profile(user["id"])
        try:
            yt_id = extract_youtube_id(body.url)
            meta = yt.fetch_video_metadata(yt_id)
        except YouTubeError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        video = db.upsert_video(
            user["id"],
            prof["id"],
            youtube_id=meta["youtube_id"],
            title=meta["title"],
            channel=meta["channel"],
            duration_sec=meta["duration_sec"],
            thumbnail_url=meta["thumbnail_url"],
            topic_tag=body.topic_tag or "Custom",
            dialect_tag=prof.get("listening_dialect") or "",
        )
        return {"ok": True, "video": video}

    @app.post("/api/videos/{video_id}/analyze")
    def analyze_video(
        video_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        _enforce_usage_caps(user)
        prof = db.get_active_profile(user["id"])
        video = db.get_video(user["id"], video_id)
        if not video:
            raise HTTPException(status_code=404, detail="Video not found.")
        already_sec = db.analyzed_youtube_seconds_today()
        try:
            res = yt.analyze_video_with_gemini(
                youtube_id=video["youtube_id"],
                profile=prof,
                already_analyzed_sec_today=already_sec,
                video_duration_sec=int(video.get("duration_sec") or 0),
            )
        except YouTubeError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        usage = res.get("usage") or {}
        db.log_usage(
            user_id=user["id"],
            workflow="youtube_breakdown",
            model=str(res.get("model_used") or cfg.youtube_breakdown_model),
            input_tokens=usage.get("input_tokens", 0),
            output_tokens=usage.get("output_tokens", 0),
            cached_tokens=usage.get("cached_tokens", 0),
        )
        bd = res["breakdown"]
        updated = db.save_video_breakdown(
            user["id"],
            video_id,
            bd,
            dialect_tag=bd.get("dialect_tag") or "",
            cefr_estimate=bd.get("cefr_estimate") or "",
        )
        return {"ok": True, "video": updated}

    @app.post("/api/videos/{video_id}/mine")
    def mine_video_phrase(
        video_id: str,
        body: MinePhrasePayload,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        prof = db.get_active_profile(user["id"])
        video = db.get_video(user["id"], video_id)
        if not video:
            raise HTTPException(status_code=404, detail="Video not found.")
        if not body.phrase.strip() or not body.meaning.strip():
            raise HTTPException(status_code=400, detail="Phrase and meaning are required.")
        card = db.add_card(
            user["id"],
            prof["id"],
            deck=body.deck or "YouTube Immersion",
            card_type=body.card_type,
            front=body.meaning if body.card_type in {"speak", "recall"} else f"«{body.phrase}»",
            back=body.phrase if body.card_type in {"speak", "recall"} else body.meaning,
            example=body.phrase,
            notes=body.note or f"From YouTube: {video['title']}",
            voice_dialect=prof["listening_dialect"] if body.card_type == "listen" else prof["spoken_dialect"],
            source="youtube",
            video_id=video["youtube_id"],
            clip_start_sec=body.start_sec,
            clip_end_sec=body.end_sec,
        )
        return {"ok": True, "card": card}

    @app.patch("/api/videos/{video_id}")
    def patch_video(
        video_id: str,
        body: VideoStatusPayload,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        updated = db.update_video_status(user["id"], video_id, body.status)
        if not updated:
            raise HTTPException(status_code=404, detail="Video not found or invalid status.")
        return {"ok": True, "video": updated}

    @app.delete("/api/videos/{video_id}")
    def delete_video(
        video_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        if not db.delete_video(user["id"], video_id):
            raise HTTPException(status_code=404, detail="Video not found.")
        return {"ok": True}

    # ── AI Tutor Drawer (Sandboxed agy + Zero-Leak Proposals) ──

    @app.get("/api/tutor/threads")
    def list_tutor_threads(user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        prof = db.get_active_profile(user["id"])
        threads = db.list_threads(user["id"], prof["id"])
        if not threads:
            threads = [db.create_thread(user["id"], prof["id"], f"{prof['name']} Tutor")]
        return {"threads": threads}

    @app.post("/api/tutor/threads")
    def create_tutor_thread(
        body: ThreadCreatePayload,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        prof = db.get_active_profile(user["id"])
        thread = db.create_thread(user["id"], prof["id"], body.title or f"{prof['name']} Tutor")
        return {"ok": True, "thread": thread}

    @app.get("/api/tutor/threads/{thread_id}/messages")
    def get_tutor_messages(
        thread_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        thread = db.get_thread(user["id"], thread_id)
        if not thread:
            raise HTTPException(status_code=404, detail="Thread not found.")
        return {"thread": thread, "messages": db.list_messages(user["id"], thread_id)}

    @app.delete("/api/tutor/threads/{thread_id}")
    def delete_tutor_thread(
        thread_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        if not db.delete_thread(user["id"], thread_id):
            raise HTTPException(status_code=404, detail="Thread not found.")
        return {"ok": True}

    @app.post("/api/tutor/cancel")
    async def cancel_tutor_turn(user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        ok = await agy_runner.cancel(user["id"])
        return {"ok": ok}

    @app.post("/api/tutor/threads/{thread_id}/stream")
    async def stream_tutor_turn(
        request: Request,
        thread_id: str,
        body: TutorTurnPayload,
        user: dict[str, Any] = Depends(_current_user),
    ) -> StreamingResponse:
        _enforce_usage_caps(user)
        thread = db.get_thread(user["id"], thread_id)
        if not thread:
            raise HTTPException(status_code=404, detail="Thread not found.")
        msg_text = body.message.strip()
        if not msg_text:
            raise HTTPException(status_code=400, detail="Message cannot be empty.")

        prof = db.get_active_profile(user["id"])
        db.add_message(user["id"], thread_id, role="user", content=msg_text)

        # Auto-title fresh thread from first message
        existing_msgs = db.list_messages(user["id"], thread_id)
        if len(existing_msgs) <= 1 and thread["title"].endswith("Tutor"):
            short_title = msg_text.splitlines()[0][:52].strip()
            if len(short_title) >= 4:
                db.update_thread(user["id"], thread_id, title=short_title)

        tz = resolve_request_tz(request)
        ws = export_tutor_workspace(
            cfg.user_workspace_dir(user["id"]),
            profile=prof,
            trouble_spots=db.list_trouble_spots(user["id"], prof["id"]),
            review_stats=db.get_due_queue(user["id"], prof["id"], limit=10, tz_name=tz),
            recent_speaking=db.list_speaking_attempts(user["id"], prof["id"], limit=10),
            recent_videos=db.list_videos(user["id"], prof["id"], status="all"),
        )
        chosen_model = body.model.strip() or cfg.resolve_auto_model(user["role"], workflow="chat")
        turn_id = uuid.uuid4().hex[:10]

        async def _sse() -> AsyncIterator[str]:
            sanitizer = StreamingProposalSanitizer()
            async for ev in agy_runner.run_turn(
                scope_key=user["id"],
                turn_id=turn_id,
                user_id=user["id"],
                user_role=user["role"],
                workspace_dir=ws,
                prompt=msg_text,
                conversation_id=thread.get("conversation_id") or "",
                model=chosen_model,
            ):
                kind = ev.get("type")
                if kind == "delta":
                    safe_text, prop_ev = sanitizer.feed_snapshot(str(ev.get("content") or ""))
                    yield f"data: {json.dumps({'type': 'delta', 'content': safe_text})}\n\n"
                    if prop_ev is not None:
                        yield f"data: {json.dumps({'type': 'proposal_building', **prop_ev})}\n\n"
                elif kind == "step":
                    yield f"data: {json.dumps({'type': 'step', 'step': ev['step']})}\n\n"
                elif kind == "error":
                    yield f"data: {json.dumps({'type': 'error', 'error': ev['error']})}\n\n"
                    return
                elif kind == "done":
                    raw_out = str(ev.get("content") or "")
                    clean_prose, proposals = extract_proposals(raw_out)
                    saved_msg = db.add_message(
                        user["id"],
                        thread_id,
                        role="assistant",
                        content=clean_prose,
                        proposals=proposals,
                        steps=ev.get("steps") or [],
                        model=str(ev.get("model") or chosen_model),
                        duration_seconds=float(ev.get("duration_seconds") or 0.0),
                    )
                    if ev.get("conversation_id"):
                        db.update_thread(user["id"], thread_id, conversation_id=str(ev["conversation_id"]))
                    usage = ev.get("usage") or {}
                    db.log_usage(
                        user_id=user["id"],
                        workflow="tutor_chat",
                        model=str(ev.get("model") or chosen_model),
                        auth_mode=str(ev.get("auth_mode") or "api_key"),
                        input_tokens=usage.get("input_tokens", 0),
                        output_tokens=usage.get("output_tokens", 0),
                        cached_tokens=usage.get("cached_tokens", 0),
                    )
                    yield f"data: {json.dumps({'type': 'done', 'message': saved_msg})}\n\n"

        return StreamingResponse(
            _sse(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    def _find_proposal(user_id: str, message_id: str, proposal_id: str) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
        with db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM advisor_messages WHERE user_id = ? AND id = ?",
                (user_id, message_id),
            ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Tutor message not found.")
        proposals = json.loads(row["proposals_json"] or "[]")
        target = next((p for p in proposals if p.get("id") == proposal_id), None)
        if not target:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        return dict(row), proposals, target

    @app.post("/api/tutor/proposals/apply")
    def apply_proposal(
        body: ProposalActionPayload,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        _, proposals, target = _find_proposal(user["id"], body.message_id, body.proposal_id)
        if target.get("status") == "applied":
            return {"ok": True, "already_applied": True, "proposal": target}

        prof = db.get_active_profile(user["id"])
        kind = target.get("kind")
        payload = target.get("payload") or {}
        applied_summary = ""

        if kind == "add_cards":
            cards_raw = payload.get("cards") if isinstance(payload.get("cards"), list) else []
            created = db.add_cards_bulk(user["id"], prof["id"], cards_raw, source="tutor")
            applied_summary = f"Added {len(created)} flashcard(s)."
        elif kind == "add_speak_drill":
            db.add_speak_drill(
                user["id"],
                prof["id"],
                title=str(payload.get("title") or target.get("title") or "Tutor Drill"),
                category=str(payload.get("category") or "scenario"),
                difficulty=str(payload.get("difficulty") or prof["cefr_level"]),
                prompt=str(payload.get("prompt") or target.get("summary") or "Practice speaking clearly."),
                target_phrase=str(payload.get("target_phrase") or ""),
                focus_sounds=list(payload.get("focus_sounds") or []),
                source="tutor",
            )
            applied_summary = "Added speaking drill to Speak Lab."
        elif kind == "queue_videos":
            vids = payload.get("videos") if isinstance(payload.get("videos"), list) else []
            added = 0
            for v in vids[:10]:
                if not isinstance(v, dict):
                    continue
                raw_id = str(v.get("youtube_id") or v.get("url") or "").strip()
                try:
                    yt_id = extract_youtube_id(raw_id)
                except YouTubeError:
                    continue
                db.upsert_video(
                    user["id"],
                    prof["id"],
                    youtube_id=yt_id,
                    title=str(v.get("title") or f"YouTube Video ({yt_id})"),
                    channel=str(v.get("channel") or ""),
                    topic_tag=str(v.get("topic_tag") or "Tutor Pick"),
                    dialect_tag=prof["listening_dialect"],
                )
                added += 1
            applied_summary = f"Queued {added} video(s) in Watch."
        elif kind == "update_profile":
            db.update_profile(user["id"], prof["id"], payload)
            applied_summary = "Updated language profile."

        target["status"] = "applied"
        target["applied_summary"] = applied_summary
        db.update_message_proposals(user["id"], body.message_id, proposals)
        return {"ok": True, "summary": applied_summary, "proposal": target}

    @app.post("/api/tutor/proposals/dismiss")
    def dismiss_proposal(
        body: ProposalActionPayload,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        _, proposals, target = _find_proposal(user["id"], body.message_id, body.proposal_id)
        target["status"] = "dismissed"
        db.update_message_proposals(user["id"], body.message_id, proposals)
        return {"ok": True, "proposal": target}

    # ── Export & Admin Usage ──

    @app.get("/api/export")
    def export_data(
        request: Request,
        format: str = Query(default="json"),
        user: dict[str, Any] = Depends(_current_user),
    ) -> Response:
        prof = db.get_active_profile(user["id"])
        today_local = today_iso_in_tz(resolve_request_tz(request))
        data = db.export_user_data(user["id"], prof["id"])
        if format.lower() == "csv":
            buf = io.StringIO()
            writer = csv.writer(buf)
            writer.writerow(["deck", "card_type", "front", "back", "example", "notes", "voice_dialect", "state", "reps", "due_at"])
            for c in data["cards"]:
                writer.writerow([
                    c["deck"],
                    c["card_type"],
                    c["front"],
                    c["back"],
                    c["example"],
                    c["notes"],
                    c["voice_dialect"],
                    c["state"],
                    c["reps"],
                    c["due_at"],
                ])
            return Response(
                content=buf.getvalue(),
                media_type="text/csv; charset=utf-8",
                headers={"Content-Disposition": f'attachment; filename="language-lab-cards-{today_local}.csv"'},
            )
        return Response(
            content=json.dumps(data, indent=2, ensure_ascii=False),
            media_type="application/json; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="language-lab-export-{today_local}.json"'},
        )

    @app.get("/api/admin/usage")
    def admin_usage(
        month: str = Query(default=""),
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        if user["role"] != "admin":
            raise HTTPException(status_code=403, detail="Admin access required.")
        mk = month.strip() if _MONTH_RE.match(month.strip()) else current_month_prefix()
        return db.get_monthly_usage(month_key=mk)

    return app
