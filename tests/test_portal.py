from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from portal.auth import AuthError
from portal.config import Settings
from portal.main import create_app
from portal.store import AppConfigStore, ConfigValidationError, _validate_url

CSRF_HEADERS = {"X-Requested-With": "WakeHub"}


class FakeVM:
    def __init__(self, status: str = "TERMINATED") -> None:
        self.status = status
        self.start_calls = 0

    def get_status(self) -> str:
        return self.status

    def start(self) -> str:
        self.start_calls += 1
        if self.status not in {"RUNNING", "STAGING", "PROVISIONING"}:
            self.status = "STAGING"
        return self.status


def _make_settings(tmp_path: Path, **overrides) -> Settings:
    defaults = {
        "public_origin": "http://127.0.0.1:8080",
        "hub_title": "Test Hub",
        "google_oauth_client_id": "client-id.apps.googleusercontent.com",
        "app_secret_key": "a" * 64,
        "super_admin_emails": frozenset({"super@example.com"}),
        "sync_token": "sync-secret-token-123",
        "gcs_bucket": "",
        "gcs_object": "apps.json",
        "local_config_file": tmp_path / "apps.json",
        "vm_project": "test-proj",
        "vm_zone": "us-central1-a",
        "vm_instance": "devbox",
        "health_probe_timeout_sec": 1.0,
        "config_cache_ttl_sec": 30.0,
        "dev_bypass_email": "",
    }
    defaults.update(overrides)
    return Settings(**defaults)


def _seed_store(tmp_path: Path) -> AppConfigStore:
    store = AppConfigStore(local_path=tmp_path / "apps.json", cache_ttl_sec=0.0)
    store.save(
        updated_by="super@example.com",
        apps={
            "study": {
                "name": "Study Studio",
                "description": "Homework helper",
                "url": "https://study.example.com",
                "health_url": "https://study.example.com/healthz",
                "admins": ["super@example.com"],
                "members": ["kid@example.com"],
            },
            "notes": {
                "name": "Notes App",
                "description": "Private notes",
                "url": "https://notes.example.com",
                "health_url": "https://notes.example.com/healthz",
                "admins": ["super@example.com"],
                "members": ["colleague@example.com"],
            },
        },
    )
    return store


def _fake_verifier(credential: str, _client_id: str) -> dict[str, str]:
    if credential.startswith("valid:"):
        email = credential.split(":", 1)[1]
        return {"email": email, "name": email.split("@")[0], "picture": ""}
    raise AuthError("Invalid token")


def test_public_endpoints_do_not_leak_apps(tmp_path: Path) -> None:
    store = _seed_store(tmp_path)
    app = create_app(
        settings=_make_settings(tmp_path),
        store=store,
        vm=FakeVM(),
        google_verifier=_fake_verifier,
    )
    client = TestClient(app)

    assert client.get("/healthz").json() == {"ok": True}

    pub = client.get("/api/public-config")
    assert pub.status_code == 200
    assert pub.json() == {
        "hub_title": "Test Hub",
        "google_oauth_client_id": "client-id.apps.googleusercontent.com",
    }

    home = client.get("/")
    assert home.status_code == 200
    assert home.headers["Cache-Control"] == "no-store"
    assert "X-Content-Type-Options" in home.headers
    assert "study.example.com" not in home.text

    admin_html = client.get("/admin")
    assert admin_html.status_code == 200
    assert admin_html.headers["Cache-Control"] == "no-store"

    assert client.get("/api/me").status_code == 401
    assert client.get("/api/status").status_code == 401
    assert client.get("/api/admin/config").status_code == 401


def test_auth_filters_apps_per_user_and_blocks_strangers(tmp_path: Path) -> None:
    store = _seed_store(tmp_path)
    app = create_app(
        settings=_make_settings(tmp_path),
        store=store,
        vm=FakeVM(),
        google_verifier=_fake_verifier,
    )
    client = TestClient(app)

    bad = client.post("/api/auth/google", json={"credential": "bad"})
    assert bad.status_code == 403

    stranger = client.post("/api/auth/google", json={"credential": "valid:stranger@example.com"})
    assert stranger.status_code == 403

    kid = client.post("/api/auth/google", json={"credential": "valid:kid@example.com"})
    assert kid.status_code == 200
    payload = kid.json()
    assert payload["is_super_admin"] is False
    assert [a["key"] for a in payload["apps"]] == ["study"]
    assert payload["apps"][0]["role"] == "member"
    assert "admins" not in payload["apps"][0]
    assert "members" not in payload["apps"][0]

    # Non-super-admin cannot access /api/admin/config
    assert client.get("/api/admin/config").status_code == 403
    assert client.put("/api/admin/config", json={"apps": {}}, headers=CSRF_HEADERS).status_code == 403


