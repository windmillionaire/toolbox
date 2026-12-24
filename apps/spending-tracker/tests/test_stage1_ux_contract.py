from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings, derive_suite_app_url, get_suite_apps_for_user
from app.main import create_spending_app
from app.prompts import StreamingProposalSanitizer


def _make_settings(tmp_path: Path, allowlist_file: Path | None = None, wake_origin: str = "https://wake.example.com") -> Settings:
    return Settings(
        root_dir=tmp_path,
        data_dir=tmp_path / "data",
        spending_origin="http://testserver",
        wake_origin=wake_origin,
        google_oauth_client_id="",
        app_secret_key="test-secret-key-1234567890abcdef",
        admin_emails=frozenset({"alice@example.com"}),
        member_emails=frozenset({"bob@example.com"}),
        gemini_api_key="",
        member_default_model="gemini-helium-high",
        member_default_effort="high",
        admin_default_model="gemini-4-neon-high",
        admin_default_effort="high",
        member_monthly_token_limit=0,
        admin_gemini_dir=tmp_path / "gemini-admin",
        agent_image="study-agent:latest",
        sandbox_network="study_sandbox_net",
        activity_touch_path=tmp_path / "last-active",
        dev_bypass_email="alice@example.com",
        allowlist_file=allowlist_file,
    )


def _login(client: TestClient, email: str) -> dict:
    r = client.post("/api/auth/dev-login", json={"email": email})
    assert r.status_code == 200
    return r.json()["user"]


def test_derive_suite_app_url_and_allowlist_filtering(tmp_path: Path) -> None:
    assert derive_suite_app_url("https://wake.example.com", "spending") == "https://spending.example.com"
    assert derive_suite_app_url("https://wake.example.com:8443/", "portfolio") == "https://portfolio.example.com:8443"
    assert derive_suite_app_url("https://notwake.example.com", "spending") == ""
    assert derive_suite_app_url("", "spending") == ""

    al_dir = tmp_path / "allowlists"
    al_dir.mkdir()
    (al_dir / "spending.json").write_text(
        json.dumps({"admins": ["alice@example.com"], "members": ["bob@example.com"]}),
        encoding="utf-8",
    )
    (al_dir / "portfolio.json").write_text(
        json.dumps({"admins": ["alice@example.com"], "members": ["bob@example.com"]}),
        encoding="utf-8",
    )
    (al_dir / "focus.json").write_text(
        json.dumps({"admins": ["alice@example.com"], "members": []}),
        encoding="utf-8",
    )
    (al_dir / ".hidden.json").write_text(
        json.dumps({"admins": ["alice@example.com"]}),
        encoding="utf-8",
    )

    alice_suite = get_suite_apps_for_user(
        email="alice@example.com",
        allowlist_file=al_dir / "spending.json",
        wake_origin="https://wake.example.com",
        current_app_key="spending",
    )
    assert alice_suite["is_admin"] is True
    assert alice_suite["wake_origin"] == "https://wake.example.com"
    assert [a["key"] for a in alice_suite["suite_apps"]] == ["focus", "portfolio", "spending"]
    assert [a["url"] for a in alice_suite["suite_apps"]] == [
        "https://focus.example.com",
        "https://portfolio.example.com",
        "https://spending.example.com",
    ]
    assert [a["current"] for a in alice_suite["suite_apps"]] == [False, False, True]

    bob_suite = get_suite_apps_for_user(
        email="bob@example.com",
        allowlist_file=al_dir / "spending.json",
        wake_origin="https://wake.example.com",
        current_app_key="spending",
    )
    assert bob_suite["is_admin"] is False
    assert [a["key"] for a in bob_suite["suite_apps"]] == ["portfolio", "spending"]


