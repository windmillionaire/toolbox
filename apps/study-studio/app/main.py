from __future__ import annotations

import csv
import io
import json
import re
import shutil
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import sentry_sdk
from fastapi import (
    Depends,
    FastAPI,
    File,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
)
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
from app.db import Database, current_month_prefix, utc_now
from app.practice_tests import (
    build_generate_test_prompts,
    build_grade_test_prompts,
    create_retake_test,
    finalize_generated_test,
    finalize_graded_test,
    is_valid_practice_test_slug,
    list_prior_test_paths,
    load_test_and_submission,
    next_practice_test_slug,
    save_submission_and_mark_grading,
)
from app.prompts import (
    DEFAULT_STUDY_LEVEL,
    STUDY_LEVELS,
    build_turn_prompt,
    ensure_topic_workspace,
    normalize_study_level,
)
from app.tz import resolve_request_tz, today_iso_in_tz
from app.uploads import UploadError, discover_artifacts, save_upload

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


_ARTIFACT_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_MONTH_RE = re.compile(r"^\d{4}-\d{2}$")
_SAFE_EXPORT_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_LEADING_FILLER_RE = re.compile(
    r"^(?:(?:hi|hey|hello|please|can you|could you|would you|help me|i need help with|i want to|"
    r"walk me through|explain|review|summarize|build|create|make|generate|write)\b[\s,:-]*)+",
    re.IGNORECASE,
)
_GENERIC_FILENAME_RE = re.compile(r"^(?:image|photo|img|screenshot|pasted[-_ ]?(?:image|note)?)[-_ ]*\d*$", re.IGNORECASE)


def infer_topic_title(prompt: str = "", filenames: list[str] | None = None) -> str:
    """Deterministically derive a concise topic title from the first prompt or filename."""
    cleaned_chars = re.sub(r"[`*_#>[\]()]+", " ", prompt or "")
    segments = [
        " ".join(seg.split()).strip()
        for seg in re.split(r"[\r\n?!.]+", cleaned_chars)
    ]
    segments = [s for s in segments if s]
    if segments:
        first_line = segments[0]
        cleaned = _LEADING_FILLER_RE.sub("", first_line).strip(" :-–—\"'")
        candidate = cleaned if len(cleaned) >= 4 else first_line
        if len(candidate) > 56:
            cut = candidate[:56].rsplit(" ", 1)[0].strip(" ,;:-")
            candidate = (cut or candidate[:56]).strip() + "…"
        if candidate:
            return candidate[0].upper() + candidate[1:]

    for fname in filenames or []:
        stem = Path(str(fname or "")).stem.strip()
        if not stem or _GENERIC_FILENAME_RE.match(stem):
            continue
        pretty = " ".join(re.sub(r"[-_]+", " ", stem).split()).strip()
        if pretty:
            return pretty[:56].title() if pretty.islower() else pretty[:56]

    return "Study Session"


def _slugify_filename(text: str, fallback: str = "topic") -> str:
    cleaned = _SAFE_EXPORT_NAME_RE.sub("-", (text or "").strip().lower()).strip(".-_")[:64]
    return cleaned or fallback


def _delete_topic_artifact(
    topic_dir: Path,
    slug: str,
    *,
    require_practice_test: bool = False,
) -> bool:
    clean_slug = (slug or "").strip()
    if require_practice_test:
        if not is_valid_practice_test_slug(clean_slug):
            raise HTTPException(status_code=400, detail="Invalid practice test identifier.")
    elif not _ARTIFACT_SLUG_RE.match(clean_slug) or ".." in clean_slug:
        raise HTTPException(status_code=400, detail="Invalid artifact identifier.")

    artifacts_root = (topic_dir / "artifacts").resolve()
    if not artifacts_root.is_dir():
        return False

    dir_target = (artifacts_root / clean_slug).resolve()
    try:
        dir_target.relative_to(artifacts_root)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid artifact path.") from exc

    if dir_target != artifacts_root and dir_target.is_dir():
        shutil.rmtree(dir_target)
        return True

    if not require_practice_test:
        html_name = clean_slug if clean_slug.lower().endswith(".html") else f"{clean_slug}.html"
        file_target = (artifacts_root / html_name).resolve()
        try:
            file_target.relative_to(artifacts_root)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid artifact path.") from exc
        if file_target != artifacts_root and file_target.is_file():
            file_target.unlink()
            return True

    return False


