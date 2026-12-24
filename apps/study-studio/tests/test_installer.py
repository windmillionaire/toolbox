from __future__ import annotations

import json
import re
import stat
import threading
from pathlib import Path
from typing import Any

import requests

from installer.agent_mode import (
    EXIT_INVALID_ANSWERS,
    EXIT_NEEDS_INPUT,
    EXIT_OK,
    run_agent_install,
    run_agent_users,
)
from installer.doctor import run_doctor
from installer.envfile import parse_env_file, upsert_env_file
from installer.secret_vault import (
    VaultSubmitResult,
    build_install_vault_sections,
    extract_google_client_id,
    run_secret_vault,
)


def _write_answers(tmp_path: Path, payload: dict[str, Any]) -> Path:
    path = tmp_path / ".setup" / "answers.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_answers_rejects_secret_keys_and_raw_credentials(tmp_path: Path) -> None:
    bad_key_file = _write_answers(
        tmp_path,
        {
            "hosting_mode": "local",
            "admin_emails": ["admin@example.com"],
            "gemini_api_key": "AIzaSyFakeKeyValue1234567890abcdef",
        },
    )
    code, res = run_agent_install(tmp_path, answers_path=bad_key_file, check_docker=False)
    assert code == EXIT_INVALID_ANSWERS
    assert res["status"] == "invalid_answers"
    assert "gemini_api_key" in res["message"]

    bad_val_file = _write_answers(
        tmp_path,
        {
            "hosting_mode": "local",
            "admin_emails": ["admin@example.com"],
            "sentry_org": "AIzaSyLeakedKeyInsideNonSecretField99999",
        },
    )
    code2, res2 = run_agent_install(tmp_path, answers_path=bad_val_file, check_docker=False)
    assert code2 == EXIT_INVALID_ANSWERS
    assert res2["status"] == "invalid_answers"


def test_needs_input_and_distinct_origins_validation(tmp_path: Path) -> None:
    empty_file = _write_answers(tmp_path, {})
    code, res = run_agent_install(tmp_path, answers_path=empty_file, check_docker=False)
    assert code == EXIT_NEEDS_INPUT
    assert res["status"] == "needs_input"
    fields = {item["field"] for item in res["missing_fields"]}
    assert {"hosting_mode", "admin_emails"}.issubset(fields)

    same_origin_file = _write_answers(
        tmp_path,
        {
            "hosting_mode": "domain",
            "study_origin": "https://study.example.com",
            "artifact_origin": "https://study.example.com",
            "admin_emails": ["admin@example.com"],
        },
    )
    code2, res2 = run_agent_install(tmp_path, answers_path=same_origin_file, check_docker=False)
    assert code2 == EXIT_INVALID_ANSWERS
    assert "distinct origins" in res2["message"]


def test_envfile_atomic_upsert_preserves_comments_and_mode_600(tmp_path: Path) -> None:
    env_path = tmp_path / ".env"
    env_path.write_text("# Keep this comment\nGEMINI_API_KEY=keep-existing-key\n", encoding="utf-8")

    generated, updated = upsert_env_file(env_path, {"STUDY_ORIGIN": "https://study.example.com"})
    assert generated is True
    assert "APP_SECRET_KEY" in updated
    assert stat.S_IMODE(env_path.stat().st_mode) == 0o600

    raw = env_path.read_text(encoding="utf-8")
    assert "# Keep this comment" in raw
    parsed = parse_env_file(env_path)
    assert parsed["GEMINI_API_KEY"] == "keep-existing-key"
    assert parsed["STUDY_ORIGIN"] == "https://study.example.com"
    assert len(parsed["APP_SECRET_KEY"]) == 64


def test_extract_google_client_id_handles_raw_and_oauth_json() -> None:
    raw_id = "1234567890-abc123def.apps.googleusercontent.com"
    assert extract_google_client_id(raw_id) == raw_id
    oauth_json = json.dumps({"web": {"client_id": raw_id, "client_secret": "ignored"}})
    assert extract_google_client_id(oauth_json) == raw_id