def test_status_only_probes_when_running_and_scopes_to_user_apps(tmp_path: Path) -> None:
    store = _seed_store(tmp_path)
    vm = FakeVM(status="TERMINATED")
    probed_batches: list[dict[str, str]] = []

    def fake_probe(urls: dict[str, str], _timeout: float) -> dict[str, bool]:
        probed_batches.append(dict(urls))
        return {k: True for k in urls}

    app = create_app(
        settings=_make_settings(tmp_path),
        store=store,
        vm=vm,
        health_prober=fake_probe,
        google_verifier=_fake_verifier,
    )
    client = TestClient(app)
    assert client.post("/api/auth/google", json={"credential": "valid:kid@example.com"}).status_code == 200

    # While VM is asleep, no health URLs should be probed
    st1 = client.get("/api/status").json()
    assert st1 == {"vm_status": "TERMINATED", "apps": {"study": {"healthy": False}}}
    assert probed_batches == []

    # Wake requires CSRF header
    assert client.post("/api/wake").status_code == 403
    assert vm.start_calls == 0

    w = client.post("/api/wake", headers=CSRF_HEADERS)
    assert w.status_code == 200
    assert w.json() == {"vm_status": "STAGING"}
    assert vm.start_calls == 1

    # Once running, probe ONLY the user's allowed app (study, not notes)
    vm.status = "RUNNING"
    st2 = client.get("/api/status").json()
    assert st2 == {"vm_status": "RUNNING", "apps": {"study": {"healthy": True}}}
    assert probed_batches == [{"study": "https://study.example.com/healthz"}]


def test_super_admin_crud_optimistic_lock_and_immediate_revocation(tmp_path: Path) -> None:
    store = _seed_store(tmp_path)
    vm = FakeVM(status="TERMINATED")
    app = create_app(
        settings=_make_settings(tmp_path),
        store=store,
        vm=vm,
        google_verifier=_fake_verifier,
    )

    admin_client = TestClient(app)
    kid_client = TestClient(app)

    assert admin_client.post("/api/auth/google", json={"credential": "valid:super@example.com"}).status_code == 200
    assert kid_client.post("/api/auth/google", json={"credential": "valid:kid@example.com"}).status_code == 200
    assert kid_client.get("/api/me").status_code == 200

    cfg = admin_client.get("/api/admin/config").json()
    gen1 = cfg["generation"]
    assert vm.start_calls == 0  # Admin access never wakes VM

    # Remove kid from study and add a new app
    new_apps = dict(cfg["apps"])
    new_apps["study"] = {
        **new_apps["study"],
        "admins": ["SUPER@EXAMPLE.COM"],
        "members": ["SUPER@EXAMPLE.COM", "newkid@example.com"],
    }
    new_apps["lab"] = {
        "name": "Lab",
        "description": "Experiments",
        "url": "https://lab.example.com/",
        "admins": ["super@example.com"],
        "members": [],
    }
    save_resp = admin_client.put(
        "/api/admin/config",
        json={"generation": gen1, "apps": new_apps},
        headers=CSRF_HEADERS,
    )
    assert save_resp.status_code == 200
    saved = save_resp.json()
    # Admin email deduped from members & normalized; default health_url filled
    assert saved["apps"]["study"]["admins"] == ["super@example.com"]
    assert saved["apps"]["study"]["members"] == ["newkid@example.com"]
    assert saved["apps"]["lab"]["health_url"] == "https://lab.example.com/healthz"

    # Stale generation triggers 409 Conflict
    conflict = admin_client.put(
        "/api/admin/config",
        json={"generation": gen1, "apps": new_apps},
        headers=CSRF_HEADERS,
    )
    assert conflict.status_code == 409

    # Removed user is immediately revoked on next request
    assert kid_client.get("/api/me").status_code == 401