def _render_topic_markdown(
    topic: dict[str, Any],
    turns: list[dict[str, Any]],
    uploads: list[dict[str, Any]],
    *,
    pinned_only: bool = False,
) -> str:
    heading = f"# {topic['title']} — Pinned Cheat Sheet" if pinned_only else f"# {topic['title']}"
    lines: list[str] = [heading]
    meta_bits = [f"Level: {topic.get('level') or DEFAULT_STUDY_LEVEL}"]
    if topic.get("updated_at"):
        meta_bits.append(f"Updated: {topic['updated_at']}")
    meta_bits.append(f"Exported: {utc_now()}")
    lines.append("")
    lines.append(" · ".join(meta_bits))
    if (topic.get("description") or "").strip():
        lines.append("")
        lines.append(f"> {topic['description'].strip()}")
    if uploads and not pinned_only:
        lines.append("")
        lines.append("## Uploaded Files")
        for u in uploads:
            lines.append(f"- `{u['filename']}` ({u.get('original_name') or u['filename']})")
    lines.append("")
    lines.append("## Pinned Explanations & Formulas" if pinned_only else "## Conversation")
    if not turns:
        lines.append("")
        lines.append("_No pinned turns yet._" if pinned_only else "_No turns recorded yet._")
    for idx, t in enumerate(turns, start=1):
        lines.append("")
        header = f"### Pinned #{idx}" if pinned_only else f"### Turn {idx}"
        if t.get("created_at"):
            header += f" — {t['created_at']}"
        lines.append(header)
        turn_meta: list[str] = []
        if t.get("model"):
            turn_meta.append(f"Model: `{t['model']}`")
        if t.get("duration_seconds"):
            turn_meta.append(f"{float(t['duration_seconds']):.1f}s")
        tok_total = int(t.get("input_tokens") or 0) + int(t.get("output_tokens") or 0)
        if tok_total:
            turn_meta.append(f"{tok_total:,} tokens")
        if turn_meta:
            lines.append(f"*{' · '.join(turn_meta)}*")
        lines.append("")
        lines.append("#### Prompt")
        attachments = t.get("attachments") or []
        if attachments:
            lines.append("Attachments: " + ", ".join(f"`{a}`" for a in attachments))
            lines.append("")
        lines.append((t.get("user_prompt") or "").strip())
        lines.append("")
        lines.append("#### Response")
        if t.get("response_md"):
            lines.append(str(t["response_md"]).strip())
        elif t.get("error"):
            lines.append(f"**Error:** {t['error']}")
        else:
            lines.append("_(No response recorded)_")
    lines.append("")
    return "\n".join(lines)


class GoogleAuthRequest(BaseModel):
    credential: str


class TopicCreateRequest(BaseModel):
    title: str = ""
    description: str = ""
    model: str = ""
    effort: str = ""
    level: str = ""
    prompt: str = ""
    filenames: list[str] = []


class TopicUpdateRequest(BaseModel):
    title: str | None = None
    description: str | None = None
    model: str | None = None
    effort: str | None = None
    level: str | None = None


class TurnCreateRequest(BaseModel):
    prompt: str
    attachments: list[str] = []
    artifact_context: str = ""
    model: str | None = None
    effort: str | None = None


class TurnUpdateRequest(BaseModel):
    is_pinned: bool


class PracticeTestCreateRequest(BaseModel):
    question_count: int = 5
    difficulty: str = "match"
    question_mix: str = "mixed"
    focus: str = ""
    model: str | None = None
    effort: str | None = None


class PracticeTestRetakeRequest(BaseModel):
    mode: str = "missed"


class PracticeTestAnswerPayload(BaseModel):
    choice: str = ""
    text: str = ""
    photos: list[str] = []


class PracticeTestSubmitRequest(BaseModel):
    answers: dict[str, PracticeTestAnswerPayload] = {}
    retry: bool = False
    model: str | None = None
    effort: str | None = None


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


