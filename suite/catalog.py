"""Machine-readable catalog loader and live status inspector for Personal Toolbox."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import requests

APP_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")


@dataclass(frozen=True)
class SandboxSpec:
    image: str
    image_aliases: tuple[str, ...]
    network: str
    dockerfile: str
    firewall_script: str


@dataclass(frozen=True)
class BridgeProvides:
    name: str
    token_env: str
    url_template: str


@dataclass(frozen=True)
class BridgeConsumes:
    from_app: str
    url_env: str
    token_env: str


@dataclass(frozen=True)
class BackupSpec:
    sqlite_db: str
    include_globs: tuple[str, ...] = ()
    exclude_globs: tuple[str, ...] = ()


@dataclass(frozen=True)
class AppSpec:
    key: str
    name: str
    tagline: str
    category: str
    path: str
    group: str
    accent_name: str
    accent_light: str
    accent_dark: str
    main_port: int
    extra_ports: dict[str, int]
    main_subdomain: str
    extra_subdomains: dict[str, str]
    env_prefix: str
    origin_env: str
    extra_origin_envs: dict[str, str]
    port_env: str
    run_module: str
    service_name: str
    runtime_dir: str
    activity_env: str
    dev_bypass_env: str
    agent_image_env: str
    sandbox_network_env: str
    secrets_needed: tuple[str, ...]
    optional_secrets: tuple[str, ...]
    backup: BackupSpec
    customization_hooks: tuple[str, ...]
    provides_bridge: BridgeProvides | None = None
    consumes_bridge: BridgeConsumes | None = None
    consumes_bridges: tuple[BridgeConsumes, ...] = ()

    def all_consumed_bridges(self) -> tuple[BridgeConsumes, ...]:
        seen: set[str] = set()
        out: list[BridgeConsumes] = []
        for b in ([self.consumes_bridge] if self.consumes_bridge else []) + list(self.consumes_bridges):
            if b.from_app not in seen:
                seen.add(b.from_app)
                out.append(b)
        return tuple(out)

    def app_dir(self, root: Path) -> Path:
        return (root / self.path).resolve()

    def env_path(self, root: Path) -> Path:
        return self.app_dir(root) / ".env"

    def db_path(self, root: Path) -> Path:
        return self.app_dir(root) / self.backup.sqlite_db

    def local_origin(self) -> str:
        return f"http://127.0.0.1:{self.main_port}"

    def domain_origin(self, base_domain: str) -> str:
        return f"https://{self.main_subdomain}.{base_domain}"

    def extra_local_origins(self) -> dict[str, str]:
        return {k: f"http://127.0.0.1:{port}" for k, port in self.extra_ports.items()}

    def extra_domain_origins(self, base_domain: str) -> dict[str, str]:
        return {k: f"https://{sub}.{base_domain}" for k, sub in self.extra_subdomains.items()}

    def all_ports(self) -> list[int]:
        return [self.main_port, *self.extra_ports.values()]


@dataclass(frozen=True)
class Catalog:
    schema_version: int
    suite_name: str
    repo_url: str
    sandbox: SandboxSpec
    apps: dict[str, AppSpec] = field(default_factory=dict)

    def get(self, key: str) -> AppSpec:
        norm = key.strip().lower()
        if norm not in self.apps:
            raise KeyError(f"Unknown Toolbox app key: {key!r}. Valid keys: {', '.join(self.apps)}")
        return self.apps[norm]


def load_catalog(root_dir: Path | None = None) -> Catalog:
    """Load and validate root catalog.json."""
    root = (root_dir or Path(__file__).resolve().parents[1]).resolve()
    cat_path = root / "catalog.json"
    if not cat_path.is_file():
        raise FileNotFoundError(f"Catalog file not found: {cat_path}")
    raw = json.loads(cat_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not isinstance(raw.get("apps"), dict):
        raise TypeError("catalog.json must be a JSON object with an 'apps' mapping.")

    sb_raw = raw.get("sandbox") or {}
    sandbox = SandboxSpec(
        image=str(sb_raw.get("image") or "study-agent:latest"),
        image_aliases=tuple(str(x) for x in sb_raw.get("image_aliases", [])),
        network=str(sb_raw.get("network") or "study_sandbox_net"),
        dockerfile=str(sb_raw.get("dockerfile") or "docker/agent.Dockerfile"),
        firewall_script=str(sb_raw.get("firewall_script") or "host/setup-firewall.sh"),
    )

    apps: dict[str, AppSpec] = {}
    used_ports: dict[int, str] = {}
    used_subdomains: dict[str, str] = {}

    for key, entry in raw["apps"].items():
        if not APP_KEY_RE.match(key):
            raise ValueError(f"Invalid app key in catalog.json: {key!r}")
        ports_raw = entry["ports"]
        main_port = int(ports_raw["main"])
        extra_ports = {k: int(v) for k, v in ports_raw.items() if k != "main"}
        for port in [main_port, *extra_ports.values()]:
            if port in used_ports:
                raise ValueError(f"Duplicate port {port} between {used_ports[port]} and {key}")
            used_ports[port] = key

        subs_raw = entry["subdomains"]
        main_sub = str(subs_raw["main"]).strip().lower()
        extra_subs = {k: str(v).strip().lower() for k, v in subs_raw.items() if k != "main"}
        for sub in [main_sub, *extra_subs.values()]:
            if sub in used_subdomains:
                raise ValueError(f"Duplicate subdomain {sub!r} between {used_subdomains[sub]} and {key}")
            used_subdomains[sub] = key

        accent = entry.get("accent") or {}
        bkp = entry.get("backup") or {}
        prov_raw = entry.get("provides_bridge")
        cons_raw = entry.get("consumes_bridge")
        cons_list_raw = entry.get("consumes_bridges") or []
        parsed_cons_list = tuple(
            BridgeConsumes(
                from_app=str(b["from_app"]),
                url_env=str(b["url_env"]),
                token_env=str(b["token_env"]),
            )
            for b in cons_list_raw
            if isinstance(b, dict)
        )

        apps[key] = AppSpec(
            key=key,
            name=str(entry["name"]),
            tagline=str(entry["tagline"]),
            category=str(entry.get("category") or "general"),
            path=str(entry["path"]),
            group=str(entry.get("group") or "advisor"),
            accent_name=str(accent.get("name") or ""),
            accent_light=str(accent.get("light") or ""),
            accent_dark=str(accent.get("dark") or ""),
            main_port=main_port,
            extra_ports=extra_ports,
            main_subdomain=main_sub,
            extra_subdomains=extra_subs,
            env_prefix=str(entry["env_prefix"]),
            origin_env=str(entry["origin_env"]),
            extra_origin_envs={
                str(k): str(v) for k, v in (entry.get("extra_origin_envs") or {}).items()
            },
            port_env=str(entry.get("port_env") or f"{entry['env_prefix']}_PORT"),
            run_module=str(entry.get("run_module") or "app.run_server"),
            service_name=str(entry["service_name"]),
            runtime_dir=str(entry.get("runtime_dir") or entry["service_name"]),
            activity_env=str(entry["activity_env"]),
            dev_bypass_env=str(entry["dev_bypass_env"]),
            agent_image_env=str(entry["agent_image_env"]),
            sandbox_network_env=str(entry["sandbox_network_env"]),
            secrets_needed=tuple(str(x) for x in entry.get("secrets_needed", [])),
            optional_secrets=tuple(str(x) for x in entry.get("optional_secrets", [])),
            backup=BackupSpec(
                sqlite_db=str(bkp["sqlite_db"]),
                include_globs=tuple(str(x) for x in bkp.get("include_globs", [])),
                exclude_globs=tuple(str(x) for x in bkp.get("exclude_globs", [])),
            ),
            customization_hooks=tuple(str(x) for x in entry.get("customization_hooks", [])),
            provides_bridge=(
                BridgeProvides(
                    name=str(prov_raw["name"]),
                    token_env=str(prov_raw["token_env"]),
                    url_template=str(prov_raw["url_template"]),
                )
                if isinstance(prov_raw, dict)
                else None
            ),
            consumes_bridge=(
                BridgeConsumes(
                    from_app=str(cons_raw["from_app"]),
                    url_env=str(cons_raw["url_env"]),
                    token_env=str(cons_raw["token_env"]),
                )
                if isinstance(cons_raw, dict)
                else None
            ),
            consumes_bridges=parsed_cons_list,
        )

    for key, app in apps.items():
        for b in app.all_consumed_bridges():
            if b.from_app not in apps:
                raise ValueError(
                    f"App {key!r} consumes bridge from unknown app {b.from_app!r}"
                )

    return Catalog(
        schema_version=int(raw.get("schema_version") or 1),
        suite_name=str(raw.get("suite_name") or "Personal Toolbox"),
        repo_url=str(raw.get("repo_url") or ""),
        sandbox=sandbox,
        apps=apps,
    )


def discover_configured_apps(root_dir: Path, catalog: Catalog | None = None) -> list[str]:
    """Return app keys that currently have a configured .env or SQLite DB on disk."""
    root = root_dir.resolve()
    cat = catalog or load_catalog(root)
    found: list[str] = []
    for key, spec in cat.apps.items():
        app_dir = spec.app_dir(root)
        if not app_dir.is_dir():
            continue
        if spec.env_path(root).is_file() or spec.db_path(root).is_file():
            found.append(key)
    return found


def probe_local_healthz(port: int, *, timeout: float = 1.0) -> bool:
    try:
        resp = requests.get(f"http://127.0.0.1:{port}/healthz", timeout=timeout)
        if resp.status_code == 200:
            data = resp.json()
            return bool(isinstance(data, dict) and data.get("ok"))
    except (requests.RequestException, ValueError):
        return False
    return False


def build_catalog_report(root_dir: Path, *, check_runtime: bool = False) -> dict[str, Any]:
    """Return a structured, secret-free catalog listing for humans and AI assistants."""
    root = root_dir.resolve()
    cat = load_catalog(root)
    items: list[dict[str, Any]] = []
    for key, spec in cat.apps.items():
        app_dir = spec.app_dir(root)
        env_exists = spec.env_path(root).is_file()
        venv_exists = (app_dir / ".venv" / "bin" / "python").is_file()
        db_exists = spec.db_path(root).is_file()
        entry: dict[str, Any] = {
            "key": key,
            "name": spec.name,
            "tagline": spec.tagline,
            "category": spec.category,
            "path": spec.path,
            "ports": {"main": spec.main_port, **spec.extra_ports},
            "subdomains": {"main": spec.main_subdomain, **spec.extra_subdomains},
            "accent": spec.accent_name,
            "present": app_dir.is_dir(),
            "configured": env_exists,
            "venv_ready": venv_exists,
            "has_data": db_exists,
            "customization_hooks": list(spec.customization_hooks),
        }
        consumed = spec.all_consumed_bridges()
        if len(consumed) == 1:
            entry["optional_bridge_from"] = consumed[0].from_app
        elif len(consumed) > 1:
            entry["optional_bridges_from"] = [b.from_app for b in consumed]
        if spec.optional_secrets:
            entry["optional_secrets"] = list(spec.optional_secrets)
        if check_runtime:
            entry["healthy"] = all(probe_local_healthz(p) for p in spec.all_ports())
        items.append(entry)

    return {
        "status": "ok",
        "suite_name": cat.suite_name,
        "repo_url": cat.repo_url,
        "apps": items,
        "optional_modules": [
            {
                "key": "cloudflare_tunnel",
                "name": "Cloudflare Tunnel HTTPS",
                "summary": "Free outbound HTTPS tunnel for custom domains with zero open inbound ports.",
            },
            {
                "key": "wake_portal",
                "name": "Wake Portal & Worker (Optional GCE Sleep/Wake)",
                "summary": "Cloud Run chooser/allowlist admin + Cloudflare Worker 530 redirect + 45-min idle auto-shutdown.",
            },
            {
                "key": "backups",
                "name": "Automated WAL-Safe Backups",
                "summary": "Online SQLite snapshots + persistent uploads + Toolbox config/git overlay to GCS, rclone, rsync, or local (optional age encryption).",
            },
        ],
    }
