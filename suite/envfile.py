"""Atomic, permission-safe .env reader and updater for Personal Toolbox."""

from __future__ import annotations

import os
import re
import secrets
from collections.abc import Mapping
from pathlib import Path

ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
WEAK_APP_SECRETS = frozenset({"", "dev-insecure-change-me", "replace-me"})
PLACEHOLDER_VALUES = frozenset(
    {
        "",
        "replace-me",
        "replace-me.apps.googleusercontent.com",
        "replace-with-google-oauth-client-id",
        "dev-insecure-change-me",
    }
)


def is_configured_value(value: str | None) -> bool:
    """Return True if an env value is populated and not a template placeholder."""
    cleaned = (value or "").strip()
    return cleaned.lower() not in PLACEHOLDER_VALUES


def parse_env_file(path: Path) -> dict[str, str]:
    """Parse KEY=VALUE lines from an existing .env file without mutating os.environ."""
    if not path.is_file():
        return {}
    result: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not ENV_KEY_RE.match(key):
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        result[key] = value
    return result


def _format_env_value(value: str) -> str:
    cleaned = value.replace("\r", "").replace("\n", "")
    if any(ch in cleaned for ch in (" ", "#", '"', "'")):
        escaped = cleaned.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return cleaned


def upsert_env_file(
    env_path: Path,
    updates: Mapping[str, str],
    *,
    ensure_app_secret: bool = True,
    header_comment: str = "# Personal Toolbox app configuration (managed by ./setup.sh; never commit)",
) -> tuple[bool, list[str]]:
    """Merge key/value updates into ``env_path`` atomically with mode 0600.

    Returns ``(generated_secret, updated_keys)``. Never prints or returns secret values.
    """
    existing = parse_env_file(env_path)
    merged_updates = {k: str(v) for k, v in updates.items() if ENV_KEY_RE.match(k)}

    generated_secret = False
    if ensure_app_secret and "APP_SECRET_KEY" not in merged_updates:
        current_secret = existing.get("APP_SECRET_KEY", "").strip()
        if current_secret.lower() in WEAK_APP_SECRETS or len(current_secret) < 16:
            merged_updates["APP_SECRET_KEY"] = secrets.token_hex(32)
            generated_secret = True

    lines: list[str] = []
    seen: set[str] = set()
    if env_path.is_file():
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            stripped = raw_line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                lines.append(raw_line)
                continue
            lhs = stripped[7:].strip() if stripped.startswith("export ") else stripped
            key = lhs.split("=", 1)[0].strip()
            if key in merged_updates:
                lines.append(f"{key}={_format_env_value(merged_updates[key])}")
                seen.add(key)
            else:
                lines.append(raw_line)
    else:
        lines.append(header_comment)

    for key, value in merged_updates.items():
        if key not in seen:
            lines.append(f"{key}={_format_env_value(value)}")

    content = "\n".join(lines).rstrip("\n") + "\n"
    env_path.parent.mkdir(parents=True, exist_ok=True)

    tmp_path = env_path.with_name(f".{env_path.name}.tmp.{os.getpid()}.{secrets.token_hex(4)}")
    fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.replace(tmp_path, env_path)
        os.chmod(env_path, 0o600)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)

    return generated_secret, sorted(merged_updates.keys())
