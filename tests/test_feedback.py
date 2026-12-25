from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from host.allowlist_sync import flush_feedback_outbox
from portal.auth import AuthError
from portal.config import Settings
from portal.feedback_store import FeedbackStore
from portal.main import create_app
from portal.store import AppConfigStore
from suite.feedback import (
    append_feedback_instructions,
    create_turn_feedback_dir,
    ingest_turn_feedback,
    resolve_outbox_dir,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
CSRF_HEADERS = {"X-Requested-With": "WakeHub"}


class _FakeVM:
    def get_status(self) -> str:
        return "TERMINATED"

    def start(self) -> str:
        return "STAGING"


def _fake_verifier(credential: str, _client_id: str) -> dict[str, str]:
    if credential.startswith("valid:"):
        email = credential.split(":", 1)[1]
        return {"email": email, "name": email.split("@")[0], "picture": ""}
    raise AuthError("Invalid token")


def _make_portal_client(tmp_path: Path) -> tuple[TestClient, FeedbackStore]:
    cfg_store = AppConfigStore(local_path=tmp_path / "apps.json", cache_ttl_sec=0.0)
    cfg_store.save(
        updated_by="super@example.com",
        apps={
            "spending": {
                "name": "Spending Tracker",
                "description": "CSV ledger",
                "url": "https://spending.example.com",
                "admins": ["super@example.com"],
                "members": ["family@example.com"],
            },
            "tax": {
                "name": "Tax Checkup",
                "description": "1040 workbench",
                "url": "https://tax.example.com",
                "admins": ["super@example.com"],
                "members": [],
            },
        },
    )
    fb_store = FeedbackStore(local_path=tmp_path / "feedback.json", cache_ttl_sec=0.0)
    settings = Settings(
        public_origin="http://127.0.0.1:8080",
        hub_title="Test Hub",
        google_oauth_client_id="client-id.apps.googleusercontent.com",
        app_secret_key="b" * 64,
        super_admin_emails=frozenset({"super@example.com"}),
        sync_token="sync-secret-123",
        gcs_bucket="",
        gcs_object="apps.json",
        local_config_file=tmp_path / "apps.json",
        local_feedback_file=tmp_path / "feedback.json",
        vm_project="p",
        vm_zone="us-central1-a",
        vm_instance="vm",
    )
    app = create_app(
        settings=settings,
        store=cfg_store,
        feedback_store=fb_store,
        vm=_FakeVM(),
        google_verifier=_fake_verifier,
    )
    return TestClient(app), fb_store


def test_sandbox_cli_writes_jsonl_and_validates(tmp_path: Path) -> None:
    cli = REPO_ROOT / "docker" / "toolbox-feedback"
    events_file = tmp_path / "events.jsonl"
    env = {**os.environ, "TOOLBOX_FEEDBACK_FILE": str(events_file)}

    res = subprocess.run(
        [
            sys.executable,
            str(cli),
            "--category",
            "missing_tool",
            "--severity",
            "high",
            "--trigger",
            "user_request",
            "--title",
            "Bulk transfer pairing",
            "--detail",
            "User wanted to mark multiple card payments as transfers at once.",
            "--user-context",
            "User was reconciling monthly statements and wished for a bulk action.",
            "--suggestion",
            "Add bulk_mark_transfers proposal type.",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    assert json.loads(res.stdout)["ok"] is True

    # Also test --json-stdin
    stdin_payload = json.dumps(
        {
            "category": "feature_idea",
            "title": "CSV preset memory",
            "detail": "Remember last selected account during CSV import.",
        }
    )
    res2 = subprocess.run(
        [sys.executable, str(cli), "--json-stdin"],
        input=stdin_payload,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res2.returncode == 0, res2.stderr

    lines = [json.loads(line) for line in events_file.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 2
    assert lines[0]["trigger"] == "user_request"
    assert "reconciling" in lines[0]["user_context"]
    assert lines[1]["trigger"] == "agent_observation"

    # Bad category exits non-zero
    bad = subprocess.run(
        [sys.executable, str(cli), "--category", "bogus", "--title", "abc", "--detail", "abcdef"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad.returncode != 0


def test_host_ingest_scrubs_pii_caps_turns_and_cleans_up(tmp_path: Path) -> None:
    allowlist_file = tmp_path / "wake-hub" / "allowlists" / "spending.json"
    allowlist_file.parent.mkdir(parents=True)
    outbox = resolve_outbox_dir(allowlist_file=allowlist_file)
    assert outbox == tmp_path / "wake-hub" / "feedback-outbox"

    fb_dir = create_turn_feedback_dir()
    events = [
        {
            "category": "bug_or_parser",
            "severity": "high",
            "trigger": "user_request",
            "title": "Parser skipped row for test@example.com",
            "detail": "Failed on SSN 123-45-6789 and account 987654321012.",
            "user_context": "Importing statement with EIN 12-3456789.",
            "suggested_fix": "Handle multiline descriptions.",
        },
        {
            "category": "feature_idea",
            "title": "Second item",
            "detail": "Valid second item detail.",
        },
        {
            "category": "feature_idea",
            "title": "Third item dropped by cap",
            "detail": "Should be capped when max_per_turn=2.",
        },
    ]
    (fb_dir / "events.jsonl").write_text(
        "\n".join(json.dumps(e) for e in events) + "\nnot-json\n",
        encoding="utf-8",
    )

    written = ingest_turn_feedback(
        fb_dir,
        app_key="spending",
        allowlist_file=allowlist_file,
        release="spending@abc1234",
        model="gemini-4-neon-high",
        user_role="admin",
        max_per_turn=2,
    )
    assert written == 2
    assert not fb_dir.exists()

    spooled = sorted(outbox.glob("*.json"))
    assert len(spooled) == 2
    first = json.loads(spooled[0].read_text(encoding="utf-8"))
    assert "[REDACTED-EMAIL]" in first["title"]
    assert "[REDACTED-SSN]" in first["detail"]
    assert "[REDACTED-NUM]" in first["detail"]
    assert "[REDACTED-EIN]" in first["user_context"]
    assert first["app_key"] == "spending"
    assert first["meta"]["release"] == "spending@abc1234"
    assert (spooled[0].stat().st_mode & 0o777) == 0o600

    p1 = append_feedback_instructions("Base prompt", app_key="spending", is_followup=False)
    assert "toolbox-feedback" in p1 and "user_request" in p1
    p2 = append_feedback_instructions("Followup", app_key="spending", is_followup=True)
    assert len(p2) < len(p1) and "toolbox-feedback" in p2


def test_portal_feedback_ingest_dedupe_merge_and_admin_triage(tmp_path: Path) -> None:
    client, _store = _make_portal_client(tmp_path)

    # /feedback HTML served without leaking data
    page = client.get("/feedback")
    assert page.status_code == 200
    assert page.headers["Cache-Control"] == "no-store"

    # Unauthenticated internal ingest blocked
    assert client.post("/internal/feedback", json={"events": []}).status_code == 401
    assert client.get("/internal/feedback").status_code == 401

    auth_h = {"Authorization": "Bearer sync-secret-123"}
    ev1 = {
        "event_id": "ev_first_0001",
        "app_key": "spending",
        "category": "missing_tool",
        "severity": "low",
        "trigger": "agent_observation",
        "title": "Bulk transfer pairing",
        "detail": "Proposal schema only supports one transfer edit at a time.",
        "created_at": "2026-12-25T09:00:00Z",
        "meta": {"model": "gemini-4-neon-high", "release": "spending@111", "user_role": "admin"},
    }
    r1 = client.post("/internal/feedback", json={"events": [ev1]}, headers=auth_h)
    assert r1.status_code == 200
    assert r1.json() == {"ok": True, "accepted": 1, "merged": 0, "deduped": 0, "rejected": 0}

    # Exact retry with same event_id is idempotently deduped
    r_dup = client.post("/internal/feedback", json={"events": [ev1]}, headers=auth_h)
    assert r_dup.json()["deduped"] == 1
    assert r_dup.json()["accepted"] == 0

    # Same fingerprint with new event_id merges, bumps occurrences, upgrades severity & trigger
    ev2 = {
        **ev1,
        "event_id": "ev_second_0002",
        "severity": "high",
        "trigger": "user_request",
        "user_context": "User asked to pair 14 credit card payments at once.",
        "suggested_fix": "Add bulk_mark_transfers proposal.",
        "created_at": "2026-12-25T10:00:00Z",
    }
    r2 = client.post("/internal/feedback", json={"events": [ev2]}, headers=auth_h)
    assert r2.json()["merged"] == 1

    # Non-super-admin cannot see feedback counts or admin feedback endpoints
    fam = TestClient(client.app)
    fam_login = fam.post("/api/auth/google", json={"credential": "valid:family@example.com"})
    assert fam_login.status_code == 200
    assert "feedback_counts" not in fam_login.json()
    assert fam.get("/api/admin/feedback").status_code == 403

    # Super-admin sees feedback counts and full merged item
    sup_login = client.post("/api/auth/google", json={"credential": "valid:super@example.com"})
    assert sup_login.status_code == 200
    assert sup_login.json()["feedback_counts"]["new"] == 1
    assert sup_login.json()["feedback_counts"]["user_requests_open"] == 1

    listed = client.get("/api/admin/feedback")
    assert listed.status_code == 200
    data = listed.json()
    assert len(data["items"]) == 1
    item = data["items"][0]
    assert item["occurrences"] == 2
    assert item["severity"] == "high"
    assert item["trigger"] == "user_request"
    assert "14 credit card payments" in item["user_context"]
    assert data["app_names"]["spending"] == "Spending Tracker"

    # Patch status + admin_notes (requires CSRF)
    assert (
        client.patch(f"/api/admin/feedback/{item['id']}", json={"status": "planned"}).status_code
        == 403
    )
    patched = client.patch(
        f"/api/admin/feedback/{item['id']}",
        json={"status": "planned", "admin_notes": "Ship in next weekend sprint."},
        headers=CSRF_HEADERS,
    )
    assert patched.status_code == 200
    assert patched.json()["item"]["status"] == "planned"
    assert patched.json()["item"]["admin_notes"] == "Ship in next weekend sprint."
    assert patched.json()["counts"]["new"] == 0
    assert patched.json()["counts"]["open"] == 1

    # Internal list endpoint supports filtering for CLI
    internal_open = client.get("/internal/feedback?status=open&app_key=spending", headers=auth_h)
    assert internal_open.status_code == 200
    assert len(internal_open.json()["items"]) == 1

    # Bulk update to done
    bulk = client.post(
        "/api/admin/feedback/bulk",
        json={"ids": [item["id"]], "status": "done"},
        headers=CSRF_HEADERS,
    )
    assert bulk.status_code == 200
    assert bulk.json()["updated"] == 1
    assert bulk.json()["counts"]["open"] == 0

    # Delete item
    deleted = client.delete(f"/api/admin/feedback/{item['id']}", headers=CSRF_HEADERS)
    assert deleted.status_code == 200
    assert deleted.json()["counts"]["total"] == 0

    # Reserved 'feedback' app key rejected on /api/admin/config
    bad_app = client.put(
        "/api/admin/config",
        json={"apps": {"feedback": {"name": "Bad", "url": "https://fb.example.com"}}},
        headers=CSRF_HEADERS,
    )
    assert bad_app.status_code == 400


def test_flush_feedback_outbox_posts_deletes_and_quarantines(tmp_path: Path) -> None:
    received: list[dict[str, Any]] = []
    status_code = {"code": 200}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            if self.headers.get("Authorization") != "Bearer tok-xyz":
                self.send_response(401)
                self.end_headers()
                return
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            if status_code["code"] != 200:
                self.send_response(status_code["code"])
                self.end_headers()
                return
            received.extend(body.get("events") or [])
            resp = json.dumps(
                {"ok": True, "accepted": len(body.get("events") or []), "merged": 0, "deduped": 0, "rejected": 0}
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)

        def log_message(self, format: str, *args: Any) -> None:
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    outbox = tmp_path / "feedback-outbox"
    outbox.mkdir()
    try:
        (outbox / "01-good.json").write_text(
            json.dumps({"event_id": "ev_a", "app_key": "tax", "category": "feature_idea", "title": "Idea", "detail": "Detail text"}),
            encoding="utf-8",
        )
        (outbox / "02-corrupt.json").write_text("{broken json", encoding="utf-8")

        # 404 from older portal preserves valid files and quarantines corrupt ones
        status_code["code"] = 404
        res404 = flush_feedback_outbox(
            hub_url=f"http://127.0.0.1:{port}",
            sync_token="tok-xyz",
            outbox_dir=outbox,
        )
        assert res404["sent"] == 0
        assert res404["quarantined"] == 1
        assert (outbox / "01-good.json").is_file()
        assert (outbox / ".corrupt" / "02-corrupt.json").is_file()

        # 200 flushes and removes valid files
        status_code["code"] = 200
        res200 = flush_feedback_outbox(
            hub_url=f"http://127.0.0.1:{port}",
            sync_token="tok-xyz",
            outbox_dir=outbox,
        )
        assert res200["sent"] == 1
        assert res200["accepted"] == 1
        assert len(received) == 1
        assert not (outbox / "01-good.json").exists()
    finally:
        server.shutdown()
        server.server_close()


def test_portal_static_autofill_hygiene_and_contract() -> None:
    static_dir = REPO_ROOT / "portal" / "static"
    for html_name in ("index.html", "admin.html", "feedback.html"):
        text = (static_dir / html_name).read_text(encoding="utf-8")
        assert "/static/styles.css?v=7" in text, f"Stale styles.css version in {html_name}"
        for form_tag in re.findall(r"<form\b[^>]*>", text, re.IGNORECASE):
            assert 'autocomplete="off"' in form_tag, f"Missing autocomplete=off in {html_name}: {form_tag}"
        for inp_tag in re.findall(r"<(?:input|textarea)\b[^>]*>", text, re.IGNORECASE):
            for attr in (
                'autocomplete="off"',
                'data-1p-ignore="true"',
                'data-lpignore="true"',
                'data-bwignore="true"',
                'data-form-type="other"',
            ):
                assert attr in inp_tag, f"Missing {attr} in {html_name}: {inp_tag}"

    for js_name in ("app.js", "admin.js", "feedback.js"):
        js_text = (static_dir / js_name).read_text(encoding="utf-8")
        assert "window.confirm(" not in js_text
        assert "window.prompt(" not in js_text
        assert "window.alert(" not in js_text
