"""Non-interactive multi-app agent installer driver (`./setup.sh --agent`).

Accepts strictly non-secret choices from `.setup/answers.json`, rejects any
secret-like keys or credential values (exit code 2), returns structured
`needs_input` / `needs_action` JSON (exit code 3), collects shared credentials
ONCE via the one-shot 127.0.0.1 browser vault, fans them out cleanly across
selected apps (generating unique per-app APP_SECRET_KEYs and auto-wiring
cross-app bridges), builds the shared sandbox image, renders ops/generated/,
configures optional backups, and verifies everything via read-only doctor.
"""

from __future__ import annotations

import contextlib
import json
import os
import platform
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from suite.backup import save_backup_config
from suite.catalog import Catalog, discover_configured_apps, load_catalog
from suite.doctor import run_doctor
from suite.envfile import is_configured_value, parse_env_file, upsert_env_file
from suite.ops_render import render_ops_files, resolve_host_user_group
from suite.secret_vault import (
    SENTRY_DSN_RE,
    VaultError,
    VaultSubmitResult,
    build_suite_vault_sections,
    extract_google_client_id,
    probe_gemini_api_key,
    run_secret_vault,
)

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_INVALID_ANSWERS = 2
EXIT_NEEDS_INPUT = 3

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_DOMAIN_RE = re.compile(
    r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$"
)
_ORIGIN_RE = re.compile(r"^https?://[a-z0-9.-]+(?::\d+)?$")
_GEMINI_KEY_VALUE_RE = re.compile(r"AIza[0-9A-Za-z_-]{20,}")

_ALLOWED_NON_SECRET_KEYS = frozenset(
    {
        "apps",
        "hosting_mode",
        "base_domain",
        "wake_mode",
        "wake_origin",
        "allowlist_dir",
        "admin_emails",
        "member_emails",
        "app_access",
        "admin_auth_mode",
        "admin_gemini_dir",
        "member_monthly_token_limit",
        "enable_portfolio_spending_bridge",
        "local_dev_bypass",
        "tiingo_enabled",
        "youtube_enabled",
        "sentry_enabled",
        "sentry_environment",
        "build_image",
        "rebuild_image",
        "setup_firewall",
        "install_systemd",
        "firewall_configured",
        "systemd_installed",
        "open_browser",
        "rotate_secrets",
        "backup",
    }
)

_FORBIDDEN_SECRET_MARKERS = (
    "SECRET",
    "PASSWORD",
    "PASSWD",
    "API_KEY",
    "APIKEY",
    "TOKEN",
    "CREDENTIAL",
    "PRIVATE_KEY",
    "DSN",
    "CLIENT_ID",
)


class SetupError(RuntimeError):
    exit_code: int = EXIT_ERROR


class AgentAnswersError(SetupError):
    """Raised when an answers file is invalid or contains secret fields/values."""

    exit_code = EXIT_INVALID_ANSWERS


@dataclass(frozen=True)
class MissingField:
    field: str
    question: str
    options: tuple[str, ...] = ()
    default: str = ""

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"field": self.field, "question": self.question}
        if self.options:
            out["options"] = list(self.options)
        if self.default:
            out["default"] = self.default
        return out


class AgentNeedsInputError(SetupError):
    exit_code = EXIT_NEEDS_INPUT

    def __init__(
        self,
        message: str,
        missing_fields: list[MissingField],
        *,
        context: Mapping[str, object] | None = None,
    ) -> None:
        super().__init__(message)
        self.missing_fields = missing_fields
        self.context = dict(context) if context else {}


class AgentNeedsActionError(SetupError):
    exit_code = EXIT_NEEDS_INPUT

    def __init__(
        self,
        message: str,
        *,
        action: str,
        instructions: tuple[str, ...] = (),
        links: tuple[Mapping[str, str], ...] = (),
        details: Mapping[str, object] | None = None,
        resume_command: str = "",
        resume_answers_hint: Mapping[str, object] | None = None,
    ) -> None:
        super().__init__(message)
        self.action = action
        self.instructions = instructions
        self.links = links
        self.details = dict(details) if details else {}
        self.resume_command = resume_command
        self.resume_answers_hint = dict(resume_answers_hint) if resume_answers_hint else {}