def create_studio_app(
    settings: Settings | None = None,
    runner: Any | None = None,
) -> FastAPI:
    cfg = settings or load_settings()
    db = Database(cfg.db_path)
    signer = TokenSigner(cfg.app_secret_key)
    agent_runner = runner or DockerAgyRunner(cfg)

    app = FastAPI(title="Study Studio", docs_url=None, redoc_url=None)
    static_dir = Path(__file__).resolve().parent / "static"
    static_dir.mkdir(parents=True, exist_ok=True)
    app.mount("/static", StaticFiles(directory=static_dir), name="static")

    def require_csrf(request: Request) -> None:
        if request.headers.get("X-Requested-With") == "StudyStudio":
            return
        origin = (request.headers.get("Origin") or "").rstrip("/")
        if origin and origin in {cfg.study_origin, "http://127.0.0.1:8080", "http://localhost:8080"}:
            return
        raise HTTPException(status_code=403, detail="Missing required request origin header.")

    def current_user(request: Request) -> dict[str, Any]:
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
                _touch_activity(cfg)
                sentry_sdk.set_user({"id": user["id"], "username": user["role"]})
                return user
        raise HTTPException(status_code=401, detail="Sign in required.")

    @app.get("/healthz")
    def healthz(response: Response) -> dict[str, bool]:
        if cfg.wake_origin:
            response.headers["Access-Control-Allow-Origin"] = cfg.wake_origin
        return {"ok": True}

    @app.get("/", response_class=HTMLResponse)
    def index() -> HTMLResponse:
        index_file = static_dir / "index.html"
        if not index_file.is_file():
            return HTMLResponse("<h1>Study Studio</h1><p>UI not built yet.</p>")
        html = index_file.read_text(encoding="utf-8")
        boot = json.dumps({
            "googleClientId": cfg.google_oauth_client_id,
            "studyOrigin": cfg.study_origin,
            "artifactOrigin": cfg.artifact_origin,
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
        html = html.replace("__STUDIO_BOOT_JSON__", boot)
        return HTMLResponse(html)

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

    def _default_model_for(user: dict[str, Any]) -> str:
        if user["role"] != "admin":
            raw = cfg.member_default_model
        elif cfg.admin_auth_mode == "api_key":
            raw = cfg.admin_default_model or cfg.member_default_model
        else:
            raw = cfg.admin_default_model
        return "" if raw.strip().lower() == "auto" else raw.strip()

    def _resolve_model(user: dict[str, Any], requested: str | None, topic_model: str, workflow: str) -> str:
        chosen = (requested if requested is not None else topic_model) or ""
        chosen = chosen.strip()
        if chosen and chosen.lower() != "auto":
            return chosen
        return cfg.resolve_auto_model(user["role"], workflow)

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
            current_app_key="study",
        )
        suite["is_admin"] = bool(suite["is_admin"] or user.get("role") == "admin")
        return {
            "user": user,
            "usage": usage,
            "monthly_limit": limits["member_monthly_token_limit"] if user["role"] == "member" else 0,
            "limits": limits,
            "model_defaults": model_defaults,
            "default_model": _default_model_for(user),
            "default_effort": cfg.admin_default_effort if user["role"] == "admin" else cfg.member_default_effort,
            "default_level": normalize_study_level(user.get("default_level")),
            "available_models": [
                {"id": mid, "label": label}
                for mid, label in (ADMIN_MODELS if use_admin_models else MEMBER_MODELS)
            ],
            "available_levels": [
                {"id": lid, "label": label}
                for lid, label, _ in STUDY_LEVELS
            ],
            "suite": suite,
            "suite_apps": suite["suite_apps"],
            "wake_origin": suite["wake_origin"],
            "is_admin": suite["is_admin"],
        }

    @app.get("/api/topics")
    def list_topics(user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
        return {"topics": db.list_topics(user["id"])}

    @app.get("/api/search")
    def search_content(
        q: str = Query(default=""),
        limit: int = Query(default=20, ge=1, le=50),
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, Any]:
        return db.search_user_content(user["id"], q, limit=limit)

    @app.post("/api/topics", dependencies=[Depends(require_csrf)])
    def create_topic(
        body: TopicCreateRequest,
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, Any]:
        default_model = _default_model_for(user)
        default_effort = cfg.admin_default_effort if user["role"] == "admin" else cfg.member_default_effort
        user_default_level = normalize_study_level(user.get("default_level"))
        level = normalize_study_level(body.level, default=user_default_level) if body.level else user_default_level
        resolved_title = body.title.strip() or infer_topic_title(body.prompt, body.filenames)
        topic = db.create_topic(
            user_id=user["id"],
            title=resolved_title,
            description=body.description,
            model=body.model or default_model,
            effort=body.effort or default_effort,
            level=level,
        )
        db.set_user_default_level(user["id"], level)
        ensure_topic_workspace(
            cfg.users_dir,
            user["id"],
            topic["id"],
            topic_title=topic["title"],
            topic_description=topic["description"],
            topic_level=topic["level"],
        )
        return {"topic": topic}

    @app.get("/api/topics/{topic_id}")
    def get_topic_detail(
        topic_id: str,
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, Any]:
        topic = db.get_topic(topic_id, user["id"])
        if not topic:
            raise HTTPException(status_code=404, detail="Topic not found.")
        topic_dir = ensure_topic_workspace(
            cfg.users_dir,
            user["id"],
            topic_id,
            topic_title=topic["title"],
            topic_description=topic["description"],
            topic_level=topic.get("level") or DEFAULT_STUDY_LEVEL,
        )
        artifact_token = signer.sign_artifact_scope(user["id"], topic_id)
        return {
            "topic": topic,
            "turns": db.list_turns(topic_id),
            "uploads": db.list_uploads(topic_id),
            "artifacts": discover_artifacts(topic_dir),
            "artifact_token": artifact_token,
            "artifact_origin": cfg.artifact_origin,
            "running": agent_runner.is_running(topic_id),
        }

    @app.patch("/api/topics/{topic_id}", dependencies=[Depends(require_csrf)])
    def patch_topic(
        topic_id: str,
        body: TopicUpdateRequest,
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, Any]:
        normalized_level = normalize_study_level(body.level) if body.level is not None else None
        topic = db.update_topic(
            topic_id,
            user["id"],
            title=body.title,
            description=body.description,
            model=body.model,
            effort=body.effort,
            level=normalized_level,
        )
        if not topic:
            raise HTTPException(status_code=404, detail="Topic not found.")
        if normalized_level is not None:
            db.set_user_default_level(user["id"], normalized_level)
        ensure_topic_workspace(
            cfg.users_dir,
            user["id"],
            topic_id,
            topic_title=topic["title"],
            topic_description=topic["description"],
            topic_level=topic.get("level") or DEFAULT_STUDY_LEVEL,
        )
        return {"topic": topic}

    @app.delete("/api/topics/{topic_id}", dependencies=[Depends(require_csrf)])
    async def delete_topic(
        topic_id: str,
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, bool]:
        if not db.get_topic(topic_id, user["id"]):
            raise HTTPException(status_code=404, detail="Topic not found.")
        if agent_runner.is_running(topic_id):
            await agent_runner.cancel(topic_id)
        if not db.delete_topic(topic_id, user["id"]):
            raise HTTPException(status_code=404, detail="Topic not found.")
        topic_dir = (cfg.users_dir / user["id"] / "topics" / topic_id).resolve()
        if topic_dir.is_dir():
            shutil.rmtree(topic_dir, ignore_errors=True)
        return {"ok": True}

    @app.post("/api/topics/{topic_id}/uploads", dependencies=[Depends(require_csrf)])
    async def upload_files(
        topic_id: str,
        files: list[UploadFile] = File(...),
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, Any]:
        topic = db.get_topic(topic_id, user["id"])
        if not topic:
            raise HTTPException(status_code=404, detail="Topic not found.")
        topic_dir = ensure_topic_workspace(
            cfg.users_dir,
            user["id"],
            topic_id,
            topic_title=topic["title"],
            topic_description=topic["description"],
            topic_level=topic.get("level") or DEFAULT_STUDY_LEVEL,
        )
        saved = []
        for up in files:
            raw = await up.read()
            try:
                filename, mime, size = save_upload(topic_dir, up.filename or "upload", raw)
            except UploadError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            rec = db.add_upload(
                topic_id=topic_id,
                filename=filename,
                original_name=up.filename or filename,
                mime_type=mime,
                size_bytes=size,
            )
            saved.append(rec)
        return {"uploads": saved}

    @app.get("/api/topics/{topic_id}/uploads/{upload_id}/download")
    def download_upload(
        topic_id: str,
        upload_id: str,
        user: dict[str, Any] = Depends(current_user),
    ) -> FileResponse:
        topic = db.get_topic(topic_id, user["id"])
        if not topic:
            raise HTTPException(status_code=404, detail="Topic not found.")
        rec = db.get_upload(upload_id, topic_id)
        if not rec:
            raise HTTPException(status_code=404, detail="Upload not found.")
        uploads_root = (cfg.users_dir / user["id"] / "topics" / topic_id / "uploads").resolve()
        target = (uploads_root / rec["filename"]).resolve()
        try:
            target.relative_to(uploads_root)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid upload path.") from exc
        if not target.is_file():
            raise HTTPException(status_code=404, detail="Uploaded file not found on disk.")
        safe_dl_name = Path(rec.get("original_name") or rec["filename"]).name
        return FileResponse(
            target,
            media_type=rec.get("mime_type") or "application/octet-stream",
            filename=safe_dl_name,
            headers={
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @app.delete("/api/topics/{topic_id}/uploads/{upload_id}", dependencies=[Depends(require_csrf)])
    def delete_upload(
        topic_id: str,
        upload_id: str,
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, bool]:
        topic = db.get_topic(topic_id, user["id"])
        if not topic:
            raise HTTPException(status_code=404, detail="Topic not found.")
        deleted = db.delete_upload(upload_id, topic_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Upload not found.")
        topic_dir = ensure_topic_workspace(
            cfg.users_dir,
            user["id"],
            topic_id,
            topic_title=topic["title"],
            topic_description=topic["description"],
            topic_level=topic.get("level") or DEFAULT_STUDY_LEVEL,
        )
        (topic_dir / "uploads" / deleted["filename"]).unlink(missing_ok=True)
        return {"ok": True}

    @app.delete("/api/topics/{topic_id}/artifacts/{slug}", dependencies=[Depends(require_csrf)])
    def delete_artifact(
        topic_id: str,
        slug: str,
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, Any]:
        topic = db.get_topic(topic_id, user["id"])
        if not topic:
            raise HTTPException(status_code=404, detail="Topic not found.")
        topic_dir = ensure_topic_workspace(
            cfg.users_dir,
            user["id"],
            topic_id,
            topic_title=topic["title"],
            topic_description=topic["description"],
            topic_level=topic.get("level") or DEFAULT_STUDY_LEVEL,
        )
        if not _delete_topic_artifact(topic_dir, slug, require_practice_test=False):
            raise HTTPException(status_code=404, detail="Artifact not found.")
        return {"ok": True, "slug": slug, "artifacts": discover_artifacts(topic_dir)}

    @app.delete("/api/topics/{topic_id}/practice-tests/{slug}", dependencies=[Depends(require_csrf)])
    def delete_practice_test(
        topic_id: str,
        slug: str,
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, Any]:
        topic = db.get_topic(topic_id, user["id"])
        if not topic:
            raise HTTPException(status_code=404, detail="Topic not found.")
        topic_dir = ensure_topic_workspace(
            cfg.users_dir,
            user["id"],
            topic_id,
            topic_title=topic["title"],
            topic_description=topic["description"],
            topic_level=topic.get("level") or DEFAULT_STUDY_LEVEL,
        )
        if not _delete_topic_artifact(topic_dir, slug, require_practice_test=True):
            raise HTTPException(status_code=404, detail="Practice test not found.")
        return {"ok": True, "slug": slug, "artifacts": discover_artifacts(topic_dir)}

    @app.patch("/api/topics/{topic_id}/turns/{turn_id}", dependencies=[Depends(require_csrf)])
    def patch_turn(
        topic_id: str,
        turn_id: str,
        body: TurnUpdateRequest,
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, Any]:
        turn = db.set_turn_pinned(topic_id, turn_id, user["id"], body.is_pinned)
        if not turn:
            raise HTTPException(status_code=404, detail="Turn not found.")
        return {"turn": turn}

    @app.get("/api/topics/{topic_id}/export")
    def export_topic(
        request: Request,
        topic_id: str,
        export_format: str = Query(default="md", alias="format"),
        pinned_only: bool = Query(default=False),
        user: dict[str, Any] = Depends(current_user),
    ) -> Response:
        topic = db.get_topic(topic_id, user["id"])
        if not topic:
            raise HTTPException(status_code=404, detail="Topic not found.")
        turns = db.list_turns(topic_id, pinned_only=pinned_only)
        uploads = db.list_uploads(topic_id)
        today = today_iso_in_tz(resolve_request_tz(request))
        slug = _slugify_filename(topic["title"], fallback=topic_id)
        suffix = "-pinned" if pinned_only else ""
        fmt = (export_format or "md").strip().lower()
        if fmt == "json":
            payload = {
                "schema_version": 1,
                "app": "study",
                "exported_at": utc_now(),
                "pinned_only": pinned_only,
                "user": {"id": user["id"], "email": user["email"]},
                "data": {
                    "topic": topic,
                    "turns": turns,
                    "uploads": uploads,
                },
            }
            return Response(
                content=json.dumps(payload, indent=2, ensure_ascii=False),
                media_type="application/json; charset=utf-8",
                headers={
                    "Content-Disposition": f'attachment; filename="study-{slug}{suffix}-{today}.json"',
                    "Cache-Control": "no-store",
                    "X-Content-Type-Options": "nosniff",
                },
            )
        if fmt != "md":
            raise HTTPException(status_code=400, detail="Unsupported export format. Use 'md' or 'json'.")
        md_content = _render_topic_markdown(topic, turns, uploads, pinned_only=pinned_only)
        return Response(
            content=md_content,
            media_type="text/markdown; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="study-{slug}{suffix}-{today}.md"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @app.get("/api/export")
    def export_user_data(
        request: Request,
        export_format: str = Query(default="json", alias="format"),
        user: dict[str, Any] = Depends(current_user),
    ) -> Response:
        if (export_format or "json").strip().lower() != "json":
            raise HTTPException(status_code=400, detail="Unsupported export format. Use 'json'.")
        topics = db.list_topics(user["id"])
        exported_topics = []
        for t in topics:
            exported_topics.append({
                **t,
                "turns": db.list_turns(t["id"]),
                "uploads": db.list_uploads(t["id"]),
            })
        today = today_iso_in_tz(resolve_request_tz(request))
        payload = {
            "schema_version": 1,
            "app": "study",
            "exported_at": utc_now(),
            "user": {"id": user["id"], "email": user["email"]},
            "data": {"topics": exported_topics},
        }
        return Response(
            content=json.dumps(payload, indent=2, ensure_ascii=False),
            media_type="application/json; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="study-export-{today}.json"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @app.post("/api/topics/{topic_id}/cancel", dependencies=[Depends(require_csrf)])
    async def cancel_turn(
        topic_id: str,
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, bool]:
        topic = db.get_topic(topic_id, user["id"])
        if not topic:
            raise HTTPException(status_code=404, detail="Topic not found.")
        canceled = await agent_runner.cancel(topic_id)
        return {"canceled": canceled}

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
                    detail="Monthly token limit reached for this account. Ask your Study Studio admin to raise the limit.",
                )
            if mem_usd_lim > 0 and used_usd >= mem_usd_lim:
                raise HTTPException(
                    status_code=429,
                    detail=f"Monthly API budget (${mem_usd_lim:.2f}) reached for this account. Ask your admin to raise the limit.",
                )

        if app_tok_lim > 0 or app_usd_lim > 0:
            app_usage = db.app_monthly_member_usage()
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

    def _stream_topic_turn(
        *,
        user: dict[str, Any],
        topic: dict[str, Any],
        topic_dir: Path,
        display_prompt: str,
        effective_prompt: str,
        attachments: list[str],
        model: str,
        effort: str,
        on_complete: Callable[[], str | None] | None = None,
    ) -> StreamingResponse:
        topic_id = topic["id"]
        topic_level = normalize_study_level(topic.get("level"))
        turn = db.create_turn(
            topic_id=topic_id,
            user_prompt=display_prompt,
            attachments=attachments,
            model=model,
            effort=effort,
            level=topic_level,
        )

        async def event_stream() -> AsyncIterator[str]:
            yield _sse(
                "turn_started",
                {"turn_id": turn["id"], "display_prompt": display_prompt, "attachments": attachments},
            )
            deltas: list[str] = []
            steps: list[dict[str, Any]] = []
            conv_id = topic["agy_conversation_id"]
            final_status = "ERROR"
            final_response = ""
            final_error = ""
            usage_obj: dict[str, Any] = {}
            duration_s = 0.0

            try:
                async for ev in agent_runner.run_turn(
                    turn_id=turn["id"],
                    user_id=user["id"],
                    user_role=user["role"],
                    topic_id=topic_id,
                    topic_dir=topic_dir,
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
                            db.update_topic(topic_id, user["id"], agy_conversation_id=conv_id)
                        yield _sse("init", {"conversation_id": conv_id, "model": ev.get("model", model)})
                    elif etype == "delta":
                        text = str(ev.get("text") or "")
                        deltas.append(text)
                        yield _sse("delta", {"text": text})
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
                        yield _sse("step", {"step": step})
                    elif etype == "error":
                        final_error = str(ev.get("error") or "Agent error.")
                        final_status = "ERROR"
                        yield _sse("error", {"error": final_error})
                    elif etype == "result":
                        if ev.get("conversation_id"):
                            conv_id = ev["conversation_id"]
                            db.update_topic(topic_id, user["id"], agy_conversation_id=conv_id)
                        final_status = str(ev.get("status") or "SUCCESS")
                        final_response = str(ev.get("response") or "".join(deltas))
                        final_error = str(ev.get("error") or "")
                        raw_usage = ev.get("usage") or {}
                        if ev.get("usage_is_cumulative"):
                            prior = db.topic_token_totals(topic_id, exclude_turn_id=turn["id"])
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
                yield _sse("error", {"error": final_error})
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

            open_artifact_path: str | None = None
            if on_complete is not None:
                try:
                    open_artifact_path = on_complete()
                except Exception as exc:  # noqa: BLE001
                    sentry_sdk.capture_exception(exc)

            artifacts = discover_artifacts(topic_dir)
            artifact_token = signer.sign_artifact_scope(user["id"], topic_id)
            done_payload: dict[str, Any] = {
                "turn_id": turn["id"],
                "status": final_status,
                "model": model,
                "response": final_response or "".join(deltas),
                "error": final_error,
                "steps": steps,
                "usage": usage_obj,
                "duration_seconds": duration_s,
                "artifacts": artifacts,
                "artifact_token": artifact_token,
            }
            if open_artifact_path:
                done_payload["open_artifact_path"] = open_artifact_path
            yield _sse("done", done_payload)

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/topics/{topic_id}/turns", dependencies=[Depends(require_csrf)])
    async def create_turn_stream(
        topic_id: str,
        body: TurnCreateRequest,
        user: dict[str, Any] = Depends(current_user),
    ) -> StreamingResponse:
        prompt_text = body.prompt.strip()
        if not prompt_text:
            raise HTTPException(status_code=400, detail="Prompt cannot be empty.")

        topic = db.get_topic(topic_id, user["id"])
        if not topic:
            raise HTTPException(status_code=404, detail="Topic not found.")
        if agent_runner.is_running(topic_id):
            raise HTTPException(status_code=409, detail="Another turn is already running in this topic.")

        _check_member_budget(user)

        known_files = {u["filename"] for u in db.list_uploads(topic_id)}
        attachments = [name for name in body.attachments if name in known_files]

        model = _resolve_model(user, body.model, topic["model"], "chat")
        effort = (body.effort if body.effort is not None else topic["effort"]) or "high"
        topic_level = normalize_study_level(topic.get("level"))
        topic_dir = ensure_topic_workspace(
            cfg.users_dir,
            user["id"],
            topic_id,
            topic_title=topic["title"],
            topic_description=topic["description"],
            topic_level=topic_level,
        )

        is_first_turn = not bool(topic["agy_conversation_id"])
        prev_level = db.last_turn_level(topic_id)
        level_changed = bool(prev_level and prev_level != topic_level)
        effective_prompt = build_turn_prompt(
            prompt_text,
            attachments,
            body.artifact_context,
            topic_title=topic["title"] if is_first_turn else "",
            topic_description=topic["description"] if is_first_turn else "",
            topic_level=topic_level,
            level_changed=level_changed,
        )
        return _stream_topic_turn(
            user=user,
            topic=topic,
            topic_dir=topic_dir,
            display_prompt=prompt_text,
            effective_prompt=effective_prompt,
            attachments=attachments,
            model=model,
            effort=effort,
        )

    @app.post("/api/topics/{topic_id}/tests/generate", dependencies=[Depends(require_csrf)])
    async def generate_practice_test(
        topic_id: str,
        body: PracticeTestCreateRequest,
        user: dict[str, Any] = Depends(current_user),
    ) -> StreamingResponse:
        topic = db.get_topic(topic_id, user["id"])
        if not topic:
            raise HTTPException(status_code=404, detail="Topic not found.")
        if agent_runner.is_running(topic_id):
            raise HTTPException(status_code=409, detail="Another turn is already running in this topic.")

        _check_member_budget(user)

        question_count = max(3, min(15, int(body.question_count or 5)))
        model = _resolve_model(user, body.model, topic["model"], "test_generate")
        effort = (body.effort if body.effort is not None else topic["effort"]) or "high"
        topic_level = normalize_study_level(topic.get("level"))
        topic_dir = ensure_topic_workspace(
            cfg.users_dir,
            user["id"],
            topic_id,
            topic_title=topic["title"],
            topic_description=topic["description"],
            topic_level=topic_level,
        )

        slug, test_number = next_practice_test_slug(topic_dir)
        test_dir = topic_dir / "artifacts" / slug
        test_dir.mkdir(parents=True, exist_ok=True)

        prior_slugs = list_prior_test_paths(topic_dir, exclude_slug=slug)
        upload_filenames = [u["filename"] for u in db.list_uploads(topic_id)]
        is_first_turn = not bool(topic["agy_conversation_id"])

        display_prompt, effective_prompt = build_generate_test_prompts(
            slug=slug,
            test_number=test_number,
            question_count=question_count,
            difficulty=body.difficulty,
            question_mix=body.question_mix,
            focus=body.focus,
            topic_title=topic["title"],
            topic_description=topic["description"],
            topic_level=topic_level,
            is_first_turn=is_first_turn,
            prior_slugs=prior_slugs,
            upload_filenames=upload_filenames,
        )

        def _finalize() -> str | None:
            meta = finalize_generated_test(topic_dir, slug, test_number)
            if meta is not None:
                return f"artifacts/{slug}/index.html"
            if test_dir.is_dir() and not (test_dir / "index.html").is_file():
                shutil.rmtree(test_dir, ignore_errors=True)
            return None

        return _stream_topic_turn(
            user=user,
            topic=topic,
            topic_dir=topic_dir,
            display_prompt=display_prompt,
            effective_prompt=effective_prompt,
            attachments=[],
            model=model,
            effort=effort,
            on_complete=_finalize,
        )

    @app.post("/api/topics/{topic_id}/tests/{slug}/retake", dependencies=[Depends(require_csrf)])
    def retake_practice_test(
        topic_id: str,
        slug: str,
        body: PracticeTestRetakeRequest,
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, Any]:
        if not is_valid_practice_test_slug(slug):
            raise HTTPException(status_code=400, detail="Invalid practice test identifier.")

        topic = db.get_topic(topic_id, user["id"])
        if not topic:
            raise HTTPException(status_code=404, detail="Topic not found.")

        topic_dir = ensure_topic_workspace(
            cfg.users_dir,
            user["id"],
            topic_id,
            topic_title=topic["title"],
            topic_description=topic["description"],
            topic_level=topic.get("level") or DEFAULT_STUDY_LEVEL,
        )

        try:
            new_slug, meta = create_retake_test(topic_dir, slug, mode=body.mode)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        return {
            "slug": new_slug,
            "path": f"artifacts/{new_slug}/index.html",
            "title": meta["title"],
            "question_count": meta["test_meta"]["question_count"],
            "mode": (body.mode or "missed").strip().lower(),
            "source_slug": slug,
            "artifacts": discover_artifacts(topic_dir),
            "artifact_token": signer.sign_artifact_scope(user["id"], topic_id),
        }

    @app.post("/api/topics/{topic_id}/tests/{slug}/submit", dependencies=[Depends(require_csrf)])
    async def submit_practice_test(
        topic_id: str,
        slug: str,
        body: PracticeTestSubmitRequest,
        user: dict[str, Any] = Depends(current_user),
    ) -> StreamingResponse:
        if not is_valid_practice_test_slug(slug):
            raise HTTPException(status_code=400, detail="Invalid practice test identifier.")

        topic = db.get_topic(topic_id, user["id"])
        if not topic:
            raise HTTPException(status_code=404, detail="Topic not found.")
        if agent_runner.is_running(topic_id):
            raise HTTPException(status_code=409, detail="Another turn is already running in this topic.")

        _check_member_budget(user)

        model = _resolve_model(user, body.model, topic["model"], "test_grade")
        effort = (body.effort if body.effort is not None else topic["effort"]) or "high"
        topic_level = normalize_study_level(topic.get("level"))
        topic_dir = ensure_topic_workspace(
            cfg.users_dir,
            user["id"],
            topic_id,
            topic_title=topic["title"],
            topic_description=topic["description"],
            topic_level=topic_level,
        )

        known_files = {u["filename"] for u in db.list_uploads(topic_id)}
        attached_photos: list[str] = []
        seen_photos: set[str] = set()

        try:
            if body.retry:
                test_data, submission = load_test_and_submission(topic_dir, slug)
                for ans in (submission.get("answers") or {}).values():
                    for fname in (ans or {}).get("photos") or []:
                        if fname in known_files and fname not in seen_photos:
                            seen_photos.add(fname)
                            attached_photos.append(fname)
            else:
                cleaned_answers: dict[str, dict[str, Any]] = {}
                for qid, payload in body.answers.items():
                    valid_photos: list[str] = []
                    for fname in payload.photos:
                        if fname in known_files:
                            valid_photos.append(fname)
                            if fname not in seen_photos:
                                seen_photos.add(fname)
                                attached_photos.append(fname)
                    cleaned_answers[str(qid)] = {
                        "choice": payload.choice.strip(),
                        "text": payload.text.strip(),
                        "photos": valid_photos,
                    }
                test_data, submission = save_submission_and_mark_grading(topic_dir, slug, cleaned_answers)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=400, detail=f"Invalid practice test data: {exc}") from exc

        display_prompt, effective_prompt = build_grade_test_prompts(
            slug=slug,
            test_data=test_data,
            submission=submission,
            attached_photos=attached_photos,
            is_retry=body.retry,
        )

        def _finalize() -> str | None:
            meta = finalize_graded_test(topic_dir, slug)
            return f"artifacts/{slug}/index.html" if meta is not None else None

        return _stream_topic_turn(
            user=user,
            topic=topic,
            topic_dir=topic_dir,
            display_prompt=display_prompt,
            effective_prompt=effective_prompt,
            attachments=attached_photos,
            model=model,
            effort=effort,
            on_complete=_finalize,
        )

    def _resolve_usage_month(month: str | None) -> str:
        if not month:
            return current_month_prefix()
        clean = month.strip()
        if not _MONTH_RE.match(clean):
            raise HTTPException(status_code=400, detail="Invalid month format. Expected YYYY-MM.")
        return clean

    @app.get("/api/usage/summary")
    @app.get("/api/admin/usage")
    def admin_usage(
        month: str | None = Query(default=None),
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, Any]:
        if user["role"] != "admin":
            raise HTTPException(status_code=403, detail="Admin access required.")
        active_month = _resolve_usage_month(month)
        return {
            "month": active_month,
            "available_months": db.list_usage_months(),
            "users": db.all_users_monthly_usage(active_month),
            "app_api_usage": db.app_monthly_member_usage(active_month),
            "limits": cfg.effective_limits(),
            "model_defaults": {
                k: v for k, v in cfg.effective_model_defaults().items() if not k.startswith("_")
            },
        }

    @app.get("/api/usage/export")
    def admin_usage_export(
        month: str | None = Query(default=None),
        user: dict[str, Any] = Depends(current_user),
    ) -> Response:
        if user["role"] != "admin":
            raise HTTPException(status_code=403, detail="Admin access required.")
        active_month = _resolve_usage_month(month)
        users_usage = db.all_users_monthly_usage(active_month)
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow([
            "month",
            "email",
            "name",
            "role",
            "turns",
            "input_tokens",
            "output_tokens",
            "thinking_tokens",
            "cache_read_tokens",
            "estimated_cost_usd",
        ])
        for u in users_usage:
            writer.writerow([
                active_month,
                u["email"],
                u["name"],
                u["role"],
                u["turns"],
                u["input_tokens"],
                u["output_tokens"],
                u["thinking_tokens"],
                u["cache_read_tokens"],
                f"{float(u.get('estimated_cost_usd') or 0.0):.2f}",
            ])
        return Response(
            content=buf.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="study-usage-{active_month}.csv"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )


    return app
