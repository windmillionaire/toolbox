"""Render host-specific systemd units, unified cloudflared config, Worker routes, and backup units."""

from __future__ import annotations

import grp
import json
import os
import pwd
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from suite.catalog import AppSpec, Catalog


def resolve_host_user_group() -> tuple[str, str, int, int]:
    uid = os.getuid() if hasattr(os, "getuid") else 1000
    gid = os.getgid() if hasattr(os, "getgid") else 1000
    try:
        user_name = pwd.getpwuid(uid).pw_name
    except KeyError:
        user_name = os.environ.get("USER", "toolbox")
    try:
        group_name = grp.getgrgid(gid).gr_name
    except KeyError:
        group_name = user_name
    return user_name, group_name, uid, gid


def render_app_service(root: Path, spec: AppSpec, *, user_name: str, group_name: str) -> str:
    app_dir = spec.app_dir(root)
    return (
        "[Unit]\n"
        f"Description=Personal Toolbox — {spec.name}\n"
        "After=network-online.target docker.service study-sandbox-firewall.service\n"
        "Requires=docker.service study-sandbox-firewall.service\n\n"
        "[Service]\n"
        "Type=simple\n"
        f"User={user_name}\n"
        f"Group={group_name}\n"
        f"WorkingDirectory={app_dir}\n"
        f"RuntimeDirectory={spec.runtime_dir}\n"
        f"Environment={spec.activity_env}=/run/{spec.runtime_dir}/last-active\n"
        f"ExecStart={app_dir}/.venv/bin/python -m {spec.run_module}\n"
        "Restart=on-failure\n"
        "RestartSec=3\n\n"
        "[Install]\n"
        "WantedBy=multi-user.target\n"
    )


