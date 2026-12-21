from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

from app.auth import TokenSigner
from app.config import Settings

ALLOWED_TOP_DIRS = frozenset({"artifacts", "uploads"})


def create_artifact_app(settings: Settings) -> FastAPI:
    app = FastAPI(title="Study Studio Artifact Preview", docs_url=None, redoc_url=None)
    signer = TokenSigner(settings.app_secret_key)
    frame_ancestors = " ".join(
        dict.fromkeys([
            settings.study_origin,
            "http://127.0.0.1:8080",
            "http://localhost:8080",
        ])
    )
    csp = (
        "default-src 'self' 'unsafe-inline' 'unsafe-eval' data: blob: "
        "https://cdn.jsdelivr.net https://unpkg.com; "
        f"frame-ancestors {frame_ancestors};"
    )

    @app.get("/healthz")
    def healthz() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/p/{token}/{rel_path:path}")
    def serve_artifact_file(token: str, rel_path: str) -> FileResponse:
        scope = signer.verify_artifact_scope(token)
        if not scope:
            raise HTTPException(status_code=403, detail="Invalid or expired preview link.")
        user_id, topic_id = scope

        rel = Path(rel_path)
        if rel.is_absolute() or ".." in rel.parts or not rel.parts:
            raise HTTPException(status_code=400, detail="Invalid path.")
        if rel.parts[0] not in ALLOWED_TOP_DIRS:
            raise HTTPException(status_code=403, detail="Access restricted to artifacts and uploads.")
        if any(part.startswith(".") for part in rel.parts):
            raise HTTPException(status_code=403, detail="Hidden files are not served.")

        topic_root = (settings.users_dir / user_id / "topics" / topic_id).resolve()
        candidate = (topic_root / rel).resolve()
        try:
            candidate.relative_to(topic_root)
        except ValueError as exc:
            raise HTTPException(status_code=403, detail="Path escapes topic workspace.") from exc

        if candidate.is_dir():
            candidate = candidate / "index.html"
        if not candidate.is_file():
            raise HTTPException(status_code=404, detail="Artifact file not found.")

        response = FileResponse(candidate)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["Content-Security-Policy"] = csp
        return response

    return app
