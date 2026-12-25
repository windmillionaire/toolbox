from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_focus_app


class FakeCoachRunner:
    def __init__(self, reply_text: str) -> None:
        self.reply_text = reply_text
        self.calls: list[dict[str, Any]] = []

    def auth_mode_for_role(self, user_role: str) -> str:
        return "subscription" if user_role == "admin" else "api_key"

    async def cancel(self, scope_key: str) -> bool:
        return True

    async def run_turn(
        self,
        *,
        scope_key: str,
        turn_id: str,
        user_id: str,
        user_role: str,
        workspace_dir: Path,
        prompt: str,
        conversation_id: str = "",
        model: str = "",
        effort: str = "high",
    ) -> AsyncIterator[dict[str, Any]]:
        self.calls.append(
            {
                "user_id": user_id,
                "workspace_exists": (workspace_dir / "focus_snapshot.json").is_file(),
                "prompt": prompt,
            }
        )
        yield {"type": "delta", "content": self.reply_text[:40]}
        yield {
            "type": "done",
            "content": self.reply_text,
            "conversation_id": "conv_fake_123",
            "usage": {"input_tokens": 120, "output_tokens": 80, "cached_tokens": 0},
            "steps": [],
            "model": model or "fake-model",
            "auth_mode": self.auth_mode_for_role(user_role),
            "duration_seconds": 0.42,
        }


def _make_settings(tmp_path: Path, allowlist_file: Path | None = None) -> Settings:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return Settings(
        root_dir=tmp_path,
        data_dir=data_dir,
        app_origin="http://127.0.0.1:8130",
        wake_origin="https://wake.example.com",
        google_oauth_client_id="fake-client-id",
        app_secret_key="test-secret-key-at-least-32-chars-long",
        admin_emails=frozenset({"admin@example.com"}),
        member_emails=frozenset({"son@example.com"}),
        gemini_api_key="fake-api-key",
        member_default_model="auto",
        member_default_effort="high",
        admin_default_model="auto",
        admin_default_effort="high",
        member_monthly_token_limit=0,
        admin_gemini_dir=tmp_path / "admin-gemini",
        agent_image="study-agent:latest",
        sandbox_network="study_sandbox_net",
        activity_touch_path=tmp_path / "last-active",
        dev_bypass_email="admin@example.com",
        allowlist_file=allowlist_file,
    )


def _login_as(client: TestClient, settings: Settings, email: str) -> None:
    # Use the app's signer indirectly via dev login or a fresh settings bypass
    resp = client.post("/api/auth/dev-login")
    assert resp.status_code == 200


