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


def make_settings(
    tmp_path: Path,
    *,
    member_limit: int = 0,
    admin_auth_mode: str = "antigravity",
    app_secret_key: str = "test-secret-key-not-for-prod",
    study_origin: str = "https://study.example.com",
    dev_bypass_email: str = "",
) -> Settings:
    data_dir = tmp_path / "data"
    (data_dir / "users").mkdir(parents=True, exist_ok=True)
    return Settings(
        root_dir=tmp_path,
        data_dir=data_dir,
        study_origin=study_origin,
        artifact_origin="https://artifacts.example.com",
        wake_origin="https://wake.example.com",
        google_oauth_client_id="test-client-id.apps.googleusercontent.com",
        app_secret_key=app_secret_key,
        admin_emails=frozenset({"admin@example.com"}),
        member_emails=frozenset({"son@example.com", "daughter@example.com"}),
        gemini_api_key="test-key",
        member_default_model="neon",
        member_default_effort="high",
        admin_default_model="",
        admin_default_effort="high",
        member_monthly_token_limit=member_limit,
        admin_gemini_dir=tmp_path / "admin-gemini",
        admin_auth_mode=admin_auth_mode,
        agent_image="study-agent:latest",
        sandbox_network="study_sandbox_net",
        activity_touch_path=tmp_path / "last-active",
        dev_bypass_email=dev_bypass_email,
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
    admin = db.upsert_user(email="admin@example.com", name="Admin", role="admin")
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
    assert "study-studio:print" in preview.text
    assert preview.headers["x-content-type-options"] == "nosniff"
    assert "frame-ancestors https://study.example.com" in preview.headers["content-security-policy"]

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
    admin = db.upsert_user(email="admin@example.com", name="Admin", role="admin")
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

    assert round(estimate_turn_cost_usd("gemini-helium-high", 1_000_000, 1_000_000, 1_000_000), 3) == 9.075
    assert round(estimate_turn_cost_usd("gemini-4-hydrogen-high", 1_000_000, 1_000_000, 1_000_000), 3) == 9.075
    assert round(estimate_turn_cost_usd("gemini-4-carbon-high", 1_000_000, 1_000_000, 1_000_000), 2) == 24.20


class PracticeTestAgentRunner(FakeAgentRunner):
    def __init__(self) -> None:
        super().__init__()
        self.running = False
        self.fail_next_write = False

    def is_running(self, topic_id: str) -> bool:
        return self.running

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
        conv_id = conversation_id or "conv-pt-1"
        yield {"type": "init", "conversation_id": conv_id, "model": model or "default"}

        if self.fail_next_write:
            self.fail_next_write = False
            yield {
                "type": "result",
                "conversation_id": conv_id,
                "status": "ERROR",
                "response": "",
                "error": "Simulated agent interruption",
                "usage": {},
                "duration_seconds": 0.5,
            }
            return

        if "test.json`" in prompt and "Generate Practice Test #" in prompt:
            import re

            m = re.search(r"Write ONLY the JSON file `artifacts/(practice-test-\d+)/test\.json`", prompt)
            assert m is not None
            slug = m.group(1)
            test_dir = topic_dir / "artifacts" / slug
            test_dir.mkdir(parents=True, exist_ok=True)
            (test_dir / "test.json").write_text(
                json.dumps({
                    "title": f"Practice Test ({slug})",
                    "instructions": "Show all steps.",
                    "estimated_minutes": 15,
                    "questions": [
                        {
                            "id": "q1",
                            "type": "multiple_choice",
                            "points": 10,
                            "topic_tag": "u-sub",
                            "prompt": "Evaluate $\\int 2x\\cos(x^2)\\,dx$.",
                            "choices": [
                                {"id": "A", "text": "$\\sin(x^2)+C$"},
                                {"id": "B", "text": "$-\\sin(x^2)+C$"},
                            ],
                            "answer_key": "A",
                            "rubric": "SECRET_RUBRIC_Q1",
                        },
                        {
                            "id": "q2",
                            "type": "free_response",
                            "points": 20,
                            "topic_tag": "partial fractions",
                            "prompt": "Integrate $\\frac{1}{x^2-1}$.",
                            "answer_key": "SECRET_KEY_Q2",
                            "rubric": "SECRET_RUBRIC_Q2",
                        },
                    ],
                }),
                encoding="utf-8",
            )
            reply = f"Created {slug}."
        elif "results.json`" in prompt and "Grade the student's submission" in prompt:
            import re

            m = re.search(r"artifacts/(practice-test-\d+)/results\.json", prompt)
            assert m is not None
            slug = m.group(1)
            test_dir = topic_dir / "artifacts" / slug
            (test_dir / "results.json").write_text(
                json.dumps({
                    "summary": "Great u-sub, small sign mistake on partial fractions.",
                    "strengths": ["u-sub"],
                    "focus_areas": ["partial fractions"],
                    "questions": [
                        {
                            "id": "q1",
                            "earned_points": 10,
                            "max_points": 10,
                            "status": "correct",
                            "feedback": "Spot on.",
                            "solution": "Let $u=x^2$.",
                        },
                        {
                            "id": "q2",
                            "earned_points": 14,
                            "max_points": 20,
                            "status": "partial",
                            "feedback": "Good setup in your photo, flipped sign on $B$.",
                            "solution": "$\\frac{1}{2}\\ln|\\frac{x-1}{x+1}|+C$.",
                        },
                    ],
                }),
                encoding="utf-8",
            )
            reply = "Graded: 24/30 (80%)."
        else:
            reply = "Regular reply."

        yield {"type": "delta", "text": reply}
        yield {
            "type": "result",
            "conversation_id": conv_id,
            "status": "SUCCESS",
            "response": reply,
            "error": "",
            "usage": {"input_tokens": 500, "output_tokens": 150, "thinking_tokens": 0, "cache_read_tokens": 0},
            "duration_seconds": 1.2,
        }


def test_practice_test_generate_submit_with_photo_grade_and_retry(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    runner = PracticeTestAgentRunner()
    studio_client = TestClient(create_studio_app(settings, runner=runner))
    artifact_client = TestClient(create_artifact_app(settings))

    from app.db import Database
    db = Database(settings.db_path)
    son = db.upsert_user(email="son@example.com", name="Son", role="member")
    cookies = auth_cookie(settings, son)
    hdrs = {"X-Requested-With": "StudyStudio"}

    topic_id = studio_client.post(
        "/api/topics",
        json={"title": "Calculus II", "description": "Integration techniques"},
        cookies=cookies,
        headers=hdrs,
    ).json()["topic"]["id"]

    # 1. Generate Practice Test #1
    gen1 = studio_client.post(
        f"/api/topics/{topic_id}/tests/generate",
        json={"question_count": 5, "difficulty": "exam", "question_mix": "mixed"},
        cookies=cookies,
        headers=hdrs,
    )
    assert gen1.status_code == 200
    assert "event: done" in gen1.text
    assert '"open_artifact_path": "artifacts/practice-test-1/index.html"' in gen1.text

    detail1 = studio_client.get(f"/api/topics/{topic_id}", cookies=cookies).json()
    assert detail1["topic"]["agy_conversation_id"] == "conv-pt-1"
    assert len(detail1["artifacts"]) == 1
    pt1 = detail1["artifacts"][0]
    assert pt1["kind"] == "practice-test"
    assert pt1["test_meta"]["status"] == "ready"
    assert pt1["test_meta"]["question_count"] == 2
    assert pt1["test_meta"]["total_points"] == 30

    # Verify rendered HTML hides answer keys & rubrics before grading
    token = detail1["artifact_token"]
    html1 = artifact_client.get(f"/p/{token}/{pt1['path']}")
    assert html1.status_code == 200
    assert "SECRET_RUBRIC_Q1" not in html1.text
    assert "SECRET_KEY_Q2" not in html1.text

    # 2. Upload a handwritten-work photo and submit Practice Test #1
    up = studio_client.post(
        f"/api/topics/{topic_id}/uploads",
        files=[("files", ("q2-work.jpg", make_jpeg(800, 600), "image/jpeg"))],
        cookies=cookies,
        headers=hdrs,
    )
    photo_name = up.json()["uploads"][0]["filename"]

    # Simulate a failed grading run first to verify retry resilience
    runner.fail_next_write = True
    sub_fail = studio_client.post(
        f"/api/topics/{topic_id}/tests/practice-test-1/submit",
        json={
            "answers": {
                "q1": {"choice": "A", "text": "", "photos": []},
                "q2": {"choice": "", "text": "See photo", "photos": [photo_name, "nonexistent.jpg"]},
            }
        },
        cookies=cookies,
        headers=hdrs,
    )
    assert sub_fail.status_code == 200
    detail_failed = studio_client.get(f"/api/topics/{topic_id}", cookies=cookies).json()
    assert detail_failed["artifacts"][0]["test_meta"]["status"] == "grading_failed"

    # Retry grading using saved submission (re-attaches valid photo, drops nonexistent.jpg)
    sub_ok = studio_client.post(
        f"/api/topics/{topic_id}/tests/practice-test-1/submit",
        json={"retry": True},
        cookies=cookies,
        headers=hdrs,
    )
    assert sub_ok.status_code == 200
    assert f"uploads/{photo_name}" in runner.calls[-1]["prompt"]
    assert "nonexistent.jpg" not in runner.calls[-1]["prompt"]
    assert runner.calls[-1]["conversation_id"] == "conv-pt-1"

    detail_graded = studio_client.get(f"/api/topics/{topic_id}", cookies=cookies).json()
    pt1_graded = detail_graded["artifacts"][0]
    assert pt1_graded["test_meta"]["status"] == "graded"
    assert pt1_graded["test_meta"]["percent"] == 80
    assert pt1_graded["test_meta"]["earned_points"] == 24
    assert pt1_graded["test_meta"]["total_points"] == 30

    # Graded HTML now includes results & worked solutions
    html_graded = artifact_client.get(f"/p/{detail_graded['artifact_token']}/{pt1_graded['path']}")
    assert html_graded.status_code == 200
    assert "Good setup in your photo" in html_graded.text
    assert "SECRET_RUBRIC_Q1" in html_graded.text

    # 3. Generate Practice Test #2 — should reference prior test #1 and custom focus
    gen2 = studio_client.post(
        f"/api/topics/{topic_id}/tests/generate",
        json={"question_count": 4, "difficulty": "challenge", "focus": "partial fractions"},
        cookies=cookies,
        headers=hdrs,
    )
    assert gen2.status_code == 200
    assert '"open_artifact_path": "artifacts/practice-test-2/index.html"' in gen2.text
    assert "artifacts/practice-test-1/test.json" in runner.calls[-1]["prompt"]
    assert "partial fractions" in runner.calls[-1]["prompt"]

    # 4. Failed generation cleans up empty test directory
    runner.fail_next_write = True
    gen3_fail = studio_client.post(
        f"/api/topics/{topic_id}/tests/generate",
        json={"question_count": 5},
        cookies=cookies,
        headers=hdrs,
    )
    assert gen3_fail.status_code == 200
    assert not (settings.users_dir / son["id"] / "topics" / topic_id / "artifacts" / "practice-test-3").exists()

    # 5. Validation & concurrency guards
    assert studio_client.post(
        f"/api/topics/{topic_id}/tests/not-a-test/submit",
        json={"answers": {}},
        cookies=cookies,
        headers=hdrs,
    ).status_code == 400
    assert studio_client.post(
        f"/api/topics/{topic_id}/tests/practice-test-99/submit",
        json={"answers": {}},
        cookies=cookies,
        headers=hdrs,
    ).status_code == 404

    runner.running = True
    assert studio_client.post(
        f"/api/topics/{topic_id}/tests/generate",
        json={"question_count": 5},
        cookies=cookies,
        headers=hdrs,
    ).status_code == 409
    assert studio_client.post(
        f"/api/topics/{topic_id}/tests/practice-test-1/submit",
        json={"answers": {}},
        cookies=cookies,
        headers=hdrs,
    ).status_code == 409


def test_topic_levels_memory_mid_conversation_update_and_migration(tmp_path: Path) -> None:
    import sqlite3

    settings = make_settings(tmp_path)

    # Create a legacy DB without level/default_level columns to verify safe migration
    with sqlite3.connect(settings.db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE users (
                id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, name TEXT NOT NULL DEFAULT '',
                role TEXT NOT NULL, picture TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL
            );
            CREATE TABLE topics (
                id TEXT PRIMARY KEY, user_id TEXT NOT NULL, title TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '', agy_conversation_id TEXT NOT NULL DEFAULT '',
                model TEXT NOT NULL DEFAULT '', effort TEXT NOT NULL DEFAULT 'high',
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            CREATE TABLE turns (
                id TEXT PRIMARY KEY, topic_id TEXT NOT NULL, user_prompt TEXT NOT NULL,
                attachments_json TEXT NOT NULL DEFAULT '[]', response_md TEXT NOT NULL DEFAULT '',
                steps_json TEXT NOT NULL DEFAULT '[]', status TEXT NOT NULL DEFAULT 'RUNNING',
                error TEXT NOT NULL DEFAULT '', model TEXT NOT NULL DEFAULT '',
                effort TEXT NOT NULL DEFAULT '', input_tokens INTEGER NOT NULL DEFAULT 0,
                output_tokens INTEGER NOT NULL DEFAULT 0, thinking_tokens INTEGER NOT NULL DEFAULT 0,
                cache_read_tokens INTEGER NOT NULL DEFAULT 0, duration_seconds REAL NOT NULL DEFAULT 0.0,
                created_at TEXT NOT NULL
            );
            """
        )

    runner = PracticeTestAgentRunner()
    client = TestClient(create_studio_app(settings, runner=runner))

    from app.db import Database
    db = Database(settings.db_path)
    son = db.upsert_user(email="son@example.com", name="Son", role="member")
    cookies = auth_cookie(settings, son)
    hdrs = {"X-Requested-With": "StudyStudio"}

    # Initial default level is college and available_levels lists all 5 presets
    me = client.get("/api/me", cookies=cookies).json()
    assert me["default_level"] == "college"
    assert [lvl["id"] for lvl in me["available_levels"]] == [
        "elementary", "middle", "high_school", "college", "graduate"
    ]

    # Creating a topic at high_school remembers that level for the user
    t1 = client.post(
        "/api/topics",
        json={"title": "Algebra II", "level": "high_school"},
        cookies=cookies,
        headers=hdrs,
    ).json()["topic"]
    assert t1["level"] == "high_school"
    assert client.get("/api/me", cookies=cookies).json()["default_level"] == "high_school"

    agents_md = (settings.users_dir / son["id"] / "topics" / t1["id"] / "AGENTS.md").read_text(encoding="utf-8")
    assert "Target level: High School" in agents_md

    # First turn includes topic level; patching mid-conversation to elementary notifies on next turn
    r1 = client.post(
        f"/api/topics/{t1['id']}/turns",
        json={"prompt": "Explain factoring"},
        cookies=cookies,
        headers=hdrs,
    )
    assert r1.status_code == 200
    assert "Level: High School" in runner.calls[0]["prompt"]

    patched = client.patch(
        f"/api/topics/{t1['id']}",
        json={"level": "elementary"},
        cookies=cookies,
        headers=hdrs,
    ).json()["topic"]
    assert patched["level"] == "elementary"
    assert client.get("/api/me", cookies=cookies).json()["default_level"] == "elementary"

    r2 = client.post(
        f"/api/topics/{t1['id']}/turns",
        json={"prompt": "Try simpler"},
        cookies=cookies,
        headers=hdrs,
    )
    assert r2.status_code == 200
    assert "[Target level updated to: Elementary" in runner.calls[1]["prompt"]

    # Practice test prompt reflects updated level
    gen = client.post(
        f"/api/topics/{t1['id']}/tests/generate",
        json={"question_count": 4, "difficulty": "exam"},
        cookies=cookies,
        headers=hdrs,
    )
    assert gen.status_code == 200
    assert "Target student level: Elementary" in runner.calls[2]["prompt"]

    # Creating another topic without specifying level inherits remembered 'elementary'
    t2 = client.post(
        "/api/topics",
        json={"title": "Fractions"},
        cookies=cookies,
        headers=hdrs,
    ).json()["topic"]
    assert t2["level"] == "elementary"


def test_runtime_secret_guard_and_admin_api_key_mode(tmp_path: Path) -> None:
    import pytest

    from app.db import Database
    from app.main import MEMBER_MODELS

    insecure_https = make_settings(tmp_path, app_secret_key="dev-insecure-change-me")
    with pytest.raises(RuntimeError, match="APP_SECRET_KEY"):
        insecure_https.validate_runtime()

    local_http = make_settings(
        tmp_path,
        app_secret_key="dev-insecure-change-me",
        study_origin="http://127.0.0.1:8080",
    )
    local_http.validate_runtime()

    api_key_settings = make_settings(tmp_path, admin_auth_mode="api_key")
    api_key_settings.validate_runtime()
    client = TestClient(create_studio_app(api_key_settings, runner=FakeAgentRunner()))
    db = Database(api_key_settings.db_path)
    admin = db.upsert_user(email="admin@example.com", name="Admin", role="admin")

    me = client.get("/api/me", cookies=auth_cookie(api_key_settings, admin)).json()
    assert [m["id"] for m in me["available_models"]] == [mid for mid, _ in MEMBER_MODELS]
    assert me["default_model"] == "neon"

    # HTTPS + dev bypass email must be rejected by validate_runtime()
    bypass_https = make_settings(tmp_path, dev_bypass_email="admin@example.com")
    with pytest.raises(RuntimeError, match="STUDY_DEV_BYPASS_EMAIL"):
        bypass_https.validate_runtime()

    # create_topic inherits the same fallback default model in api_key mode
    hdrs = {"X-Requested-With": "StudyStudio"}
    created = client.post(
        "/api/topics",
        json={"title": "Chemistry"},
        cookies=auth_cookie(api_key_settings, admin),
        headers=hdrs,
    ).json()["topic"]
    assert created["model"] == "neon"

    # Concurrent turn guard on /turns and cancel-on-delete
    class _BusyRunner(FakeAgentRunner):
        def __init__(self) -> None:
            super().__init__()
            self.canceled_topics: list[str] = []

        def is_running(self, topic_id: str) -> bool:
            return True

        async def cancel(self, topic_id: str) -> bool:
            self.canceled_topics.append(topic_id)
            return True

    busy_runner = _BusyRunner()
    busy_client = TestClient(create_studio_app(api_key_settings, runner=busy_runner))
    conflict = busy_client.post(
        f"/api/topics/{created['id']}/turns",
        json={"prompt": "Concurrent message"},
        cookies=auth_cookie(api_key_settings, admin),
        headers=hdrs,
    )
    assert conflict.status_code == 409

    deleted = busy_client.delete(
        f"/api/topics/{created['id']}",
        cookies=auth_cookie(api_key_settings, admin),
        headers=hdrs,
    )
    assert deleted.status_code == 200
    assert busy_runner.canceled_topics == [created["id"]]


def test_allowlist_file_live_reload_role_update_and_fallback(tmp_path: Path) -> None:
    import time

    from app.db import Database

    allowlist_path = tmp_path / "study-allowlist.json"
    allowlist_path.write_text(
        json.dumps({"admins": ["admin@example.com"], "members": ["student@example.com"]}),
        encoding="utf-8",
    )

    from dataclasses import replace

    base = make_settings(tmp_path)
    missing_cfg = replace(
        base,
        admin_emails=frozenset({"fallback-admin@example.com"}),
        member_emails=frozenset(),
        allowlist_file=tmp_path / "does-not-exist.json",
    )
    assert missing_cfg.role_for_email("fallback-admin@example.com") == "admin"

    cfg = replace(
        base,
        admin_emails=frozenset({"fallback-admin@example.com"}),
        member_emails=frozenset(),
        allowlist_file=allowlist_path,
    )

    assert cfg.role_for_email("admin@example.com") == "admin"
    assert cfg.role_for_email("student@example.com") == "member"
    assert cfg.role_for_email("fallback-admin@example.com") is None

    client = TestClient(create_studio_app(cfg, runner=FakeAgentRunner()))
    db = Database(cfg.db_path)
    student = db.upsert_user(email="student@example.com", name="Student", role="member")
    cookie = auth_cookie(cfg, student)

    me1 = client.get("/api/me", cookies=cookie)
    assert me1.status_code == 200
    assert me1.json()["user"]["role"] == "member"

    # Live-promote student to admin without restarting app
    time.sleep(0.02)
    allowlist_path.write_text(
        json.dumps({"admins": ["admin@example.com", "student@example.com"], "members": []}),
        encoding="utf-8",
    )
    me2 = client.get("/api/me", cookies=cookie)
    assert me2.status_code == 200
    assert me2.json()["user"]["role"] == "admin"

    # Corrupt JSON retains last-known-good allowlist instead of locking everyone out
    time.sleep(0.02)
    allowlist_path.write_text("{not valid json", encoding="utf-8")
    assert cfg.role_for_email("student@example.com") == "admin"

    # Removing student immediately invalidates their active session
    time.sleep(0.02)
    allowlist_path.write_text(
        json.dumps({"admins": ["admin@example.com"], "members": []}),
        encoding="utf-8",
    )
    assert client.get("/api/me", cookies=cookie).status_code == 401



def test_auto_workflow_models_and_live_allowlist_usd_limits(tmp_path: Path) -> None:
    import dataclasses
    import json
    import os

    from app.db import Database

    allow_file = tmp_path / "study.json"
    allow_file.write_text(
        json.dumps({
            "admins": ["admin@example.com"],
            "members": ["student@example.com"],
            "limits": {"member_monthly_usd_limit": 0.02, "app_monthly_usd_limit": 0.05},
            "model_defaults": {"member_chat": "gemini-helium-medium"},
        }),
        encoding="utf-8",
    )
    settings = dataclasses.replace(
        make_settings(tmp_path),
        allowlist_file=allow_file,
        admin_default_model="auto",
        member_default_model="auto",
    )

    class _ModelTrackingRunner(FakeAgentRunner):
        def __init__(self) -> None:
            super().__init__()
            self.seen_models: list[str] = []

        async def run_turn(self, **kwargs: Any):
            self.seen_models.append(kwargs.get("model", ""))
            yield {"type": "init", "conversation_id": "c-auto", "model": kwargs.get("model", "")}
            yield {"type": "delta", "text": "Done"}
            yield {
                "type": "result",
                "conversation_id": "c-auto",
                "status": "SUCCESS",
                "response": "Done",
                "error": "",
                "usage": {"input_tokens": 5000, "output_tokens": 3000, "thinking_tokens": 0, "cache_read_tokens": 0},
                "duration_seconds": 0.2,
            }

    runner = _ModelTrackingRunner()
    client = TestClient(create_studio_app(settings, runner=runner))
    db = Database(settings.db_path)
    admin = db.upsert_user(email="admin@example.com", name="Admin", role="admin")
    student = db.upsert_user(email="student@example.com", name="Student", role="member")
    hdrs = {"X-Requested-With": "StudyStudio"}

    # Admin topic defaults to "" (Auto)
    a_topic = client.post("/api/topics", json={"title": "Calc"}, cookies=auth_cookie(settings, admin), headers=hdrs).json()["topic"]
    assert a_topic["model"] == ""
    assert client.post(
        f"/api/topics/{a_topic['id']}/turns",
        json={"prompt": "Hint please"},
        cookies=auth_cookie(settings, admin),
        headers=hdrs,
    ).status_code == 200
    assert runner.seen_models[-1] == "gemini-4-neon-medium"

    assert client.post(
        f"/api/topics/{a_topic['id']}/tests/generate",
        json={"question_count": 5},
        cookies=auth_cookie(settings, admin),
        headers=hdrs,
    ).status_code == 200
    assert runner.seen_models[-1] == "gemini-4-neon-high"

    # Student Auto chat uses live Wake Hub override (gemini-helium-medium) and enforces USD cap
    s_topic = client.post("/api/topics", json={"title": "Bio"}, cookies=auth_cookie(settings, student), headers=hdrs).json()["topic"]
    assert client.post(
        f"/api/topics/{s_topic['id']}/turns",
        json={"prompt": "Explain mitosis"},
        cookies=auth_cookie(settings, student),
        headers=hdrs,
    ).status_code == 200
    assert runner.seen_models[-1] == "gemini-helium-medium"

    blocked = client.post(
        f"/api/topics/{s_topic['id']}/turns",
        json={"prompt": "Another turn"},
        cookies=auth_cookie(settings, student),
        headers=hdrs,
    )
    assert blocked.status_code == 429
    assert "budget" in blocked.json()["detail"].lower()

    # Raising USD limit in synced allowlist file immediately unblocks
    allow_file.write_text(
        json.dumps({
            "admins": ["admin@example.com"],
            "members": ["student@example.com"],
            "limits": {"member_monthly_usd_limit": 5.0},
        }),
        encoding="utf-8",
    )
    st = allow_file.stat()
    os.utime(allow_file, ns=(st.st_atime_ns + 5_000_000, st.st_mtime_ns + 5_000_000))
    assert client.post(
        f"/api/topics/{s_topic['id']}/turns",
        json={"prompt": "Unblocked turn"},
        cookies=auth_cookie(settings, student),
        headers=hdrs,
    ).status_code == 200
    assert runner.seen_models[-1] == "gemini-helium-high"


def test_suite_switcher_allowlist_filtering_and_me_payload(tmp_path: Path) -> None:
    from dataclasses import replace

    from app.config import derive_suite_app_url, get_suite_apps_for_user
    from app.db import Database

    assert derive_suite_app_url("https://wake.example.com", "study") == "https://study.example.com"
    assert derive_suite_app_url("https://wake.example.com/", "focus") == "https://focus.example.com"
    assert derive_suite_app_url("https://example.com", "study") == ""
    assert derive_suite_app_url("", "study") == ""

    allow_dir = tmp_path / "allowlists"
    allow_dir.mkdir(parents=True, exist_ok=True)
    study_allow = allow_dir / "study.json"
    study_allow.write_text(
        json.dumps({"admins": ["admin@example.com"], "members": ["student@example.com"]}),
        encoding="utf-8",
    )
    (allow_dir / "focus.json").write_text(
        json.dumps({"admins": ["admin@example.com"], "members": []}),
        encoding="utf-8",
    )
    (allow_dir / "travel.json").write_text(
        json.dumps({"admins": ["admin@example.com"], "members": ["student@example.com"]}),
        encoding="utf-8",
    )
    (allow_dir / "broken.json").write_text("{not-json", encoding="utf-8")
    (allow_dir / ".hidden.json").write_text(
        json.dumps({"admins": ["admin@example.com"], "members": ["student@example.com"]}),
        encoding="utf-8",
    )

    admin_suite = get_suite_apps_for_user(
        email="admin@example.com",
        allowlist_file=study_allow,
        wake_origin="https://wake.example.com",
        current_app_key="study",
    )
    assert [a["key"] for a in admin_suite["suite_apps"]] == ["focus", "study", "travel"]
    assert admin_suite["is_admin"] is True
    assert admin_suite["wake_origin"] == "https://wake.example.com"
    assert [a["current"] for a in admin_suite["suite_apps"]] == [False, True, False]

    student_suite = get_suite_apps_for_user(
        email="student@example.com",
        allowlist_file=study_allow,
        wake_origin="https://wake.example.com",
        current_app_key="study",
    )
    assert [a["key"] for a in student_suite["suite_apps"]] == ["study", "travel"]
    assert student_suite["is_admin"] is False

    settings = replace(make_settings(tmp_path), allowlist_file=study_allow)
    app = create_studio_app(settings, runner=FakeAgentRunner())
    client = TestClient(app)

    # Index HTML exposes wakeOrigin in boot JSON (never hardcoded domain)
    idx = client.get("/")
    assert idx.status_code == 200
    assert '"wakeOrigin": "https://wake.example.com"' in idx.text

    # Unauthenticated /api/me must not leak suite apps
    assert client.get("/api/me").status_code == 401

    db = Database(settings.db_path)
    admin = db.upsert_user(email="admin@example.com", name="Admin", role="admin")
    student = db.upsert_user(email="student@example.com", name="Student", role="member")

    me_admin = client.get("/api/me", cookies=auth_cookie(settings, admin)).json()
    assert [a["key"] for a in me_admin["suite_apps"]] == ["focus", "study", "travel"]
    assert me_admin["suite"]["is_admin"] is True
    assert me_admin["wake_origin"] == "https://wake.example.com"
    assert me_admin["is_admin"] is True

    me_student = client.get("/api/me", cookies=auth_cookie(settings, student)).json()
    assert [a["key"] for a in me_student["suite_apps"]] == ["study", "travel"]
    assert me_student["suite"]["is_admin"] is False
    assert me_student["is_admin"] is False


def test_delete_artifact_and_practice_test_ownership_and_path_safety(tmp_path: Path) -> None:
    from app.db import Database

    settings = make_settings(tmp_path)
    app = create_studio_app(settings, runner=FakeAgentRunner())
    client = TestClient(app)
    db = Database(settings.db_path)

    son = db.upsert_user(email="son@example.com", name="Son", role="member")
    daughter = db.upsert_user(email="daughter@example.com", name="Daughter", role="member")
    son_cookies = auth_cookie(settings, son)
    daughter_cookies = auth_cookie(settings, daughter)
    hdrs = {"X-Requested-With": "StudyStudio"}

    topic_id = client.post("/api/topics", json={"title": "Linear Algebra"}, cookies=son_cookies, headers=hdrs).json()["topic"]["id"]
    topic_dir = settings.users_dir / son["id"] / "topics" / topic_id
    art_dir = topic_dir / "artifacts"

    # Seed directory artifact, single-file HTML artifact, and practice test
    guide_dir = art_dir / "eigen-guide"
    guide_dir.mkdir(parents=True, exist_ok=True)
    (guide_dir / "index.html").write_text("<h1>Eigenvalues</h1>", encoding="utf-8")
    (guide_dir / "meta.json").write_text(json.dumps({"title": "Eigen Guide", "kind": "study-guide"}), encoding="utf-8")
    (art_dir / "cheatsheet.html").write_text("<h1>Sheet</h1>", encoding="utf-8")

    pt_dir = art_dir / "practice-test-1"
    pt_dir.mkdir(parents=True, exist_ok=True)
    (pt_dir / "index.html").write_text("<h1>Test 1</h1>", encoding="utf-8")
    (pt_dir / "meta.json").write_text(json.dumps({"title": "Practice Test 1", "kind": "practice-test"}), encoding="utf-8")

    # Missing CSRF rejected
    assert client.delete(f"/api/topics/{topic_id}/artifacts/eigen-guide", cookies=son_cookies).status_code == 403

    # Other user cannot delete artifacts or practice tests
    assert client.delete(f"/api/topics/{topic_id}/artifacts/eigen-guide", cookies=daughter_cookies, headers=hdrs).status_code == 404
    assert client.delete(f"/api/topics/{topic_id}/practice-tests/practice-test-1", cookies=daughter_cookies, headers=hdrs).status_code == 404

    # Invalid slugs / path traversal rejected
    assert client.delete(f"/api/topics/{topic_id}/artifacts/.hidden", cookies=son_cookies, headers=hdrs).status_code == 400
    assert client.delete(f"/api/topics/{topic_id}/artifacts/foo..bar", cookies=son_cookies, headers=hdrs).status_code == 400
    assert client.delete(f"/api/topics/{topic_id}/practice-tests/eigen-guide", cookies=son_cookies, headers=hdrs).status_code == 400

    # Owner deletes directory artifact, single HTML artifact, and practice test
    del_guide = client.delete(f"/api/topics/{topic_id}/artifacts/eigen-guide", cookies=son_cookies, headers=hdrs)
    assert del_guide.status_code == 200
    assert not guide_dir.exists()
    assert {a["slug"] for a in del_guide.json()["artifacts"]} == {"cheatsheet", "practice-test-1"}

    del_sheet = client.delete(f"/api/topics/{topic_id}/artifacts/cheatsheet", cookies=son_cookies, headers=hdrs)
    assert del_sheet.status_code == 200
    assert not (art_dir / "cheatsheet.html").exists()

    del_pt = client.delete(f"/api/topics/{topic_id}/practice-tests/practice-test-1", cookies=son_cookies, headers=hdrs)
    assert del_pt.status_code == 200
    assert not pt_dir.exists()
    assert del_pt.json()["artifacts"] == []

    # Deleting again returns 404
    assert client.delete(f"/api/topics/{topic_id}/practice-tests/practice-test-1", cookies=son_cookies, headers=hdrs).status_code == 404


def test_topic_markdown_export_user_export_and_usage_month_csv(tmp_path: Path) -> None:
    from app.db import Database, current_month_prefix

    settings = make_settings(tmp_path)
    app = create_studio_app(settings, runner=FakeAgentRunner())
    client = TestClient(app)
    db = Database(settings.db_path)

    admin = db.upsert_user(email="admin@example.com", name="Admin", role="admin")
    son = db.upsert_user(email="son@example.com", name="Son", role="member")
    daughter = db.upsert_user(email="daughter@example.com", name="Daughter", role="member")
    hdrs = {"X-Requested-With": "StudyStudio"}

    son_topic = client.post(
        "/api/topics",
        json={"title": "Organic Chem", "description": "Chapters 4-6 mechanisms", "level": "college"},
        cookies=auth_cookie(settings, son),
        headers=hdrs,
    ).json()["topic"]
    daughter_topic = client.post(
        "/api/topics",
        json={"title": "World History"},
        cookies=auth_cookie(settings, daughter),
        headers=hdrs,
    ).json()["topic"]

    # Stream one turn so transcript & usage exist
    turn_res = client.post(
        f"/api/topics/{son_topic['id']}/turns",
        json={"prompt": "Explain SN1 vs SN2 reactions"},
        cookies=auth_cookie(settings, son),
        headers=hdrs,
    )
    assert turn_res.status_code == 200
    assert '"model":' in turn_res.text

    # Unauthenticated blocked
    assert client.get(f"/api/topics/{son_topic['id']}/export").status_code == 401
    assert client.get("/api/export").status_code == 401
    assert client.get("/api/usage/export").status_code == 401

    # Cross-user isolation on topic export
    assert client.get(f"/api/topics/{son_topic['id']}/export", cookies=auth_cookie(settings, daughter)).status_code == 404

    # Markdown transcript export
    md_res = client.get(f"/api/topics/{son_topic['id']}/export?format=md", cookies=auth_cookie(settings, son))
    assert md_res.status_code == 200
    assert "text/markdown" in md_res.headers["content-type"]
    assert md_res.headers["cache-control"] == "no-store"
    assert "attachment; filename=\"study-organic-chem-" in md_res.headers["content-disposition"]
    assert "# Organic Chem" in md_res.text
    assert "Chapters 4-6 mechanisms" in md_res.text
    assert "Explain SN1 vs SN2 reactions" in md_res.text
    assert "Problem 2" in md_res.text

    # User-scoped JSON export contains only caller's topics
    export_res = client.get("/api/export?format=json", cookies=auth_cookie(settings, son))
    assert export_res.status_code == 200
    assert export_res.headers["cache-control"] == "no-store"
    env = export_res.json()
    assert env["schema_version"] == 1
    assert env["app"] == "study"
    assert env["user"]["email"] == "son@example.com"
    exported_ids = [t["id"] for t in env["data"]["topics"]]
    assert son_topic["id"] in exported_ids
    assert daughter_topic["id"] not in exported_ids

    # Admin usage month selector & CSV export
    month = current_month_prefix()
    assert client.get("/api/usage/export", cookies=auth_cookie(settings, son)).status_code == 403
    assert client.get("/api/usage/summary?month=bad", cookies=auth_cookie(settings, admin)).status_code == 400
    assert client.get("/api/usage/export?month=bad", cookies=auth_cookie(settings, admin)).status_code == 400

    summary = client.get(f"/api/usage/summary?month={month}", cookies=auth_cookie(settings, admin)).json()
    assert summary["month"] == month
    assert month in summary["available_months"]

    csv_res = client.get(f"/api/usage/export?month={month}", cookies=auth_cookie(settings, admin))
    assert csv_res.status_code == 200
    assert "text/csv" in csv_res.headers["content-type"]
    assert f'filename="study-usage-{month}.csv"' in csv_res.headers["content-disposition"]
    assert "month,email,name,role,turns" in csv_res.text
    assert f"{month},son@example.com,Son,member,1," in csv_res.text


def test_auto_topic_title_inference_and_stage3_smoke(tmp_path: Path) -> None:
    from app.db import Database
    from app.main import infer_topic_title

    assert infer_topic_title("Can you please explain Integration by Parts for Exam 2?") == "Integration by Parts for Exam 2"
    assert infer_topic_title("# Linear Algebra Eigenvalues\nHere are my notes from week 4") == "Linear Algebra Eigenvalues"
    assert infer_topic_title("", ["Organic_Chem_Midterm_2.pdf"]) == "Organic Chem Midterm 2"
    assert infer_topic_title("", ["pasted-image-12345.png"]) == "Study Session"

    settings = make_settings(tmp_path)
    app = create_studio_app(settings, runner=FakeAgentRunner())
    client = TestClient(app)
    db = Database(settings.db_path)

    son = db.upsert_user(email="son@example.com", name="Son", role="member")
    cookies = auth_cookie(settings, son)
    hdrs = {"X-Requested-With": "StudyStudio"}

    # Auto-create topic from prompt without explicit title
    t1 = client.post(
        "/api/topics",
        json={"prompt": "Help me review Taylor series convergence tests."},
        cookies=cookies,
        headers=hdrs,
    )
    assert t1.status_code == 200
    assert t1.json()["topic"]["title"] == "Taylor series convergence tests"

    # Auto-create topic from uploaded filename when prompt is blank
    t2 = client.post(
        "/api/topics",
        json={"filenames": ["physics_ch4_kinematics.pdf"]},
        cookies=cookies,
        headers=hdrs,
    )
    assert t2.status_code == 200
    assert t2.json()["topic"]["title"] == "Physics Ch4 Kinematics"

    # Stage 3 asset version & landing composer smoke check
    idx = client.get("/")
    assert idx.status_code == 200
    assert "/static/styles.css?v=4" in idx.text
    assert "/static/app.js?v=4" in idx.text
    assert 'id="composer" class="composer" autocomplete="off">' in idx.text
    assert 'id="attachment-quick-actions"' in idx.text
