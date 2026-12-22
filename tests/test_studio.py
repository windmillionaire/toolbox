from __future__ import annotations

import json
from collections.abc import AsyncIterator
from io import BytesIO
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from PIL import Image

from app.artifact_server import create_artifact_app
from app.auth import SESSION_COOKIE, TokenSigner
from app.config import Settings
from app.main import create_studio_app
from app.prompts import build_turn_prompt


class FakeAgentRunner:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def is_running(self, topic_id: str) -> bool:
        return False

    async def cancel(self, topic_id: str) -> bool:
        return False

    async def run_turn(
        self,
        *,
        turn_id: str,
        user_id: str,
        user_role: str,
        topic_id: str,
        topic_dir: Path,
        prompt: str,
        conversation_id: str = "",
        model: str = "",
        effort: str = "high",
    ) -> AsyncIterator[dict[str, Any]]:
        self.calls.append({
            "user_id": user_id,
            "user_role": user_role,
            "topic_id": topic_id,
            "prompt": prompt,
            "conversation_id": conversation_id,
            "model": model,
            "effort": effort,
        })
        yield {"type": "init", "conversation_id": conversation_id or "conv-123", "model": model or "default"}
        yield {
            "type": "step",
            "step": {"index": 1, "state": "DONE", "tool": "read_file", "detail": "uploads/exam.jpg", "duration": 0.2, "has_error": False},
        }
        art_dir = topic_dir / "artifacts" / "exam-review"
        art_dir.mkdir(parents=True, exist_ok=True)
        (art_dir / "index.html").write_text("<h1>Exam Review</h1>", encoding="utf-8")
        (art_dir / "meta.json").write_text(
            json.dumps({"title": "Exam Review", "summary": "Missed concepts breakdown", "kind": "test-review"}),
            encoding="utf-8",
        )
        yield {"type": "delta", "text": "Here is what went wrong on **Problem 2**."}
        yield {
            "type": "result",
            "conversation_id": conversation_id or "conv-123",
            "status": "SUCCESS",
            "response": "Here is what went wrong on **Problem 2**.",
            "error": "",
            "usage": {"input_tokens": 1200, "output_tokens": 350, "thinking_tokens": 200, "cache_read_tokens": 500},
            "duration_seconds": 2.4,
        }


def make_settings(tmp_path: Path, *, member_limit: int = 0) -> Settings:
    data_dir = tmp_path / "data"
    (data_dir / "users").mkdir(parents=True, exist_ok=True)
    return Settings(
        root_dir=tmp_path,
        data_dir=data_dir,
        study_origin="https://study.cwright.esq",
        artifact_origin="https://artifacts.cwright.esq",
        wake_origin="https://wake.cwright.esq",
        google_oauth_client_id="test-client-id.apps.googleusercontent.com",
        app_secret_key="test-secret-key-not-for-prod",
        admin_emails=frozenset({"admin@example.com"}),
        member_emails=frozenset({"son@example.com", "daughter@example.com"}),
        gemini_api_key="test-key",
        member_default_model="neon",
        member_default_effort="high",
        admin_default_model="",
        admin_default_effort="high",
        member_monthly_token_limit=member_limit,
        admin_gemini_dir=tmp_path / "admin-gemini",
        agent_image="study-agent:latest",
        sandbox_network="study_sandbox_net",
        activity_touch_path=tmp_path / "last-active",
        dev_bypass_email="",
    )


def auth_cookie(settings: Settings, db_user: dict[str, Any]) -> dict[str, str]:
    signer = TokenSigner(settings.app_secret_key)
    return {SESSION_COOKIE: signer.sign_session(db_user["id"], db_user["email"], db_user["role"])}


def make_jpeg(w: int, h: int) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (w, h), color=(40, 80, 120)).save(buf, format="JPEG")
    return buf.getvalue()


