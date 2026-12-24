"""Read-only diagnostics for a Study Studio installation (``./setup.sh doctor``).

Never outputs secret values; reports only boolean presence, file mode hygiene,
Docker image/network readiness, and local health probes.
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

import requests

from app.config import load_settings
from installer.envfile import WEAK_APP_SECRETS, is_configured_value, parse_env_file


def _check(name: str, status: str, detail: str) -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _run_quiet(cmd: list[str], *, timeout: float = 10.0) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return proc.returncode, (proc.stdout or proc.stderr or "").strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return 127, str(exc)


def _probe_healthz(url: str) -> bool:
    try:
        resp = requests.get(url, timeout=1.5)
        if resp.status_code == 200:
            data = resp.json()
            return bool(isinstance(data, dict) and data.get("ok"))
    except (requests.RequestException, ValueError):
        return False
    return False


def run_doctor(root_dir: Path, *, check_runtime: bool = True) -> dict[str, Any]:
    """Inspect local Study Studio configuration and dependencies without mutating state."""
    root = root_dir.resolve()
    env_path = root / ".env"
    env_map = parse_env_file(env_path)
    checks: list[dict[str, str]] = []
    warnings: list[str] = []

    # 1. Python version
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    checks.append(_check("python", "ok", f"Python {py_ver}"))

    # 2. .env file & permissions
    if not env_path.is_file():
        checks.append(_check("env_file", "error", ".env file not found. Run ./setup.sh to create it."))
        return {
            "ok": False,
            "status": "issues",
            "config": {"env_exists": False},
            "checks": checks,
            "warnings": warnings,
        }

    mode = stat.S_IMODE(env_path.stat().st_mode)
    if mode & 0o077:
        warnings.append(f".env permissions are {oct(mode)}; tighten to 0600 (chmod 600 .env).")
        checks.append(_check("env_permissions", "warn", f".env mode is {oct(mode)} (recommend 0o600)"))
    else:
        checks.append(_check("env_permissions", "ok", ".env permissions are 0600"))

    # Validate settings from .env values (isolated from unrelated process env)
    settings = load_settings(root)
    study_origin = env_map.get("STUDY_ORIGIN", settings.study_origin).rstrip("/")
    artifact_origin = env_map.get("ARTIFACT_ORIGIN", settings.artifact_origin).rstrip("/")
    admin_auth_raw = env_map.get("ADMIN_AUTH_MODE", settings.admin_auth_mode).strip().lower()
    admin_auth_mode = "api_key" if admin_auth_raw in {"api_key", "api-key", "gemini"} else "antigravity"
    admin_emails = [e.strip().lower() for e in env_map.get("ADMIN_EMAILS", "").split(",") if e.strip()]
    member_emails = [e.strip().lower() for e in env_map.get("MEMBER_EMAILS", "").split(",") if e.strip()]
    dev_bypass = env_map.get("STUDY_DEV_BYPASS_EMAIL", "").strip().lower()
    agent_image = env_map.get("STUDY_AGENT_IMAGE", "study-agent:latest").strip() or "study-agent:latest"
    sandbox_net = env_map.get("STUDY_SANDBOX_NETWORK", "study_sandbox_net").strip() or "study_sandbox_net"

    secret_val = env_map.get("APP_SECRET_KEY", "").strip()
    if secret_val.lower() in WEAK_APP_SECRETS or len(secret_val) < 16:
        status = "error" if study_origin.startswith("https://") else "warn"
        checks.append(_check("app_secret_key", status, "APP_SECRET_KEY is missing or using a weak default"))
    else:
        checks.append(_check("app_secret_key", "ok", "APP_SECRET_KEY is configured"))

    allowlist_file_raw = env_map.get("ALLOWLIST_FILE", "").strip()
    if allowlist_file_raw:
        allowlist_path = Path(allowlist_file_raw).expanduser()
        if not allowlist_path.is_file():
            status = "warn" if admin_emails else "error"
            checks.append(
                _check(
                    "allowlist",
                    status,
                    f"ALLOWLIST_FILE ({allowlist_path}) does not exist yet",
                )
            )
        else:
            try:
                parsed_al = json.loads(allowlist_path.read_text(encoding="utf-8"))
                file_admins = [
                    str(e).strip().lower() for e in parsed_al.get("admins", []) if str(e).strip()
                ]
                file_members = [
                    str(e).strip().lower() for e in parsed_al.get("members", []) if str(e).strip()
                ]
                if not file_admins and not file_members:
                    checks.append(
                        _check("allowlist", "error", f"ALLOWLIST_FILE ({allowlist_path}) has no emails")
                    )
                else:
                    checks.append(
                        _check(
                            "allowlist",
                            "ok",
                            f"{len(file_admins)} admin(s), {len(file_members)} member(s) from {allowlist_path}",
                        )
                    )
            except (OSError, ValueError, AttributeError) as exc:
                checks.append(
                    _check("allowlist", "error", f"ALLOWLIST_FILE ({allowlist_path}) invalid: {exc}")
                )
    elif not admin_emails:
        checks.append(_check("allowlist", "error", "ADMIN_EMAILS is empty"))
    else:
        checks.append(
            _check(
                "allowlist",
                "ok",
                f"{len(admin_emails)} admin(s), {len(member_emails)} member(s)",
            )
        )

    has_oauth = is_configured_value(env_map.get("GOOGLE_OAUTH_CLIENT_ID"))
    if dev_bypass and study_origin.startswith("https://"):
        checks.append(
            _check(
                "dev_bypass",
                "error",
                "STUDY_DEV_BYPASS_EMAIL is set on an HTTPS origin; remove it from .env immediately",
            )
        )
    if has_oauth:
        checks.append(_check("google_oauth", "ok", "GOOGLE_OAUTH_CLIENT_ID is configured"))
    elif dev_bypass and not study_origin.startswith("https://"):
        checks.append(
            _check("google_oauth", "warn", "Using STUDY_DEV_BYPASS_EMAIL for local development (no OAuth)")
        )
    else:
        checks.append(_check("google_oauth", "error", "GOOGLE_OAUTH_CLIENT_ID is missing"))

    needs_gemini_key = admin_auth_mode == "api_key" or bool(member_emails)
    has_gemini_key = is_configured_value(env_map.get("GEMINI_API_KEY"))
    if has_gemini_key:
        checks.append(_check("gemini_api_key", "ok", "GEMINI_API_KEY is configured"))
    elif needs_gemini_key:
        checks.append(
            _check(
                "gemini_api_key",
                "error",
                "GEMINI_API_KEY is missing (required for member sessions or ADMIN_AUTH_MODE=api_key)",
            )
        )
    else:
        checks.append(_check("gemini_api_key", "warn", "GEMINI_API_KEY is not set (only admin antigravity mode active)"))

    if admin_auth_mode == "antigravity":
        admin_dir = Path(
            env_map.get("ADMIN_GEMINI_DIR", str(Path.home() / ".gemini-study-admin"))
        ).expanduser()
        if admin_dir.is_dir() and any(admin_dir.iterdir()):
            checks.append(_check("admin_antigravity_auth", "ok", f"Admin agy state dir populated ({admin_dir})"))
        else:
            checks.append(
                _check(
                    "admin_antigravity_auth",
                    "warn",
                    f"Admin agy state dir ({admin_dir}) is empty; sign in once or set ADMIN_AUTH_MODE=api_key",
                )
            )

    # 3. Docker daemon, image, UID/GID match, sandbox network
    if shutil.which("docker") is None:
        checks.append(_check("docker", "error", "docker CLI not found in PATH"))
    else:
        rc, out = _run_quiet(["docker", "info", "--format", "{{.ServerVersion}}"])
        if rc != 0:
            checks.append(_check("docker", "error", f"Docker daemon unreachable: {out[:160]}"))
        else:
            checks.append(_check("docker", "ok", f"Docker daemon {out}"))

            img_rc, img_user = _run_quiet(["docker", "image", "inspect", agent_image, "--format", "{{.Config.User}}"])
            if img_rc != 0:
                checks.append(
                    _check(
                        "agent_image",
                        "error",
                        f"Docker image '{agent_image}' not built yet. Run ./setup.sh build-image.",
                    )
                )
            else:
                expected_uid_gid = f"{os.getuid()}:{os.getgid()}" if hasattr(os, "getuid") else ""
                if expected_uid_gid and img_user and img_user != expected_uid_gid:
                    warnings.append(
                        f"Image '{agent_image}' user is {img_user}, host user is {expected_uid_gid}. "
                        "Rebuild with ./setup.sh build-image for clean bind-mount permissions."
                    )
                    checks.append(
                        _check(
                            "agent_image",
                            "warn",
                            f"Image '{agent_image}' built for UID:GID {img_user} (host is {expected_uid_gid})",
                        )
                    )
                else:
                    checks.append(_check("agent_image", "ok", f"Image '{agent_image}' ready (user {img_user or 'default'})"))

            net_rc, _ = _run_quiet(["docker", "network", "inspect", sandbox_net])
            if net_rc != 0:
                checks.append(
                    _check(
                        "sandbox_network",
                        "error",
                        f"Docker network '{sandbox_net}' does not exist. Run sudo ./ops/setup-firewall.sh.",
                    )
                )
            else:
                checks.append(_check("sandbox_network", "ok", f"Docker network '{sandbox_net}' exists"))

    if platform.system() == "Linux" and shutil.which("systemctl"):
        fw_rc, fw_state = _run_quiet(["systemctl", "is-active", "study-sandbox-firewall.service"])
        if fw_rc == 0:
            checks.append(_check("sandbox_firewall_service", "ok", f"study-sandbox-firewall.service is {fw_state}"))
        else:
            warnings.append("study-sandbox-firewall.service is not active (optional on local dev, recommended on cloud VMs).")

    # 4. Local server probes (informational / runtime)
    if check_runtime:
        studio_port = int(os.environ.get("STUDIO_PORT", "8080"))
        artifact_port = int(os.environ.get("ARTIFACT_PORT", "8081"))
        studio_up = _probe_healthz(f"http://127.0.0.1:{studio_port}/healthz")
        artifact_up = _probe_healthz(f"http://127.0.0.1:{artifact_port}/healthz")
        if studio_up and artifact_up:
            checks.append(_check("servers", "ok", f"Studio (:{studio_port}) and Artifact (:{artifact_port}) servers healthy"))
        else:
            checks.append(
                _check(
                    "servers",
                    "warn",
                    f"Local servers not currently running (studio={studio_up}, artifacts={artifact_up})",
                )
            )

    has_errors = any(c["status"] == "error" for c in checks)
    return {
        "ok": not has_errors,
        "status": "ok" if not has_errors else "issues",
        "config": {
            "env_exists": True,
            "study_origin": study_origin,
            "artifact_origin": artifact_origin,
            "wake_origin": env_map.get("WAKE_ORIGIN", "").strip(),
            "admin_auth_mode": admin_auth_mode,
            "admin_count": len(admin_emails),
            "member_count": len(member_emails),
            "has_gemini_api_key": has_gemini_key,
            "has_google_oauth_client_id": has_oauth,
            "has_sentry_backend": is_configured_value(env_map.get("SENTRY_BACKEND_DSN")),
            "has_sentry_frontend": is_configured_value(env_map.get("SENTRY_FRONTEND_DSN")),
            "agent_image": agent_image,
            "sandbox_network": sandbox_net,
        },
        "checks": checks,
        "warnings": warnings,
    }