def test_me_endpoint_exposes_suite_only_when_authenticated(tmp_path: Path) -> None:
    al_dir = tmp_path / "allowlists"
    al_dir.mkdir()
    al_spending = al_dir / "spending.json"
    al_spending.write_text(
        json.dumps({"admins": ["alice@example.com"], "members": ["bob@example.com"]}),
        encoding="utf-8",
    )
    (al_dir / "portfolio.json").write_text(
        json.dumps({"admins": ["alice@example.com"], "members": []}),
        encoding="utf-8",
    )

    app = create_spending_app(_make_settings(tmp_path, allowlist_file=al_spending))
    client = TestClient(app)

    # Unauthenticated request must NOT return suite_apps
    r_unauth = client.get("/api/me")
    assert r_unauth.status_code == 401
    assert "suite_apps" not in r_unauth.text

    _login(client, "bob@example.com")
    r_bob = client.get("/api/me")
    assert r_bob.status_code == 200
    body = r_bob.json()
    assert body["suite"]["is_admin"] is False
    assert body["suite"]["wake_origin"] == "https://wake.example.com"
    assert [a["key"] for a in body["suite"]["suite_apps"]] == ["spending"]


def test_streaming_proposal_sanitizer_cumulative_zero_leak() -> None:
    sanitizer = StreamingProposalSanitizer("spending-proposal")
    full = (
        'Here is your summary.\n\n'
        '```spending-proposal\n'
        '{"proposal_type": "create_rule", "title": "Rule for Whole Foods", "payload": {"pattern": "WHOLEFDS"}}\n'
        '```\n\n'
        'Let me know if you want another rule.'
    )

    saw_building = False
    saw_title = False
    for idx in range(1, len(full) + 1):
        snap = full[:idx]
        safe, prop_ev = sanitizer.feed_snapshot(snap)
        # Never leak raw fence or raw JSON keys/values into visible text
        assert "spending-proposal" not in safe.lower()
        assert '"proposal_type"' not in safe
        assert '"WHOLEFDS"' not in safe
        assert not safe.endswith("`")
        if prop_ev:
            saw_building = True
            if "Rule for Whole Foods" in prop_ev.get("titles", []):
                saw_title = True

    assert saw_building
    assert saw_title
    final_safe, _ = sanitizer.feed_snapshot(full)
    assert "Here is your summary." in final_safe
    assert "Let me know if you want another rule." in final_safe

    # Regular code fences (e.g. ```python) must NOT be stripped once disambiguated
    code_san = StreamingProposalSanitizer("spending-proposal")
    safe_py_mid, ev_py_mid = code_san.feed_snapshot("Run:\n```python\nprint(123)\n```")
    assert "```python\nprint(123)" in safe_py_mid
    assert ev_py_mid is None
    safe_py_after, ev_py_after = code_san.feed_snapshot("Run:\n```python\nprint(123)\n```\nDone.")
    assert "```python\nprint(123)\n```" in safe_py_after
    assert ev_py_after is None

    # Incremental chunk mode holds back partial backticks and flushes cleanly at EOF
    inc_san = StreamingProposalSanitizer("spending-proposal")
    emitted: list[str] = []
    for ch in "Run:\n```python\nprint(1)\n```":
        delta, ev = inc_san.feed_chunk(ch)
        assert ev is None
        emitted.append(delta)
    emitted.append(inc_san.flush_chunk())
    assert "".join(emitted) == "Run:\n```python\nprint(1)\n```"