def test_one_shot_secret_vault_http_security_and_submission(tmp_path: Path) -> None:
    env_path = tmp_path / ".env"
    sections = build_install_vault_sections(
        study_origin="https://study.example.com",
        need_gemini_key=True,
        need_google_client_id=True,
    )
    ready_url: list[str] = []
    ready_event = threading.Event()
    vault_outcome: list[VaultSubmitResult] = []

    def _on_submit(values: dict[str, str]) -> VaultSubmitResult:
        key = values.get("gemini_api_key", "")
        if not key.startswith("AIzaValid"):
            return VaultSubmitResult(
                ok=False,
                error="Invalid key",
                field_errors={"gemini_api_key": "Key rejected"},
            )
        cid = extract_google_client_id(values.get("google_oauth_client_id", ""))
        upsert_env_file(
            env_path,
            {"GEMINI_API_KEY": key, "GOOGLE_OAUTH_CLIENT_ID": cid},
            ensure_app_secret=True,
        )
        return VaultSubmitResult(ok=True, summary=("Saved!",))

    def _run() -> None:
        res = run_secret_vault(
            title="Test Vault",
            subtitle="Test",
            sections=sections,
            on_submit=_on_submit,  # type: ignore[arg-type]
            open_browser=False,
            timeout_seconds=15.0,
            on_ready=lambda u: (ready_url.append(u), ready_event.set()),
        )
        vault_outcome.append(res)

    thread = threading.Thread(target=_run, daemon=True)
    thread.start()
    assert ready_event.wait(timeout=5.0)
    url = ready_url[0]
    base = url.rsplit("/vault/", 1)[0]

    # Wrong token -> 404
    assert requests.get(f"{base}/vault/wrong-token", timeout=3).status_code == 404

    # Valid GET -> 200 with security headers and CSRF token
    get_resp = requests.get(url, timeout=3)
    assert get_resp.status_code == 200
    assert get_resp.headers["Cache-Control"] == "no-store, max-age=0"
    assert get_resp.headers["X-Frame-Options"] == "DENY"
    assert "frame-ancestors 'none'" in get_resp.headers["Content-Security-Policy"]
    m = re.search(r'name="_csrf" value="([^"]+)"', get_resp.text)
    assert m is not None
    csrf = m.group(1)

    # Wrong CSRF -> 403
    bad_csrf = requests.post(url, data={"_csrf": "bogus", "gemini_api_key": "x"}, timeout=3)
    assert bad_csrf.status_code == 403

    # Invalid key -> 400 and secret is NOT echoed back in HTML
    bad_key = requests.post(
        url,
        data={
            "_csrf": csrf,
            "gemini_api_key": "BAD_SECRET_VALUE_999",
            "google_oauth_client_id": "12345-test.apps.googleusercontent.com",
        },
        timeout=3,
    )
    assert bad_key.status_code == 400
    assert "Key rejected" in bad_key.text
    assert "BAD_SECRET_VALUE_999" not in bad_key.text

    # Valid submit using downloaded OAuth JSON -> 200 + writes 0600 .env + shuts down
    oauth_json = json.dumps({"web": {"client_id": "99999-valid.apps.googleusercontent.com"}})
    ok_resp = requests.post(
        url,
        data={
            "_csrf": csrf,
            "gemini_api_key": "AIzaValidSecretKeyForTest123456",
            "google_oauth_client_id": oauth_json,
        },
        timeout=3,
    )
    assert ok_resp.status_code == 200
    assert "Credentials saved" in ok_resp.text

    thread.join(timeout=5.0)
    assert not thread.is_alive()
    assert len(vault_outcome) == 1 and vault_outcome[0].ok is True

    saved = parse_env_file(env_path)
    assert saved["GEMINI_API_KEY"] == "AIzaValidSecretKeyForTest123456"
    assert saved["GOOGLE_OAUTH_CLIENT_ID"] == "99999-valid.apps.googleusercontent.com"
    assert len(saved["APP_SECRET_KEY"]) == 64


