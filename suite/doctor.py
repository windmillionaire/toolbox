"""Read-only, secret-free whole-suite diagnostics (`./setup.sh doctor`)."""

from __future__ import annotations

import json
import os
import platform
import shutil
import stat
import subprocess
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from suite.catalog import Catalog, discover_configured_apps, load_catalog, probe_local_healthz
from suite.envfile import WEAK_APP_SECRETS, is_configured_value, parse_env_file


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


def _check_allowlist_file(raw_path: str, fallback_admins: list[str]) -> dict[str, str]:
    al_path = Path(raw_path).expanduser()
    if not al_path.is_file():
        status = "warn" if fallback_admins else "error"
        return _check("allowlist", status, f"ALLOWLIST_FILE ({al_path}) does not exist yet")
    try:
        parsed = json.loads(al_path.read_text(encoding="utf-8"))
        admins = [str(e).strip().lower() for e in parsed.get("admins", []) if str(e).strip()]
        members = [str(e).strip().lower() for e in parsed.get("members", []) if str(e).strip()]
        if not admins and not members:
            return _check("allowlist", "error", f"ALLOWLIST_FILE ({al_path}) has no emails")
        return _check("allowlist", "ok", f"{len(admins)} admin(s), {len(members)} member(s) from {al_path}")
    except (OSError, ValueError, AttributeError) as exc:
        return _check("allowlist", "error", f"ALLOWLIST_FILE ({al_path}) invalid: {exc}")