def test_chat_stream_sse_never_leaks_raw_proposal_json(tmp_path: Path) -> None:
    app = create_spending_app(_make_settings(tmp_path))

    full_reply = (
        "I checked your groceries spend.\n\n"
        "```spending-proposal\n"
        '{"proposal_type": "create_rule", "title": "Whole Foods -> Groceries", '
        '"summary": "Map WHOLEFDS to groceries", '
        '"payload": {"pattern": "WHOLEFDS", "category_slug": "groceries", "flow_kind": "expense"}}\n'
        "```\n\n"
        "Click Apply above to save the rule."
    )

    async def fake_run_turn(**_kwargs):
        yield {
            "type": "step",
            "step": {"index": 0, "state": "RUNNING", "tool": "run_command", "detail": "python query.py"},
        }
        yield {
            "type": "step",
            "step": {"index": 0, "state": "DONE", "tool": "run_command", "detail": "python query.py"},
        }
        for cut in range(1, len(full_reply) + 1, 7):
            yield {"type": "delta", "content": full_reply[:cut]}
        yield {"type": "delta", "content": full_reply}
        yield {
            "type": "done",
            "content": full_reply,
            "conversation_id": "conv_test_1",
            "usage": {"input_tokens": 100, "output_tokens": 50, "cached_tokens": 0},
            "steps": [{"index": 0, "state": "DONE", "tool": "run_command", "detail": "python query.py"}],
            "model": "gemini-4-neon-medium",
            "auth_mode": "subscription",
            "duration_seconds": 1.2,
        }

    app.state.runner.run_turn = fake_run_turn  # type: ignore[method-assign]

    client = TestClient(app)
    _login(client, "alice@example.com")

    resp = client.post("/api/chat/stream", json={"message": "Create a Whole Foods rule"})
    assert resp.status_code == 200

    events: list[tuple[str, dict]] = []
    for block in resp.text.strip().split("\n\n"):
        ev_type = ""
        data_str = ""
        for line in block.splitlines():
            if line.startswith("event:"):
                ev_type = line[6:].strip()
            elif line.startswith("data:"):
                data_str += line[5:].strip()
        if data_str:
            events.append((ev_type, json.loads(data_str)))

    deltas = [p["content"] for t, p in events if t == "delta"]
    assert deltas
    for d in deltas:
        assert "spending-proposal" not in d.lower()
        assert '"proposal_type"' not in d
        assert '"WHOLEFDS"' not in d

    building_events = [p for t, p in events if t == "proposal_building"]
    assert building_events
    assert any("Whole Foods -> Groceries" in ev.get("titles", []) for ev in building_events)

    done_events = [p for t, p in events if t == "done"]
    assert len(done_events) == 1
    msg = done_events[0]["message"]
    assert "spending-proposal" not in msg["content"]
    assert len(msg["proposals"]) == 1
    assert msg["proposals"][0]["title"] == "Whole Foods -> Groceries"


def test_rule_patch_updates_in_place_without_orphan_duplicate(tmp_path: Path) -> None:
    app = create_spending_app(_make_settings(tmp_path))
    client = TestClient(app)
    _login(client, "alice@example.com")

    cats = client.get("/api/categories").json()["categories"]
    groceries = next(c for c in cats if c["slug"] == "groceries")
    dining = next(c for c in cats if c["slug"] == "dining")

    r_create = client.post(
        "/api/rules",
        json={
            "pattern": "WHOLEFDS",
            "clean_merchant": "Whole Foods",
            "account_scope": "personal",
            "flow_kind": "expense",
            "category_id": groceries["id"],
            "apply_to_existing": False,
        },
    )
    assert r_create.status_code == 200
    rule_id = r_create.json()["rule"]["id"]

    # Editing pattern, scope, and category via PATCH must update the SAME rule without leaving an orphan
    r_patch = client.patch(
        f"/api/rules/{rule_id}",
        json={
            "pattern": "WHOLE FOODS MKT",
            "clean_merchant": "Whole Foods Market",
            "account_scope": "any",
            "flow_kind": "expense",
            "category_id": dining["id"],
            "apply_to_existing": False,
        },
    )
    assert r_patch.status_code == 200
    updated = r_patch.json()["rule"]
    assert updated["id"] == rule_id
    assert updated["pattern"] == "WHOLE FOODS MKT"
    assert updated["account_scope"] == "any"
    assert updated["category_id"] == dining["id"]

    rules = client.get("/api/rules").json()["rules"]
    assert len(rules) == 1
    assert rules[0]["id"] == rule_id

    # Generic pattern rejected on PATCH too
    r_bad = client.patch(
        f"/api/rules/{rule_id}",
        json={"pattern": "CHECK PAID", "flow_kind": "expense"},
    )
    assert r_bad.status_code == 400

    # Conflict with another existing rule returns 409
    r_other = client.post(
        "/api/rules",
        json={"pattern": "TRADER JOE", "account_scope": "any", "flow_kind": "expense", "apply_to_existing": False},
    )
    assert r_other.status_code == 200
    r_conflict = client.patch(
        f"/api/rules/{rule_id}",
        json={"pattern": "TRADER JOE", "account_scope": "any", "flow_kind": "expense", "apply_to_existing": False},
    )
    assert r_conflict.status_code == 409