def test_agent_install_end_to_end_and_secret_free_doctor(tmp_path: Path) -> None:
    answers_path = _write_answers(
        tmp_path,
        {
            "hosting_mode": "domain",
            "base_domain": "school.example.com",
            "admin_emails": ["parent@example.com"],
            "member_emails": ["kid1@example.com", "kid2@example.com"],
            "admin_auth_mode": "api_key",
            "install_systemd": False,
            "setup_firewall": False,
            "build_image": False,
        },
    )
    secret_gemini_key = "AIzaSuperSecretTestKeyDoNotLeak123456"
    client_id = "77777-school.apps.googleusercontent.com"

    def _fake_vault(**kwargs: Any) -> VaultSubmitResult:
        on_submit = kwargs["on_submit"]
        return on_submit({"gemini_api_key": secret_gemini_key, "google_oauth_client_id": client_id})

    code, payload = run_agent_install(
        tmp_path,
        answers_path=answers_path,
        json_output=True,
        vault_runner=_fake_vault,
        key_prober=lambda k: (True, "Verified in test."),
        check_docker=False,
    )
    assert code == EXIT_OK
    assert payload["status"] == "ok"
    assert payload["study_origin"] == "https://study.school.example.com"
    assert payload["artifact_origin"] == "https://artifacts.school.example.com"
    assert payload["admin_auth_mode"] == "api_key"

    # Confirm rendered ops templates exist
    assert (tmp_path / "ops" / "generated" / "study-studio.service").is_file()
    assert (tmp_path / "ops" / "generated" / "study-sandbox-firewall.service").is_file()
    cf_cfg = (tmp_path / "ops" / "generated" / "cloudflared-config.yml").read_text(encoding="utf-8")
    assert "study.school.example.com" in cf_cfg
    assert "artifacts.school.example.com" in cf_cfg

    # Confirm NO secret values ever appear in installer JSON or doctor JSON
    saved = parse_env_file(tmp_path / ".env")
    serialized = json.dumps(payload) + json.dumps(run_doctor(tmp_path, check_runtime=False))
    assert secret_gemini_key not in serialized
    assert saved["APP_SECRET_KEY"] not in serialized


def test_agent_users_add_list_remove_and_allowlist_file_doctor(tmp_path: Path) -> None:
    upsert_env_file(
        tmp_path / ".env",
        {
            "ADMIN_EMAILS": "parent@example.com",
            "MEMBER_EMAILS": "kid1@example.com",
            "GEMINI_API_KEY": "AIzaKeepSecretOutOfUsersOutput123456",
        },
        ensure_app_secret=True,
    )

    code, listed = run_agent_users(tmp_path, action="list")
    assert code == EXIT_OK
    assert listed["admin_emails"] == ["parent@example.com"]
    assert listed["member_emails"] == ["kid1@example.com"]

    restarted_calls: list[bool] = []
    code2, added = run_agent_users(
        tmp_path,
        action="add",
        emails=["kid2@example.com"],
        role="member",
        service_checker=lambda: True,
        service_restarter=lambda: (restarted_calls.append(True), True)[1],
    )
    assert code2 == EXIT_OK
    assert added["changed"] == ["kid2@example.com"]
    assert added["member_emails"] == ["kid1@example.com", "kid2@example.com"]
    assert added["restarted"] is True
    assert len(restarted_calls) == 1
    assert "AIzaKeepSecretOutOfUsersOutput123456" not in json.dumps(added)

    # Guard against removing the last admin
    code3, denied = run_agent_users(tmp_path, action="remove", emails=["parent@example.com"], restart=False)
    assert code3 == EXIT_INVALID_ANSWERS
    assert "last remaining admin" in denied["message"]

    # Removing a member works cleanly
    code4, removed = run_agent_users(tmp_path, action="remove", emails=["kid1@example.com"], restart=False)
    assert code4 == EXIT_OK
    assert removed["member_emails"] == ["kid2@example.com"]
    saved = parse_env_file(tmp_path / ".env")
    assert saved["MEMBER_EMAILS"] == "kid2@example.com"
    assert saved["GEMINI_API_KEY"] == "AIzaKeepSecretOutOfUsersOutput123456"

    # Doctor accepts a valid ALLOWLIST_FILE even when ADMIN_EMAILS is empty
    allowlist_json = tmp_path / "allowlist.json"
    allowlist_json.write_text(
        json.dumps({"admins": ["parent@example.com"], "members": ["kid2@example.com"]}),
        encoding="utf-8",
    )
    upsert_env_file(
        tmp_path / ".env",
        {
            "ADMIN_EMAILS": "",
            "MEMBER_EMAILS": "",
            "ALLOWLIST_FILE": str(allowlist_json),
        },
        ensure_app_secret=True,
    )
    doc_al = run_doctor(tmp_path, check_runtime=False)
    assert any(c["name"] == "allowlist" and c["status"] == "ok" for c in doc_al["checks"])

    # Doctor flags STUDY_DEV_BYPASS_EMAIL on HTTPS origins as an error
    upsert_env_file(
        tmp_path / ".env",
        {
            "STUDY_ORIGIN": "https://study.example.com",
            "STUDY_DEV_BYPASS_EMAIL": "parent@example.com",
        },
        ensure_app_secret=True,
    )
    doc = run_doctor(tmp_path, check_runtime=False)
    assert doc["ok"] is False
    assert any(c["name"] == "dev_bypass" and c["status"] == "error" for c in doc["checks"])
