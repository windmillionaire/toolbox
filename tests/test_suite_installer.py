"""Tests for unified multi-app agent installer, secret vault fan-out, bridge wiring, and doctor."""

from __future__ import annotations

import json
import shutil
import stat
from pathlib import Path
from typing import Any

from suite.agent_mode import (
    EXIT_INVALID_ANSWERS,
    EXIT_NEEDS_INPUT,
    EXIT_OK,
    run_agent_install,
    run_agent_users,
)
from suite.doctor import run_doctor
from suite.envfile import parse_env_file
from suite.secret_vault import VaultSubmitResult

REPO_ROOT = Path(__file__).resolve().parents[1]


def _make_mini_toolbox(tmp_path: Path) -> Path:
    shutil.copy2(REPO_ROOT / "catalog.json", tmp_path / "catalog.json")
    (tmp_path / "host").mkdir()
    (tmp_path / "docker").mkdir()
    (tmp_path / "host" / "setup-firewall.sh").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    (tmp_path / "docker" / "agent.Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
    for app_dir in (
        "study-studio",
        "travel-planner",
        "portfolio-planner",
        "spending-tracker",
        "health-tracker",
        "focus-lab",
        "language-lab",
        "giving-planner",
    ):
        (tmp_path / "apps" / app_dir).mkdir(parents=True)
    return tmp_path


def test_answers_rejects_secret_keys_and_raw_api_keys(tmp_path: Path) -> None:
    root = _make_mini_toolbox(tmp_path)

    bad_key_path = tmp_path / "bad_key.json"
    bad_key_path.write_text(
        json.dumps({"apps": ["study"], "hosting_mode": "local", "gemini_api_key": "fake"}),
        encoding="utf-8",
    )
    code, payload = run_agent_install(
        root,
        answers_path=bad_key_path,
        check_docker=False,
        bootstrap_venvs=False,
    )
    assert code == EXIT_INVALID_ANSWERS
    assert payload["status"] == "error"

    bad_val_path = tmp_path / "bad_val.json"
    bad_val_path.write_text(
        json.dumps(
            {
                "apps": ["study"],
                "hosting_mode": "domain",
                "base_domain": "AIzaSyD12345678901234567890123456789",
                "admin_emails": ["alice@example.com"],
            }
        ),
        encoding="utf-8",
    )
    code2, _ = run_agent_install(
        root,
        answers_path=bad_val_path,
        check_docker=False,
        bootstrap_venvs=False,
    )
    assert code2 == EXIT_INVALID_ANSWERS


def test_missing_fields_returns_needs_input(tmp_path: Path) -> None:
    root = _make_mini_toolbox(tmp_path)
    empty = tmp_path / "answers.json"
    empty.write_text("{}", encoding="utf-8")
    code, payload = run_agent_install(
        root,
        answers_path=empty,
        check_docker=False,
        bootstrap_venvs=False,
    )
    assert code == EXIT_NEEDS_INPUT
    assert payload["status"] == "needs_input"
    fields = {f["field"] for f in payload["missing_fields"]}
    assert {"apps", "hosting_mode", "admin_emails"}.issubset(fields)


def test_single_vault_fans_out_secrets_distinct_app_keys_bridge_and_ops(tmp_path: Path) -> None:
    root = _make_mini_toolbox(tmp_path)
    allowlist_dir = tmp_path / "allowlists"
    answers_path = tmp_path / "answers.json"
    answers_path.write_text(
        json.dumps(
            {
                "apps": ["study", "portfolio", "spending"],
                "hosting_mode": "domain",
                "base_domain": "example.com",
                "wake_mode": "none",
                "allowlist_dir": str(allowlist_dir),
                "admin_emails": ["alice@example.com"],
                "member_emails": ["bob@example.com"],
                "app_access": {
                    "study": {"admins": ["alice@example.com"], "members": ["bob@example.com", "kid@example.com"]},
                },
                "admin_auth_mode": "api_key",
                "enable_portfolio_spending_bridge": True,
                "install_systemd": False,
                "setup_firewall": False,
                "build_image": False,
                "backup": {
                    "enabled": True,
                    "backend": "local",
                    "target": str(tmp_path / "backups"),
                },
            }
        ),
        encoding="utf-8",
    )

    vault_calls: list[dict[str, Any]] = []

    def _fake_vault(**kwargs: Any) -> VaultSubmitResult:
        vault_calls.append(kwargs)
        return kwargs["on_submit"](
            {
                "gemini_api_key": "AIzaSyFakeTestKey1234567890abcdef",
                "google_oauth_client_id": "1234567890-abc.apps.googleusercontent.com",
            }
        )

    code, payload = run_agent_install(
        root,
        answers_path=answers_path,
        json_output=True,
        vault_runner=_fake_vault,
        key_prober=lambda k: (True, "Verified mock key"),
        check_docker=False,
        bootstrap_venvs=False,
    )
    assert code == EXIT_OK
    assert len(vault_calls) == 1
    assert payload["bridges_wired"] == ["portfolio->spending"]

    # Check all three apps received shared creds, chmod 600, and DISTINCT APP_SECRET_KEYs
    envs = {}
    for app_dir in ("study-studio", "portfolio-planner", "spending-tracker"):
        ep = root / "apps" / app_dir / ".env"
        assert ep.is_file()
        assert stat.S_IMODE(ep.stat().st_mode) == 0o600
        envs[app_dir] = parse_env_file(ep)
        assert envs[app_dir]["GEMINI_API_KEY"] == "AIzaSyFakeTestKey1234567890abcdef"
        assert envs[app_dir]["GOOGLE_OAUTH_CLIENT_ID"] == "1234567890-abc.apps.googleusercontent.com"
        assert len(envs[app_dir]["APP_SECRET_KEY"]) == 64

    secret_keys = {e["APP_SECRET_KEY"] for e in envs.values()}
    assert len(secret_keys) == 3

    # Portfolio <-> Spending bridge auto-paired
    assert envs["portfolio-planner"]["INTERNAL_CONTEXT_TOKEN"]
    assert envs["spending-tracker"]["PORTFOLIO_BRIDGE_TOKEN"] == envs["portfolio-planner"]["INTERNAL_CONTEXT_TOKEN"]
    assert envs["spending-tracker"]["PORTFOLIO_BRIDGE_URL"] == "http://127.0.0.1:8100/internal/context"

    # Local allowlist files written for Suite Switcher (zero Cloud Run needed)
    study_al = json.loads((allowlist_dir / "study.json").read_text(encoding="utf-8"))
    assert study_al["admins"] == ["alice@example.com"]
    assert study_al["members"] == ["bob@example.com", "kid@example.com"]

    # Unified cloudflared config covers all 3 apps + artifacts subdomain
    cf = (root / "ops" / "generated" / "cloudflared-config.yml").read_text(encoding="utf-8")
    for host in ("study.example.com", "artifacts.example.com", "portfolio.example.com", "spending.example.com"):
        assert host in cf

    # Doctor must never leak secret values
    doc = run_doctor(root, apps=["study", "portfolio", "spending"], check_runtime=False)
    serialized = json.dumps(doc)
    assert "AIzaSyFakeTestKey" not in serialized
    assert envs["study-studio"]["APP_SECRET_KEY"] not in serialized
    assert envs["portfolio-planner"]["INTERNAL_CONTEXT_TOKEN"] not in serialized

    # Users add/remove updates local allowlists cleanly
    ucode, upayload = run_agent_users(root, action="add", emails=["new@example.com"], apps=["spending"], role="member")
    assert ucode == EXIT_OK
    spending_al = json.loads((allowlist_dir / "spending.json").read_text(encoding="utf-8"))
    assert "new@example.com" in spending_al["members"]
    assert "new@example.com" in upayload["apps"]["spending"]["members"]


def test_language_lab_optional_youtube_api_key_vault_routing(tmp_path: Path) -> None:
    root = _make_mini_toolbox(tmp_path)
    allowlist_dir = tmp_path / "allowlists"
    answers_path = tmp_path / "answers.json"
    answers_path.write_text(
        json.dumps(
            {
                "apps": ["language", "focus"],
                "hosting_mode": "local",
                "allowlist_dir": str(allowlist_dir),
                "admin_emails": ["alice@example.com"],
                "admin_auth_mode": "api_key",
                "local_dev_bypass": True,
                "youtube_enabled": True,
                "install_systemd": False,
                "setup_firewall": False,
                "build_image": False,
            }
        ),
        encoding="utf-8",
    )

    def _fake_vault(**kwargs: Any) -> VaultSubmitResult:
        return kwargs["on_submit"](
            {
                "gemini_api_key": "AIzaSyFakeTestKey1234567890abcdef",
                "youtube_api_key": "AIzaSyFakeYouTubeKey9876543210xyz",
            }
        )

    code, _ = run_agent_install(
        root,
        answers_path=answers_path,
        json_output=True,
        vault_runner=_fake_vault,
        key_prober=lambda k: (True, "Verified mock key"),
        check_docker=False,
        bootstrap_venvs=False,
    )
    assert code == EXIT_OK
    lang_env = parse_env_file(root / "apps" / "language-lab" / ".env")
    focus_env = parse_env_file(root / "apps" / "focus-lab" / ".env")
    assert lang_env["YOUTUBE_API_KEY"] == "AIzaSyFakeYouTubeKey9876543210xyz"
    assert "YOUTUBE_API_KEY" not in focus_env


def test_multiple_consumers_share_same_portfolio_bridge_token(tmp_path: Path) -> None:
    root = _make_mini_toolbox(tmp_path)
    allowlist_dir = tmp_path / "allowlists"
    answers_path = tmp_path / "answers.json"
    answers_path.write_text(
        json.dumps(
            {
                "apps": ["portfolio", "spending", "giving"],
                "hosting_mode": "local",
                "allowlist_dir": str(allowlist_dir),
                "admin_emails": ["alice@example.com"],
                "admin_auth_mode": "api_key",
                "local_dev_bypass": True,
                "enable_portfolio_spending_bridge": True,
                "install_systemd": False,
                "setup_firewall": False,
                "build_image": False,
            }
        ),
        encoding="utf-8",
    )

    def _fake_vault(**kwargs: Any) -> VaultSubmitResult:
        return kwargs["on_submit"]({"gemini_api_key": "AIzaSyFakeTestKey1234567890abcdef"})

    code, payload = run_agent_install(
        root,
        answers_path=answers_path,
        json_output=True,
        vault_runner=_fake_vault,
        key_prober=lambda k: (True, "Verified mock key"),
        check_docker=False,
        bootstrap_venvs=False,
    )
    assert code == EXIT_OK
    assert payload["bridges_wired"] == ["portfolio->spending", "portfolio->giving"]
    p_env = parse_env_file(root / "apps" / "portfolio-planner" / ".env")
    s_env = parse_env_file(root / "apps" / "spending-tracker" / ".env")
    g_env = parse_env_file(root / "apps" / "giving-planner" / ".env")
    tok = p_env["INTERNAL_CONTEXT_TOKEN"]
    assert tok
    assert s_env["PORTFOLIO_BRIDGE_TOKEN"] == tok
    assert g_env["PORTFOLIO_BRIDGE_TOKEN"] == tok
    assert g_env["PORTFOLIO_BRIDGE_URL"] == "http://127.0.0.1:8100/internal/context"
