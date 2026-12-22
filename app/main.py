from __future__ import annotations

import json
import shutil
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import sentry_sdk
from fastapi import Depends, FastAPI, File, HTTPException, Request, Response, UploadFile
from fastapi.responses import HTMLResponse, StreamingResponse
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
from app.config import Settings, load_settings
from app.db import Database
from app.prompts import build_turn_prompt, ensure_topic_workspace
from app.uploads import UploadError, discover_artifacts, save_upload

ADMIN_MODELS: tuple[tuple[str, str], ...] = (
    ("gemini-4-neon-high", "Gemini Neon (High)"),
    ("gemini-4-neon-xhigh", "Gemini Neon (Extra High)"),
    ("gemini-4-neon-medium", "Gemini Neon (Medium)"),
    ("gemini-helium-high", "Gemini Helium (High)"),
    ("gemini-helium-xhigh", "Gemini Helium (Extra High)"),
    ("gemini-4-carbon-high", "Gemini Carbon (High)"),
    ("gemini-4-hydrogen-high", "Gemini Hydrogen (High)"),
    ("gemini-pro-orchestrator-neon", "Orchestrator (Neon)"),
)

MEMBER_MODELS: tuple[tuple[str, str], ...] = (
    ("gemini-4-neon-high", "Gemini Neon (High)"),
    ("gemini-4-neon-xhigh", "Gemini Neon (Extra High)"),
    ("gemini-4-neon-medium", "Gemini Neon (Medium)"),
    ("gemini-4-carbon-high", "Gemini Carbon (High)"),
    ("gemini-4-hydrogen-high", "Gemini Hydrogen (High)"),
    ("gemini-3.8-flash-high", "Gemini 3.8 Flash (High)"),
)


class GoogleAuthRequest(BaseModel):
    credential: str


class TopicCreateRequest(BaseModel):
    title: str
    description: str = ""
    model: str = ""
    effort: str = ""


class TopicUpdateRequest(BaseModel):
    title: str | None = None
    description: str | None = None
    model: str | None = None
    effort: str | None = None


class TurnCreateRequest(BaseModel):
    prompt: str
    attachments: list[str] = []
    artifact_context: str = ""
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
                if user and cfg.role_for_email(user["email"]):
                    _touch_activity(cfg)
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
            "memberDefaultModel": cfg.member_default_model,
            "memberDefaultEffort": cfg.member_default_effort,
            "adminDefaultModel": cfg.admin_default_model,
            "adminDefaultEffort": cfg.admin_default_effort,
            "sentryDsn": cfg.sentry_frontend_dsn,
            "sentryEnvironment": cfg.sentry_environment,
            "sentryRelease": cfg.sentry_release,
        })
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

    @app.get("/api/me")
    def get_me(user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
        usage = db.user_monthly_usage(user["id"])
        return {
            "user": user,
            "usage": usage,
            "monthly_limit": cfg.member_monthly_token_limit if user["role"] == "member" else 0,
            "default_model": cfg.admin_default_model if user["role"] == "admin" else cfg.member_default_model,
            "default_effort": cfg.admin_default_effort if user["role"] == "admin" else cfg.member_default_effort,
            "available_models": [
                {"id": mid, "label": label}
                for mid, label in (ADMIN_MODELS if user["role"] == "admin" else MEMBER_MODELS)
            ],
        }

    @app.get("/api/topics")
    def list_topics(user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
        return {"topics": db.list_topics(user["id"])}

    @app.post("/api/topics", dependencies=[Depends(require_csrf)])
    def create_topic(
        body: TopicCreateRequest,
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, Any]:
        default_model = cfg.admin_default_model if user["role"] == "admin" else cfg.member_default_model
        default_effort = cfg.admin_default_effort if user["role"] == "admin" else cfg.member_default_effort
        topic = db.create_topic(
            user_id=user["id"],
            title=body.title,
            description=body.description,
            model=body.model or default_model,
            effort=body.effort or default_effort,
        )
        ensure_topic_workspace(
            cfg.users_dir,
            user["id"],
            topic["id"],
            topic_title=topic["title"],
            topic_description=topic["description"],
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
        topic = db.update_topic(
            topic_id,
            user["id"],
            title=body.title,
            description=body.description,
            model=body.model,
            effort=body.effort,
        )
        if not topic:
            raise HTTPException(status_code=404, detail="Topic not found.")
        ensure_topic_workspace(
            cfg.users_dir,
            user["id"],
            topic_id,
            topic_title=topic["title"],
            topic_description=topic["description"],
        )
        return {"topic": topic}

    @app.delete("/api/topics/{topic_id}", dependencies=[Depends(require_csrf)])
    def delete_topic(
        topic_id: str,
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, bool]:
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
        topic_dir = ensure_topic_workspace(cfg.users_dir, user["id"], topic_id)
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
        topic_dir = ensure_topic_workspace(cfg.users_dir, user["id"], topic_id)
        (topic_dir / "uploads" / deleted["filename"]).unlink(missing_ok=True)
        return {"ok": True}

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

        if user["role"] == "member" and cfg.member_monthly_token_limit > 0:
            usage = db.user_monthly_usage(user["id"])
            used = usage["input_tokens"] + usage["output_tokens"]
            if used >= cfg.member_monthly_token_limit:
                raise HTTPException(
                    status_code=429,
                    detail="Monthly token limit reached for this account. Ask Caleb to raise the limit.",
                )

        known_files = {u["filename"] for u in db.list_uploads(topic_id)}
        attachments = [name for name in body.attachments if name in known_files]

        model = (body.model if body.model is not None else topic["model"]) or ""
        effort = (body.effort if body.effort is not None else topic["effort"]) or "high"
        topic_dir = ensure_topic_workspace(
            cfg.users_dir,
            user["id"],
            topic_id,
            topic_title=topic["title"],
            topic_description=topic["description"],
        )

        turn = db.create_turn(
            topic_id=topic_id,
            user_prompt=prompt_text,
            attachments=attachments,
            model=model,
            effort=effort,
        )
        is_first_turn = not bool(topic["agy_conversation_id"])
        effective_prompt = build_turn_prompt(
            prompt_text,
            attachments,
            body.artifact_context,
            topic_title=topic["title"] if is_first_turn else "",
            topic_description=topic["description"] if is_first_turn else "",
        )

        async def event_stream() -> AsyncIterator[str]:
            yield _sse("turn_started", {"turn_id": turn["id"], "attachments": attachments})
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

            artifacts = discover_artifacts(topic_dir)
            artifact_token = signer.sign_artifact_scope(user["id"], topic_id)
            yield _sse(
                "done",
                {
                    "turn_id": turn["id"],
                    "status": final_status,
                    "response": final_response or "".join(deltas),
                    "error": final_error,
                    "steps": steps,
                    "usage": usage_obj,
                    "duration_seconds": duration_s,
                    "artifacts": artifacts,
                    "artifact_token": artifact_token,
                },
            )

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/api/usage/summary")
    @app.get("/api/admin/usage")
    def admin_usage(user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
        if user["role"] != "admin":
            raise HTTPException(status_code=403, detail="Admin access required.")
        return {"users": db.all_users_monthly_usage()}


    return app