def test_admin_config_validation_rejects_bad_inputs(tmp_path: Path) -> None:
    store = _seed_store(tmp_path)
    app = create_app(
        settings=_make_settings(tmp_path),
        store=store,
        vm=FakeVM(),
        google_verifier=_fake_verifier,
    )
    client = TestClient(app)
    assert client.post("/api/auth/google", json={"credential": "valid:super@example.com"}).status_code == 200

    # Reserved app key
    r1 = client.put(
        "/api/admin/config",
        json={"apps": {"admin": {"name": "Bad", "url": "https://a.example.com"}}},
        headers=CSRF_HEADERS,
    )
    assert r1.status_code == 400

    # Non-HTTPS URL (non-localhost)
    r2 = client.put(
        "/api/admin/config",
        json={"apps": {"good": {"name": "Good", "url": "http://evil.example.com"}}},
        headers=CSRF_HEADERS,
    )
    assert r2.status_code == 400

    # Invalid email
    r3 = client.put(
        "/api/admin/config",
        json={
            "apps": {
                "good": {
                    "name": "Good",
                    "url": "https://good.example.com",
                    "admins": ["not-an-email"],
                    "members": [],
                }
            }
        },
        headers=CSRF_HEADERS,
    )
    assert r3.status_code == 400

    # URL containing internal whitespace
    r4 = client.put(
        "/api/admin/config",
        json={"apps": {"focus": {"name": "Focus", "url": "https://focus.example .com"}}},
        headers=CSRF_HEADERS,
    )
    assert r4.status_code == 400

    # Health URL containing internal whitespace
    r5 = client.put(
        "/api/admin/config",
        json={
            "apps": {
                "focus": {
                    "name": "Focus",
                    "url": "https://focus.example.com",
                    "health_url": "https://focus.example.com/health z",
                }
            }
        },
        headers=CSRF_HEADERS,
    )
    assert r5.status_code == 400


def test_validate_url_handles_trims_and_rejects_whitespace() -> None:
    assert _validate_url("  https://focus.example.com/  ", "url") == "https://focus.example.com"
    assert _validate_url("  http://localhost:8080/  ", "url") == "http://localhost:8080"
    assert _validate_url("\thttps://study.example.com/app/\n", "url") == "https://study.example.com/app"

    bad_urls = [
        "",
        "   ",
        "https://focus.example .com",
        "https://focus.example.com /",
        "https://focus.example.com/path with space",
        "https://focus.example.com\t/healthz",
        "https://focus.example.com\n/healthz",
        "https://focus.example\u00a0.com",
        "http://local host:8080",
        "https://",
    ]
    for bad in bad_urls:
        with pytest.raises(ConfigValidationError):
            _validate_url(bad, "url")


def test_internal_allowlists_bearer_auth_and_etag(tmp_path: Path) -> None:
    store = _seed_store(tmp_path)
    app = create_app(
        settings=_make_settings(tmp_path),
        store=store,
        vm=FakeVM(),
        google_verifier=_fake_verifier,
    )
    client = TestClient(app)

    assert client.get("/internal/allowlists").status_code == 401
    assert (
        client.get("/internal/allowlists", headers={"Authorization": "Bearer wrong"}).status_code
        == 401
    )

    r1 = client.get("/internal/allowlists", headers={"Authorization": "Bearer sync-secret-token-123"})
    assert r1.status_code == 200
    etag = r1.headers["ETag"]
    body = r1.json()
    assert body["apps"]["study"] == {
        "admins": ["super@example.com"],
        "members": ["kid@example.com"],
    }
    assert "url" not in body["apps"]["study"]

    r2 = client.get(
        "/internal/allowlists",
        headers={"Authorization": "Bearer sync-secret-token-123", "If-None-Match": etag},
    )
    assert r2.status_code == 304


def test_https_runtime_validation(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="APP_SECRET_KEY"):
        _make_settings(
            tmp_path,
            public_origin="https://wake.example.com",
            app_secret_key="dev-insecure-change-me",
        ).validate_runtime()

    with pytest.raises(RuntimeError, match="WAKE_HUB_DEV_BYPASS_EMAIL"):
        _make_settings(
            tmp_path,
            public_origin="https://wake.example.com",
            dev_bypass_email="super@example.com",
        ).validate_runtime()