def test_auth_allowlist_and_csrf(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    app = create_studio_app(settings, runner=FakeAgentRunner())
    client = TestClient(app)

    assert client.get("/healthz").json() == {"ok": True}
    assert client.get("/api/me").status_code == 401
    assert settings.role_for_email("ADMIN@EXAMPLE.COM") == "admin"
    assert settings.role_for_email("son@example.com") == "member"
    assert settings.role_for_email("stranger@example.com") is None

    from app.db import Database
    db = Database(settings.db_path)
    son = db.upsert_user(email="son@example.com", name="Son", role="member")
    cookies = auth_cookie(settings, son)

    assert client.get("/api/me", cookies=cookies).status_code == 200
    assert client.post("/api/topics", json={"title": "Calc"}, cookies=cookies).status_code == 403
    res = client.post(
        "/api/topics",
        json={"title": "Calc"},
        cookies=cookies,
        headers={"X-Requested-With": "StudyStudio"},
    )
    assert res.status_code == 200
    assert res.json()["topic"]["title"] == "Calc"


def test_user_isolation_and_admin_usage(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    app = create_studio_app(settings, runner=FakeAgentRunner())
    client = TestClient(app)

    from app.db import Database
    db = Database(settings.db_path)
    admin = db.upsert_user(email="admin@example.com", name="Caleb", role="admin")
    son = db.upsert_user(email="son@example.com", name="Son", role="member")
    daughter = db.upsert_user(email="daughter@example.com", name="Daughter", role="member")

    hdrs = {"X-Requested-With": "StudyStudio"}
    t_res = client.post("/api/topics", json={"title": "Physics"}, cookies=auth_cookie(settings, son), headers=hdrs)
    topic_id = t_res.json()["topic"]["id"]

    assert client.get(f"/api/topics/{topic_id}", cookies=auth_cookie(settings, daughter)).status_code == 404
    assert client.delete(f"/api/topics/{topic_id}", cookies=auth_cookie(settings, daughter), headers=hdrs).status_code == 404

    assert client.get("/api/admin/usage", cookies=auth_cookie(settings, son)).status_code == 403
    usage_res = client.get("/api/admin/usage", cookies=auth_cookie(settings, admin))
    assert usage_res.status_code == 200
    assert len(usage_res.json()["users"]) == 3


def test_uploads_streaming_turn_artifacts_and_preview_isolation(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, member_limit=2000)
    runner = FakeAgentRunner()
    studio_client = TestClient(create_studio_app(settings, runner=runner))
    artifact_client = TestClient(create_artifact_app(settings))

    from app.db import Database
    db = Database(settings.db_path)
    son = db.upsert_user(email="son@example.com", name="Son", role="member")
    cookies = auth_cookie(settings, son)
    hdrs = {"X-Requested-With": "StudyStudio"}

    topic_id = studio_client.post("/api/topics", json={"title": "Exam 2"}, cookies=cookies, headers=hdrs).json()["topic"]["id"]

    bad = studio_client.post(
        f"/api/topics/{topic_id}/uploads",
        files=[("files", ("bad.exe", b"mz", "application/octet-stream"))],
        cookies=cookies,
        headers=hdrs,
    )
    assert bad.status_code == 400

    big_jpg = make_jpeg(3200, 1800)
    up = studio_client.post(
        f"/api/topics/{topic_id}/uploads",
        files=[("files", ("../../Exam Page 1.jpg", big_jpg, "image/jpeg"))],
        cookies=cookies,
        headers=hdrs,
    )
    assert up.status_code == 200
    uploaded_name = up.json()["uploads"][0]["filename"]
    assert "/" not in uploaded_name and ".." not in uploaded_name

    saved_path = settings.users_dir / son["id"] / "topics" / topic_id / "uploads" / uploaded_name
    with Image.open(saved_path) as im:
        assert max(im.size) <= 2400

    turn_resp = studio_client.post(
        f"/api/topics/{topic_id}/turns",
        json={"prompt": "Review this test with me", "attachments": [uploaded_name]},
        cookies=cookies,
        headers=hdrs,
    )
    assert turn_resp.status_code == 200
    body = turn_resp.text
    assert "event: done" in body
    assert "Exam Review" in body
    assert len(runner.calls) == 1
    assert f"uploads/{uploaded_name}" in runner.calls[0]["prompt"]
    assert runner.calls[0]["user_role"] == "member"

    detail = studio_client.get(f"/api/topics/{topic_id}", cookies=cookies).json()
    assert detail["topic"]["agy_conversation_id"] == "conv-123"
    assert len(detail["artifacts"]) == 1
    art_path = detail["artifacts"][0]["path"]
    token = detail["artifact_token"]

    preview = artifact_client.get(f"/p/{token}/{art_path}")
    assert preview.status_code == 200
    assert "<h1>Exam Review</h1>" in preview.text
    assert preview.headers["x-content-type-options"] == "nosniff"
    assert "frame-ancestors https://study.cwright.esq" in preview.headers["content-security-policy"]

    img_preview = artifact_client.get(f"/p/{token}/uploads/{uploaded_name}")
    assert img_preview.status_code == 200

    assert artifact_client.get(f"/p/{token}/AGENTS.md").status_code == 403
    assert artifact_client.get(f"/p/{token}/artifacts/../../AGENTS.md").status_code in {400, 403, 404}
    assert artifact_client.get(f"/p/invalid-token/{art_path}").status_code == 403

    assert settings.activity_touch_path.exists()

    r2 = studio_client.post(
        f"/api/topics/{topic_id}/turns",
        json={"prompt": "Follow up", "artifact_context": "Preset: Asymptote (1/x^2), quiz score 2/3"},
        cookies=cookies,
        headers=hdrs,
    )
    assert r2.status_code == 200
    assert "[Current study tool state: Preset: Asymptote (1/x^2), quiz score 2/3]" in runner.calls[1]["prompt"]
    r3 = studio_client.post(
        f"/api/topics/{topic_id}/turns",
        json={"prompt": "Over budget"},
        cookies=cookies,
        headers=hdrs,
    )
    assert r3.status_code == 429


def test_build_turn_prompt() -> None:
    assert build_turn_prompt("hi", []) == "hi"
    out = build_turn_prompt("review", ["p1.jpg", "notes.pdf"])
    assert "uploads/p1.jpg" in out and "uploads/notes.pdf" in out and out.endswith("review")


def test_build_turn_prompt_with_artifact_context() -> None:
    assert build_turn_prompt("hi", [], "   ") == "hi"
    only_ctx = build_turn_prompt("why does this fail?", [], "Tab: Jump\n  x = 2.01")
    assert only_ctx == "[Current study tool state: Tab: Jump x = 2.01]\n\nwhy does this fail?"
    both = build_turn_prompt("check", ["exam.jpg"], "x" * 700)
    assert "uploads/exam.jpg" in both
    assert f"[Current study tool state: {'x' * 600}]" in both
    assert both.endswith("check")
    with_topic = build_turn_prompt(
        "Help me research this topic",
        [],
        topic_title="New Deal",
        topic_description="Focus on WPA and FDIC",
    )
    assert "[Topic: New Deal — Notes: Focus on WPA and FDIC]" in with_topic
    assert with_topic.endswith("Help me research this topic")


class CumulativeAgentRunner(FakeAgentRunner):
    def __init__(self) -> None:
        super().__init__()
        self._cum = {"input_tokens": 0, "output_tokens": 0, "thinking_tokens": 0, "cache_read_tokens": 0}

    async def run_turn(
        self,
        *,
        turn_id: str,
        user_id: str,
        user_role: str,
        topic_id: str,
        topic_dir: Path,
        prompt: str,
        conversation_id: str = "",
        model: str = "",
        effort: str = "high",
    ) -> AsyncIterator[dict[str, Any]]:
        deltas = (
            {"input_tokens": 40_000, "output_tokens": 20_000, "thinking_tokens": 4_000, "cache_read_tokens": 40_000}
            if not conversation_id
            else {"input_tokens": 4_000, "output_tokens": 1_000, "thinking_tokens": 400, "cache_read_tokens": 35_000}
        )
        for k, v in deltas.items():
            self._cum[k] += v
        yield {"type": "init", "conversation_id": conversation_id or "conv-cum", "model": model or "gemini-4-neon-high"}
        yield {
            "type": "result",
            "conversation_id": conversation_id or "conv-cum",
            "status": "SUCCESS",
            "response": "ok",
            "error": "",
            "usage": dict(self._cum),
            "usage_is_cumulative": bool(conversation_id),
            "duration_seconds": 3.0,
        }


def test_cumulative_usage_delta_and_cost_estimation(tmp_path: Path) -> None:
    from app.db import Database, estimate_turn_cost_usd

    settings = make_settings(tmp_path)
    app = create_studio_app(settings, runner=CumulativeAgentRunner())
    client = TestClient(app)

    db = Database(settings.db_path)
    admin = db.upsert_user(email="admin@example.com", name="Caleb", role="admin")
    son = db.upsert_user(email="son@example.com", name="Son", role="member")
    hdrs = {"X-Requested-With": "StudyStudio"}

    t_res = client.post(
        "/api/topics",
        json={"title": "History", "model": "gemini-4-neon-high"},
        cookies=auth_cookie(settings, son),
        headers=hdrs,
    )
    topic_id = t_res.json()["topic"]["id"]

    for msg in ("turn 1", "turn 2", "turn 3"):
        r = client.post(
            f"/api/topics/{topic_id}/turns",
            json={"prompt": msg},
            cookies=auth_cookie(settings, son),
            headers=hdrs,
        )
        assert r.status_code == 200

    turns = db.list_turns(topic_id)
    assert [t["input_tokens"] for t in turns] == [40_000, 4_000, 4_000]
    assert [t["output_tokens"] for t in turns] == [20_000, 1_000, 1_000]
    assert [t["cache_read_tokens"] for t in turns] == [40_000, 35_000, 35_000]

    usage = client.get("/api/usage/summary", cookies=auth_cookie(settings, admin)).json()["users"]
    son_row = next(u for u in usage if u["email"] == "son@example.com")
    assert son_row["turns"] == 3
    assert son_row["input_tokens"] == 48_000
    assert son_row["output_tokens"] == 22_000
    assert son_row["cache_read_tokens"] == 110_000
    # 48k*3 + 22k*15 + 110k*0.15 = 0.144 + 0.330 + 0.0165 = 0.4905 -> 0.49
    assert son_row["estimated_cost_usd"] == 0.49

    assert round(estimate_turn_cost_usd("gemini-4-hydrogen-high", 1_000_000, 1_000_000, 1_000_000), 3) == 9.075
    assert round(estimate_turn_cost_usd("gemini-4-carbon-high", 1_000_000, 1_000_000, 1_000_000), 2) == 24.20
