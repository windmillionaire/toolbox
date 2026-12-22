"""Non-interactive agent-assisted installation driver (``./setup.sh --agent``).

Accepts strictly non-secret choices from an answers JSON file, rejects any
secret-like keys or credential values (exit code 2), returns structured
``needs_input`` / ``needs_action`` JSON when a choice or external step is needed
(exit code 3), opens the one-shot localhost browser vault for credentials, builds
the sandboxed agent container for the host UID/GID, prepares ops templates, and
verifies everything with read-only ``doctor``.
"""

from __future__ import annotations

import grp
import json
import os
import platform
import pwd
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from installer.doctor import run_doctor
from installer.envfile import is_configured_value, parse_env_file, upsert_env_file
from installer.secret_vault import (
    SENTRY_DSN_RE,
    VaultError,
    VaultSubmitResult,
    build_install_vault_sections,
    extract_google_client_id,
    probe_gemini_api_key,
    run_secret_vault,
)

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_INVALID_ANSWERS = 2
EXIT_NEEDS_INPUT = 3

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_DOMAIN_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$")
_ORIGIN_RE = re.compile(r"^https?://[a-z0-9.-]+(?::\d+)?$")
_GEMINI_KEY_VALUE_RE = re.compile(r"AIza[0-9A-Za-z_-]{20,}")