def test_limits_and_model_defaults_validation_and_allowlists_sync(tmp_path: Path) -> None:
    store = _seed_store(tmp_path)
    app = create_app(
        settings=_make_settings(tmp_path),
        store=store,
        vm=FakeVM(),
        google_verifier=_fake_verifier,
    )
    client = TestClient(app)
    assert client.post("/api/auth/google", json={"credential": "valid:super@example.com"}).status_code == 200

    cfg = client.get("/api/admin/config").json()
    updated_apps = dict(cfg["apps"])
    updated_apps["study"] = {
        **updated_apps["study"],
        "limits": {
            "member_monthly_usd_limit": 5.5,
            "app_monthly_usd_limit": 20.0,
            "member_monthly_token_limit": 1_500_000,
            "app_monthly_token_limit": 0,
        },
        "model_defaults": {
            "member_chat": "gemini-helium-high",
            "member_heavy": "gemini-4-neon-high",
            "admin_chat": "gemini-4-neon-medium",
            "admin_heavy": "",
        },
    }
    res = client.put(
        "/api/admin/config",
        json={"generation": cfg["generation"], "apps": updated_apps},
        headers=CSRF_HEADERS,
    )
    assert res.status_code == 200
    saved_study = res.json()["apps"]["study"]
    assert saved_study["limits"]["member_monthly_usd_limit"] == 5.5
    assert saved_study["model_defaults"]["member_chat"] == "gemini-helium-high"

    # /internal/allowlists includes non-zero limits and non-empty model_defaults
    sync_resp = client.get(
        "/internal/allowlists",
        headers={"Authorization": "Bearer sync-secret-token-123"},
    )
    assert sync_resp.status_code == 200
    study_sync = sync_resp.json()["apps"]["study"]
    assert study_sync["limits"] == {
        "member_monthly_usd_limit": 5.5,
        "app_monthly_usd_limit": 20.0,
        "member_monthly_token_limit": 1_500_000,
    }
    assert study_sync["model_defaults"] == {
        "member_chat": "gemini-helium-high",
        "member_heavy": "gemini-4-neon-high",
        "admin_chat": "gemini-4-neon-medium",
    }

    # Invalid negative limit or invalid model ID rejected
    bad_apps = dict(updated_apps)
    bad_apps["study"] = {**updated_apps["study"], "limits": {"member_monthly_usd_limit": -5}}
    assert client.put("/api/admin/config", json={"apps": bad_apps}, headers=CSRF_HEADERS).status_code == 400
    bad_apps["study"] = {**updated_apps["study"], "model_defaults": {"member_chat": "bad model!"}}
    assert client.put("/api/admin/config", json={"apps": bad_apps}, headers=CSRF_HEADERS).status_code == 400


def test_legacy_persisted_whitespace_url_loads_cleanly_while_save_stays_strict(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    cfg_path = tmp_path / "apps.json"
    legacy_doc = {
        "version": 1,
        "updated_at": "2026-01-01T00:00:00Z",
        "updated_by": "super@example.com",
        "apps": {
            "focus": {
                "name": "Focus",
                "description": "Focus planner",
                "url": "https://focus.example .com",
                "health_url": "https://focus.example .com/healthz",
                "admins": ["super@example.com"],
                "members": ["kid@example.com"],
            },
            "study": {
                "name": "Study Studio",
                "description": "Homework helper",
                "url": "https://study.example .com /",
                "admins": ["super@example.com"],
                "members": [],
            },
        },
    }
    cfg_path.write_text(json.dumps(legacy_doc), encoding="utf-8")

    store = AppConfigStore(local_path=cfg_path, cache_ttl_sec=0.0)
    with caplog.at_level(logging.WARNING, logger="wake_hub.store"):
        snap = store.load(force_refresh=True)

    assert snap.apps["focus"]["url"] == "https://focus.example.com"
    assert snap.apps["focus"]["health_url"] == "https://focus.example.com/healthz"
    assert snap.apps["study"]["url"] == "https://study.example.com"
    assert snap.apps["study"]["health_url"] == "https://study.example.com/healthz"
    assert any("Stripped legacy whitespace" in rec.message for rec in caplog.records)

    # Strict validation still rejects whitespace on save()
    with pytest.raises(ConfigValidationError, match="must not contain whitespace"):
        store.save(
            updated_by="super@example.com",
            apps={
                "focus": {
                    "name": "Focus",
                    "description": "Focus planner",
                    "url": "https://focus.example .com",
                    "admins": ["super@example.com"],
                    "members": [],
                }
            },
        )

    # Live HTTP endpoints load legacy config cleanly instead of returning HTTP 500
    app = create_app(
        settings=_make_settings(tmp_path),
        store=store,
        vm=FakeVM(),
        google_verifier=_fake_verifier,
    )
    client = TestClient(app)

    assert client.get("/").headers["Cache-Control"] == "no-store"
    assert client.get("/admin").headers["Cache-Control"] == "no-store"
    assert client.get("/api/me").status_code == 401

    login = client.post("/api/auth/google", json={"credential": "valid:kid@example.com"})
    assert login.status_code == 200
    assert login.json()["apps"] == [
        {
            "key": "focus",
            "name": "Focus",
            "description": "Focus planner",
            "url": "https://focus.example.com",
            "role": "member",
        }
    ]

    me = client.get("/api/me")
    assert me.status_code == 200
    assert me.json()["apps"][0]["url"] == "https://focus.example.com"

    allowlists = client.get(
        "/internal/allowlists",
        headers={"Authorization": "Bearer sync-secret-token-123"},
    )
    assert allowlists.status_code == 200
    assert allowlists.json()["apps"]["focus"]["members"] == ["kid@example.com"]
