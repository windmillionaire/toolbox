from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest

from host.allowlist_sync import sync_allowlists


class _MockHubState:
    def __init__(self) -> None:
        self.token = "secret-sync-token"
        self.etag = '"etag-v1"'
        self.payload: dict[str, Any] = {
            "version": 1,
            "updated_at": "2026-12-23T14:00:00Z",
            "apps": {
                "study": {"admins": ["admin@example.com"], "members": ["kid@example.com"]},
                "notes": {"admins": ["admin@example.com"], "members": []},
            },
        }
        self.status_override: int | None = None
        self.requests_seen: list[dict[str, str]] = []


def _start_mock_server(state: _MockHubState) -> tuple[HTTPServer, str]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            state.requests_seen.append(
                {
                    "path": self.path,
                    "auth": self.headers.get("Authorization") or "",
                    "if_none_match": self.headers.get("If-None-Match") or "",
                }
            )
            if state.status_override is not None:
                self.send_response(state.status_override)
                self.end_headers()
                return
            if self.headers.get("Authorization") != f"Bearer {state.token}":
                self.send_response(401)
                self.end_headers()
                return
            if self.headers.get("If-None-Match") == state.etag:
                self.send_response(304)
                self.send_header("ETag", state.etag)
                self.end_headers()
                return
            body = json.dumps(state.payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("ETag", state.etag)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{port}"


def test_sync_writes_caches_etag_updates_only_changed_and_prunes(tmp_path: Path) -> None:
    state = _MockHubState()
    server, url = _start_mock_server(state)
    out_dir = tmp_path / "allowlists"
    try:
        # 1. Initial sync writes both files
        res1 = sync_allowlists(hub_url=url, sync_token=state.token, output_dir=out_dir)
        assert res1["status"] == "updated"
        assert set(res1["written"]) == {"study", "notes"}
        study_file = out_dir / "study.json"
        notes_file = out_dir / "notes.json"
        assert json.loads(study_file.read_text(encoding="utf-8")) == {
            "admins": ["admin@example.com"],
            "members": ["kid@example.com"],
            "updated_at": "2026-12-23T14:00:00Z",
        }
        assert (study_file.stat().st_mode & 0o777) == 0o600
        study_mtime = study_file.stat().st_mtime_ns

        # 2. Second sync gets 304 and does not touch files
        res2 = sync_allowlists(hub_url=url, sync_token=state.token, output_dir=out_dir)
        assert res2 == {"status": "unchanged", "written": [], "pruned": []}
        assert state.requests_seen[-1]["if_none_match"] == '"etag-v1"'
        assert study_file.stat().st_mtime_ns == study_mtime

        # 3. Update removes notes and adds a member to study
        time.sleep(0.02)
        state.etag = '"etag-v2"'
        state.payload = {
            "version": 1,
            "updated_at": "2026-12-23T14:05:00Z",
            "apps": {
                "study": {
                    "admins": ["admin@example.com"],
                    "members": ["kid@example.com", "kid2@example.com"],
                },
            },
        }
        res3 = sync_allowlists(hub_url=url, sync_token=state.token, output_dir=out_dir)
        assert res3 == {"status": "updated", "written": ["study"], "pruned": ["notes"]}
        assert not notes_file.exists()
        assert json.loads(study_file.read_text(encoding="utf-8"))["members"] == [
            "kid2@example.com",
            "kid@example.com",
        ]

        # 4. Upstream error leaves existing files intact
        state.status_override = 500
        with pytest.raises(RuntimeError, match="HTTP 500"):
            sync_allowlists(hub_url=url, sync_token=state.token, output_dir=out_dir)
        assert study_file.is_file()
    finally:
        server.shutdown()
        server.server_close()


def test_sync_preserves_limits_and_model_defaults(tmp_path: Path) -> None:
    state = _MockHubState()
    state.payload = {
        "version": 1,
        "updated_at": "2026-12-23T16:40:00Z",
        "apps": {
            "travel": {
                "admins": ["admin@example.com"],
                "members": ["guest@example.com"],
                "limits": {"member_monthly_usd_limit": 8.0, "app_monthly_usd_limit": 25.0},
                "model_defaults": {"member_chat": "gemini-4-hydrogen-high"},
            },
        },
    }
    server, url = _start_mock_server(state)
    out_dir = tmp_path / "allowlists"
    try:
        res = sync_allowlists(hub_url=url, sync_token=state.token, output_dir=out_dir)
        assert res["status"] == "updated"
        doc = json.loads((out_dir / "travel.json").read_text(encoding="utf-8"))
        assert doc["limits"] == {"member_monthly_usd_limit": 8.0, "app_monthly_usd_limit": 25.0}
        assert doc["model_defaults"] == {"member_chat": "gemini-4-hydrogen-high"}
    finally:
        server.shutdown()
        server.server_close()