def render_ops_files(
    root: Path,
    catalog: Catalog,
    *,
    selected_apps: Sequence[str],
    hosting_mode: str,
    base_domain: str = "",
    wake_mode: str = "none",
    wake_origin: str = "",
    app_access: Mapping[str, Mapping[str, list[str]]] | None = None,
    backup_cfg: Mapping[str, Any] | None = None,
) -> list[str]:
    """Render ready-to-install host config files under ops/generated/ (gitignored)."""
    out_dir = root / "ops" / "generated"
    out_dir.mkdir(parents=True, exist_ok=True)
    user_name, group_name, _, _ = resolve_host_user_group()
    rendered: list[str] = []

    # 1. Shared sandbox firewall service
    fw_text = (
        "[Unit]\n"
        "Description=Personal Toolbox Docker sandbox network and metadata firewall\n"
        "After=docker.service\n"
        "Requires=docker.service\n\n"
        "[Service]\n"
        "Type=oneshot\n"
        "RemainAfterExit=yes\n"
        f"ExecStart={root}/{catalog.sandbox.firewall_script}\n\n"
        "[Install]\n"
        "WantedBy=multi-user.target\n"
    )
    fw_path = out_dir / "study-sandbox-firewall.service"
    fw_path.write_text(fw_text, encoding="utf-8")
    rendered.append(str(fw_path))

    # 2. Per-app systemd services
    for key in selected_apps:
        spec = catalog.get(key)
        svc_path = out_dir / f"{spec.service_name}.service"
        svc_path.write_text(
            render_app_service(root, spec, user_name=user_name, group_name=group_name),
            encoding="utf-8",
        )
        rendered.append(str(svc_path))

    # 3. Unified Cloudflare Tunnel ingress config + optional Wake Portal artifacts
    if hosting_mode == "domain" and base_domain:
        ingress_lines = [
            "# Copy or merge into /etc/cloudflared/config.yml after creating a Cloudflare Tunnel",
            "tunnel: REPLACE_WITH_TUNNEL_UUID",
            "credentials-file: /etc/cloudflared/REPLACE_WITH_TUNNEL_UUID.json",
            "",
            "ingress:",
        ]
        worker_routes: dict[str, str] = {}
        wake_apps_seed: dict[str, Any] = {"apps": {}}

        for key in selected_apps:
            spec = catalog.get(key)
            main_host = f"{spec.main_subdomain}.{base_domain}"
            ingress_lines.append(f"  - hostname: {main_host}")
            ingress_lines.append(f"    service: http://127.0.0.1:{spec.main_port}")
            worker_routes[main_host] = key

            for extra_key, extra_port in spec.extra_ports.items():
                sub = spec.extra_subdomains.get(extra_key)
                if sub:
                    ingress_lines.append(f"  - hostname: {sub}.{base_domain}")
                    ingress_lines.append(f"    service: http://127.0.0.1:{extra_port}")

            access = (app_access or {}).get(key) or {}
            wake_apps_seed["apps"][key] = {
                "name": spec.name,
                "description": spec.tagline,
                "url": f"https://{main_host}",
                "health_url": f"https://{main_host}/healthz",
                "admins": list(access.get("admins", [])),
                "members": list(access.get("members", [])),
            }

        ingress_lines.append("  - service: http_status:404")
        cf_path = out_dir / "cloudflared-config.yml"
        cf_path.write_text("\n".join(ingress_lines) + "\n", encoding="utf-8")
        rendered.append(str(cf_path))

        if wake_mode == "gce":
            effective_wake = (wake_origin or f"https://wake.{base_domain}").rstrip("/") + "/"
            worker_script = (
                "#!/usr/bin/env bash\n"
                "set -euo pipefail\n"
                f"cd {root}/worker\n"
                f"CLOUDFLARE_ZONE={base_domain} \\\n"
                f"WAKE_URL={effective_wake} \\\n"
                f"APP_ROUTES='{json.dumps(worker_routes, separators=(',', ':'))}' \\\n"
                "npm run deploy\n"
            )
            ws_path = out_dir / "worker-deploy.sh"
            ws_path.write_text(worker_script, encoding="utf-8")
            os.chmod(ws_path, 0o755)
            rendered.append(str(ws_path))

            seed_path = out_dir / "apps.json"
            seed_path.write_text(json.dumps(wake_apps_seed, indent=2) + "\n", encoding="utf-8")
            rendered.append(str(seed_path))

    # 4. Backup service, timer, and pre-shutdown hook
    if backup_cfg and backup_cfg.get("enabled"):
        bkp_svc = (
            "[Unit]\n"
            "Description=Personal Toolbox WAL-Safe Backup\n"
            "After=network-online.target\n"
            "Wants=network-online.target\n\n"
            "[Service]\n"
            "Type=oneshot\n"
            f"User={user_name}\n"
            f"Group={group_name}\n"
            f"WorkingDirectory={root}\n"
            "RuntimeDirectory=suite-backup\n"
            f"ExecStart={root}/.venv/bin/python -m suite backup --if-changed --json\n"
        )
        bkp_svc_path = out_dir / "suite-backup.service"
        bkp_svc_path.write_text(bkp_svc, encoding="utf-8")
        rendered.append(str(bkp_svc_path))

        bkp_timer = (
            "[Unit]\n"
            "Description=Daily Personal Toolbox WAL-Safe Backup\n\n"
            "[Timer]\n"
            "OnCalendar=daily\n"
            "RandomizedDelaySec=10m\n"
            "Persistent=true\n\n"
            "[Install]\n"
            "WantedBy=timers.target\n"
        )
        bkp_timer_path = out_dir / "suite-backup.timer"
        bkp_timer_path.write_text(bkp_timer, encoding="utf-8")
        rendered.append(str(bkp_timer_path))

        hook_script = (
            "#!/usr/bin/env bash\n"
            "set -euo pipefail\n"
            f"exec su -s /bin/bash {user_name} -c "
            f"\"timeout 120 {root}/.venv/bin/python -m suite backup --if-changed --json\"\n"
        )
        hook_path = out_dir / "toolbox-pre-shutdown-backup"
        hook_path.write_text(hook_script, encoding="utf-8")
        os.chmod(hook_path, 0o755)
        rendered.append(str(hook_path))

    return rendered