def _parse_bool(value: Any, *, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        low = value.strip().lower()
        if low in {"true", "1", "yes", "y", "on"}:
            return True
        if low in {"false", "0", "no", "n", "off"}:
            return False
    return bool(value)


def _parse_emails(raw: Any, field_name: str) -> list[str]:
    if raw is None or raw == "":
        return []
    if isinstance(raw, str):
        items = [part.strip().lower() for part in raw.split(",") if part.strip()]
    elif isinstance(raw, list):
        items = [str(part).strip().lower() for part in raw if str(part).strip()]
    else:
        raise AgentAnswersError(f"Field '{field_name}' must be a list of emails or comma-separated string.")
    for email in items:
        if not _EMAIL_RE.match(email):
            raise AgentAnswersError(f"Invalid email address in '{field_name}': {email!r}")
    return list(dict.fromkeys(items))


def _scan_value_for_secrets(key: str, value: Any) -> None:
    if isinstance(value, str):
        if _GEMINI_KEY_VALUE_RE.search(value) or SENTRY_DSN_RE.match(value.strip()):
            raise AgentAnswersError(
                f"Refusing answers file: field '{key}' appears to contain a raw credential or DSN. "
                "Remove it from answers.json and enter secrets only in the localhost browser vault."
            )
    elif isinstance(value, list):
        for item in value:
            _scan_value_for_secrets(key, item)
    elif isinstance(value, dict):
        for sub_k, sub_v in value.items():
            upper = str(sub_k).upper()
            if any(marker in upper for marker in _FORBIDDEN_SECRET_MARKERS):
                raise AgentAnswersError(
                    f"Refusing answers file containing secret or credential key '{key}.{sub_k}'. "
                    "Enter secrets only in the localhost browser vault."
                )
            _scan_value_for_secrets(f"{key}.{sub_k}", sub_v)


def load_agent_answers(answers_path: Path | None) -> dict[str, Any]:
    """Load and validate a strictly non-secret agent answers JSON file."""
    if answers_path is None:
        return {}
    if not answers_path.is_file():
        raise AgentAnswersError(f"Answers file not found: {answers_path}")
    try:
        loaded = json.loads(answers_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise AgentAnswersError(f"Answers file is not valid JSON: {exc}") from exc
    if not isinstance(loaded, dict):
        raise AgentAnswersError("Answers file must contain a top-level JSON object.")

    forbidden_keys: list[str] = []
    unknown_keys: list[str] = []
    for raw_key, value in loaded.items():
        key = str(raw_key).strip()
        upper = key.upper()
        if any(marker in upper for marker in _FORBIDDEN_SECRET_MARKERS):
            forbidden_keys.append(key)
            continue
        if key not in _ALLOWED_NON_SECRET_KEYS:
            unknown_keys.append(key)
            continue
        _scan_value_for_secrets(key, value)

    if forbidden_keys:
        raise AgentAnswersError(
            "Refusing answers file containing secret or credential keys: "
            f"{', '.join(sorted(forbidden_keys))}. "
            "Secrets must be entered only in the one-shot localhost browser vault."
        )
    if unknown_keys:
        raise AgentAnswersError(
            f"Unknown field(s) in answers file: {', '.join(sorted(unknown_keys))}. "
            "Check docs/INSTALL_WITH_AI.md for supported non-secret fields."
        )
    return loaded


def emit_agent_result(payload: Mapping[str, object], *, json_output: bool) -> None:
    if json_output:
        sys.stdout.write(json.dumps(payload, indent=2) + "\n")
        sys.stdout.flush()
        return
    status = str(payload.get("status", "ok"))
    message = str(payload.get("message", ""))
    if message:
        print(f"[{status.upper()}] {message}")
    if payload.get("missing_fields"):
        print("Missing choices:")
        for item in payload["missing_fields"]:  # type: ignore[index]
            print(f"  - {item['field']}: {item['question']}")
    if payload.get("instructions"):
        print("Next steps:")
        for idx, step in enumerate(payload["instructions"], start=1):  # type: ignore[arg-type]
            print(f"  {idx}. {step}")
    elif payload.get("next_steps"):
        print("Next steps:")
        for idx, step in enumerate(payload["next_steps"], start=1):  # type: ignore[arg-type]
            print(f"  {idx}. {step}")


def _build_vault_ready_callback(*, json_output: bool) -> Callable[[str], None]:
    def _on_ready(url: str) -> None:
        msg = f"\n[Personal Toolbox Vault] Open this one-shot localhost URL in your browser:\n  {url}\n"
        stream = sys.stderr if json_output else sys.stdout
        stream.write(msg)
        stream.flush()

    return _on_ready


def _atomic_write_json(path: Path, doc: Mapping[str, Any], mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(path.parent, 0o700)
    data = (json.dumps(doc, indent=2, sort_keys=True) + "\n").encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        os.write(fd, data)
        os.fchmod(fd, mode)
    finally:
        os.close(fd)
    os.replace(tmp_name, path)


def build_agent_image(root: Path, catalog: Catalog | None = None) -> None:
    """Build the shared sandboxed agent image matching host UID/GID and apply aliases."""
    cat = catalog or load_catalog(root)
    _, _, uid, gid = resolve_host_user_group()
    dockerfile = root / cat.sandbox.dockerfile
    cmd = [
        "docker",
        "build",
        "--build-arg",
        f"HOST_UID={uid}",
        "--build-arg",
        f"HOST_GID={gid}",
        "-f",
        str(dockerfile),
        "-t",
        cat.sandbox.image,
    ]
    for alias in cat.sandbox.image_aliases:
        cmd.extend(["-t", alias])
    cmd.append(str(root))
    proc = subprocess.run(cmd, check=False)
    if proc.returncode != 0:
        raise SetupError(f"Docker build failed with exit code {proc.returncode}.")


def _docker_image_needs_build(image_name: str) -> bool:
    _, _, uid, gid = resolve_host_user_group()
    proc = subprocess.run(
        ["docker", "image", "inspect", image_name, "--format", "{{.Config.User}}"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return True
    actual = (proc.stdout or "").strip()
    return bool(actual and actual != f"{uid}:{gid}")


def _docker_network_exists(network_name: str) -> bool:
    return (
        subprocess.run(
            ["docker", "network", "inspect", network_name],
            capture_output=True,
            check=False,
        ).returncode
        == 0
    )


def _ensure_app_venv(app_dir: Path) -> None:
    venv_py = app_dir / ".venv" / "bin" / "python"
    has_uv = shutil.which("uv") is not None
    if not venv_py.is_file():
        if has_uv:
            proc = subprocess.run(["uv", "venv", str(app_dir / ".venv")], capture_output=True, text=True, check=False)
        else:
            proc = subprocess.run([sys.executable, "-m", "venv", str(app_dir / ".venv")], capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise SetupError(f"Failed creating .venv for {app_dir.name}: {proc.stderr.strip()}")
    # Install editable package if fastapi isn't importable yet
    chk = subprocess.run([str(venv_py), "-c", "import fastapi"], capture_output=True, check=False)
    if chk.returncode != 0:
        cmd = (
            ["uv", "pip", "install", "--quiet", "--python", str(venv_py), "-e", ".[dev]"]
            if has_uv
            else [str(venv_py), "-m", "pip", "install", "--quiet", "-e", ".[dev]"]
        )
        proc = subprocess.run(cmd, cwd=app_dir, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise SetupError(f"Failed installing dependencies for {app_dir.name}: {proc.stderr.strip()[:300]}")


def _collect_shared_vault_credentials(
    *,
    env_paths: Sequence[tuple[str, Path]],
    authorized_origins: Sequence[tuple[str, str]],
    need_gemini_key: bool,
    need_google_client_id: bool,
    need_tiingo_key: bool,
    need_youtube_key: bool = False,
    need_sentry_backend: bool = False,
    need_sentry_frontend: bool = False,
    open_browser: bool,
    json_output: bool,
    vault_runner: Callable[..., VaultSubmitResult] = run_secret_vault,
    key_prober: Callable[[str], tuple[bool, str]] = probe_gemini_api_key,
) -> tuple[str, ...]:
    sections = build_suite_vault_sections(
        authorized_origins=authorized_origins,
        need_gemini_key=need_gemini_key,
        need_google_client_id=need_google_client_id,
        need_tiingo_key=need_tiingo_key,
        need_youtube_key=need_youtube_key,
        need_sentry_backend=need_sentry_backend,
        need_sentry_frontend=need_sentry_frontend,
    )
    if not sections:
        return ()

    def _on_submit(values: Mapping[str, str]) -> VaultSubmitResult:
        shared_updates: dict[str, str] = {}
        portfolio_only: dict[str, str] = {}
        language_only: dict[str, str] = {}
        summary: list[str] = []
        field_errors: dict[str, str] = {}

        if need_gemini_key:
            raw_key = values.get("gemini_api_key", "").strip()
            if not raw_key:
                field_errors["gemini_api_key"] = "Gemini API key is required."
            else:
                ok_key, msg = key_prober(raw_key)
                if not ok_key:
                    field_errors["gemini_api_key"] = msg
                else:
                    shared_updates["GEMINI_API_KEY"] = raw_key
                    summary.append(msg)

        if need_google_client_id:
            raw_cid = values.get("google_oauth_client_id", "").strip()
            if not raw_cid:
                field_errors["google_oauth_client_id"] = "Google OAuth Web Client ID is required."
            else:
                try:
                    shared_updates["GOOGLE_OAUTH_CLIENT_ID"] = extract_google_client_id(raw_cid)
                    summary.append(f"Google OAuth Web Client ID saved across {len(env_paths)} app(s).")
                except ValueError as exc:
                    field_errors["google_oauth_client_id"] = str(exc)

        if need_tiingo_key:
            tkey = values.get("tiingo_api_key", "").strip()
            if tkey:
                portfolio_only["TIINGO_API_KEY"] = tkey
                summary.append("Tiingo API token saved to Portfolio Planner.")

        if need_youtube_key:
            ykey = values.get("youtube_api_key", "").strip()
            if ykey:
                language_only["YOUTUBE_API_KEY"] = ykey
                summary.append("YouTube Data API v3 key saved to Language Lab.")

        if need_sentry_backend:
            dsn = values.get("sentry_backend_dsn", "").strip()
            if dsn and not SENTRY_DSN_RE.match(dsn):
                field_errors["sentry_backend_dsn"] = "Expected a valid https://...@.../project_id Sentry DSN."
            elif dsn:
                shared_updates["SENTRY_BACKEND_DSN"] = dsn
                summary.append("Sentry backend DSN saved.")

        if need_sentry_frontend:
            dsn = values.get("sentry_frontend_dsn", "").strip()
            if dsn and not SENTRY_DSN_RE.match(dsn):
                field_errors["sentry_frontend_dsn"] = "Expected a valid https://...@.../project_id Sentry DSN."
            elif dsn:
                shared_updates["SENTRY_FRONTEND_DSN"] = dsn
                summary.append("Sentry frontend DSN saved.")

        if field_errors:
            return VaultSubmitResult(
                ok=False,
                error="Please fix the highlighted fields below.",
                field_errors=field_errors,
            )

        gen_count = 0
        for app_key, path in env_paths:
            per_app = dict(shared_updates)
            if app_key == "portfolio" and portfolio_only:
                per_app.update(portfolio_only)
            if app_key == "language" and language_only:
                per_app.update(language_only)
            generated, _ = upsert_env_file(path, per_app, ensure_app_secret=True)
            if generated:
                gen_count += 1
        if gen_count:
            summary.append(f"Generated distinct 64-hex APP_SECRET_KEY for {gen_count} app(s) (chmod 600).")
        return VaultSubmitResult(ok=True, summary=tuple(summary))

    result = vault_runner(
        title="Personal Toolbox Credentials",
        subtitle=(
            f"Enter credentials once to configure {len(env_paths)} selected app(s) "
            "(written directly to chmod 600 .env files)."
        ),
        sections=sections,
        on_submit=_on_submit,
        open_browser=open_browser,
        on_ready=_build_vault_ready_callback(json_output=json_output),
    )
    return result.summary


def _resolve_selected_apps(raw_apps: Any, catalog: Catalog) -> list[str]:
    if raw_apps is None:
        return []
    if isinstance(raw_apps, str):
        if raw_apps.strip().lower() == "all":
            return list(catalog.apps.keys())
        keys = [k.strip().lower() for k in raw_apps.split(",") if k.strip()]
    elif isinstance(raw_apps, list):
        keys = [str(k).strip().lower() for k in raw_apps if str(k).strip()]
    else:
        raise AgentAnswersError("Field 'apps' must be a list of app keys or 'all'.")
    deduped = list(dict.fromkeys(keys))
    for k in deduped:
        if k not in catalog.apps:
            raise AgentAnswersError(
                f"Unknown app key '{k}' in 'apps'. Valid keys: {', '.join(catalog.apps)}"
            )
    return deduped


def run_agent_install(
    root_dir: Path,
    *,
    answers_path: Path | None,
    json_output: bool = False,
    vault_runner: Callable[..., VaultSubmitResult] = run_secret_vault,
    key_prober: Callable[[str], tuple[bool, str]] = probe_gemini_api_key,
    docker_runner: Callable[..., None] = build_agent_image,
    check_docker: bool = True,
    bootstrap_venvs: bool = True,
) -> tuple[int, dict[str, Any]]:
    """Execute one resumable, non-interactive multi-app install pass."""
    root = root_dir.resolve()
    cat = load_catalog(root)
    resume_cmd = (
        f"./setup.sh --agent --answers {answers_path} --json"
        if answers_path is not None
        else "./setup.sh --agent --json"
    )

    try:
        answers = load_agent_answers(answers_path)

        # 1. Validate required non-secret choices
        missing: list[MissingField] = []
        selected_apps = _resolve_selected_apps(answers.get("apps"), cat)
        if not selected_apps:
            existing = discover_configured_apps(root, cat)
            if existing:
                selected_apps = existing
            else:
                missing.append(
                    MissingField(
                        field="apps",
                        question="Which Personal Toolbox apps would you like to install?",
                        options=tuple(cat.apps.keys()),
                        default="all",
                    )
                )

        hosting_mode = str(answers.get("hosting_mode") or "").strip().lower()
        if not hosting_mode:
            missing.append(
                MissingField(
                    field="hosting_mode",
                    question="Run locally on 127.0.0.1 or behind your own HTTPS domain (e.g. Cloudflare Tunnel)?",
                    options=("local", "domain"),
                    default="local",
                )
            )
        elif hosting_mode not in {"local", "domain"}:
            raise AgentAnswersError("hosting_mode must be 'local' or 'domain'.")

        base_domain = str(answers.get("base_domain") or "").strip().lower().strip(".")
        if hosting_mode == "domain":
            if not base_domain:
                missing.append(
                    MissingField(
                        field="base_domain",
                        question="What base domain will host your Toolbox apps (e.g. example.com -> study.example.com, spending.example.com)?",
                    )
                )
            elif not _DOMAIN_RE.match(base_domain):
                raise AgentAnswersError(f"Invalid base_domain: {base_domain!r}")

        admin_emails = _parse_emails(answers.get("admin_emails"), "admin_emails")
        if not admin_emails:
            missing.append(
                MissingField(
                    field="admin_emails",
                    question="Which Google email address(es) should have admin access?",
                )
            )

        if missing:
            raise AgentNeedsInputError(
                "One or more non-secret installation choices are needed before continuing.",
                missing,
                context={"resume_command": resume_cmd},
            )

        member_emails = _parse_emails(answers.get("member_emails"), "member_emails")
        wake_mode = str(answers.get("wake_mode") or "none").strip().lower()
        if wake_mode not in {"none", "gce"}:
            raise AgentAnswersError("wake_mode must be 'none' or 'gce'.")

        wake_origin = str(answers.get("wake_origin") or "").strip().rstrip("/")
        if not wake_origin and hosting_mode == "domain" and base_domain:
            wake_origin = f"https://wake.{base_domain}"
        if wake_origin and not _ORIGIN_RE.match(wake_origin):
            raise AgentAnswersError(f"Invalid wake_origin URL: {wake_origin!r}")

        raw_auth_mode = str(answers.get("admin_auth_mode") or "api_key").strip().lower()
        if raw_auth_mode not in {"api_key", "antigravity"}:
            raise AgentAnswersError("admin_auth_mode must be 'api_key' or 'antigravity'.")

        local_dev_bypass = hosting_mode == "local" and _parse_bool(answers.get("local_dev_bypass"), default=False)
        enable_bridge = _parse_bool(answers.get("enable_portfolio_spending_bridge"), default=True)
        tiingo_enabled = _parse_bool(answers.get("tiingo_enabled"), default=False)
        youtube_enabled = _parse_bool(answers.get("youtube_enabled"), default=False)
        sentry_enabled = _parse_bool(answers.get("sentry_enabled"), default=False)
        open_browser = _parse_bool(answers.get("open_browser"), default=True)
        rotate_secrets = _parse_bool(answers.get("rotate_secrets"), default=False)
        build_image = _parse_bool(answers.get("build_image"), default=True)
        rebuild_image = _parse_bool(answers.get("rebuild_image"), default=False)
        is_linux = platform.system() == "Linux"
        setup_firewall = _parse_bool(answers.get("setup_firewall"), default=True)
        install_systemd = _parse_bool(
            answers.get("install_systemd"),
            default=(is_linux and hosting_mode == "domain"),
        )

        # Resolve per-app allowlists
        raw_access = answers.get("app_access") or {}
        if not isinstance(raw_access, dict):
            raise AgentAnswersError("Field 'app_access' must be a JSON object keyed by app key.")
        per_app_access: dict[str, dict[str, list[str]]] = {}
        for key in selected_apps:
            ov = raw_access.get(key) or {}
            if not isinstance(ov, dict):
                raise AgentAnswersError(f"app_access.{key} must be an object with admins/members.")
            app_admins = _parse_emails(ov.get("admins"), f"app_access.{key}.admins") if "admins" in ov else list(admin_emails)
            app_members = _parse_emails(ov.get("members"), f"app_access.{key}.members") if "members" in ov else list(member_emails)
            per_app_access[key] = {"admins": app_admins or list(admin_emails), "members": app_members}

        # Allowlist directory
        if answers.get("allowlist_dir"):
            allowlist_dir = Path(str(answers["allowlist_dir"])).expanduser().resolve()
        elif wake_mode == "gce":
            allowlist_dir = Path("/var/lib/wake-hub/allowlists")
        else:
            allowlist_dir = (Path.home() / ".config" / "toolbox" / "allowlists").resolve()

        # 2. Check Docker prerequisite before changing host state
        if check_docker:
            if shutil.which("docker") is None:
                raise AgentNeedsActionError(
                    "Docker is required to run sandboxed AI turns.",
                    action="install_docker",
                    instructions=(
                        "Install Docker Engine (Linux) or Docker Desktop (macOS/Windows WSL2).",
                        "Verify `docker info` succeeds for your user, then rerun setup.",
                    ),
                    links=({"label": "Docker Install Guide", "url": "https://docs.docker.com/engine/install/"},),
                    resume_command=resume_cmd,
                )
            dproc = subprocess.run(["docker", "info"], capture_output=True, text=True, check=False)
            if dproc.returncode != 0:
                raise AgentNeedsActionError(
                    "Docker is installed, but the Docker daemon is not reachable.",
                    action="start_docker",
                    instructions=(
                        "Start Docker (`sudo systemctl enable --now docker` on Linux, or open Docker Desktop).",
                        "Ensure your user is in the docker group (`sudo usermod -aG docker $USER`) and start a fresh shell.",
                    ),
                    resume_command=resume_cmd,
                )

        # 3. Bootstrap app virtualenvs & write non-secret .env updates
        env_paths: list[tuple[str, Path]] = []
        authorized_origins: list[tuple[str, str]] = []
        existing_envs: dict[str, dict[str, str]] = {}

        for key in selected_apps:
            spec = cat.get(key)
            app_dir = spec.app_dir(root)
            if not app_dir.is_dir():
                raise SetupError(f"App directory missing in monorepo: {app_dir}")
            if bootstrap_venvs:
                _ensure_app_venv(app_dir)

            env_path = spec.env_path(root)
            env_paths.append((key, env_path))
            existing_env = parse_env_file(env_path)

            origin = spec.domain_origin(base_domain) if hosting_mode == "domain" else spec.local_origin()
            authorized_origins.append((spec.name, origin))

            al_file = allowlist_dir / f"{key}.json"
            if wake_mode == "none":
                _atomic_write_json(
                    al_file,
                    {
                        "admins": per_app_access[key]["admins"],
                        "members": per_app_access[key]["members"],
                        "updated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    },
                    mode=0o600,
                )

            updates: dict[str, str] = {
                spec.origin_env: origin,
                spec.port_env: str(spec.main_port),
                "WAKE_ORIGIN": wake_origin,
                "ALLOWLIST_FILE": str(al_file),
                "ADMIN_EMAILS": ",".join(per_app_access[key]["admins"]),
                "MEMBER_EMAILS": ",".join(per_app_access[key]["members"]),
                "ADMIN_AUTH_MODE": raw_auth_mode,
                spec.agent_image_env: cat.sandbox.image,
                spec.sandbox_network_env: cat.sandbox.network,
                spec.activity_env: f"/run/{spec.runtime_dir}/last-active",
                "MEMBER_MONTHLY_TOKEN_LIMIT": str(
                    answers.get(
                        "member_monthly_token_limit",
                        existing_env.get("MEMBER_MONTHLY_TOKEN_LIMIT", "0"),
                    )
                ).strip(),
                "SENTRY_ENVIRONMENT": str(
                    answers.get(
                        "sentry_environment",
                        existing_env.get("SENTRY_ENVIRONMENT", "production" if hosting_mode == "domain" else "development"),
                    )
                ).strip(),
            }
            if answers.get("admin_gemini_dir"):
                updates["ADMIN_GEMINI_DIR"] = str(answers["admin_gemini_dir"]).strip()

            extra_origins = (
                spec.extra_domain_origins(base_domain)
                if hosting_mode == "domain"
                else spec.extra_local_origins()
            )
            for extra_key, extra_env in spec.extra_origin_envs.items():
                if extra_key in extra_origins:
                    updates[extra_env] = extra_origins[extra_key]

            if local_dev_bypass:
                updates[spec.dev_bypass_env] = per_app_access[key]["admins"][0]
            elif "local_dev_bypass" in answers and not local_dev_bypass:
                updates[spec.dev_bypass_env] = ""

            upsert_env_file(env_path, updates, ensure_app_secret=True)
            existing_envs[key] = parse_env_file(env_path)

        if wake_mode == "gce" and wake_origin:
            authorized_origins.append(("Wake Portal", wake_origin))

        # Auto-wire cross-app localhost bridges (e.g. portfolio -> spending, portfolio/giving/spending -> tax)
        bridges_wired: list[str] = []
        if enable_bridge:
            for key in selected_apps:
                spec = cat.get(key)
                for bridge in spec.all_consumed_bridges():
                    if bridge.from_app not in selected_apps:
                        continue
                    prov_key = bridge.from_app
                    prov_spec = cat.get(prov_key)
                    if not prov_spec.provides_bridge:
                        continue
                    prov_env = existing_envs[prov_key]
                    cons_env = existing_envs[key]
                    tok = (
                        prov_env.get(prov_spec.provides_bridge.token_env, "").strip()
                        or cons_env.get(bridge.token_env, "").strip()
                        or secrets.token_hex(32)
                    )
                    bridge_url = prov_spec.provides_bridge.url_template.format(port=prov_spec.main_port)
                    upsert_env_file(
                        prov_spec.env_path(root),
                        {prov_spec.provides_bridge.token_env: tok},
                        ensure_app_secret=True,
                    )
                    prov_env[prov_spec.provides_bridge.token_env] = tok
                    upsert_env_file(
                        spec.env_path(root),
                        {
                            bridge.url_env: bridge_url,
                            bridge.token_env: tok,
                        },
                        ensure_app_secret=True,
                    )
                    cons_env[bridge.token_env] = tok
                    bridges_wired.append(f"{prov_key}->{key}")

        # 4. Launch ONE shared localhost browser vault for any missing credentials
        refreshed_envs = {k: parse_env_file(p) for k, p in env_paths}
        any_members = any(bool(per_app_access[k]["members"]) for k in selected_apps)
        need_gemini = (raw_auth_mode == "api_key" or any_members) and (
            rotate_secrets or any(not is_configured_value(e.get("GEMINI_API_KEY")) for e in refreshed_envs.values())
        )
        need_oauth = (not local_dev_bypass) and (
            rotate_secrets or any(not is_configured_value(e.get("GOOGLE_OAUTH_CLIENT_ID")) for e in refreshed_envs.values())
        )
        need_tiingo = (
            tiingo_enabled
            and "portfolio" in refreshed_envs
            and (rotate_secrets or not is_configured_value(refreshed_envs["portfolio"].get("TIINGO_API_KEY")))
        )
        need_youtube = (
            youtube_enabled
            and "language" in refreshed_envs
            and (rotate_secrets or not is_configured_value(refreshed_envs["language"].get("YOUTUBE_API_KEY")))
        )
        need_sentry_be = sentry_enabled and (
            rotate_secrets or any(not is_configured_value(e.get("SENTRY_BACKEND_DSN")) for e in refreshed_envs.values())
        )
        need_sentry_fe = sentry_enabled and (
            rotate_secrets or any(not is_configured_value(e.get("SENTRY_FRONTEND_DSN")) for e in refreshed_envs.values())
        )

        vault_summary = _collect_shared_vault_credentials(
            env_paths=env_paths,
            authorized_origins=authorized_origins,
            need_gemini_key=need_gemini,
            need_google_client_id=need_oauth,
            need_tiingo_key=need_tiingo,
            need_youtube_key=need_youtube,
            need_sentry_backend=need_sentry_be,
            need_sentry_frontend=need_sentry_fe,
            open_browser=open_browser,
            json_output=json_output,
            vault_runner=vault_runner,
            key_prober=key_prober,
        )

        # 5. Build shared sandbox image once
        image_built = False
        if check_docker and build_image and (rebuild_image or _docker_image_needs_build(cat.sandbox.image)):
            docker_runner(root, cat)
            image_built = True

        # 6. Persist optional backup config
        backup_cfg = answers.get("backup") if isinstance(answers.get("backup"), dict) else None
        if backup_cfg and backup_cfg.get("enabled"):
            save_backup_config(root, dict(backup_cfg))

        # 7. Render ops/generated/
        generated_ops = render_ops_files(
            root,
            cat,
            selected_apps=selected_apps,
            hosting_mode=hosting_mode,
            base_domain=base_domain,
            wake_mode=wake_mode,
            wake_origin=wake_origin,
            app_access=per_app_access,
            backup_cfg=backup_cfg,
        )

        # 8. Ensure sandbox network / firewall
        if (
            check_docker
            and setup_firewall
            and not _parse_bool(answers.get("firewall_configured"), default=False)
            and not _docker_network_exists(cat.sandbox.network)
        ):
            if is_linux:
                fw_proc = subprocess.run(
                    ["sudo", "-n", str(root / cat.sandbox.firewall_script)],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if fw_proc.returncode != 0:
                    raise AgentNeedsActionError(
                        "Shared Docker sandbox network and metadata firewall require one sudo command.",
                        action="configure_sandbox_firewall",
                        instructions=(
                            f"Run: sudo {root}/{cat.sandbox.firewall_script}",
                            "Once it reports the sandbox network is active, rerun setup.",
                        ),
                        resume_command=resume_cmd,
                        resume_answers_hint={"firewall_configured": True},
                    )
            else:
                net_proc = subprocess.run(
                    [
                        "docker",
                        "network",
                        "create",
                        "--driver",
                        "bridge",
                        "--opt",
                        "com.docker.network.bridge.enable_icc=false",
                        cat.sandbox.network,
                    ],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if net_proc.returncode != 0:
                    raise SetupError(f"Could not create Docker network '{cat.sandbox.network}': {net_proc.stderr.strip()}")

        # 9. Optional systemd installation prompt on Linux
        if is_linux and install_systemd and not _parse_bool(answers.get("systemd_installed"), default=False):
            svc_names = [f"{cat.get(k).service_name}.service" for k in selected_apps]
            inactive = [
                s
                for s in svc_names
                if subprocess.run(["systemctl", "is-active", s], capture_output=True, check=False).returncode != 0
            ]
            if inactive:
                copy_parts = [f"sudo cp {root}/ops/generated/study-sandbox-firewall.service /etc/systemd/system/"]
                for s in svc_names:
                    copy_parts.append(f"sudo cp {root}/ops/generated/{s} /etc/systemd/system/")
                enable_units = ["study-sandbox-firewall.service", *svc_names]
                if backup_cfg and backup_cfg.get("enabled"):
                    copy_parts.append(f"sudo cp {root}/ops/generated/suite-backup.service /etc/systemd/system/")
                    copy_parts.append(f"sudo cp {root}/ops/generated/suite-backup.timer /etc/systemd/system/")
                    enable_units.append("suite-backup.timer")
                install_cmd = (
                    " && ".join(copy_parts)
                    + " && sudo systemctl daemon-reload && sudo systemctl enable --now "
                    + " ".join(enable_units)
                )
                raise AgentNeedsActionError(
                    "Generated host-specific systemd units in ops/generated/; install and start them with sudo.",
                    action="install_systemd_services",
                    instructions=(
                        f"Run: {install_cmd}",
                        "Then rerun setup to verify health across all enabled apps.",
                    ),
                    details={"generated_files": generated_ops, "inactive_services": inactive},
                    resume_command=resume_cmd,
                    resume_answers_hint={"systemd_installed": True},
                )

        doctor_report = run_doctor(root, apps=selected_apps, check_runtime=True, catalog=cat)
        next_steps: list[str] = []
        if hosting_mode == "domain":
            next_steps.append(
                f"Configure Cloudflare Tunnel using {root}/ops/generated/cloudflared-config.yml."
            )
        if "spending" in selected_apps or "portfolio" in selected_apps:
            next_steps.append(
                "Optional: customize banks/credit cards or brokerages via `./setup.sh customize inspect-csv <file> --json` (see docs/CUSTOMIZATION.md)."
            )

        return EXIT_OK, {
            "status": "ok" if doctor_report["ok"] else "warning",
            "message": f"Configured {len(selected_apps)} Personal Toolbox app(s): {', '.join(selected_apps)}.",
            "apps": selected_apps,
            "bridges_wired": bridges_wired,
            "image_built": image_built,
            "vault_summary": list(vault_summary),
            "generated_ops": generated_ops,
            "doctor": doctor_report,
            "next_steps": next_steps,
        }

    except AgentNeedsInputError as exc:
        return exc.exit_code, {
            "status": "needs_input",
            "message": str(exc),
            "missing_fields": [f.to_dict() for f in exc.missing_fields],
            **exc.context,
        }
    except AgentNeedsActionError as exc:
        return exc.exit_code, {
            "status": "needs_action",
            "action": exc.action,
            "message": str(exc),
            "instructions": list(exc.instructions),
            "links": [dict(link) for link in exc.links],
            "details": exc.details,
            "resume_command": exc.resume_command,
            "resume_answers_hint": exc.resume_answers_hint,
        }
    except (SetupError, VaultError) as exc:
        code = getattr(exc, "exit_code", EXIT_ERROR)
        return code, {"status": "error", "message": str(exc)}


def run_agent_secrets(
    root_dir: Path,
    *,
    apps: Sequence[str] | None = None,
    open_browser: bool = True,
    json_output: bool = False,
    include_tiingo: bool = False,
    include_youtube: bool = False,
    include_sentry: bool = False,
    vault_runner: Callable[..., VaultSubmitResult] = run_secret_vault,
    key_prober: Callable[[str], tuple[bool, str]] = probe_gemini_api_key,
) -> tuple[int, dict[str, Any]]:
    """Open the shared localhost browser vault to set or rotate credentials across apps."""
    root = root_dir.resolve()
    cat = load_catalog(root)
    keys = list(apps) if apps else discover_configured_apps(root, cat)
    if not keys:
        return EXIT_ERROR, {"status": "error", "message": "No configured apps found. Run install first."}

    env_paths: list[tuple[str, Path]] = []
    origins: list[tuple[str, str]] = []
    for k in keys:
        spec = cat.get(k)
        ep = spec.env_path(root)
        env_paths.append((k, ep))
        em = parse_env_file(ep)
        origins.append((spec.name, em.get(spec.origin_env, spec.local_origin())))

    try:
        summary = _collect_shared_vault_credentials(
            env_paths=env_paths,
            authorized_origins=origins,
            need_gemini_key=True,
            need_google_client_id=True,
            need_tiingo_key=include_tiingo and "portfolio" in keys,
            need_youtube_key=include_youtube and "language" in keys,
            need_sentry_backend=include_sentry,
            need_sentry_frontend=include_sentry,
            open_browser=open_browser,
            json_output=json_output,
            vault_runner=vault_runner,
            key_prober=key_prober,
        )
        return EXIT_OK, {
            "status": "ok",
            "message": f"Updated credentials across {len(keys)} app(s).",
            "apps": keys,
            "summary": list(summary),
        }
    except VaultError as exc:
        return EXIT_ERROR, {"status": "error", "message": str(exc)}


def run_agent_users(
    root_dir: Path,
    *,
    action: str,
    emails: Sequence[str] = (),
    apps: Sequence[str] | None = None,
    role: str = "member",
) -> tuple[int, dict[str, Any]]:
    """List, add, or remove allowlisted users across selected configured apps."""
    root = root_dir.resolve()
    cat = load_catalog(root)
    keys = list(apps) if apps else discover_configured_apps(root, cat)
    if not keys:
        return EXIT_ERROR, {"status": "error", "message": "No configured apps found."}

    action_norm = action.strip().lower()
    if action_norm not in {"list", "add", "remove"}:
        return EXIT_INVALID_ANSWERS, {"status": "error", "message": f"Unknown users action: {action!r}"}
    if role not in {"admin", "member"}:
        return EXIT_INVALID_ANSWERS, {"status": "error", "message": "Role must be 'admin' or 'member'."}

    try:
        parsed_emails = _parse_emails(list(emails), "emails") if emails else []
    except AgentAnswersError as exc:
        return EXIT_INVALID_ANSWERS, {"status": "error", "message": str(exc)}

    if action_norm in {"add", "remove"} and not parsed_emails:
        return EXIT_INVALID_ANSWERS, {"status": "error", "message": "Specify at least one email address."}

    result_apps: dict[str, Any] = {}
    for key in keys:
        spec = cat.get(key)
        env_path = spec.env_path(root)
        env_map = parse_env_file(env_path)
        al_raw = env_map.get("ALLOWLIST_FILE", "").strip()
        al_path = Path(al_raw).expanduser() if al_raw else None

        # Detect externally managed /var/lib/wake-hub allowlist
        if al_path and str(al_path).startswith("/var/lib/wake-hub/"):
            if action_norm == "list":
                data = json.loads(al_path.read_text(encoding="utf-8")) if al_path.is_file() else {}
                result_apps[key] = {
                    "source": str(al_path),
                    "managed_by": "wake_portal",
                    "admins": data.get("admins", []),
                    "members": data.get("members", []),
                }
                continue
            return EXIT_ERROR, {
                "status": "error",
                "message": (
                    f"{key} uses Wake Portal synced allowlist ({al_path}). "
                    "Manage users at your Wake Portal /admin page so changes sync cleanly."
                ),
            }

        if al_path and al_path.is_file():
            doc = json.loads(al_path.read_text(encoding="utf-8"))
            admins = [str(e).strip().lower() for e in doc.get("admins", []) if str(e).strip()]
            members = [str(e).strip().lower() for e in doc.get("members", []) if str(e).strip()]
        else:
            admins = [e.strip().lower() for e in env_map.get("ADMIN_EMAILS", "").split(",") if e.strip()]
            members = [e.strip().lower() for e in env_map.get("MEMBER_EMAILS", "").split(",") if e.strip()]

        if action_norm == "add":
            for email in parsed_emails:
                if role == "admin":
                    if email not in admins:
                        admins.append(email)
                    members = [m for m in members if m != email]
                else:
                    if email not in admins and email not in members:
                        members.append(email)
        elif action_norm == "remove":
            admins = [a for a in admins if a not in parsed_emails]
            members = [m for m in members if m not in parsed_emails]
            if not admins:
                return EXIT_ERROR, {
                    "status": "error",
                    "message": f"Refusing to remove the last admin from {key}.",
                }

        if action_norm in {"add", "remove"}:
            if al_path:
                _atomic_write_json(
                    al_path,
                    {
                        "admins": sorted(set(admins)),
                        "members": sorted(set(members)),
                        "updated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    },
                    mode=0o600,
                )
            upsert_env_file(
                env_path,
                {"ADMIN_EMAILS": ",".join(sorted(set(admins))), "MEMBER_EMAILS": ",".join(sorted(set(members)))},
                ensure_app_secret=True,
            )

        result_apps[key] = {
            "admins": sorted(set(admins)),
            "members": sorted(set(members)),
            "allowlist_file": str(al_path) if al_path else "",
        }

    return EXIT_OK, {"status": "ok", "action": action_norm, "apps": result_apps}
