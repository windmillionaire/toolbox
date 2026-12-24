"""Safe monorepo update flow (`./setup.sh update`)."""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from suite.backup import load_backup_config, run_backup
from suite.catalog import discover_configured_apps, load_catalog, probe_local_healthz


def _run(cmd: list[str], *, cwd: Path) -> tuple[int, str]:
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=False)
    out = (proc.stdout or "") + (proc.stderr or "")
    return proc.returncode, out.strip()


def run_update(
    root_dir: Path,
    *,
    apps: Sequence[str] | None = None,
    skip_backup: bool = False,
    skip_pull: bool = False,
    restart_services: bool = True,
) -> dict[str, Any]:
    """Take a pre-update backup, fast-forward pull if clean, refresh deps, test, and restart active services."""
    root = root_dir.resolve()
    cat = load_catalog(root)
    target_keys = list(apps) if apps else discover_configured_apps(root, cat)
    steps: list[dict[str, Any]] = []

    # 1. Pre-update backup if backup is configured
    if not skip_backup and load_backup_config(root).get("target"):
        bkp = run_backup(root, if_changed=True)
        steps.append({"step": "pre_update_backup", "status": bkp.get("status", "ok")})

    # 2. Git fast-forward pull (only when working tree is clean)
    if not skip_pull and (root / ".git").exists():
        _, dirty = _run(["git", "status", "--porcelain"], cwd=root)
        if dirty:
            return {
                "ok": False,
                "status": "dirty_worktree",
                "message": "Working tree has uncommitted changes; commit/stash them or rerun with --skip-pull.",
                "steps": steps,
            }
        rc, out = _run(["git", "pull", "--ff-only"], cwd=root)
        if rc != 0:
            return {
                "ok": False,
                "status": "git_pull_failed",
                "message": out[:300],
                "steps": steps,
            }
        steps.append({"step": "git_pull", "status": "ok", "detail": out[:160]})

    # 3. Refresh root & enabled app tests/deps
    has_uv = shutil.which("uv") is not None
    app_results: dict[str, Any] = {}
    all_ok = True
    for key in target_keys:
        spec = cat.get(key)
        app_dir = spec.app_dir(root)
        venv_py = app_dir / ".venv" / "bin" / "python"
        if not venv_py.is_file():
            app_results[key] = {"status": "skipped", "detail": "No .venv found"}
            continue
        install_cmd = (
            ["uv", "pip", "install", "--quiet", "--python", str(venv_py), "-e", ".[dev]"]
            if has_uv
            else [str(venv_py), "-m", "pip", "install", "--quiet", "-e", ".[dev]"]
        )
        rc_i, out_i = _run(install_cmd, cwd=app_dir)
        if rc_i != 0:
            all_ok = False
            app_results[key] = {"status": "error", "stage": "install", "detail": out_i[:240]}
            continue

        rc_t, out_t = _run([str(app_dir / ".venv" / "bin" / "pytest"), "-q"], cwd=app_dir)
        if rc_t != 0:
            all_ok = False
            app_results[key] = {"status": "error", "stage": "pytest", "detail": out_t[-240:]}
            continue

        restarted = False
        healthy = None
        if restart_services and shutil.which("systemctl"):
            svc = f"{spec.service_name}.service"
            is_act = subprocess.run(["systemctl", "is-active", svc], capture_output=True, check=False).returncode == 0
            if is_act:
                rc_r, _ = _run(["sudo", "-n", "systemctl", "restart", svc], cwd=app_dir)
                restarted = rc_r == 0
                healthy = all(probe_local_healthz(p) for p in spec.all_ports())

        app_results[key] = {"status": "ok", "restarted": restarted, "healthy": healthy}

    return {
        "ok": all_ok,
        "status": "ok" if all_ok else "issues",
        "steps": steps,
        "apps": app_results,
    }
