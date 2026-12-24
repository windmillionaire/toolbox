from __future__ import annotations

import re
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, Response

from app.auth import TokenSigner
from app.config import Settings
from app.practice_tests import (
    is_valid_practice_test_slug,
    render_existing_practice_test_html,
)

ALLOWED_TOP_DIRS = frozenset({"artifacts", "uploads"})
_BODY_CLOSE_RE = re.compile(r"</body\s*>", re.IGNORECASE)
_ARTIFACT_PRINT_BRIDGE = (
    '<script>(function(){window.addEventListener("message",function(e){'
    'if(e.data&&e.data.type==="study-studio:print"){window.print();}'
    "});})();</script>"
)


def _inject_print_bridge(html: str) -> str:
    if "study-studio:print" in html:
        return html
    if _BODY_CLOSE_RE.search(html):
        return _BODY_CLOSE_RE.sub(lambda m: f"{_ARTIFACT_PRINT_BRIDGE}{m.group(0)}", html, count=1)
    return html + _ARTIFACT_PRINT_BRIDGE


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
    def serve_artifact_file(token: str, rel_path: str) -> Response:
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

        response: Response
        if (
            rel.parts[0] == "artifacts"
            and len(rel.parts) >= 2
            and candidate.name == "index.html"
            and is_valid_practice_test_slug(rel.parts[1])
        ):
            live_html = render_existing_practice_test_html(candidate.parent, rel.parts[1])
            response = HTMLResponse(live_html) if live_html is not None else FileResponse(candidate)
        elif rel.parts[0] == "artifacts" and candidate.suffix.lower() == ".html":
            raw_html = candidate.read_text(encoding="utf-8", errors="replace")
            response = HTMLResponse(_inject_print_bridge(raw_html))
        else:
            response = FileResponse(candidate)

        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["Content-Security-Policy"] = csp
        return response

    return app