def test_health_pwa_and_unauth_guards(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    app = create_focus_app(cfg)
    client = TestClient(app)

    assert client.get("/healthz").json() == {"ok": True}
    assert client.get("/").status_code == 200
    assert client.get("/manifest.json").status_code == 200
    sw = client.get("/sw.js")
    assert sw.status_code == 200
    assert sw.headers.get("service-worker-allowed") == "/"

    me = client.get("/api/auth/me").json()
    assert me["authenticated"] is False
    assert client.get("/api/dashboard").status_code == 401


def test_daily_pulses_med_comparison_mood_watch_and_prescriber_summary(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    app = create_focus_app(cfg)
    client = TestClient(app)
    _login_as(client, cfg, "admin@example.com")

    # Seed 6 days: 3 med days (high focus, flat/heavy mood, crash/flat tags) & 3 no-med days
    days_data = [
        ("2026-12-18", 3, 1, 3, "taken", ["flat", "crash"], ["caffeine"]),
        ("2026-12-19", 3, 1, 2, "taken", ["flat"], ["ate_protein"]),
        ("2026-12-20", 3, 2, 2, "taken", ["smooth"], ["ate_protein", "got_outside"]),
        ("2026-12-21", 1, 1, 1, "none", [], ["bad_sleep"]),
        ("2026-12-22", 1, 1, 1, "none", [], ["bad_sleep"]),
        ("2026-12-23", 2, 1, 2, "none", [], ["got_outside"]),
    ]
    for d, focus, mood, energy, med_status, feel_tags, ctx_tags in days_data:
        r = client.put(
            f"/api/daily/{d}",
            json={
                "focus": focus,
                "mood": mood,
                "energy": energy,
                "med_status": med_status,
                "med_time_slot": "morning" if med_status == "taken" else "",
                "med_feel_tags": feel_tags,
                "context_tags": ctx_tags,
                "note": f"Note for {d}",
            },
        )
        assert r.status_code == 200

    # Log timestamped anytime pulses (including activity, no_med, server timestamping & idempotency)
    p1 = client.post(
        "/api/pulses",
        json={
            "local_date": "2026-12-24",
            "occurred_at": "2026-12-24T09:00:00+00:00",
            "time_label": "09:00",
            "med_event": "took_med",
            "focus": 3,
            "activity": "studying",
            "client_id": "dup_test_1",
        },
    )
    assert p1.status_code == 200
    assert p1.json()["pulse"]["activity"] == "studying"
    p1_dup = client.post(
        "/api/pulses",
        json={
            "local_date": "2026-12-24",
            "occurred_at": "2026-12-24T09:00:00+00:00",
            "time_label": "09:00",
            "med_event": "took_med",
            "focus": 3,
            "activity": "studying",
            "client_id": "dup_test_1",
        },
    )
    assert p1_dup.status_code == 200
    assert p1_dup.json()["pulse"]["id"] == p1.json()["pulse"]["id"]

    p2 = client.post(
        "/api/pulses",
        json={
            "local_date": "2026-12-24",
            "occurred_at": "2026-12-24T15:30:00+00:00",
            "time_label": "15:30",
            "mood": 1,
            "med_event": "crash",
            "tags": ["flat", "no_appetite"],
            "activity": "studying",
            "note": "hit an afternoon wall",
        },
    )
    assert p2.status_code == 200

    # Verify server assigns occurred_at automatically when omitted
    p3 = client.post(
        "/api/pulses",
        json={
            "local_date": "2026-12-17",
            "time_label": "11:00",
            "med_event": "no_med",
            "focus": 2,
            "mood": 2,
        },
    )
    assert p3.status_code == 200
    assert p3.json()["pulse"]["occurred_at"]

    # Empty pulse rejected cleanly
    assert client.post("/api/pulses", json={"local_date": "2026-12-24"}).status_code == 400

    dash = client.get("/api/dashboard?today=2026-12-24&window_days=30").json()
    analytics = dash["analytics"]
    assert analytics["coverage"]["logged_7"] == 7
    assert analytics["med_comparison"]["sufficient"] is True
    assert analytics["med_comparison"]["med"]["focus"] == 3.0
    assert analytics["med_comparison"]["no_med"]["focus"] < 2.0
    assert analytics["med_comparison"]["avg_hours_to_drop"] == 6.5
    assert analytics["time_of_day"]["morning"]["count"] == 2
    assert analytics["time_of_day"]["afternoon"]["count"] == 1
    assert analytics["activity_signals"][0]["activity"] == "studying"
    assert analytics["activity_signals"][0]["count"] == 2
    assert analytics["coverage"]["crash_pulses_window"] >= 1
    assert analytics["mood_watch"]["active"] is True

    summary = client.get("/api/summary/prescriber?today=2026-12-24&window_days=30").json()
    assert "Medication vs. No-Medication Days" in summary["markdown"]
    assert "6.5 hrs" in summary["markdown"]
    assert summary["mood_watch"]["active"] is True


def test_experiment_dealer_and_full_lifecycle(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    app = create_focus_app(cfg)
    client = TestClient(app)
    _login_as(client, cfg, "admin@example.com")

    # Deal 3 low+medium effort experiments (should never include high)
    deal1 = client.get("/api/catalog/deal?goal=all&effort=low_medium&count=3").json()
    assert len(deal1["items"]) == 3
    assert all(item["effort"] in {"low", "medium"} for item in deal1["items"])

    # Deal 3 more excluding first batch
    keys1 = [i["key"] for i in deal1["items"]]
    deal2 = client.get(f"/api/catalog/deal?goal=all&effort=low_medium&count=3&exclude={','.join(keys1)}").json()
    keys2 = [i["key"] for i in deal2["items"]]
    assert set(keys1).isdisjoint(set(keys2))

    # Start first dealt experiment
    chosen = deal1["items"][0]
    created = client.post(
        "/api/experiments",
        json={"catalog_key": chosen["key"], "start_date": "2026-12-18"},
    ).json()["experiment"]
    exp_id = created["id"]

    # Check in 4 days -> ready for verdict
    for d in ("2026-12-18", "2026-12-19", "2026-12-20", "2026-12-21"):
        r = client.put(f"/api/experiments/{exp_id}/checkin", json={"local_date": d, "status": "done"})
        assert r.status_code == 200

    dash = client.get("/api/dashboard?today=2026-12-24").json()
    exp_view = next(e for e in dash["analytics"]["experiments"] if e["id"] == exp_id)
    assert exp_view["ready_for_verdict"] is True
    assert exp_view["cycle_done"] == 4

    # Call verdict -> shelf with past rotate_after_date to verify rotate_ready
    patched = client.patch(
        f"/api/experiments/{exp_id}",
        json={
            "status": "shelved",
            "verdict_helped": "helped",
            "verdict_effort": "easy",
            "verdict_note": "Helped a lot until novelty faded",
            "rotate_after_date": "2026-12-23",
        },
    ).json()["experiment"]
    assert patched["status"] == "shelved"

    dash2 = client.get("/api/dashboard?today=2026-12-24").json()
    assert any(e["id"] == exp_id for e in dash2["analytics"]["rotate_ready"])

    # Ensure already-started catalog_key is not dealt again
    deal_after = client.get("/api/catalog/deal?goal=all&effort=all&count=6").json()
    assert all(item["key"] != chosen["key"] for item in deal_after["items"])


def test_offline_sync_and_csrf_and_allowlist_revocation(tmp_path: Path) -> None:
    allowlist_file = tmp_path / "focus.json"
    allowlist_file.write_text(
        json.dumps({"admins": ["admin@example.com"], "members": ["son@example.com"]}),
        encoding="utf-8",
    )
    cfg = _make_settings(tmp_path, allowlist_file=allowlist_file)
    app = create_focus_app(cfg)
    client = TestClient(app)
    _login_as(client, cfg, "admin@example.com")

    # Cross-origin mutation rejected
    bad_origin = client.post(
        "/api/pulses",
        headers={"Origin": "https://evil.example.net"},
        json={"local_date": "2026-12-24", "mood": 2},
    )
    assert bad_origin.status_code == 403

    # Offline batch sync works cleanly
    sync_res = client.post(
        "/api/offline/sync",
        json={
            "items": [
                {
                    "kind": "daily_log",
                    "client_id": "off_1",
                    "payload": {"local_date": "2026-12-24", "focus": 2, "mood": 3, "energy": 2},
                },
                {
                    "kind": "pulse",
                    "client_id": "off_2",
                    "payload": {"local_date": "2026-12-24", "time_label": "13:10", "mood": 2, "tags": ["calm"]},
                },
            ]
        },
    )
    assert sync_res.status_code == 200
    assert sync_res.json()["synced"] == ["off_1", "off_2"]

    # Revoking user from live allowlist file immediately blocks access
    allowlist_file.write_text(json.dumps({"admins": [], "members": ["someoneelse@example.com"]}), encoding="utf-8")
    assert client.get("/api/dashboard").status_code == 401


def test_strict_per_user_isolation(tmp_path: Path) -> None:
    cfg_a = _make_settings(tmp_path)
    app = create_focus_app(cfg_a)

    # User A via dev login
    client_a = TestClient(app)
    assert client_a.post("/api/auth/dev-login").status_code == 200
    exp_a = client_a.post("/api/experiments", json={"title": "User A Private Test"}).json()["experiment"]
    client_a.put("/api/daily/2026-12-24", json={"focus": 3, "mood": 3, "note": "Private A"})

    # User B signed cookie directly via TokenSigner against same DB
    from app.auth import SESSION_COOKIE, TokenSigner
    from app.db import FocusDB

    db = FocusDB(cfg_a.db_path)
    user_b = db.upsert_user(email="son@example.com", name="Son", picture="", role="member")
    signer = TokenSigner(cfg_a.app_secret_key)
    client_b = TestClient(app)
    client_b.cookies.set(SESSION_COOKIE, signer.sign_session(user_b["id"], user_b["email"], "member"))

    dash_b = client_b.get("/api/dashboard?today=2026-12-24").json()
    assert dash_b["today_log"] is None
    assert dash_b["analytics"]["experiments"] == []
    assert client_b.patch(f"/api/experiments/{exp_a['id']}", json={"status": "archived"}).status_code == 404


def test_coach_sse_and_proposal_apply(tmp_path: Path) -> None:
    reply = (
        "Your med days show stronger focus but more flat afternoons.\n\n"
        "```focus-proposal\n"
        + json.dumps(
            {
                "action_type": "start_experiment",
                "title": "Any protein in the morning",
                "summary": "Test morning protein for 7 days to see if afternoons feel smoother.",
                "payload": {
                    "catalog_key": "protein_first",
                    "title": "Any protein in the morning",
                    "lift": "micro",
                    "goal": "meds",
                    "target_days": 7,
                },
            }
        )
        + "\n```"
    )
    fake_runner = FakeCoachRunner(reply)
    cfg = _make_settings(tmp_path)
    app = create_focus_app(cfg, coach_runner=fake_runner)
    client = TestClient(app)
    _login_as(client, cfg, "admin@example.com")

    th = client.post("/api/advisor/threads", json={"title": "Weekly check"}).json()["thread"]
    resp = client.post(
        f"/api/advisor/threads/{th['id']}/chat",
        json={"message": "What stands out?", "today": "2026-12-24"},
    )
    assert resp.status_code == 200
    events = [
        json.loads(line[5:].strip())
        for line in resp.text.splitlines()
        if line.startswith("data:")
    ]
    done_ev = next(e for e in events if e["type"] == "done")
    assert fake_runner.calls[0]["workspace_exists"] is True
    assert len(done_ev["proposals"]) == 1
    prop_id = done_ev["proposals"][0]["id"]

    applied = client.post(f"/api/advisor/proposals/{prop_id}/apply").json()
    assert applied["ok"] is True
    assert applied["proposal"]["status"] == "applied"
    assert applied["result"]["experiment"]["catalog_key"] == "protein_first"


def test_custom_tags_suggestions_medications_and_agent_proposals(tmp_path: Path) -> None:
    reply = (
        "I noticed 'energy drink' keeps showing up before crashes.\n\n"
        "```focus-proposal\n"
        + json.dumps(
            {
                "action_type": "add_context_tag",
                "title": "Add tag: Energy drink",
                "summary": "Track energy drinks with one tap.",
                "payload": {"label": "Energy drink", "category": "context"},
            }
        )
        + "\n```\n\n```focus-proposal\n"
        + json.dumps(
            {
                "action_type": "add_catalog_idea",
                "title": "Add to Lab: Post-lunch 10-min walk",
                "summary": "Save to Lab deck for next week.",
                "payload": {
                    "title": "Post-lunch 10-min walk",
                    "rule_text": "Walk outside 10 min after lunch.",
                    "why_it_helps": "Tests whether light movement eases the afternoon slump.",
                    "goal": "mood",
                    "effort": "medium",
                    "target_days": 7,
                },
            }
        )
        + "\n```"
    )
    fake_runner = FakeCoachRunner(reply)
    cfg = _make_settings(tmp_path)
    app = create_focus_app(cfg, coach_runner=fake_runner)
    client = TestClient(app)
    _login_as(client, cfg, "admin@example.com")

    # 1. Medications CRUD + med-tagged entries -> by_medication analytics
    m1 = client.post(
        "/api/medications",
        json={"name": "Vyvanse", "dose": "30mg", "med_type": "stimulant"},
    ).json()["medication"]
    m2 = client.post(
        "/api/medications",
        json={"name": "Adderall IR", "dose": "5mg", "med_type": "stimulant"},
    ).json()["medication"]
    assert client.patch(f"/api/medications/{m2['id']}", json={"active": False}).json()["medication"]["active"] == 0

    for d, note in (
        ("2026-12-22", "had energy drink before class"),
        ("2026-12-23", "another energy drink in afternoon"),
        ("2026-12-24", "energy drink made me jittery"),
    ):
        r = client.post(
            "/api/pulses",
            json={
                "local_date": d,
                "time_label": "10:00",
                "focus": 3,
                "mood": 2,
                "med_event": "took_med",
                "med_id": m1["id"],
                "activity": "library",
                "note": note,
            },
        )
        assert r.status_code == 200
        assert r.json()["pulse"]["med_name"] == "Vyvanse 30mg"

    # 2. Tag suggestions surface recurring activity ("library") & note phrase ("energy drink")
    tags_res = client.get("/api/tags").json()
    sug_slugs = {s["slug"] for s in tags_res["suggestions"]}
    assert "library" in sug_slugs
    assert "energy_drink" in sug_slugs

    # User adds "Library", hides default "stuck", restores defaults
    assert client.post("/api/tags", json={"label": "Library"}).status_code == 200
    assert client.delete("/api/tags/stuck").status_code == 200
    tags_mid = client.get("/api/tags").json()
    assert tags_mid["has_hidden_defaults"] is True
    assert all(t["slug"] != "stuck" for t in tags_mid["tags"])
    assert any(t["slug"] == "library" for t in tags_mid["tags"])
    assert "library" not in {s["slug"] for s in tags_mid["suggestions"]}
    assert client.post("/api/tags/restore").status_code == 200
    assert any(t["slug"] == "stuck" for t in client.get("/api/tags").json()["tags"])

    # 3. Dashboard includes per-medication breakdown
    dash = client.get("/api/dashboard?today=2026-12-24").json()
    by_med = dash["analytics"]["med_comparison"]["by_medication"]
    assert len(by_med) == 1
    assert by_med[0]["med_name"] == "Vyvanse 30mg"
    assert by_med[0]["days"] == 3

    # 4. Advisor proposes add_context_tag + add_catalog_idea -> apply both
    th = client.post("/api/advisor/threads", json={"title": "Knobs"}).json()["thread"]
    resp = client.post(
        f"/api/advisor/threads/{th['id']}/chat",
        json={"message": "What tags or ideas should I add?", "today": "2026-12-24"},
    )
    assert resp.status_code == 200
    events = [json.loads(line[5:].strip()) for line in resp.text.splitlines() if line.startswith("data:")]
    done_ev = next(e for e in events if e["type"] == "done")
    props = done_ev["proposals"]
    assert len(props) == 2

    for pr in props:
        res = client.post(f"/api/advisor/proposals/{pr['id']}/apply")
        assert res.status_code == 200
        assert res.json()["proposal"]["status"] == "applied"

    assert any(t["slug"] == "energy_drink" for t in client.get("/api/tags").json()["tags"])
    deal = client.get("/api/catalog/deal?goal=all&effort=low_medium&count=3").json()
    assert any(i["title"] == "Post-lunch 10-min walk" and i["source"] == "advisor" for i in deal["items"])

    # 5. User can also save a custom idea straight to Lab deck and delete it
    idea = client.post(
        "/api/catalog/ideas",
        json={"title": "Earplugs during reading", "rule_text": "Wear foam earplugs for 20 min.", "effort": "low"},
    ).json()["idea"]
    all_cat = client.get("/api/catalog/all").json()["items"]
    assert any(i.get("id") == idea["id"] for i in all_cat)
    assert client.delete(f"/api/catalog/ideas/{idea['id']}").status_code == 200


def test_suite_apps_for_user_and_auth_me_exposure(tmp_path: Path) -> None:
    from app.config import derive_suite_app_url, get_suite_apps_for_user

    assert derive_suite_app_url("https://wake.example.com", "focus") == "https://focus.example.com"
    assert derive_suite_app_url("https://wake.example.com/", "health") == "https://health.example.com"
    assert derive_suite_app_url("http://wake.example.com:8080", "study") == "http://study.example.com:8080"
    assert derive_suite_app_url("https://notwake.example.com", "focus") == ""
    assert derive_suite_app_url("", "focus") == ""

    al_dir = tmp_path / "allowlists"
    al_dir.mkdir()
    (al_dir / "focus.json").write_text(
        json.dumps({"admins": ["admin@example.com"], "members": ["member@example.com"]}),
        encoding="utf-8",
    )
    (al_dir / "health.json").write_text(
        json.dumps({"admins": ["admin@example.com"], "members": ["member@example.com"]}),
        encoding="utf-8",
    )
    (al_dir / "portfolio.json").write_text(
        json.dumps({"admins": ["admin@example.com"], "members": []}),
        encoding="utf-8",
    )
    (al_dir / ".hidden.json").write_text(
        json.dumps({"admins": ["admin@example.com"], "members": ["member@example.com"]}),
        encoding="utf-8",
    )
    (al_dir / "broken.json").write_text("{not valid json", encoding="utf-8")

    # Member sees ONLY focus & health (never portfolio), is_admin is False
    member_suite = get_suite_apps_for_user(
        email="member@example.com",
        allowlist_file=al_dir / "focus.json",
        wake_origin="https://wake.example.com",
        current_app_key="focus",
    )
    assert [a["key"] for a in member_suite["suite_apps"]] == ["focus", "health"]
    assert member_suite["suite_apps"][0]["current"] is True
    assert member_suite["suite_apps"][0]["url"] == "https://focus.example.com"
    assert member_suite["suite_apps"][1]["current"] is False
    assert member_suite["is_admin"] is False
    assert member_suite["wake_origin"] == "https://wake.example.com"

    # Admin sees all 3 authorized apps + is_admin=True
    admin_suite = get_suite_apps_for_user(
        email="admin@example.com",
        allowlist_file=al_dir / "focus.json",
        wake_origin="https://wake.example.com",
        current_app_key="focus",
    )
    assert [a["key"] for a in admin_suite["suite_apps"]] == ["focus", "health", "portfolio"]
    assert admin_suite["is_admin"] is True

    # Endpoint wiring: unauthenticated /api/auth/me MUST NOT expose suite; authenticated DOES
    cfg = _make_settings(tmp_path, allowlist_file=al_dir / "focus.json")
    app = create_focus_app(cfg)
    client = TestClient(app)

    unauth_me = client.get("/api/auth/me").json()
    assert unauth_me["authenticated"] is False
    assert "suite" not in unauth_me

    dev_res = client.post("/api/auth/dev-login").json()
    assert [a["key"] for a in dev_res["suite"]["suite_apps"]] == ["focus", "health", "portfolio"]
    assert dev_res["suite"]["is_admin"] is True

    auth_me = client.get("/api/auth/me").json()
    assert auth_me["authenticated"] is True
    assert [a["key"] for a in auth_me["suite"]["suite_apps"]] == ["focus", "health", "portfolio"]
    assert auth_me["suite"]["wake_origin"] == "https://wake.example.com"
    assert auth_me["suite"]["is_admin"] is True


def test_streaming_proposal_sanitizer_zero_leak_and_sse(tmp_path: Path) -> None:
    from app.prompts import StreamingProposalSanitizer

    full_reply = (
        "Here is a quick python check:\n"
        "```python\n"
        "print(42)\n"
        "```\n\n"
        "Based on your logs, try morning protein.\n\n"
        "```focus-proposal\n"
        + json.dumps(
            {
                "action_type": "add_context_tag",
                "title": "Add tag: Matcha",
                "summary": "Track matcha separately from coffee.",
                "payload": {"label": "Matcha", "category": "context"},
            }
        )
        + "\n```\n"
    )

    # 1. Cumulative snapshot mode (character-by-character): zero backtick/JSON leak
    snap_san = StreamingProposalSanitizer("focus-proposal")
    seen_events: list[dict[str, Any]] = []
    for i in range(1, len(full_reply) + 1):
        safe, ev = snap_san.feed_snapshot(full_reply[:i])
        assert "focus-proposal" not in safe.lower()
        assert '"action_type"' not in safe
        assert '"payload"' not in safe
        if ev:
            seen_events.append(ev)
    assert "print(42)" in safe
    assert "Based on your logs, try morning protein." in safe
    assert any(ev.get("building") and "Add tag: Matcha" in (ev.get("titles") or []) for ev in seen_events)

    # 2. Incremental chunk mode (character-by-character)
    inc_san = StreamingProposalSanitizer("focus-proposal")
    emitted = ""
    for ch in full_reply:
        delta, _ = inc_san.feed_chunk(ch)
        emitted += delta
        assert "focus-proposal" not in emitted.lower()
        assert '"action_type"' not in emitted
    emitted += inc_san.flush_chunk()
    assert "print(42)" in emitted
    assert "Based on your logs, try morning protein." in emitted
    assert "focus-proposal" not in emitted.lower()

    # 2b. Non-proposal fence sharing >=6-char prefix (e.g. ```focus-notes) resets building -> False
    fp_san = StreamingProposalSanitizer("focus-proposal")
    _, ev_on = fp_san.feed_snapshot("Note:\n```focus-")
    assert ev_on is not None and ev_on["building"] is True
    safe_after, ev_off = fp_san.feed_snapshot("Note:\n```focus-notes\nhello\n```")
    assert ev_off is not None and ev_off["building"] is False
    assert "```focus-notes" in safe_after

    # 3. End-to-end SSE stream with multi-step snapshots never leaks JSON on wire
    class MultiSnapshotRunner(FakeCoachRunner):
        async def run_turn(self, **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
            for cut in (30, 80, len(self.reply_text) - 50, len(self.reply_text)):
                yield {"type": "delta", "content": self.reply_text[:cut]}
            yield {
                "type": "done",
                "content": self.reply_text,
                "conversation_id": "conv_zero_leak",
                "usage": {"input_tokens": 50, "output_tokens": 50, "cached_tokens": 0},
                "steps": [],
                "model": "fake-model",
                "auth_mode": "subscription",
                "duration_seconds": 0.5,
            }

    cfg = _make_settings(tmp_path)
    app = create_focus_app(cfg, coach_runner=MultiSnapshotRunner(full_reply))
    client = TestClient(app)
    _login_as(client, cfg, "admin@example.com")

    th = client.post("/api/advisor/threads", json={"title": "Zero leak"}).json()["thread"]
    resp = client.post(
        f"/api/advisor/threads/{th['id']}/chat",
        json={"message": "Check my logs", "today": "2026-12-24"},
    )
    assert resp.status_code == 200
    events = [json.loads(line[5:].strip()) for line in resp.text.splitlines() if line.startswith("data:")]
    deltas = [e["content"] for e in events if e["type"] == "delta"]
    assert deltas
    for d in deltas:
        assert "focus-proposal" not in d.lower()
        assert '"action_type"' not in d
    assert any(e["type"] == "proposal_building" for e in events)
    done_ev = next(e for e in events if e["type"] == "done")
    assert len(done_ev["proposals"]) == 1
    assert done_ev["proposals"][0]["title"] == "Add tag: Matcha"
    assert "focus-proposal" not in done_ev["message"]["content"].lower()


def test_prescriber_summary_includes_active_medications_and_profile_notes(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    app = create_focus_app(cfg)
    client = TestClient(app)
    _login_as(client, cfg, "admin@example.com")

    m_active = client.post(
        "/api/medications",
        json={"name": "Vyvanse", "dose": "30mg", "med_type": "stimulant", "notes": "morning with breakfast"},
    ).json()["medication"]
    m_paused = client.post(
        "/api/medications",
        json={"name": "Adderall IR", "dose": "5mg", "med_type": "stimulant"},
    ).json()["medication"]
    assert client.patch(f"/api/medications/{m_paused['id']}", json={"active": False}).status_code == 200
    assert m_active["active"] == 1

    notes_text = "Watching afternoon mood dips on heavy class days; sleeping 7h avg."
    assert client.patch("/api/profile", json={"notes": notes_text}).status_code == 200

    summary = client.get("/api/summary/prescriber?today=2026-12-24&window_days=90").json()
    md = summary["markdown"]
    assert "Vyvanse 30mg (morning with breakfast)" in md
    assert "Adderall IR" not in md
    assert "## Background & Context Notes" in md
    assert notes_text in md


def test_advisor_cancel_emits_clean_cancelled_event(tmp_path: Path) -> None:
    class CancelledRunner(FakeCoachRunner):
        async def run_turn(self, **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
            yield {"type": "delta", "content": "Starting analysis..."}
            yield {"type": "cancelled", "content": "Starting analysis...", "duration_seconds": 1.2}

    cfg = _make_settings(tmp_path)
    app = create_focus_app(cfg, coach_runner=CancelledRunner(""))
    client = TestClient(app)
    _login_as(client, cfg, "admin@example.com")

    th = client.post("/api/advisor/threads", json={"title": "Cancel test"}).json()["thread"]
    resp = client.post(
        f"/api/advisor/threads/{th['id']}/chat",
        json={"message": "Analyze", "today": "2026-12-24"},
    )
    assert resp.status_code == 200
    events = [json.loads(line[5:].strip()) for line in resp.text.splitlines() if line.startswith("data:")]
    assert any(e["type"] == "cancelled" for e in events)
    assert all("137" not in json.dumps(e) for e in events)


def test_patch_pulse_edit_backdate_and_isolation(tmp_path: Path) -> None:
    from app.auth import SESSION_COOKIE, TokenSigner
    from app.db import FocusDB

    cfg = _make_settings(tmp_path)
    app = create_focus_app(cfg)
    client_a = TestClient(app)
    _login_as(client_a, cfg, "admin@example.com")

    med = client_a.post(
        "/api/medications",
        json={"name": "Vyvanse", "dose": "20mg", "med_type": "stimulant"},
    ).json()["medication"]

    created = client_a.post(
        "/api/pulses",
        json={
            "local_date": "2026-12-24",
            "time_label": "09:15",
            "focus": 2,
            "mood": 2,
            "activity": "reading",
            "note": "initial typo",
        },
    ).json()["pulse"]

    # Edit facets, backdate date/time, attach med & tags
    patched = client_a.patch(
        f"/api/pulses/{created['id']}",
        json={
            "local_date": "2026-12-23",
            "time_label": "08:30",
            "focus": 3,
            "mood": None,
            "med_event": "took_med",
            "med_id": med["id"],
            "tags": ["ate_protein", "smooth"],
            "activity": "studying",
            "note": "corrected note",
        },
    )
    assert patched.status_code == 200
    p = patched.json()["pulse"]
    assert p["local_date"] == "2026-12-23"
    assert p["time_label"] == "08:30"
    assert p["focus"] == 3
    assert p["mood"] is None
    assert p["med_event"] == "took_med"
    assert p["med_name"] == "Vyvanse 20mg"
    assert p["tags"] == ["ate_protein", "smooth"]
    assert p["activity"] == "studying"
    assert p["note"] == "corrected note"

    # Clearing all facets/fields rejected cleanly with 400
    bad = client_a.patch(
        f"/api/pulses/{created['id']}",
        json={
            "focus": None,
            "mood": None,
            "energy": None,
            "med_event": "",
            "tags": [],
            "activity": "",
            "note": "",
        },
    )
    assert bad.status_code == 400

    # Strict per-user isolation: User B cannot patch User A's pulse
    db = FocusDB(cfg.db_path)
    user_b = db.upsert_user(email="son@example.com", name="Son", picture="", role="member")
    signer = TokenSigner(cfg.app_secret_key)
    client_b = TestClient(app)
    client_b.cookies.set(SESSION_COOKIE, signer.sign_session(user_b["id"], user_b["email"], "member"))
    assert client_b.patch(f"/api/pulses/{created['id']}", json={"note": "hacked"}).status_code == 404


def test_dismissible_tag_suggestions_and_recent_activities(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    app = create_focus_app(cfg)
    client = TestClient(app)
    _login_as(client, cfg, "admin@example.com")

    for d in ("2026-12-22", "2026-12-23", "2026-12-24"):
        assert (
            client.post(
                "/api/pulses",
                json={
                    "local_date": d,
                    "time_label": "10:00",
                    "focus": 3,
                    "activity": "library",
                    "note": "had cold brew before class",
                },
            ).status_code
            == 200
        )

    dash1 = client.get("/api/dashboard?today=2026-12-24").json()
    assert "library" in [a.lower() for a in dash1["recent_activities"]]
    sug_slugs_1 = {s["slug"] for s in dash1["tag_suggestions"]}
    assert "library" in sug_slugs_1
    assert "cold_brew" in sug_slugs_1

    # Dismiss 'cold_brew' -> disappears from /api/dashboard and /api/tags
    assert client.post("/api/tags/suggestions/cold_brew/dismiss").status_code == 200
    dash2 = client.get("/api/dashboard?today=2026-12-24").json()
    assert "cold_brew" not in {s["slug"] for s in dash2["tag_suggestions"]}
    tags2 = client.get("/api/tags").json()
    assert "cold_brew" not in {s["slug"] for s in tags2["suggestions"]}
    assert "cold_brew" in tags2["dismissed_suggestions"]

    # Undismiss -> reappears cleanly (Undo flow)
    assert client.delete("/api/tags/suggestions/cold_brew/dismiss").status_code == 200
    tags3 = client.get("/api/tags").json()
    assert "cold_brew" in {s["slug"] for s in tags3["suggestions"]}


def test_export_json_and_csv_strict_user_isolation(tmp_path: Path) -> None:
    import csv
    import io

    from app.auth import SESSION_COOKIE, TokenSigner
    from app.db import FocusDB

    cfg = _make_settings(tmp_path)
    app = create_focus_app(cfg)

    # Unauthenticated blocked
    anon = TestClient(app)
    assert anon.get("/api/export").status_code == 401

    # User A logs private data
    client_a = TestClient(app)
    _login_as(client_a, cfg, "admin@example.com")
    client_a.patch("/api/profile", json={"notes": "User A secret clinical note"})
    client_a.post("/api/medications", json={"name": "Vyvanse", "dose": "30mg"})
    client_a.post(
        "/api/pulses",
        json={
            "local_date": "2026-12-24",
            "time_label": "10:15",
            "focus": 3,
            "mood": 2,
            "tags": ["ate_protein"],
            "activity": "coding",
            "note": "Private A pulse",
        },
    )

    # JSON export
    res_json = client_a.get("/api/export?format=json")
    assert res_json.status_code == 200
    assert res_json.headers.get("cache-control") == "no-store"
    assert res_json.headers.get("x-content-type-options") == "nosniff"
    assert "attachment; filename=\"focus-export-" in res_json.headers.get("content-disposition", "")
    body = res_json.json()
    assert body["schema_version"] == 1
    assert body["app"] == "focus"
    assert body["user"]["email"] == "admin@example.com"
    assert body["data"]["profile"]["notes"] == "User A secret clinical note"
    assert len(body["data"]["pulses"]) == 1
    assert body["data"]["pulses"][0]["note"] == "Private A pulse"
    assert len(body["data"]["medications"]) == 1

    # CSV export
    res_csv = client_a.get("/api/export?format=csv")
    assert res_csv.status_code == 200
    assert res_csv.headers.get("cache-control") == "no-store"
    assert ".csv\"" in res_csv.headers.get("content-disposition", "")
    rows = list(csv.DictReader(io.StringIO(res_csv.text)))
    assert len(rows) == 1
    assert rows[0]["activity"] == "coding"
    assert rows[0]["note"] == "Private A pulse"
    assert rows[0]["tags"] == "ate_protein"

    # Invalid format rejected cleanly
    assert client_a.get("/api/export?format=xml").status_code == 400

    # User B export contains ZERO of User A's data
    db = FocusDB(cfg.db_path)
    user_b = db.upsert_user(email="son@example.com", name="Son", picture="", role="member")
    signer = TokenSigner(cfg.app_secret_key)
    client_b = TestClient(app)
    client_b.cookies.set(SESSION_COOKIE, signer.sign_session(user_b["id"], user_b["email"], "member"))
    body_b = client_b.get("/api/export?format=json").json()
    assert body_b["user"]["email"] == "son@example.com"
    assert body_b["data"]["pulses"] == []
    assert body_b["data"]["medications"] == []
    assert body_b["data"]["profile"]["notes"] == ""
    assert "Private A pulse" not in client_b.get("/api/export?format=csv").text


def test_patterns_returns_more_than_8_activity_and_context_signals(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    app = create_focus_app(cfg)
    client = TestClient(app)
    _login_as(client, cfg, "admin@example.com")

    # Seed 10 distinct activities (each logged 2+ times) and 10 distinct tags
    # (each present on 2+ logged days and absent on 2+ logged days) within 30d window
    activities = [f"activity_{i}" for i in range(10)]
    tags = [f"custom_tag_{i}" for i in range(10)]

    # 12 logged days: days 1..10 each carry two tags (sliding window so each tag has 2 days with, 10 without)
    # and two activities (sliding window so each activity has 2 pulses)
    for idx in range(12):
        day = f"2026-12-{13 + idx:02d}"
        if idx < 10:
            t_pair = [tags[idx], tags[(idx + 1) % 10]]
            a1 = activities[idx]
            a2 = activities[(idx + 1) % 10]
            assert (
                client.post(
                    "/api/pulses",
                    json={
                        "local_date": day,
                        "time_label": "09:00",
                        "focus": 3 if idx % 2 == 0 else 2,
                        "mood": 3 if idx % 2 == 0 else 2,
                        "energy": 2,
                        "tags": t_pair,
                        "activity": a1,
                    },
                ).status_code
                == 200
            )
            assert (
                client.post(
                    "/api/pulses",
                    json={
                        "local_date": day,
                        "time_label": "14:00",
                        "focus": 2,
                        "mood": 2,
                        "energy": 2,
                        "activity": a2,
                    },
                ).status_code
                == 200
            )
        else:
            # Extra baseline days without those tags so every tag has >=2 days without
            assert (
                client.post(
                    "/api/pulses",
                    json={
                        "local_date": day,
                        "time_label": "11:00",
                        "focus": 1,
                        "mood": 1,
                        "energy": 1,
                    },
                ).status_code
                == 200
            )

    dash = client.get("/api/dashboard?today=2026-12-24&window_days=30").json()
    analytics = dash["analytics"]
    assert len(analytics["activity_signals"]) == 10
    assert len(analytics["context_signals"]) == 10


def test_multi_med_types_pulses_patch_and_legacy_compat(tmp_path: Path) -> None:
    import sqlite3

    from app.auth import SESSION_COOKIE, TokenSigner
    from app.db import FocusDB

    cfg = _make_settings(tmp_path)
    app = create_focus_app(cfg)
    client = TestClient(app)
    _login_as(client, cfg, "admin@example.com")

    # 1. Expanded med types + legacy aliases accepted cleanly
    lex = client.post(
        "/api/medications",
        json={"name": "Lexapro", "dose": "10mg", "med_type": "antidepressant", "notes": "daily AM"},
    ).json()["medication"]
    vyv = client.post(
        "/api/medications",
        json={"name": "Vyvanse", "dose": "30mg", "med_type": "stimulant", "notes": "school days"},
    ).json()["medication"]
    hyd = client.post(
        "/api/medications",
        json={"name": "Hydroxyzine", "dose": "25mg", "med_type": "anxiety_sleep"},
    ).json()["medication"]
    legacy_other = client.post(
        "/api/medications",
        json={"name": "Magnesium", "dose": "200mg", "med_type": "other"},
    ).json()["medication"]
    assert lex["med_type"] == "antidepressant"
    assert vyv["med_type"] == "stimulant"
    assert hyd["med_type"] == "anxiety_sleep"
    assert legacy_other["med_type"] == "other"

    # 2. Multi-med POST valid even when focus/mood/energy/note are blank;
    #    deduplicates by med_id, auto-hydrates med_name & med_type, mirrors stimulant to legacy columns
    p_multi = client.post(
        "/api/pulses",
        json={
            "local_date": "2026-12-24",
            "time_label": "08:15",
            "med_events": [
                {"med_id": lex["id"], "event": "took_med"},
                {"med_id": vyv["id"], "event": "took_med"},
                {"med_id": vyv["id"], "event": "no_med"},  # overwrites duplicate med_id
            ],
        },
    )
    assert p_multi.status_code == 200
    pm = p_multi.json()["pulse"]
    assert len(pm["med_events"]) == 2
    assert pm["med_events"][0] == {
        "med_id": lex["id"],
        "med_name": "Lexapro 10mg",
        "med_type": "antidepressant",
        "event": "took_med",
    }
    assert pm["med_events"][1] == {
        "med_id": vyv["id"],
        "med_name": "Vyvanse 30mg",
        "med_type": "stimulant",
        "event": "no_med",
    }
    # Legacy mirror prefers stimulant event
    assert pm["med_event"] == "no_med"
    assert pm["med_id"] == vyv["id"]
    assert pm["med_name"] == "Vyvanse 30mg"

    # 3. Non-stimulant-only multi-med pulse mirrors first event
    p_daily = client.post(
        "/api/pulses",
        json={
            "local_date": "2026-12-24",
            "time_label": "21:00",
            "med_events": [
                {"med_id": lex["id"], "event": "took_med"},
                {"med_id": hyd["id"], "event": "no_med"},
            ],
        },
    ).json()["pulse"]
    assert p_daily["med_event"] == "took_med"
    assert p_daily["med_id"] == lex["id"]
    assert p_daily["med_name"] == "Lexapro 10mg"

    # 4. Legacy-only POST populates med_events_json cleanly
    p_legacy_post = client.post(
        "/api/pulses",
        json={
            "local_date": "2026-12-23",
            "time_label": "09:00",
            "med_event": "took_med",
            "med_id": vyv["id"],
        },
    ).json()["pulse"]
    assert p_legacy_post["med_events"] == [
        {
            "med_id": vyv["id"],
            "med_name": "Vyvanse 30mg",
            "med_type": "stimulant",
            "event": "took_med",
        }
    ]

    # 5. Pre-migration legacy DB row (empty med_events_json, legacy med_event set) synthesizes med_events on read
    uid = client.get("/api/auth/me").json()["user"]["id"]
    with sqlite3.connect(cfg.db_path) as conn:
        conn.execute(
            """
            INSERT INTO moment_pulses (
                id, user_id, local_date, occurred_at, time_label,
                med_event, med_id, med_name, med_events_json, tags_json, created_at
            ) VALUES (?, ?, '2026-12-22', '2026-12-22T15:00:00+00:00', '15:00',
                      'wearing_off', ?, 'Vyvanse 30mg', '[]', '[]', '2026-12-22T15:00:00+00:00')
            """,
            ("pls_legacy_row", uid, vyv["id"]),
        )
    pulses_dec22 = client.get("/api/pulses?local_date=2026-12-22").json()["pulses"]
    assert len(pulses_dec22) == 1
    assert pulses_dec22[0]["med_events"] == [
        {
            "med_id": vyv["id"],
            "med_name": "Vyvanse 30mg",
            "med_type": "",
            "event": "wearing_off",
        }
    ]

    # 6. PATCH pulse updates med_events and allows clearing med_events when other facets remain
    patched = client.patch(
        f"/api/pulses/{pm['id']}",
        json={
            "focus": 3,
            "med_events": [
                {"med_id": lex["id"], "event": "took_med"},
                {"med_id": vyv["id"], "event": "took_med"},
            ],
        },
    )
    assert patched.status_code == 200
    pp = patched.json()["pulse"]
    assert pp["focus"] == 3
    assert pp["med_event"] == "took_med"
    assert pp["med_name"] == "Vyvanse 30mg"
    assert len(pp["med_events"]) == 2

    cleared_meds = client.patch(f"/api/pulses/{pm['id']}", json={"med_events": []})
    assert cleared_meds.status_code == 200
    cm = cleared_meds.json()["pulse"]
    assert cm["med_events"] == []
    assert cm["med_event"] == ""
    assert cm["med_id"] == ""
    assert cm["med_name"] == ""

    # Clearing final remaining facet rejected cleanly
    assert client.patch(f"/api/pulses/{pm['id']}", json={"focus": None, "med_events": []}).status_code == 400

    # 7. Offline sync persists multi-med med_events
    sync_res = client.post(
        "/api/offline/sync",
        json={
            "items": [
                {
                    "kind": "pulse",
                    "client_id": "off_multimed_1",
                    "payload": {
                        "local_date": "2026-12-21",
                        "time_label": "08:00",
                        "med_events": [
                            {"med_id": lex["id"], "event": "took_med"},
                            {"med_id": vyv["id"], "event": "no_med"},
                        ],
                    },
                }
            ]
        },
    )
    assert sync_res.status_code == 200
    assert sync_res.json()["synced"] == ["off_multimed_1"]
    synced_pulses = client.get("/api/pulses?local_date=2026-12-21").json()["pulses"]
    assert len(synced_pulses) == 1
    assert len(synced_pulses[0]["med_events"]) == 2

    # 8. Strict user isolation: User B cannot hydrate User A's med_id
    db = FocusDB(cfg.db_path)
    user_b = db.upsert_user(email="son@example.com", name="Son", picture="", role="member")
    signer = TokenSigner(cfg.app_secret_key)
    client_b = TestClient(app)
    client_b.cookies.set(SESSION_COOKIE, signer.sign_session(user_b["id"], user_b["email"], "member"))
    p_b = client_b.post(
        "/api/pulses",
        json={
            "local_date": "2026-12-24",
            "focus": 2,
            "med_events": [{"med_id": vyv["id"], "event": "took_med"}],
        },
    ).json()["pulse"]
    assert p_b["med_events"][0]["med_id"] == ""
    assert p_b["med_events"][0]["med_name"] == ""


def test_multi_med_analytics_combinations_prescriber_summary_and_export(tmp_path: Path) -> None:
    import csv
    import io

    cfg = _make_settings(tmp_path)
    app = create_focus_app(cfg)
    client = TestClient(app)
    _login_as(client, cfg, "admin@example.com")

    lex = client.post(
        "/api/medications",
        json={"name": "Lexapro", "dose": "10mg", "med_type": "antidepressant", "notes": "daily morning"},
    ).json()["medication"]
    vyv = client.post(
        "/api/medications",
        json={"name": "Vyvanse", "dose": "30mg", "med_type": "stimulant", "notes": "as needed"},
    ).json()["medication"]

    # Days 1-2: Lexapro + Vyvanse (with wearing_off 6.5h later and 1 crash)
    for idx, d in enumerate(("2026-12-19", "2026-12-20")):
        assert client.post(
            "/api/pulses",
            json={
                "local_date": d,
                "occurred_at": f"{d}T08:30:00+00:00",
                "time_label": "08:30",
                "focus": 3,
                "mood": 3,
                "energy": 2,
                "med_events": [
                    {"med_id": lex["id"], "event": "took_med"},
                    {"med_id": vyv["id"], "event": "took_med"},
                ],
            },
        ).status_code == 200
        assert client.post(
            "/api/pulses",
            json={
                "local_date": d,
                "occurred_at": f"{d}T15:00:00+00:00",
                "time_label": "15:00",
                "focus": 3,
                "mood": 3,
                "energy": 2,
                "med_events": [
                    {"med_id": vyv["id"], "event": "wearing_off"},
                ],
            },
        ).status_code == 200
        if idx == 0:
            assert client.post(
                "/api/pulses",
                json={
                    "local_date": d,
                    "occurred_at": f"{d}T17:00:00+00:00",
                    "time_label": "17:00",
                    "med_events": [{"med_id": vyv["id"], "event": "crash"}],
                },
            ).status_code == 200

    # Days 3-4: Lexapro only (skipped Vyvanse)
    for d in ("2026-12-21", "2026-12-22"):
        assert client.post(
            "/api/pulses",
            json={
                "local_date": d,
                "occurred_at": f"{d}T09:00:00+00:00",
                "time_label": "09:00",
                "focus": 2,
                "mood": 3,
                "energy": 2,
                "med_events": [
                    {"med_id": lex["id"], "event": "took_med"},
                    {"med_id": vyv["id"], "event": "no_med"},
                ],
            },
        ).status_code == 200

    # Days 5-6: Neither med
    for d in ("2026-12-23", "2026-12-24"):
        assert client.post(
            "/api/pulses",
            json={
                "local_date": d,
                "occurred_at": f"{d}T10:00:00+00:00",
                "time_label": "10:00",
                "focus": 1,
                "mood": 1,
                "energy": 1,
                "med_events": [
                    {"med_id": lex["id"], "event": "no_med"},
                    {"med_id": vyv["id"], "event": "no_med"},
                ],
            },
        ).status_code == 200

    dash = client.get("/api/dashboard?today=2026-12-24&window_days=30").json()
    mc = dash["analytics"]["med_comparison"]
    assert mc["multi_med"] is True
    assert mc["sufficient"] is True
    assert mc["med"]["days"] == 4
    assert mc["no_med"]["days"] == 2
    assert mc["avg_hours_to_drop"] == 6.5

    by_med = {m["med_name"]: m for m in mc["by_medication"]}
    assert set(by_med.keys()) == {"Lexapro 10mg", "Vyvanse 30mg"}

    lex_stat = by_med["Lexapro 10mg"]
    assert lex_stat["days_taken"] == 4
    assert lex_stat["days_skipped"] == 2
    assert lex_stat["sufficient"] is True
    assert lex_stat["with"]["mood"] == 3.0
    assert lex_stat["without"]["mood"] == 1.0

    vyv_stat = by_med["Vyvanse 30mg"]
    assert vyv_stat["days_taken"] == 2
    assert vyv_stat["days_skipped"] == 4
    assert vyv_stat["wearing_off_count"] == 2
    assert vyv_stat["crash_count"] == 1
    assert vyv_stat["avg_hours_to_drop"] == 6.5
    assert vyv_stat["with"]["focus"] == 3.0
    assert vyv_stat["without"]["focus"] == 1.5

    combos = {c["label"]: c for c in mc["combinations"]}
    assert set(combos.keys()) == {"Lexapro 10mg + Vyvanse 30mg", "Lexapro 10mg only", "No meds"}
    assert combos["Lexapro 10mg + Vyvanse 30mg"]["days"] == 2
    assert combos["Lexapro 10mg + Vyvanse 30mg"]["focus"] == 3.0
    assert combos["Lexapro 10mg only"]["days"] == 2
    assert combos["Lexapro 10mg only"]["focus"] == 2.0
    assert combos["Lexapro 10mg only"]["mood"] == 3.0
    assert combos["No meds"]["days"] == 2
    assert combos["No meds"]["focus"] == 1.0

    # Doctor Summary includes per-med counts, wear-off/crash, and Daily Medication Combinations
    summary = client.get("/api/summary/prescriber?today=2026-12-24&window_days=30").json()
    md = summary["markdown"]
    assert "Lexapro 10mg (daily morning) [Antidepressant]" in md
    assert "Vyvanse 30mg (as needed) [Stimulant]" in md
    assert "taken 2d, skipped 4d, 2 wearing-off, 1 crash" in md
    assert "taken 4d, skipped 2d" in md
    assert "### Daily Medication Combinations" in md
    assert "Lexapro 10mg + Vyvanse 30mg (2d)" in md
    assert "Lexapro 10mg only (2d)" in md

    # Export JSON & CSV include med_events cleanly
    exp_json = client.get("/api/export?format=json").json()
    assert any(len(p.get("med_events") or []) == 2 for p in exp_json["data"]["pulses"])

    exp_csv = client.get("/api/export?format=csv")
    assert exp_csv.status_code == 200
    rows = list(csv.DictReader(io.StringIO(exp_csv.text)))
    assert "med_events" in rows[0]
    assert any("Lexapro 10mg:took_med" in r["med_events"] and "Vyvanse 30mg:no_med" in r["med_events"] for r in rows)


def test_post_dose_curve_crash_fingerprint_and_prescriber_summary(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    app = create_focus_app(cfg)
    client = TestClient(app)
    _login_as(client, cfg, "admin@example.com")

    vyv = client.post(
        "/api/medications",
        json={"name": "Vyvanse", "dose": "30mg", "med_type": "stimulant"},
    ).json()["medication"]
    lex = client.post(
        "/api/medications",
        json={"name": "Lexapro", "dose": "10mg", "med_type": "antidepressant"},
    ).json()["medication"]

    # 2 crash days: took at 08:00, peaked at 10:30 (+2.5h), crashed at 14:30 (+6.5h) with skipped_meal & caffeine
    for d in ("2026-12-20", "2026-12-21"):
        assert client.post(
            "/api/pulses",
            json={
                "local_date": d,
                "occurred_at": f"{d}T08:00:00+00:00",
                "time_label": "08:00",
                "focus": 2,
                "mood": 2,
                "energy": 2,
                "med_events": [
                    {"med_id": lex["id"], "event": "took_med"},
                    {"med_id": vyv["id"], "event": "took_med"},
                ],
                "tags": ["caffeine"],
            },
        ).status_code == 200
        assert client.post(
            "/api/pulses",
            json={
                "local_date": d,
                "occurred_at": f"{d}T10:30:00+00:00",
                "time_label": "10:30",
                "focus": 3,
                "mood": 3,
                "energy": 2,
            },
        ).status_code == 200
        assert client.post(
            "/api/pulses",
            json={
                "local_date": d,
                "occurred_at": f"{d}T14:30:00+00:00",
                "time_label": "14:30",
                "focus": 1,
                "mood": 1,
                "energy": 1,
                "med_events": [{"med_id": vyv["id"], "event": "crash"}],
                "tags": ["skipped_meal"],
            },
        ).status_code == 200

    # 2 smooth med days (baseline without crash, without skipped_meal or caffeine)
    for d in ("2026-12-22", "2026-12-23"):
        assert client.post(
            "/api/pulses",
            json={
                "local_date": d,
                "occurred_at": f"{d}T08:00:00+00:00",
                "time_label": "08:00",
                "focus": 2,
                "mood": 3,
                "energy": 2,
                "med_events": [
                    {"med_id": lex["id"], "event": "took_med"},
                    {"med_id": vyv["id"], "event": "took_med"},
                ],
                "tags": ["ate_protein"],
            },
        ).status_code == 200
        assert client.post(
            "/api/pulses",
            json={
                "local_date": d,
                "occurred_at": f"{d}T11:00:00+00:00",
                "time_label": "11:00",
                "focus": 3,
                "mood": 3,
                "energy": 2,
            },
        ).status_code == 200
        assert client.post(
            "/api/pulses",
            json={
                "local_date": d,
                "occurred_at": f"{d}T15:00:00+00:00",
                "time_label": "15:00",
                "focus": 2,
                "mood": 2,
                "energy": 2,
            },
        ).status_code == 200

    dash = client.get("/api/dashboard?today=2026-12-24&window_days=30").json()
    pdc = dash["analytics"]["post_dose_curve"]
    assert pdc["sufficient"] is True
    assert pdc["total_entries"] == 12
    assert pdc["peak_focus_window"] == "2–4h"
    buckets_by_key = {b["key"]: b for b in pdc["buckets"]}
    assert buckets_by_key["0_2"]["count"] == 4
    assert buckets_by_key["2_4"]["focus"] == 3.0
    assert buckets_by_key["6_8"]["count"] == 4
    assert buckets_by_key["6_8"]["crash_count"] == 2
    assert buckets_by_key["6_8"]["drop_count"] == 2
    assert buckets_by_key["6_8"]["focus"] == 1.5

    cfp = dash["analytics"]["crash_fingerprint"]
    assert cfp["has_signal"] is True
    assert cfp["crash_pulses"] == 2
    assert cfp["drop_pulses"] == 2
    assert cfp["crash_days"] == 2
    assert cfp["typical_post_dose_window"] == "6–8h"
    assert cfp["typical_clock_window"] == "2–4 PM"
    assert cfp["avg_hours_to_drop"] == 6.5
    top_tag_slugs = {t["tag"]: t for t in cfp["top_tags"]}
    assert "skipped_meal" in top_tag_slugs
    assert top_tag_slugs["skipped_meal"]["crash_pct"] == 100
    assert top_tag_slugs["skipped_meal"]["baseline_pct"] == 0
    assert "caffeine" in top_tag_slugs
    assert "6–8h post-dose" in cfp["summary"]

    summary = client.get("/api/summary/prescriber?today=2026-12-24&window_days=30").json()
    md = summary["markdown"]
    assert "**Post-dose response curve:**" in md
    assert "**Crash / wear-off fingerprint:**" in md
    assert "6–8h post-dose" in md


def test_active_experiment_partial_backfill_streak_days_remaining_and_impact(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    app = create_focus_app(cfg)
    client = TestClient(app)
    _login_as(client, cfg, "admin@example.com")

    exp = client.post(
        "/api/experiments",
        json={"catalog_key": "protein_first", "start_date": "2026-12-20", "target_days": 7},
    ).json()["experiment"]
    eid = exp["id"]

    # Seed focus/mood pulses on both on-days and off-days for live impact preview
    for d, focus, mood in (
        ("2026-12-18", 1, 1),
        ("2026-12-19", 1, 2),
        ("2026-12-20", 3, 3),
        ("2026-12-21", 2, 2),
        ("2026-12-22", 3, 3),
        ("2026-12-23", 3, 3),
    ):
        assert client.post(
            "/api/pulses",
            json={"local_date": d, "time_label": "10:00", "focus": focus, "mood": mood},
        ).status_code == 200

    # Backfill 4 consecutive days including an honest 'partial' day
    for d, status in (
        ("2026-12-20", "done"),
        ("2026-12-21", "partial"),
        ("2026-12-22", "done"),
        ("2026-12-23", "done"),
    ):
        assert client.put(
            f"/api/experiments/{eid}/checkin",
            json={"local_date": d, "status": status},
        ).status_code == 200

    # Today (2026-12-24) is still unlogged -> streak continues from yesterday (4d), 2d left
    dash1 = client.get("/api/dashboard?today=2026-12-24").json()
    e1 = next(e for e in dash1["analytics"]["experiments"] if e["id"] == eid)
    assert e1["elapsed_days"] == 5
    assert e1["days_remaining"] == 2
    assert e1["cycle_done"] == 4
    assert e1["cycle_partial"] == 1
    assert e1["current_streak"] == 4
    assert e1["done_dates"] == ["2026-12-20", "2026-12-21", "2026-12-22", "2026-12-23"]
    assert e1["partial_dates"] == ["2026-12-21"]
    assert e1["impact"]["sufficient"] is True
    assert e1["impact"]["focus_on"] == 2.75
    assert e1["impact"]["focus_off"] == 1.0

    # Mark today partial -> streak increments to 5
    assert client.put(
        f"/api/experiments/{eid}/checkin",
        json={"local_date": "2026-12-24", "status": "partial"},
    ).status_code == 200
    dash2 = client.get("/api/dashboard?today=2026-12-24").json()
    e2 = next(e for e in dash2["analytics"]["experiments"] if e["id"] == eid)
    assert e2["today_status"] == "partial"
    assert e2["current_streak"] == 5
    assert e2["cycle_partial"] == 2

    # Mark today skipped -> streak resets to 0
    assert client.put(
        f"/api/experiments/{eid}/checkin",
        json={"local_date": "2026-12-24", "status": "skipped"},
    ).status_code == 200
    dash3 = client.get("/api/dashboard?today=2026-12-24").json()
    e3 = next(e for e in dash3["analytics"]["experiments"] if e["id"] == eid)
    assert e3["today_status"] == "skipped"
    assert e3["current_streak"] == 0

    # Clear today's check-in -> streak restores to 4
    assert client.delete(f"/api/experiments/{eid}/checkin/2026-12-24").status_code == 200
    dash4 = client.get("/api/dashboard?today=2026-12-24").json()
    e4 = next(e for e in dash4["analytics"]["experiments"] if e["id"] == eid)
    assert e4["today_status"] == ""
    assert e4["current_streak"] == 4


def test_series_adherence_crash_flags_and_pulses_range_query(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    app = create_focus_app(cfg)
    client = TestClient(app)
    _login_as(client, cfg, "admin@example.com")

    lex = client.post(
        "/api/medications",
        json={"name": "Lexapro", "dose": "10mg", "med_type": "antidepressant"},
    ).json()["medication"]
    vyv = client.post(
        "/api/medications",
        json={"name": "Vyvanse", "dose": "20mg", "med_type": "stimulant"},
    ).json()["medication"]

    # Day 1: both taken + crash on Vyvanse
    assert client.post(
        "/api/pulses",
        json={
            "local_date": "2026-12-22",
            "occurred_at": "2026-12-22T08:00:00+00:00",
            "time_label": "08:00",
            "focus": 3,
            "mood": 2,
            "med_events": [
                {"med_id": lex["id"], "event": "took_med"},
                {"med_id": vyv["id"], "event": "took_med"},
            ],
        },
    ).status_code == 200
    assert client.post(
        "/api/pulses",
        json={
            "local_date": "2026-12-22",
            "occurred_at": "2026-12-22T15:00:00+00:00",
            "time_label": "15:00",
            "mood": 1,
            "med_events": [{"med_id": vyv["id"], "event": "crash"}],
        },
    ).status_code == 200

    # Day 2: Lexapro taken, Vyvanse skipped
    assert client.post(
        "/api/pulses",
        json={
            "local_date": "2026-12-23",
            "occurred_at": "2026-12-23T09:00:00+00:00",
            "time_label": "09:00",
            "focus": 2,
            "mood": 3,
            "med_events": [
                {"med_id": lex["id"], "event": "took_med"},
                {"med_id": vyv["id"], "event": "no_med"},
            ],
        },
    ).status_code == 200

    # Day 3: Lexapro taken, Vyvanse taken + wearing_off
    assert client.post(
        "/api/pulses",
        json={
            "local_date": "2026-12-24",
            "occurred_at": "2026-12-24T08:30:00+00:00",
            "time_label": "08:30",
            "focus": 3,
            "mood": 3,
            "med_events": [
                {"med_id": lex["id"], "event": "took_med"},
                {"med_id": vyv["id"], "event": "took_med"},
            ],
        },
    ).status_code == 200
    assert client.post(
        "/api/pulses",
        json={
            "local_date": "2026-12-24",
            "occurred_at": "2026-12-24T15:00:00+00:00",
            "time_label": "15:00",
            "med_events": [{"med_id": vyv["id"], "event": "wearing_off"}],
        },
    ).status_code == 200

    dash = client.get("/api/dashboard?today=2026-12-24&window_days=14").json()
    series_by_date = {pt["date"]: pt for pt in dash["analytics"]["series"]}

    d22 = series_by_date["2026-12-22"]
    assert "Lexapro 10mg" in d22["med_names_taken"]
    assert "Vyvanse 20mg" in d22["med_names_taken"]
    assert d22["has_crash"] is True
    assert d22["crash_count"] == 1

    d23 = series_by_date["2026-12-23"]
    assert d23["med_names_taken"] == ["Lexapro 10mg"]
    assert d23["skipped_med_names"] == ["Vyvanse 20mg"]
    assert d23["has_crash"] is False
    assert d23["has_wear_off"] is False

    d24 = series_by_date["2026-12-24"]
    assert d24["has_crash"] is False
    assert d24["has_wear_off"] is True

    by_med = {m["med_name"]: m for m in dash["analytics"]["med_comparison"]["by_medication"]}
    assert by_med["Lexapro 10mg"]["adherence_pct"] == round(100 * 3 / 14)
    assert by_med["Vyvanse 20mg"]["adherence_pct"] == round(100 * 2 / 14)

    # F3: GET /api/pulses?days=...&today=... returns multi-day entries
    pulses_res = client.get("/api/pulses?days=14&today=2026-12-24").json()
    assert len(pulses_res["pulses"]) == 5


def test_pattern_matched_lab_deck_recommendations(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    app = create_focus_app(cfg)
    client = TestClient(app)
    _login_as(client, cfg, "admin@example.com")

    vyv = client.post(
        "/api/medications",
        json={"name": "Vyvanse", "dose": "30mg", "med_type": "stimulant"},
    ).json()["medication"]

    # Seed signals:
    # - 2 med + caffeine days with low mood, phone_spiral, and afternoon crashes
    # - 2 med + no-caffeine days with high mood/focus (clean baseline)
    for d in ("2026-12-20", "2026-12-21"):
        assert client.post(
            "/api/pulses",
            json={
                "local_date": d,
                "occurred_at": f"{d}T08:30:00+00:00",
                "time_label": "08:30",
                "focus": 1,
                "mood": 1,
                "energy": 3,
                "med_events": [{"med_id": vyv["id"], "event": "took_med"}],
                "tags": ["caffeine", "phone_spiral"],
            },
        ).status_code == 200
        assert client.post(
            "/api/pulses",
            json={
                "local_date": d,
                "occurred_at": f"{d}T15:00:00+00:00",
                "time_label": "15:00",
                "focus": 1,
                "mood": 1,
                "energy": 1,
                "med_events": [{"med_id": vyv["id"], "event": "crash"}],
            },
        ).status_code == 200

    for d in ("2026-12-22", "2026-12-23"):
        assert client.post(
            "/api/pulses",
            json={
                "local_date": d,
                "occurred_at": f"{d}T08:30:00+00:00",
                "time_label": "08:30",
                "focus": 3,
                "mood": 3,
                "energy": 2,
                "med_events": [{"med_id": vyv["id"], "event": "took_med"}],
                "tags": ["ate_protein"],
            },
        ).status_code == 200

    deal = client.get(
        "/api/catalog/deal?goal=all&effort=low_medium&count=3&today=2026-12-24&window_days=30"
    ).json()
    items = deal["items"]
    assert len(items) == 3
    keys = [i["key"] for i in items]
    # Top matched recommendations should surface ahead of alphabetical defaults
    assert "no_caffeine_with_meds" in keys
    assert "phone_other_room_20m" in keys
    assert all(i.get("match_reason", "").startswith("Matched:") for i in items)

    # Goal-scoped meds deal surfaces crash & caffeine matched experiments
    meds_deal = client.get(
        "/api/catalog/deal?goal=meds&effort=low_medium&count=3&today=2026-12-24&window_days=30"
    ).json()["items"]
    meds_keys = [i["key"] for i in meds_deal]
    assert meds_keys[0] == "no_caffeine_with_meds"
    assert "afternoon_water_snack" in meds_keys
    assert all(i.get("match_reason", "").startswith("Matched:") for i in meds_deal)

    # Starting a matched experiment excludes it from future deals
    assert client.post(
        "/api/experiments",
        json={"catalog_key": "no_caffeine_with_meds", "start_date": "2026-12-24"},
    ).status_code == 200
    after = client.get(
        "/api/catalog/deal?goal=meds&effort=low_medium&count=3&today=2026-12-24&window_days=30"
    ).json()["items"]
    assert all(i["key"] != "no_caffeine_with_meds" for i in after)


def test_custom_facets_mapped_discontinuous_reset_summary_and_isolation(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    app = create_focus_app(cfg)
    client = TestClient(app)
    _login_as(client, cfg, "admin@example.com")

    # 1. Default facets shape
    f0 = client.get("/api/facets").json()["facet_config"]
    assert f0["facets"]["focus"]["label"] == "Focus"
    assert f0["facets"]["focus"]["options"] == {"1": "Low", "2": "Okay", "3": "High"}
    assert f0["show_meds"] is None
    assert f0["history"] == []

    # 2. Seed historical pulses
    p1 = client.post(
        "/api/pulses",
        json={
            "local_date": "2026-12-20",
            "occurred_at": "2026-12-20T09:00:00+00:00",
            "time_label": "09:00",
            "focus": 1,
            "mood": 3,
            "energy": 2,
            "tags": ["moved"],
        },
    ).json()["pulse"]
    p2 = client.post(
        "/api/pulses",
        json={
            "local_date": "2026-12-21",
            "occurred_at": "2026-12-21T10:00:00+00:00",
            "time_label": "10:00",
            "focus": 3,
            "mood": 2,
            "energy": 1,
            "tags": ["moved"],
        },
    ).json()["pulse"]

    # 3. Mapped update with historical value_maps remapping (focus: 1->2, 3->1)
    mapped_res = client.patch(
        "/api/facets",
        json={
            "facets": {
                "focus": {
                    "label": "Locked in",
                    "options": {"1": "Scattered", "2": "Mid", "3": "Locked"},
                    "enabled": True,
                }
            },
            "continuity": "mapped",
            "value_maps": {"focus": {"1": 2, "3": 1}},
            "show_meds": False,
        },
    )
    assert mapped_res.status_code == 200
    f1 = mapped_res.json()["facet_config"]
    assert f1["facets"]["focus"]["label"] == "Locked in"
    assert f1["facets"]["focus"]["options"]["3"] == "Locked"
    assert f1["facets"]["focus"]["effective_from"] == ""
    assert f1["show_meds"] is False
    assert len(f1["history"]) == 1

    # Verify old pulses were remapped atomically (p1: 1->2, p2: 3->1)
    pulses_after_map = {
        p["id"]: p
        for p in client.get("/api/pulses?days=14&today=2026-12-24").json()["pulses"]
    }
    assert pulses_after_map[p1["id"]]["focus"] == 2
    assert pulses_after_map[p2["id"]]["focus"] == 1

    # 4. Discontinuous change on mood sets effective_from on mood only
    disc_res = client.patch(
        "/api/facets",
        json={
            "facets": {
                "mood": {
                    "label": "Stress",
                    "options": {"1": "Calm", "2": "Tense", "3": "Stressed"},
                    "enabled": True,
                }
            },
            "continuity": "discontinuous",
        },
    )
    assert disc_res.status_code == 200
    f2 = disc_res.json()["facet_config"]
    assert f2["facets"]["mood"]["label"] == "Stress"
    assert f2["facets"]["mood"]["effective_from"] != ""
    assert f2["facets"]["focus"]["effective_from"] == ""
    assert len(f2["history"]) == 2

    # Pre-break pulses keep raw mood in DB, but analytics excludes them from mood series/aggregates
    dash_before_new = client.get("/api/dashboard?today=2026-12-24&window_days=14").json()
    series_by_date = {pt["date"]: pt for pt in dash_before_new["analytics"]["series"]}
    assert series_by_date["2026-12-20"]["focus"] == 2.0
    assert series_by_date["2026-12-20"]["mood"] is None
    assert series_by_date["2026-12-21"]["focus"] == 1.0
    assert series_by_date["2026-12-21"]["mood"] is None

    # Adding a new pulse AFTER the effective_from cutoff appears in analytics
    assert client.post(
        "/api/pulses",
        json={
            "local_date": "2026-12-24",
            "occurred_at": "2099-01-01T12:00:00+00:00",
            "time_label": "12:00",
            "focus": 3,
            "mood": 2,
            "energy": 3,
        },
    ).status_code == 200
    dash_after_new = client.get("/api/dashboard?today=2026-12-24&window_days=14").json()
    s24 = next(pt for pt in dash_after_new["analytics"]["series"] if pt["date"] == "2026-12-24")
    assert s24["mood"] == 2.0
    assert s24["focus"] == 3.0

    # 5. Adding a medication automatically resets explicit show_meds=False back to auto (None)
    assert client.post(
        "/api/medications",
        json={"name": "Concerta", "dose": "18mg", "med_type": "stimulant"},
    ).status_code == 200
    assert client.get("/api/facets").json()["facet_config"]["show_meds"] is None

    # 6. Export includes facet_config; prescriber summary uses custom labels & Habits (not Playbook)
    exp_habit = client.post(
        "/api/experiments",
        json={
            "title": "Morning stretch",
            "rule_text": "Stretch 5 minutes after waking up.",
            "status": "playbook",
            "start_date": "2026-12-24",
        },
    )
    assert exp_habit.status_code == 200
    assert exp_habit.json()["experiment"]["status"] == "playbook"

    export_data = client.get("/api/export?format=json").json()
    assert export_data["data"]["facet_config"]["facets"]["focus"]["label"] == "Locked in"
    assert export_data["data"]["facet_config"]["facets"]["mood"]["label"] == "Stress"

    summary_md = client.get("/api/summary/prescriber?window_days=30&today=2026-12-24").json()["markdown"]
    assert "Locked in" in summary_md
    assert "Stress" in summary_md
    assert "## Habits & Experiments" in summary_md
    assert "Playbook" not in summary_md

    # 7. Strict per-user isolation BEFORE resetting admin's custom facets
    from app.auth import SESSION_COOKIE, TokenSigner
    from app.db import FocusDB

    db = FocusDB(cfg.db_path)
    user_b = db.upsert_user(email="son@example.com", name="Son", picture="", role="member")
    signer = TokenSigner(cfg.app_secret_key)
    client_son = TestClient(app)
    client_son.cookies.set(SESSION_COOKIE, signer.sign_session(user_b["id"], user_b["email"], "member"))
    son_facets = client_son.get("/api/facets").json()["facet_config"]
    assert son_facets["facets"]["focus"]["label"] == "Focus"
    assert son_facets["facets"]["mood"]["label"] == "Mood"
    assert son_facets["history"] == []

    # 8. Reset restores defaults without losing pulses
    reset_res = client.post("/api/facets/reset")
    assert reset_res.status_code == 200
    f_reset = reset_res.json()["facet_config"]
    assert f_reset["facets"]["focus"]["label"] == "Focus"
    assert f_reset["facets"]["mood"]["label"] == "Mood"
    assert len(client.get("/api/pulses?days=14&today=2026-12-24").json()["pulses"]) == 3


def test_tag_rename_and_advisor_facets_and_manage_tags_proposals(tmp_path: Path) -> None:
    reply = (
        "Got it — I can swap the Focus bar labels and tidy up your tags.\n\n"
        "```focus-proposal\n"
        + json.dumps(
            {
                "action_type": "update_facets",
                "title": "Customize Focus bar",
                "summary": "Rename Focus buttons to Foggy / Fine / Sharp.",
                "payload": {
                    "continuity": "mapped",
                    "facets": {
                        "focus": {
                            "label": "Brain",
                            "options": {"1": "Foggy", "2": "Fine", "3": "Sharp"},
                            "enabled": True,
                        }
                    },
                },
            }
        )
        + "\n```\n\n```focus-proposal\n"
        + json.dumps(
            {
                "action_type": "manage_tags",
                "title": "Tidy tags",
                "summary": "Add Gaming, rename Moved to Workout, hide Stuck.",
                "payload": {
                    "add": [{"label": "Gaming", "category": "context"}],
                    "rename": [{"from_slug": "moved", "to_label": "Workout"}],
                    "remove": ["stuck"],
                },
            }
        )
        + "\n```"
    )
    fake_runner = FakeCoachRunner(reply)
    cfg = _make_settings(tmp_path)
    app = create_focus_app(cfg, coach_runner=fake_runner)
    client = TestClient(app)
    _login_as(client, cfg, "admin@example.com")

    # 1. Create a typo tag, log a pulse with it, then rename via PATCH /api/tags/{slug}
    assert client.post("/api/tags", json={"label": "Excercised", "category": "context"}).status_code == 200
    p = client.post(
        "/api/pulses",
        json={
            "local_date": "2026-12-24",
            "time_label": "09:30",
            "focus": 3,
            "tags": ["excercised", "moved"],
        },
    ).json()["pulse"]

    ren = client.patch("/api/tags/excercised", json={"label": "Exercised"})
    assert ren.status_code == 200
    assert ren.json()["tag"]["slug"] == "exercised"

    pulses = client.get("/api/pulses?date=2026-12-24").json()["pulses"]
    assert pulses[0]["id"] == p["id"]
    assert "exercised" in pulses[0]["tags"]
    assert "excercised" not in pulses[0]["tags"]

    # 2. Run Advisor chat & inspect prompt + proposals + zero-leak SSE
    th = client.post("/api/advisor/threads", json={"title": "Custom setup"}).json()["thread"]
    resp = client.post(
        f"/api/advisor/threads/{th['id']}/chat",
        json={"message": "Can we rename Focus to Brain and fix my tags?", "today": "2026-12-24"},
    )
    assert resp.status_code == 200
    events = [json.loads(line[5:].strip()) for line in resp.text.splitlines() if line.startswith("data:")]
    deltas = "".join(e.get("content", "") for e in events if e["type"] == "delta")
    assert "focus-proposal" not in deltas

    done_ev = next(e for e in events if e["type"] == "done")
    assert "focus-proposal" not in (done_ev.get("message", {}).get("content", ""))
    props = done_ev["proposals"]
    assert len(props) == 2
    assert {pr["action_type"] for pr in props} == {"update_facets", "manage_tags"}

    # Check Turn 1 prompt tone, brevity, habits, no-internal-filename, and facet summary
    prompt_1 = fake_runner.calls[0]["prompt"]
    assert "teacher or therapist" in prompt_1
    assert "2–5 short sentences" in prompt_1
    assert "Never mention internal filenames" in prompt_1
    assert '"Habits"' in prompt_1
    assert "update_facets" in prompt_1
    assert "manage_tags" in prompt_1
    assert "Current button bars (1-3):" in prompt_1

    # Apply both proposals
    for pr in props:
        res = client.post(f"/api/advisor/proposals/{pr['id']}/apply")
        assert res.status_code == 200
        assert res.json()["proposal"]["status"] == "applied"

    # Verify update_facets took effect
    fc = client.get("/api/facets").json()["facet_config"]
    assert fc["facets"]["focus"]["label"] == "Brain"
    assert fc["facets"]["focus"]["options"] == {"1": "Foggy", "2": "Fine", "3": "Sharp"}

    # Verify manage_tags added Gaming, renamed Moved -> Workout (migrating pulse!), hid Stuck
    tags_after = {t["slug"]: t for t in client.get("/api/tags").json()["tags"]}
    assert "gaming" in tags_after
    assert "workout" in tags_after
    assert "moved" not in tags_after
    assert "stuck" not in tags_after

    pulses_after = client.get("/api/pulses?date=2026-12-24").json()["pulses"]
    assert "workout" in pulses_after[0]["tags"]
    assert "moved" not in pulses_after[0]["tags"]

    # Check Turn 2 follow-up prompt includes brevity reminder
    resp2 = client.post(
        f"/api/advisor/threads/{th['id']}/chat",
        json={"message": "Thanks!", "today": "2026-12-24"},
    )
    assert resp2.status_code == 200
    prompt_2 = fake_runner.calls[1]["prompt"]
    assert "2–5 short sentences" in prompt_2
    assert "1–2 short questions" in prompt_2


def test_timezone_awareness_and_travel_day_post_dose(tmp_path: Path, monkeypatch) -> None:
    """Focus Lab follows X-Timezone by default, preserves pulse tz, and computes cross-tz post-dose lag by UTC instant."""
    from datetime import UTC, datetime
    from zoneinfo import ZoneInfo

    import app.tz as tz_mod

    fixed_utc = datetime(2026, 12, 25, 1, 30, 0, tzinfo=UTC)
    monkeypatch.setattr(
        tz_mod,
        "now_in_tz",
        lambda tz_name: fixed_utc.astimezone(ZoneInfo(tz_mod.validate_tz(tz_name) or "UTC")),
    )

    cfg = _make_settings(tmp_path)
    app = create_focus_app(cfg, coach_runner=FakeCoachRunner("ok"))
    client = TestClient(app)
    assert client.post("/api/auth/dev-login", json={"email": "admin@example.com"}).status_code == 200

    # New profile defaults to Auto ("") — NOT Chicago — and resolves X-Timezone
    prof = client.get("/api/profile", headers={"X-Timezone": "America/Los_Angeles"}).json()["profile"]
    assert prof["timezone"] == ""
    assert prof["effective_timezone"] == "America/Los_Angeles"

    # Dashboard without ?today= falls back to client's local date (Dec 24 PST, not Dec 25 UTC)
    dash = client.get("/api/dashboard", headers={"X-Timezone": "America/Los_Angeles"}).json()
    assert dash["today"] == "2026-12-24"
    assert dash["effective_timezone"] == "America/Los_Angeles"

    # Travel day: take stimulant at 08:00 PST (16:00Z), fly east, log crash at 17:00 EST (22:00Z)
    # True physical elapsed time = 6.0h (NOT 17:00 - 08:00 = 9.0h!)
    p1 = client.post(
        "/api/pulses",
        headers={"X-Timezone": "America/Los_Angeles"},
        json={
            "local_date": "2026-12-24",
            "time_label": "08:00",
            "occurred_at": "2026-12-24T16:00:00Z",
            "focus": 3,
            "med_event": "took_med",
        },
    )
    assert p1.status_code == 200
    assert p1.json()["pulse"]["tz"] == "America/Los_Angeles"

    p2 = client.post(
        "/api/pulses",
        headers={"X-Timezone": "America/New_York"},
        json={
            "local_date": "2026-12-24",
            "time_label": "17:00",
            "occurred_at": "2026-12-24T22:00:00Z",
            "focus": 1,
            "med_event": "crash",
            "note": "Post-flight dip",
        },
    )
    assert p2.status_code == 200
    assert p2.json()["pulse"]["tz"] == "America/New_York"

    # Editing note without changing time must preserve exact occurred_at instant!
    upd = client.patch(
        f"/api/pulses/{p2.json()['pulse']['id']}",
        headers={"X-Timezone": "America/Los_Angeles"},
        json={"note": "Post-flight dip updated"},
    )
    assert upd.status_code == 200
    assert upd.json()["pulse"]["occurred_at"] == "2026-12-24T22:00:00Z"

    # Pulse with missing time_label uses tz to determine local hour (2026-12-25T01:30Z = 17:30 PST -> evening, NOT morning!)
    p3 = client.post(
        "/api/pulses",
        headers={"X-Timezone": "America/Los_Angeles"},
        json={
            "local_date": "2026-12-24",
            "time_label": "",
            "occurred_at": "2026-12-25T01:30:00Z",
            "mood": 2,
        },
    )
    assert p3.status_code == 200

    dash2 = client.get("/api/dashboard", headers={"X-Timezone": "America/Los_Angeles"}).json()
    analytics = dash2["analytics"]
    assert analytics["med_comparison"]["avg_hours_to_drop"] == 6.0
    assert analytics["time_of_day"]["evening"]["count"] == 2  # 17:00 EST + 17:30 PST

    # Export filename honors toolbox_tz cookie
    client.cookies.set("toolbox_tz", "America/Los_Angeles")
    exp = client.get("/api/export?format=csv")
    assert exp.status_code == 200
    assert "focus-export-2026-12-24.csv" in exp.headers.get("Content-Disposition", "")
    assert "America/New_York" in exp.text

    # Invalid profile timezone rejected
    assert client.patch("/api/profile", json={"timezone": "Not/A_Zone"}).status_code == 400






