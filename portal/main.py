from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from portal.auth import (
    SESSION_COOKIE,
    SESSION_MAX_AGE,
    AuthError,
    SessionSigner,
    verify_google_credential,
    verify_sync_token,
)
from portal.config import Settings, load_settings
from portal.feedback_store import FeedbackStore, FeedbackValidationError
from portal.store import AppConfigStore, ConfigSnapshot, ConfigValidationError, ConflictError
from portal.vm import GCEVMController, VMController, probe_health_urls

logger = logging.getLogger("wake_hub.portal")

STATIC_DIR = Path(__file__).resolve().parent / "static"

CSP_HEADER = (
    "default-src 'self'; "
    "script-src 'self' https://accounts.google.com/gsi/client https://accounts.google.com/gsi/; "
    "style-src 'self' 'unsafe-inline' https://accounts.google.com/gsi/style; "
    "frame-src https://accounts.google.com/gsi/; "
    "connect-src 'self' https://accounts.google.com/gsi/; "
    "img-src 'self' https://*.googleusercontent.com data:; "
    "base-uri 'self'; "
    "form-action 'self'; "
    "frame-ancestors 'none'"
)


class GoogleAuthRequest(BaseModel):
    credential: str


class AdminConfigUpdateRequest(BaseModel):
    generation: str | None = None
    apps: dict[str, Any]


class InternalFeedbackIngestRequest(BaseModel):
    events: list[dict[str, Any]]


class FeedbackPatchRequest(BaseModel):
    status: str | None = None
    severity: str | None = None
    category: str | None = None
    admin_notes: str | None = None


class FeedbackBulkRequest(BaseModel):
    ids: list[str]
    status: str