def run_doctor(
    root_dir: Path,
    *,
    apps: Sequence[str] | None = None,
    check_runtime: bool = True,
    catalog: Catalog | None = None,
) -> dict[str, Any]:
    """Inspect Personal Toolbox configuration, Docker sandbox, apps, bridges, and backups without secrets."""
    root = root_dir.resolve()
    cat = catalog or load_catalog(root)
    target_keys = list(apps) if apps is not None else discover_configured_apps(root, cat)

    shared_checks: list[dict[str, str]] = []
    warnings: list[str] = []

    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    shared_checks.append(_check("python", "ok", f"Python {py_ver}"))

    # Docker daemon, shared image, UID/GID alignment, sandbox network
    if shutil.which("docker") is None:
        shared_checks.append(_check("docker", "error", "docker CLI not found in PATH"))
    else:
        rc, out = _run_quiet(["docker", "info", "--format", "{{.ServerVersion}}"])
        if rc != 0:
            shared_checks.append(_check("docker", "error", f"Docker daemon unreachable: {out[:160]}"))
        else:
            shared_checks.append(_check("docker", "ok", f"Docker daemon {out}"))
            img_rc, img_user = _run_quiet(
                ["docker", "image", "inspect", cat.sandbox.image, "--format", "{{.Config.User}}"]
            )
            if img_rc != 0:
                shared_checks.append(
                    _check(
                        "agent_image",
                        "error",
                        f"Docker image '{cat.sandbox.image}' not built yet. Run ./setup.sh build-image.",
                    )
                )
            else:
                expected_uid_gid = f"{os.getuid()}:{os.getgid()}" if hasattr(os, "getuid") else ""
                if expected_uid_gid and img_user and img_user != expected_uid_gid:
                    warnings.append(
                        f"Image '{cat.sandbox.image}' user is {img_user}, host user is {expected_uid_gid}."
                    )
                    shared_checks.append(
                        _check(
                            "agent_image",
                            "warn",
                            f"Image '{cat.sandbox.image}' built for {img_user} (host {expected_uid_gid})",
                        )
                    )
                else:
                    shared_checks.append(
                        _check(
                            "agent_image",
                            "ok",
                            f"Image '{cat.sandbox.image}' ready (user {img_user or 'default'})",
                        )
                    )

            net_rc, _ = _run_quiet(["docker", "network", "inspect", cat.sandbox.network])
            if net_rc != 0:
                shared_checks.append(
                    _check(
                        "sandbox_network",
                        "error",
                        f"Docker network '{cat.sandbox.network}' missing. Run sudo ./{cat.sandbox.firewall_script}.",
                    )
                )
            else:
                shared_checks.append(
                    _check("sandbox_network", "ok", f"Docker network '{cat.sandbox.network}' exists")
                )

    if platform.system() == "Linux" and shutil.which("systemctl"):
        fw_rc, fw_state = _run_quiet(["systemctl", "is-active", "study-sandbox-firewall.service"])
        if fw_rc == 0:
            shared_checks.append(
                _check("sandbox_firewall_service", "ok", f"study-sandbox-firewall.service is {fw_state}")
            )
        else:
            warnings.append("study-sandbox-firewall.service is not active (recommended on Linux cloud VMs).")

    # Per-app checks
    app_reports: dict[str, dict[str, Any]] = {}
    app_envs: dict[str, dict[str, str]] = {}

    for key in target_keys:
        spec = cat.get(key)
        app_dir = spec.app_dir(root)
        env_path = spec.env_path(root)
        checks: list[dict[str, str]] = []

        if not app_dir.is_dir():
            checks.append(_check("app_dir", "error", f"Directory missing: {app_dir}"))
            app_reports[key] = {"ok": False, "checks": checks}
            continue

        if not env_path.is_file():
            checks.append(_check("env_file", "error", f"{spec.path}/.env not found"))
            app_reports[key] = {"ok": False, "checks": checks}
            continue

        mode = stat.S_IMODE(env_path.stat().st_mode)
        if mode & 0o077:
            warnings.append(f"{spec.path}/.env permissions are {oct(mode)}; tighten to 0600.")
            checks.append(_check("env_permissions", "warn", f".env mode is {oct(mode)} (recommend 0600)"))
        else:
            checks.append(_check("env_permissions", "ok", ".env permissions are 0600"))

        env_map = parse_env_file(env_path)
        app_envs[key] = env_map
        origin = env_map.get(spec.origin_env, "").strip().rstrip("/")
        is_https = origin.startswith("https://")

        secret_val = env_map.get("APP_SECRET_KEY", "").strip()
        if secret_val.lower() in WEAK_APP_SECRETS or len(secret_val) < 16:
            checks.append(
                _check(
                    "app_secret_key",
                    "error" if is_https else "warn",
                    "APP_SECRET_KEY is missing or weak",
                )
            )
        else:
            checks.append(_check("app_secret_key", "ok", "APP_SECRET_KEY configured"))

        dev_bypass = env_map.get(spec.dev_bypass_env, "").strip()
        if dev_bypass and is_https:
            checks.append(
                _check("dev_bypass", "error", f"{spec.dev_bypass_env} is set on HTTPS origin")
            )

        has_oauth = is_configured_value(env_map.get("GOOGLE_OAUTH_CLIENT_ID"))
        if has_oauth:
            checks.append(_check("google_oauth", "ok", "GOOGLE_OAUTH_CLIENT_ID configured"))
        elif dev_bypass and not is_https:
            checks.append(_check("google_oauth", "warn", f"Using {spec.dev_bypass_env} for local dev"))
        else:
            checks.append(_check("google_oauth", "error", "GOOGLE_OAUTH_CLIENT_ID missing"))

        admin_emails = [e.strip().lower() for e in env_map.get("ADMIN_EMAILS", "").split(",") if e.strip()]
        member_emails = [e.strip().lower() for e in env_map.get("MEMBER_EMAILS", "").split(",") if e.strip()]
        allowlist_raw = env_map.get("ALLOWLIST_FILE", "").strip()
        if allowlist_raw:
            checks.append(_check_allowlist_file(allowlist_raw, admin_emails))
        elif admin_emails:
            checks.append(
                _check("allowlist", "ok", f"{len(admin_emails)} admin(s), {len(member_emails)} member(s)")
            )
        else:
            checks.append(_check("allowlist", "error", "Neither ALLOWLIST_FILE nor ADMIN_EMAILS configured"))

        admin_auth_raw = env_map.get("ADMIN_AUTH_MODE", "api_key").strip().lower()
        admin_auth_mode = "api_key" if admin_auth_raw in {"api_key", "api-key", "gemini"} else "antigravity"
        has_gemini = is_configured_value(env_map.get("GEMINI_API_KEY"))
        if has_gemini:
            checks.append(_check("gemini_api_key", "ok", "GEMINI_API_KEY configured"))
        elif admin_auth_mode == "api_key" or member_emails:
            checks.append(_check("gemini_api_key", "error", "GEMINI_API_KEY missing"))
        else:
            checks.append(_check("gemini_api_key", "warn", "GEMINI_API_KEY unset (admin antigravity mode)"))

        venv_py = app_dir / ".venv" / "bin" / "python"
        if venv_py.is_file():
            checks.append(_check("venv", "ok", ".venv ready"))
        else:
            checks.append(_check("venv", "warn", ".venv not initialized"))

        if check_runtime:
            port_status = {p: probe_local_healthz(p) for p in spec.all_ports()}
            if all(port_status.values()):
                ports_desc = ", ".join(f":{p}" for p in port_status)
                checks.append(_check("server", "ok", f"Healthy on {ports_desc}"))
            else:
                checks.append(_check("server", "warn", f"Not currently healthy on {port_status}"))

        app_ok = not any(c["status"] == "error" for c in checks)
        app_reports[key] = {
            "ok": app_ok,
            "origin": origin,
            "ports": spec.all_ports(),
            "checks": checks,
        }

    # Cross-app bridge parity check (portfolio/giving/spending -> sibling apps)
    for key in target_keys:
        spec = cat.get(key)
        for bridge in spec.all_consumed_bridges():
            if bridge.from_app in app_envs and key in app_envs:
                prov_spec = cat.get(bridge.from_app)
                if prov_spec.provides_bridge:
                    prov_tok = app_envs[prov_spec.key].get(prov_spec.provides_bridge.token_env, "").strip()
                    cons_tok = app_envs[key].get(bridge.token_env, "").strip()
                    if prov_tok and cons_tok and prov_tok == cons_tok:
                        shared_checks.append(
                            _check(
                                f"bridge_{prov_spec.key}_{key}",
                                "ok",
                                f"{prov_spec.key} -> {key} internal bridge token paired",
                            )
                        )
                    elif prov_tok or cons_tok:
                        shared_checks.append(
                            _check(
                                f"bridge_{prov_spec.key}_{key}",
                                "warn",
                                f"{prov_spec.key} -> {key} bridge token mismatch or half-configured",
                            )
                        )

    # Backup status check (informational)
    backup_cfg_path = root / ".setup" / "backup.json"
    last_backup_path = root / ".setup" / "last-backup.json"
    if backup_cfg_path.is_file():
        try:
            bcfg = json.loads(backup_cfg_path.read_text(encoding="utf-8"))
            backend = str(bcfg.get("backend") or "local")
            if last_backup_path.is_file():
                last = json.loads(last_backup_path.read_text(encoding="utf-8"))
                ts = str(last.get("timestamp") or "")
                age_warn = False
                if ts:
                    try:
                        dt = datetime.fromisoformat(ts)
                        age_hours = (datetime.now(UTC) - dt).total_seconds() / 3600.0
                        age_warn = age_hours > 72
                    except ValueError:
                        pass
                status = "warn" if (not last.get("ok") or age_warn) else "ok"
                detail = f"backend={backend}, last={ts or 'unknown'}, ok={bool(last.get('ok'))}"
                shared_checks.append(_check("backups", status, detail))
            else:
                shared_checks.append(
                    _check("backups", "warn", f"Configured (backend={backend}) but no backup run recorded yet")
                )
        except (OSError, ValueError) as exc:
            shared_checks.append(_check("backups", "warn", f"Could not parse .setup/backup.json: {exc}"))

    has_errors = any(c["status"] == "error" for c in shared_checks) or any(
        not rep["ok"] for rep in app_reports.values()
    )
    return {
        "ok": not has_errors,
        "status": "ok" if not has_errors else "issues",
        "configured_apps": target_keys,
        "shared_checks": shared_checks,
        "apps": app_reports,
        "warnings": warnings,
    }