_ALLOWED_NON_SECRET_KEYS = frozenset(
    {
        "hosting_mode",
        "base_domain",
        "study_origin",
        "artifact_origin",
        "wake_origin",
        "admin_emails",
        "member_emails",
        "admin_auth_mode",
        "admin_gemini_dir",
        "member_default_model",
        "member_default_effort",
        "admin_default_model",
        "admin_default_effort",
        "member_monthly_token_limit",
        "local_dev_bypass",
        "sentry_enabled",
        "sentry_org",
        "sentry_environment",
        "build_image",
        "rebuild_image",
        "setup_firewall",
        "install_systemd",
        "firewall_configured",
        "systemd_installed",
        "admin_agy_authenticated",
        "open_browser",
        "rotate_secrets",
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
    """Raised when an agent answers file is invalid or contains secret fields/values."""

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
            "Check documentation/INSTALL_WITH_AI.md for supported non-secret fields."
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
        msg = f"\n[Study Studio Vault] Open this one-shot localhost URL in your browser:\n  {url}\n"
        stream = sys.stderr if json_output else sys.stdout
        stream.write(msg)
        stream.flush()

    return _on_ready


def _resolve_host_user_group() -> tuple[str, str, int, int]:
    uid = os.getuid() if hasattr(os, "getuid") else 1000
    gid = os.getgid() if hasattr(os, "getgid") else 1000
    try:
        user_name = pwd.getpwuid(uid).pw_name
    except KeyError:
        user_name = os.environ.get("USER", "student")
    try:
        group_name = grp.getgrgid(gid).gr_name
    except KeyError:
        group_name = user_name
    return user_name, group_name, uid, gid


def render_ops_files(
    root: Path,
    *,
    study_origin: str,
    artifact_origin: str,
) -> list[str]:
    """Render host-specific unit files and tunnel config into ops/generated/ (gitignored)."""
    out_dir = root / "ops" / "generated"
    out_dir.mkdir(parents=True, exist_ok=True)
    user_name, group_name, _, _ = _resolve_host_user_group()
    rendered: list[str] = []

    service_text = (
        "[Unit]\n"
        "Description=Study Studio Web App and Isolated Artifact Preview Server\n"
        "After=network-online.target docker.service study-sandbox-firewall.service\n"
        "Requires=docker.service study-sandbox-firewall.service\n\n"
        "[Service]\n"
        "Type=simple\n"
        f"User={user_name}\n"
        f"Group={group_name}\n"
        f"WorkingDirectory={root}\n"
        "RuntimeDirectory=study-studio\n"
        "Environment=STUDY_ACTIVITY_FILE=/run/study-studio/last-active\n"
        f"ExecStart={root}/.venv/bin/python -m app.run_servers\n"
        "Restart=on-failure\n"
        "RestartSec=3\n\n"
        "[Install]\n"
        "WantedBy=multi-user.target\n"
    )
    svc_path = out_dir / "study-studio.service"
    svc_path.write_text(service_text, encoding="utf-8")
    rendered.append(str(svc_path))

    fw_text = (
        "[Unit]\n"
        "Description=Study Studio Docker sandbox network and metadata firewall\n"
        "After=docker.service\n"
        "Requires=docker.service\n\n"
        "[Service]\n"
        "Type=oneshot\n"
        "RemainAfterExit=yes\n"
        f"ExecStart={root}/ops/setup-firewall.sh\n\n"
        "[Install]\n"
        "WantedBy=multi-user.target\n"
    )
    fw_path = out_dir / "study-sandbox-firewall.service"
    fw_path.write_text(fw_text, encoding="utf-8")
    rendered.append(str(fw_path))

    if study_origin.startswith("https://") and artifact_origin.startswith("https://"):
        study_host = study_origin.removeprefix("https://").split("/")[0]
        artifact_host = artifact_origin.removeprefix("https://").split("/")[0]
        cf_text = (
            "# Copy to /etc/cloudflared/config.yml after creating a Cloudflare Tunnel\n"
            "tunnel: REPLACE_WITH_TUNNEL_UUID\n"
            "credentials-file: /etc/cloudflared/REPLACE_WITH_TUNNEL_UUID.json\n\n"
            "ingress:\n"
            f"  - hostname: {study_host}\n"
            "    service: http://127.0.0.1:8080\n"
            f"  - hostname: {artifact_host}\n"
            "    service: http://127.0.0.1:8081\n"
            "  - service: http_status:404\n"
        )
        cf_path = out_dir / "cloudflared-config.yml"
        cf_path.write_text(cf_text, encoding="utf-8")
        rendered.append(str(cf_path))

    return rendered


def build_agent_image(root: Path, *, image_name: str = "study-agent:latest") -> None:
    """Build the sandboxed agent container image matching the current host UID/GID."""
    _, _, uid, gid = _resolve_host_user_group()
    cmd = [
        "docker",
        "build",
        "--build-arg",
        f"HOST_UID={uid}",
        "--build-arg",
        f"HOST_GID={gid}",
        "-f",
        str(root / "docker" / "agent.Dockerfile"),
        "-t",
        image_name,
        str(root),
    ]
    proc = subprocess.run(cmd, check=False)
    if proc.returncode != 0:
        raise SetupError(f"Docker build failed with exit code {proc.returncode}.")


def _docker_image_needs_build(image_name: str) -> bool:
    _, _, uid, gid = _resolve_host_user_group()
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
    proc = subprocess.run(
        ["docker", "network", "inspect", network_name],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode == 0


def _collect_vault_credentials(
    *,
    env_path: Path,
    study_origin: str,
    need_gemini_key: bool,
    need_google_client_id: bool,
    need_sentry_backend: bool,
    need_sentry_frontend: bool,
    open_browser: bool,
    json_output: bool,
    vault_runner: Callable[..., VaultSubmitResult] = run_secret_vault,
    key_prober: Callable[[str], tuple[bool, str]] = probe_gemini_api_key,
) -> tuple[str, ...]:
    sections = build_install_vault_sections(
        study_origin=study_origin,
        need_gemini_key=need_gemini_key,
        need_google_client_id=need_google_client_id,
        need_sentry_backend=need_sentry_backend,
        need_sentry_frontend=need_sentry_frontend,
    )
    if not sections:
        return ()

    def _on_submit(values: Mapping[str, str]) -> VaultSubmitResult:
        updates: dict[str, str] = {}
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
                    updates["GEMINI_API_KEY"] = raw_key
                    summary.append(msg)

        if need_google_client_id:
            raw_cid = values.get("google_oauth_client_id", "").strip()
            if not raw_cid:
                field_errors["google_oauth_client_id"] = "Google OAuth Web Client ID is required."
            else:
                try:
                    updates["GOOGLE_OAUTH_CLIENT_ID"] = extract_google_client_id(raw_cid)
                    summary.append("Google OAuth Web Client ID saved.")
                except ValueError as exc:
                    field_errors["google_oauth_client_id"] = str(exc)

        if need_sentry_backend:
            dsn = values.get("sentry_backend_dsn", "").strip()
            if dsn and not SENTRY_DSN_RE.match(dsn):
                field_errors["sentry_backend_dsn"] = "Expected a valid https://...@.../project_id Sentry DSN."
            elif dsn:
                updates["SENTRY_BACKEND_DSN"] = dsn
                summary.append("Sentry backend DSN saved.")

        if need_sentry_frontend:
            dsn = values.get("sentry_frontend_dsn", "").strip()
            if dsn and not SENTRY_DSN_RE.match(dsn):
                field_errors["sentry_frontend_dsn"] = "Expected a valid https://...@.../project_id Sentry DSN."
            elif dsn:
                updates["SENTRY_FRONTEND_DSN"] = dsn
                summary.append("Sentry frontend DSN saved.")

        if field_errors:
            return VaultSubmitResult(
                ok=False,
                error="Please fix the highlighted fields below.",
                field_errors=field_errors,
            )

        generated_secret, _ = upsert_env_file(env_path, updates, ensure_app_secret=True)
        if generated_secret:
            summary.append("Generated fresh 64-hex APP_SECRET_KEY in .env (chmod 600).")
        return VaultSubmitResult(ok=True, summary=tuple(summary))

    result = vault_runner(
        title="Study Studio Credentials",
        subtitle="Enter your credentials below to save them directly to .env (chmod 600).",
        sections=sections,
        on_submit=_on_submit,
        open_browser=open_browser,
        on_ready=_build_vault_ready_callback(json_output=json_output),
    )
    return result.summary


def run_agent_install(
    root_dir: Path,
    *,
    answers_path: Path | None,
    json_output: bool = False,
    vault_runner: Callable[..., VaultSubmitResult] = run_secret_vault,
    key_prober: Callable[[str], tuple[bool, str]] = probe_gemini_api_key,
    docker_runner: Callable[..., None] = build_agent_image,
    check_docker: bool = True,
) -> tuple[int, dict[str, Any]]:
    """Execute one resumable, non-interactive agent-assisted install pass."""
    root = root_dir.resolve()
    env_path = root / ".env"
    resume_cmd = (
        f"./setup.sh --agent --answers {answers_path} --json"
        if answers_path is not None
        else "./setup.sh --agent --json"
    )

    try:
        answers = load_agent_answers(answers_path)
        existing_env = parse_env_file(env_path)

        # 1. Validate required non-secret choices
        missing: list[MissingField] = []
        hosting_mode = str(answers.get("hosting_mode") or "").strip().lower()
        if not hosting_mode:
            if existing_env.get("STUDY_ORIGIN", "").startswith("https://"):
                hosting_mode = "domain"
            elif existing_env.get("STUDY_ORIGIN", "").startswith("http://"):
                hosting_mode = "local"
            else:
                missing.append(
                    MissingField(
                        field="hosting_mode",
                        question="Run locally on 127.0.0.1 (for testing/LAN) or behind your own HTTPS domain (e.g., via Cloudflare Tunnel)?",
                        options=("local", "domain"),
                        default="local",
                    )
                )
        elif hosting_mode not in {"local", "domain"}:
            raise AgentAnswersError("hosting_mode must be 'local' or 'domain'.")

        study_origin = str(answers.get("study_origin") or "").strip().rstrip("/")
        artifact_origin = str(answers.get("artifact_origin") or "").strip().rstrip("/")
        base_domain = str(answers.get("base_domain") or "").strip().lower().strip(".")

        if hosting_mode == "local":
            study_origin = study_origin or "http://127.0.0.1:8080"
            artifact_origin = artifact_origin or "http://127.0.0.1:8081"
        elif hosting_mode == "domain":
            if base_domain:
                if not _DOMAIN_RE.match(base_domain):
                    raise AgentAnswersError(f"Invalid base_domain: {base_domain!r}")
                study_origin = study_origin or f"https://study.{base_domain}"
                artifact_origin = artifact_origin or f"https://artifacts.{base_domain}"
            else:
                study_origin = study_origin or existing_env.get("STUDY_ORIGIN", "").strip().rstrip("/")
                artifact_origin = artifact_origin or existing_env.get("ARTIFACT_ORIGIN", "").strip().rstrip("/")
            if not study_origin or not artifact_origin:
                missing.append(
                    MissingField(
                        field="base_domain",
                        question="What base domain will host Study Studio (e.g. example.com → study.example.com and artifacts.example.com)? Or provide study_origin and artifact_origin explicitly.",
                    )
                )

        if study_origin and not _ORIGIN_RE.match(study_origin):
            raise AgentAnswersError(f"Invalid study_origin URL: {study_origin!r}")
        if artifact_origin and not _ORIGIN_RE.match(artifact_origin):
            raise AgentAnswersError(f"Invalid artifact_origin URL: {artifact_origin!r}")
        if study_origin and artifact_origin and study_origin == artifact_origin:
            raise AgentAnswersError(
                "study_origin and artifact_origin must be distinct origins so generated HTML artifacts stay isolated from session cookies."
            )

        if "admin_emails" in answers:
            admin_emails = _parse_emails(answers.get("admin_emails"), "admin_emails")
        else:
            admin_emails = _parse_emails(existing_env.get("ADMIN_EMAILS"), "ADMIN_EMAILS")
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

        if "member_emails" in answers:
            member_emails = _parse_emails(answers.get("member_emails"), "member_emails")
        else:
            member_emails = _parse_emails(existing_env.get("MEMBER_EMAILS"), "MEMBER_EMAILS")

        raw_auth_mode = str(
            answers.get("admin_auth_mode") or existing_env.get("ADMIN_AUTH_MODE") or "api_key"
        ).strip().lower()
        if raw_auth_mode not in {"api_key", "antigravity"}:
            raise AgentAnswersError("admin_auth_mode must be 'api_key' or 'antigravity'.")

        local_dev_bypass = hosting_mode == "local" and _parse_bool(
            answers.get("local_dev_bypass"), default=False
        )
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

        # 2. Check Docker prerequisite before changing host state
        if check_docker:
            if shutil.which("docker") is None:
                raise AgentNeedsActionError(
                    "Docker is required to run sandboxed agent turns.",
                    action="install_docker",
                    instructions=(
                        "Install Docker Engine (Linux) or Docker Desktop (macOS/Windows WSL2).",
                        "Make sure your user can run `docker info` without errors, then rerun setup.",
                    ),
                    links=({"label": "Docker Installation Guide", "url": "https://docs.docker.com/engine/install/"},),
                    resume_command=resume_cmd,
                )
            dproc = subprocess.run(["docker", "info"], capture_output=True, text=True, check=False)
            if dproc.returncode != 0:
                raise AgentNeedsActionError(
                    "Docker is installed, but the Docker daemon is not reachable by this user.",
                    action="start_docker",
                    instructions=(
                        "Start Docker (`sudo systemctl enable --now docker` on Linux, or open Docker Desktop).",
                        "If you see a permission error on Linux, add your user to the docker group (`sudo usermod -aG docker $USER`) and start a new shell.",
                    ),
                    resume_command=resume_cmd,
                )

        # 3. Write non-secret settings to .env (preserving existing secrets)
        env_updates: dict[str, str] = {
            "STUDY_ORIGIN": study_origin,
            "ARTIFACT_ORIGIN": artifact_origin,
            "WAKE_ORIGIN": str(answers.get("wake_origin", existing_env.get("WAKE_ORIGIN", ""))).strip().rstrip("/"),
            "ADMIN_EMAILS": ",".join(admin_emails),
            "MEMBER_EMAILS": ",".join(member_emails),
            "ADMIN_AUTH_MODE": raw_auth_mode,
            "MEMBER_DEFAULT_MODEL": str(
                answers.get("member_default_model", existing_env.get("MEMBER_DEFAULT_MODEL", "gemini-4-neon-high"))
            ).strip(),
            "MEMBER_DEFAULT_EFFORT": str(
                answers.get("member_default_effort", existing_env.get("MEMBER_DEFAULT_EFFORT", "high"))
            ).strip(),
            "ADMIN_DEFAULT_MODEL": str(
                answers.get("admin_default_model", existing_env.get("ADMIN_DEFAULT_MODEL", "gemini-4-neon-high"))
            ).strip(),
            "ADMIN_DEFAULT_EFFORT": str(
                answers.get("admin_default_effort", existing_env.get("ADMIN_DEFAULT_EFFORT", "high"))
            ).strip(),
            "MEMBER_MONTHLY_TOKEN_LIMIT": str(
                answers.get("member_monthly_token_limit", existing_env.get("MEMBER_MONTHLY_TOKEN_LIMIT", "0"))
            ).strip(),
            "SENTRY_ENVIRONMENT": str(
                answers.get(
                    "sentry_environment",
                    existing_env.get("SENTRY_ENVIRONMENT", "production" if hosting_mode == "domain" else "development"),
                )
            ).strip(),
        }
        if answers.get("admin_gemini_dir"):
            env_updates["ADMIN_GEMINI_DIR"] = str(answers["admin_gemini_dir"]).strip()
        if answers.get("sentry_org") is not None:
            env_updates["SENTRY_ORG"] = str(answers["sentry_org"]).strip()
        if local_dev_bypass:
            env_updates["STUDY_DEV_BYPASS_EMAIL"] = admin_emails[0]
        elif "local_dev_bypass" in answers and not local_dev_bypass:
            env_updates["STUDY_DEV_BYPASS_EMAIL"] = ""

        generated_secret, _ = upsert_env_file(env_path, env_updates, ensure_app_secret=True)
        refreshed_env = parse_env_file(env_path)

        # 4. Launch one-shot localhost browser vault ONLY for missing (or rotated) credentials
        need_gemini_key = (raw_auth_mode == "api_key" or bool(member_emails)) and (
            rotate_secrets or not is_configured_value(refreshed_env.get("GEMINI_API_KEY"))
        )
        need_google_client_id = (not local_dev_bypass) and (
            rotate_secrets or not is_configured_value(refreshed_env.get("GOOGLE_OAUTH_CLIENT_ID"))
        )
        need_sentry_backend = sentry_enabled and (
            rotate_secrets or not is_configured_value(refreshed_env.get("SENTRY_BACKEND_DSN"))
        )
        need_sentry_frontend = sentry_enabled and (
            rotate_secrets or not is_configured_value(refreshed_env.get("SENTRY_FRONTEND_DSN"))
        )

        vault_summary = _collect_vault_credentials(
            env_path=env_path,
            study_origin=study_origin,
            need_gemini_key=need_gemini_key,
            need_google_client_id=need_google_client_id,
            need_sentry_backend=need_sentry_backend,
            need_sentry_frontend=need_sentry_frontend,
            open_browser=open_browser,
            json_output=json_output,
            vault_runner=vault_runner,
            key_prober=key_prober,
        )

        # 5. Build Docker agent image matching host UID/GID
        agent_image = refreshed_env.get("STUDY_AGENT_IMAGE", "study-agent:latest").strip() or "study-agent:latest"
        image_built = False
        if check_docker and build_image and (rebuild_image or _docker_image_needs_build(agent_image)):
            docker_runner(root, image_name=agent_image)
            image_built = True

        # 6. Render ready-to-install ops files
        generated_ops = render_ops_files(
            root,
            study_origin=study_origin,
            artifact_origin=artifact_origin,
        )

        # 7. Ensure sandbox network / firewall
        sandbox_net = refreshed_env.get("STUDY_SANDBOX_NETWORK", "study_sandbox_net").strip() or "study_sandbox_net"
        if (
            check_docker
            and setup_firewall
            and not _parse_bool(answers.get("firewall_configured"), default=False)
            and not _docker_network_exists(sandbox_net)
        ):
            if is_linux:
                fw_proc = subprocess.run(
                    ["sudo", "-n", str(root / "ops" / "setup-firewall.sh")],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if fw_proc.returncode != 0:
                    raise AgentNeedsActionError(
                        "Sandbox Docker network and metadata firewall require one sudo command.",
                        action="configure_sandbox_firewall",
                        instructions=(
                            f"Run: sudo {root}/ops/setup-firewall.sh",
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
                        sandbox_net,
                    ],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if net_proc.returncode != 0:
                    raise SetupError(f"Could not create Docker network '{sandbox_net}': {net_proc.stderr.strip()}")

        # 8. Optional systemd installation on Linux
        if is_linux and install_systemd and not _parse_bool(answers.get("systemd_installed"), default=False):
            svc_active = subprocess.run(
                ["systemctl", "is-active", "study-studio.service"],
                capture_output=True,
                text=True,
                check=False,
            ).returncode == 0
            if not svc_active:
                install_cmd = (
                    f"sudo cp {root}/ops/generated/study-sandbox-firewall.service /etc/systemd/system/ && "
                    f"sudo cp {root}/ops/generated/study-studio.service /etc/systemd/system/ && "
                    "sudo systemctl daemon-reload && "
                    "sudo systemctl enable --now study-sandbox-firewall.service study-studio.service"
                )
                raise AgentNeedsActionError(
                    "Generated host-specific systemd units in ops/generated/; install and start them with sudo.",
                    action="install_systemd_services",
                    instructions=(
                        f"Run: {install_cmd}",
                        "Then confirm `curl -fsS http://127.0.0.1:8080/healthz` returns {\"ok\":true} and rerun setup.",
                    ),
                    details={"generated_files": generated_ops},
                    resume_command=resume_cmd,
                    resume_answers_hint={"systemd_installed": True},
                )

        # 9. Admin Antigravity CLI login check (only when ADMIN_AUTH_MODE=antigravity)
        if raw_auth_mode == "antigravity" and not _parse_bool(answers.get("admin_agy_authenticated"), default=False):
            admin_dir = Path(
                refreshed_env.get("ADMIN_GEMINI_DIR", str(Path.home() / ".gemini-study-admin"))
            ).expanduser()
            if not (admin_dir.is_dir() and any(admin_dir.iterdir())):
                raise AgentNeedsActionError(
                    "Admin Antigravity auth mode is selected, but the dedicated admin agy profile is empty.",
                    action="authenticate_admin_agy",
                    instructions=(
                        f"Populate {admin_dir} with a signed-in Antigravity CLI ~/.gemini directory (e.g. run `agy auth login` under a temporary HOME and move its `.gemini/` contents into `{admin_dir}`).",
                        "Alternatively, switch admin_auth_mode to 'api_key' in answers.json to use GEMINI_API_KEY for everyone.",
                    ),
                    resume_command=resume_cmd,
                    resume_answers_hint={"admin_agy_authenticated": True},
                )

        # 10. Read-only doctor verification
        doctor = run_doctor(root, check_runtime=True)
        next_steps: list[str] = []
        if hosting_mode == "local":
            next_steps.append("Start locally with: .venv/bin/python -m app.run_servers")
            next_steps.append(f"Open Study Studio at: {study_origin}")
        else:
            next_steps.append(
                f"Point your reverse proxy or Cloudflare Tunnel at 127.0.0.1:8080 ({study_origin}) "
                f"and 127.0.0.1:8081 ({artifact_origin}) — see ops/generated/cloudflared-config.yml."
            )
            next_steps.append(f"Open Study Studio at: {study_origin}")

        payload: dict[str, Any] = {
            "status": "ok",
            "message": "Study Studio configuration is ready.",
            "study_origin": study_origin,
            "artifact_origin": artifact_origin,
            "admin_auth_mode": raw_auth_mode,
            "generated_app_secret": generated_secret,
            "vault_summary": list(vault_summary),
            "image_built": image_built,
            "generated_ops_files": generated_ops,
            "doctor": doctor,
            "next_steps": next_steps,
        }
        return EXIT_OK, payload

    except AgentAnswersError as exc:
        return EXIT_INVALID_ANSWERS, {"status": "invalid_answers", "message": str(exc)}
    except AgentNeedsInputError as exc:
        return EXIT_NEEDS_INPUT, {
            "status": "needs_input",
            "message": str(exc),
            "missing_fields": [mf.to_dict() for mf in exc.missing_fields],
            "context": exc.context,
        }
    except AgentNeedsActionError as exc:
        return EXIT_NEEDS_INPUT, {
            "status": "needs_action",
            "action": exc.action,
            "message": str(exc),
            "instructions": list(exc.instructions),
            "links": [dict(link) for link in exc.links],
            "details": exc.details,
            "resume_command": exc.resume_command,
            "resume_answers_hint": exc.resume_answers_hint,
        }
    except (VaultError, SetupError) as exc:
        return exc.exit_code if isinstance(exc, SetupError) else EXIT_ERROR, {
            "status": "error",
            "message": str(exc),
        }


def run_agent_secrets(
    root_dir: Path,
    *,
    open_browser: bool = True,
    json_output: bool = False,
    include_sentry: bool = False,
    vault_runner: Callable[..., VaultSubmitResult] = run_secret_vault,
    key_prober: Callable[[str], tuple[bool, str]] = probe_gemini_api_key,
) -> tuple[int, dict[str, Any]]:
    """Re-open the localhost browser vault to update/rotate credentials in .env."""
    root = root_dir.resolve()
    env_path = root / ".env"
    existing = parse_env_file(env_path)
    study_origin = existing.get("STUDY_ORIGIN", "http://127.0.0.1:8080").rstrip("/")
    try:
        summary = _collect_vault_credentials(
            env_path=env_path,
            study_origin=study_origin,
            need_gemini_key=True,
            need_google_client_id=True,
            need_sentry_backend=include_sentry,
            need_sentry_frontend=include_sentry,
            open_browser=open_browser,
            json_output=json_output,
            vault_runner=vault_runner,
            key_prober=key_prober,
        )
        return EXIT_OK, {
            "status": "ok",
            "message": "Credentials updated in .env (chmod 600).",
            "vault_summary": list(summary),
        }
    except VaultError as exc:
        return EXIT_ERROR, {"status": "error", "message": str(exc)}


def run_agent_users(
    root_dir: Path,
    *,
    action: str = "list",
    emails: list[str] | None = None,
    role: str = "member",
    answers_path: Path | None = None,
    restart: bool = True,
    service_checker: Callable[[], bool] | None = None,
    service_restarter: Callable[[], bool] | None = None,
) -> tuple[int, dict[str, Any]]:
    """List, add, or remove allowlisted Google emails in .env and restart if active."""
    root = root_dir.resolve()
    env_path = root / ".env"

    try:
        if answers_path is not None:
            if not answers_path.is_file():
                raise AgentAnswersError(f"Answers file not found: {answers_path}")
            try:
                raw_data = json.loads(answers_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                raise AgentAnswersError(f"Answers file is not valid JSON: {exc}") from exc
            if not isinstance(raw_data, dict):
                raise AgentAnswersError("Answers file must contain a top-level JSON object.")
            for raw_key, raw_val in raw_data.items():
                if any(marker in str(raw_key).upper() for marker in _FORBIDDEN_SECRET_MARKERS):
                    raise AgentAnswersError(f"Refusing secret-like key in answers file: {raw_key}")
                _scan_value_for_secrets(str(raw_key), raw_val)
            action = str(raw_data.get("action") or action).strip().lower()
            role = str(raw_data.get("role") or role).strip().lower()
            if "emails" in raw_data:
                emails = _parse_emails(raw_data["emails"], "emails")
            elif "email" in raw_data:
                emails = _parse_emails(raw_data["email"], "email")
            if "restart" in raw_data:
                restart = _parse_bool(raw_data["restart"], default=True)

        action = (action or "list").strip().lower()
        role = (role or "member").strip().lower()
        if action not in {"list", "add", "remove"}:
            raise AgentAnswersError("users action must be 'list', 'add', or 'remove'.")
        if role not in {"member", "admin"}:
            raise AgentAnswersError("role must be 'member' or 'admin'.")

        if not env_path.is_file():
            raise SetupError(".env file not found. Run ./setup.sh --agent first to initialize Study Studio.")

        existing_env = parse_env_file(env_path)
        admins = _parse_emails(existing_env.get("ADMIN_EMAILS"), "ADMIN_EMAILS")
        members = _parse_emails(existing_env.get("MEMBER_EMAILS"), "MEMBER_EMAILS")
        wake_origin = existing_env.get("WAKE_ORIGIN", "").strip().rstrip("/")

        if action == "list":
            return EXIT_OK, {
                "status": "ok",
                "action": "list",
                "admin_emails": admins,
                "member_emails": members,
                "wake_origin": wake_origin,
                "message": f"{len(admins)} admin(s), {len(members)} member(s) currently allowlisted.",
            }

        target_emails = _parse_emails(emails or [], "emails")
        if not target_emails:
            return EXIT_NEEDS_INPUT, {
                "status": "needs_input",
                "message": f"Specify at least one Google email address to {action}.",
                "missing_fields": [
                    {
                        "field": "email",
                        "question": f"Which Google email address would you like to {action}?",
                    }
                ],
            }

        changed: list[str] = []
        if action == "add":
            for email in target_emails:
                if role == "admin":
                    if email in members:
                        members.remove(email)
                    if email not in admins:
                        admins.append(email)
                        changed.append(email)
                else:
                    if email in admins:
                        if len(admins) <= 1:
                            raise AgentAnswersError(
                                f"Cannot demote {email} to member because it is the only admin."
                            )
                        admins.remove(email)
                    if email not in members:
                        members.append(email)
                        changed.append(email)
        elif action == "remove":
            for email in target_emails:
                if email in admins:
                    if len(admins) <= 1:
                        raise AgentAnswersError(
                            f"Cannot remove {email} because it is the last remaining admin."
                        )
                    admins.remove(email)
                    changed.append(email)
                elif email in members:
                    members.remove(email)
                    changed.append(email)

        if changed:
            upsert_env_file(
                env_path,
                {
                    "ADMIN_EMAILS": ",".join(admins),
                    "MEMBER_EMAILS": ",".join(members),
                },
                ensure_app_secret=False,
            )

        restarted = False
        restart_required = False
        next_steps: list[str] = []

        if changed and restart:
            def _default_is_active() -> bool:
                if platform.system() != "Linux" or shutil.which("systemctl") is None:
                    return False
                return (
                    subprocess.run(
                        ["systemctl", "is-active", "study-studio.service"],
                        capture_output=True,
                        text=True,
                        check=False,
                    ).returncode
                    == 0
                )

            def _default_restart() -> bool:
                return (
                    subprocess.run(
                        ["sudo", "-n", "systemctl", "restart", "study-studio.service"],
                        capture_output=True,
                        text=True,
                        check=False,
                    ).returncode
                    == 0
                )

            is_active = (service_checker or _default_is_active)()
            if is_active:
                restarted = (service_restarter or _default_restart)()
                if not restarted:
                    restart_required = True
                    next_steps.append("Restart Study Studio so .env reloads: sudo systemctl restart study-studio.service")
            else:
                next_steps.append("Start or restart Study Studio for the updated allowlist to take effect.")

        wake_gate_update: dict[str, str] | None = None
        if changed and wake_origin:
            all_allowed = ",".join(dict.fromkeys([*admins, *members]))
            wg_service = existing_env.get("WAKE_GATE_SERVICE", "").strip() or "<WAKE_GATE_SERVICE>"
            wg_project = existing_env.get("WAKE_GATE_PROJECT", "").strip() or "<GCP_PROJECT>"
            wg_region = existing_env.get("WAKE_GATE_REGION", "").strip() or "<GCP_REGION>"
            gcloud_cmd = (
                f"gcloud run services update {wg_service} --project={wg_project} "
                f'--region={wg_region} --update-env-vars="^|^ALLOWED_EMAILS={all_allowed}"'
            )
            wake_gate_update = {
                "wake_origin": wake_origin,
                "allowed_emails": all_allowed,
                "command": gcloud_cmd,
            }
            next_steps.append(
                f"Also update ALLOWED_EMAILS on your Cloud Run wake gate ({wake_origin}) so the new user can wake the VM when asleep: {gcloud_cmd}"
            )

        if action == "add" and changed:
            next_steps.append(
                "Confirm your Google Auth Platform OAuth app is Published (Audience → External → Publish app) so new Google accounts can sign in."
            )

        verb = "Added" if action == "add" else "Removed"
        summary_msg = (
            f"{verb} {', '.join(changed)} ({role})."
            if changed
            else f"No changes needed — {', '.join(target_emails)} already {'present' if action == 'add' else 'absent'}."
        )
        return EXIT_OK, {
            "status": "ok",
            "action": action,
            "role": role,
            "changed": changed,
            "admin_emails": admins,
            "member_emails": members,
            "restarted": restarted,
            "restart_required": restart_required,
            "wake_gate_update": wake_gate_update,
            "next_steps": next_steps,
            "message": summary_msg,
        }
    except AgentAnswersError as exc:
        return EXIT_INVALID_ANSWERS, {"status": "invalid_answers", "message": str(exc)}
    except SetupError as exc:
        return exc.exit_code, {"status": "error", "message": str(exc)}