def create_app(
    *,
    settings: Settings | None = None,
    store: AppConfigStore | None = None,
    feedback_store: FeedbackStore | None = None,
    vm: VMController | None = None,
    health_prober: Callable[[dict[str, str], float], dict[str, bool]] | None = None,
    google_verifier: Callable[[str, str], dict[str, str]] | None = None,
) -> FastAPI:
    cfg = settings or load_settings()
    cfg.validate_runtime()

    config_store = store or AppConfigStore(
        gcs_bucket=cfg.gcs_bucket,
        gcs_object=cfg.gcs_object,
        local_path=cfg.local_config_file,
        cache_ttl_sec=cfg.config_cache_ttl_sec,
    )
    fb_store = feedback_store or FeedbackStore(
        gcs_bucket=cfg.gcs_bucket,
        gcs_object=cfg.gcs_feedback_object,
        local_path=cfg.effective_local_feedback_file,
        cache_ttl_sec=min(cfg.config_cache_ttl_sec, 15.0),
    )
    vm_ctrl: VMController = vm or GCEVMController(cfg.vm_project, cfg.vm_zone, cfg.vm_instance)
    prober = health_prober or probe_health_urls
    verifier = google_verifier or verify_google_credential
    signer = SessionSigner(cfg.app_secret_key)

    app = FastAPI(title=cfg.hub_title, docs_url=None, redoc_url=None)
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Content-Security-Policy", CSP_HEADER)
        return response

    def require_csrf(request: Request) -> None:
        if request.headers.get("X-Requested-With") == "WakeHub":
            return
        origin = (request.headers.get("Origin") or "").rstrip("/")
        allowed = {cfg.public_origin}
        if not cfg.secure_cookies:
            allowed.update({"http://127.0.0.1:8080", "http://localhost:8080"})
        if origin and origin in allowed:
            return
        raise HTTPException(status_code=403, detail="Missing required request origin header.")

    def _is_authorized(email: str, snap: ConfigSnapshot) -> bool:
        return cfg.is_super_admin(email) or snap.is_user_in_any_app(email)

    def _session_payload(user: dict[str, str], snap: ConfigSnapshot) -> dict[str, Any]:
        is_super = cfg.is_super_admin(user["email"])
        payload: dict[str, Any] = {
            "user": user,
            "is_super_admin": is_super,
            "apps": snap.apps_for_user(user["email"]),
        }
        if is_super:
            try:
                payload["feedback_counts"] = fb_store.summary_counts()
            except Exception:
                logger.exception("Failed to read feedback summary counts")
                payload["feedback_counts"] = {
                    "new": 0,
                    "open": 0,
                    "user_requests_open": 0,
                    "total": 0,
                }
        return payload

    def current_session(
        request: Request, response: Response
    ) -> tuple[dict[str, str], ConfigSnapshot]:
        snap = config_store.load()
        raw = request.cookies.get(SESSION_COOKIE)
        if raw:
            claims = signer.verify_session(raw)
            if claims and _is_authorized(claims["email"], snap):
                return claims, snap
            response.delete_cookie(SESSION_COOKIE, path="/")
        if not cfg.secure_cookies and cfg.dev_bypass_email:
            email = cfg.dev_bypass_email
            if _is_authorized(email, snap):
                return {"email": email, "name": email.split("@")[0], "picture": ""}, snap
        raise HTTPException(status_code=401, detail="Sign in required.")

    def require_super_admin(
        session: tuple[dict[str, str], ConfigSnapshot] = Depends(current_session),
    ) -> tuple[dict[str, str], ConfigSnapshot]:
        user, snap = session
        if not cfg.is_super_admin(user["email"]):
            raise HTTPException(status_code=403, detail="Super-admin access required.")
        return user, snap

    @app.get("/healthz")
    @app.get("/api/health")
    def healthz() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/")
    def index_page() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "index.html",
            media_type="text/html; charset=utf-8",
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/admin")
    def admin_page() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "admin.html",
            media_type="text/html; charset=utf-8",
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/feedback")
    def feedback_page() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "feedback.html",
            media_type="text/html; charset=utf-8",
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/public-config")
    def public_config() -> dict[str, Any]:
        return {
            "hub_title": cfg.hub_title,
            "google_oauth_client_id": cfg.google_oauth_client_id,
        }

    @app.post("/api/auth/google")
    def auth_google(body: GoogleAuthRequest, response: Response) -> dict[str, Any]:
        try:
            profile = verifier(body.credential, cfg.google_oauth_client_id)
        except AuthError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

        snap = config_store.load(force_refresh=True)
        if not _is_authorized(profile["email"], snap):
            raise HTTPException(
                status_code=403, detail="This Google account is not on the allowlist."
            )

        token = signer.sign_session(profile["email"], profile["name"], profile["picture"])
        response.set_cookie(
            key=SESSION_COOKIE,
            value=token,
            max_age=SESSION_MAX_AGE,
            httponly=True,
            secure=cfg.secure_cookies,
            samesite="lax",
            path="/",
        )
        return _session_payload(profile, snap)

    @app.post("/api/auth/logout", dependencies=[Depends(require_csrf)])
    def auth_logout(response: Response) -> dict[str, bool]:
        response.delete_cookie(SESSION_COOKIE, path="/")
        return {"ok": True}

    @app.get("/api/me")
    def api_me(
        session: tuple[dict[str, str], ConfigSnapshot] = Depends(current_session),
    ) -> dict[str, Any]:
        user, snap = session
        return _session_payload(user, snap)

    @app.get("/api/status")
    def api_status(
        session: tuple[dict[str, str], ConfigSnapshot] = Depends(current_session),
    ) -> dict[str, Any]:
        user, snap = session
        is_super = cfg.is_super_admin(user["email"])
        try:
            vm_status = vm_ctrl.get_status()
        except Exception as exc:
            logger.exception("Failed to check VM status")
            raise HTTPException(status_code=502, detail="Unable to query VM status.") from exc

        if is_super:
            target_keys = list(snap.apps.keys())
        else:
            target_keys = [item["key"] for item in snap.apps_for_user(user["email"])]

        health_map: dict[str, dict[str, bool]] = {key: {"healthy": False} for key in target_keys}
        if vm_status == "RUNNING" and target_keys:
            urls = {key: snap.apps[key]["health_url"] for key in target_keys}
            results = prober(urls, cfg.health_probe_timeout_sec)
            for key, ok in results.items():
                health_map[key] = {"healthy": bool(ok)}

        return {"vm_status": vm_status, "apps": health_map}

    @app.post("/api/wake", dependencies=[Depends(require_csrf)])
    def api_wake(
        session: tuple[dict[str, str], ConfigSnapshot] = Depends(current_session),
    ) -> dict[str, str]:
        _user, _snap = session
        try:
            vm_status = vm_ctrl.start()
        except RuntimeError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        except Exception as exc:
            logger.exception("Failed to start VM")
            raise HTTPException(status_code=502, detail="Unable to start VM.") from exc
        return {"vm_status": vm_status}

    @app.get("/api/admin/config")
    def admin_get_config(
        session: tuple[dict[str, str], ConfigSnapshot] = Depends(require_super_admin),
    ) -> dict[str, Any]:
        _user, _ = session
        snap = config_store.load(force_refresh=True)
        return {
            "version": snap.doc.get("version", 1),
            "updated_at": snap.doc.get("updated_at", ""),
            "updated_by": snap.doc.get("updated_by", ""),
            "generation": snap.generation,
            "super_admins": sorted(cfg.super_admin_emails),
            "apps": snap.apps,
        }

    @app.put("/api/admin/config", dependencies=[Depends(require_csrf)])
    def admin_put_config(
        body: AdminConfigUpdateRequest,
        session: tuple[dict[str, str], ConfigSnapshot] = Depends(require_super_admin),
    ) -> dict[str, Any]:
        user, _ = session
        try:
            snap = config_store.save(
                apps=body.apps,
                updated_by=user["email"],
                expected_generation=body.generation,
            )
        except ConfigValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except ConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

        return {
            "version": snap.doc.get("version", 1),
            "updated_at": snap.doc.get("updated_at", ""),
            "updated_by": snap.doc.get("updated_by", ""),
            "generation": snap.generation,
            "super_admins": sorted(cfg.super_admin_emails),
            "apps": snap.apps,
        }

    @app.get("/internal/allowlists")
    def internal_allowlists(request: Request, response: Response) -> Any:
        if not verify_sync_token(request.headers.get("Authorization"), cfg.sync_token):
            raise HTTPException(status_code=401, detail="Invalid sync token.")
        snap = config_store.load(force_refresh=True)
        if request.headers.get("If-None-Match") == snap.etag:
            return Response(status_code=304, headers={"ETag": snap.etag})
        response.headers["ETag"] = snap.etag
        response.headers["Cache-Control"] = "no-store"
        return snap.allowlists_payload()

    @app.post("/internal/feedback")
    def internal_ingest_feedback(
        body: InternalFeedbackIngestRequest, request: Request
    ) -> dict[str, Any]:
        if not verify_sync_token(request.headers.get("Authorization"), cfg.sync_token):
            raise HTTPException(status_code=401, detail="Invalid sync token.")
        try:
            counts = fb_store.ingest_batch(body.events)
        except FeedbackValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, **counts}

    @app.get("/internal/feedback")
    def internal_list_feedback(
        request: Request,
        status: str = "",
        app_key: str = "",
        category: str = "",
        trigger: str = "",
        limit: int = 0,
    ) -> dict[str, Any]:
        if not verify_sync_token(request.headers.get("Authorization"), cfg.sync_token):
            raise HTTPException(status_code=401, detail="Invalid sync token.")
        items, counts = fb_store.list_items(
            status=status,
            app_key=app_key,
            category=category,
            trigger=trigger,
            limit=max(0, min(limit, 500)),
            force_refresh=True,
        )
        return {"items": items, "counts": counts}

    @app.get("/api/admin/feedback")
    def admin_list_feedback(
        status: str = "",
        app_key: str = "",
        category: str = "",
        trigger: str = "",
        session: tuple[dict[str, str], ConfigSnapshot] = Depends(require_super_admin),
    ) -> dict[str, Any]:
        _user, snap = session
        items, counts = fb_store.list_items(
            status=status,
            app_key=app_key,
            category=category,
            trigger=trigger,
            force_refresh=True,
        )
        app_names = {key: entry["name"] for key, entry in snap.apps.items()}
        return {"items": items, "counts": counts, "app_names": app_names}

    @app.patch("/api/admin/feedback/{item_id}", dependencies=[Depends(require_csrf)])
    def admin_patch_feedback(
        item_id: str,
        body: FeedbackPatchRequest,
        session: tuple[dict[str, str], ConfigSnapshot] = Depends(require_super_admin),
    ) -> dict[str, Any]:
        _user, _ = session
        try:
            updated = fb_store.update_item(
                item_id,
                status=body.status,
                severity=body.severity,
                category=body.category,
                admin_notes=body.admin_notes,
            )
        except FeedbackValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if updated is None:
            raise HTTPException(status_code=404, detail="Feedback item not found.")
        return {"item": updated, "counts": fb_store.load().detailed_counts()}

    @app.post("/api/admin/feedback/bulk", dependencies=[Depends(require_csrf)])
    def admin_bulk_feedback(
        body: FeedbackBulkRequest,
        session: tuple[dict[str, str], ConfigSnapshot] = Depends(require_super_admin),
    ) -> dict[str, Any]:
        _user, _ = session
        try:
            updated = fb_store.bulk_update(body.ids, status=body.status)
        except FeedbackValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, "updated": updated, "counts": fb_store.load().detailed_counts()}

    @app.delete("/api/admin/feedback/{item_id}", dependencies=[Depends(require_csrf)])
    def admin_delete_feedback(
        item_id: str,
        session: tuple[dict[str, str], ConfigSnapshot] = Depends(require_super_admin),
    ) -> dict[str, Any]:
        _user, _ = session
        removed = fb_store.delete_item(item_id)
        if not removed:
            raise HTTPException(status_code=404, detail="Feedback item not found.")
        return {"ok": True, "counts": fb_store.load().detailed_counts()}

    return app


def _build_default_app() -> FastAPI:
    return create_app()


app = _build_default_app()
