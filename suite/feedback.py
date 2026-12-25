"""Shared feedback capture, PII scrubbing, outbox spooling, and CLI query helpers.

Standard-library only so both the root `toolbox` CLI and every isolated app `.venv`
under `apps/*` can import/load this module without extra dependencies.
"""
from __future__ import annotations

import json
import logging
import os
import re
import secrets
import shutil
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger("toolbox.feedback")

APP_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
VALID_CATEGORIES = frozenset(
    {
        "missing_tool",
        "ux_friction",
        "bug_or_parser",
        "feature_idea",
        "prompt_or_context",
    }
)
VALID_SEVERITIES = frozenset({"low", "medium", "high"})
VALID_TRIGGERS = frozenset({"agent_observation", "user_request"})

_SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_EIN_RE = re.compile(r"\b\d{2}-\d{7}\b")
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_LONG_DIGITS_RE = re.compile(r"\b(?:\d[ -]?){9,19}\d\b")
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def build_feedback_prompt_section(app_key: str) -> str:
    """Return the calibrated feedback-tool instructions appended to an app's agent prompt."""
    clean_key = (app_key or "app").strip().lower()
    return f"""
## Suite Feedback Tool (`toolbox-feedback`)
You have an optional CLI tool `toolbox-feedback` for logging high-signal improvement feedback to the developer's central inbox for `{clean_key}`.
- **When to call it (be selective — skip on routine turns):**
  1. **Agent observation (`--trigger agent_observation`):** You genuinely lack a tool, proposal type, data field, or cross-app bridge needed to help the user well; a parser/calculation/export appears broken; or you spot a concrete high-value workflow improvement.
  2. **On behalf of the user (`--trigger user_request`):** The user explicitly wishes the app could do something, reports friction, or asks to log a feature/bug idea (e.g., "I wish I could…"). Include `--user-context` explaining what the user was trying to accomplish.
- **Usage:**
  `toolbox-feedback --category <missing_tool|ux_friction|bug_or_parser|feature_idea|prompt_or_context> --severity <low|medium|high> --trigger <agent_observation|user_request> --title "Short title" --detail "Structural description of the gap or snag" --user-context "What the user was doing (optional)" --suggestion "Concrete tool, proposal, or UI fix (optional)"`
- **Strict rules:**
  - **Zero PII / private data:** Describe issues structurally. NEVER include dollar balances, account numbers, SSNs, emails, personal names, merchant specifics, or private health/tax facts.
  - **Low noise:** At most one call per distinct issue; never log generic platitudes.
  - **Quiet by default:** Do not mention logging internal feedback in your reply unless the user specifically asked you to log feedback/a feature request (then briefly confirm it was noted).
"""


def append_feedback_instructions(
    prompt: str,
    *,
    app_key: str,
    is_followup: bool = False,
) -> str:
    """Append suite feedback CLI instructions (full on turn 1, brief reminder on follow-ups)."""
    if is_followup:
        return (
            prompt
            + "\n\n(Note: `toolbox-feedback` CLI is available if you hit a concrete app capability gap "
            "or the user asks to log feedback — never include PII.)"
        )
    return prompt + "\n" + build_feedback_prompt_section(app_key)


def scrub_feedback_text(raw: Any, *, max_len: int) -> str:
    text = str(raw or "")
    text = _CTRL_RE.sub("", text).strip()
    if not text:
        return ""
    text = _SSN_RE.sub("[REDACTED-SSN]", text)
    text = _EIN_RE.sub("[REDACTED-EIN]", text)
    text = _EMAIL_RE.sub("[REDACTED-EMAIL]", text)
    text = _LONG_DIGITS_RE.sub("[REDACTED-NUM]", text)
    if len(text) > max_len:
        text = text[: max_len - 1].rstrip() + "…"
    return text


def resolve_outbox_dir(
    allowlist_file: Path | str | None = None,
    explicit_outbox: Path | str | None = None,
) -> Path:
    """Resolve the host feedback outbox spool directory.

    Priority: explicit argument -> FEEDBACK_OUTBOX_DIR env -> sibling of ALLOWLIST_FILE
    (e.g. /var/lib/wake-hub/allowlists/<app>.json -> /var/lib/wake-hub/feedback-outbox)
    -> ~/.config/toolbox/feedback-outbox.
    """
    if explicit_outbox:
        return Path(explicit_outbox).expanduser()
    env_dir = os.environ.get("FEEDBACK_OUTBOX_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser()
    if allowlist_file:
        al = Path(allowlist_file).expanduser()
        return al.parent.parent / "feedback-outbox"
    return Path.home() / ".config" / "toolbox" / "feedback-outbox"


def create_turn_feedback_dir() -> Path:
    """Create a per-turn private host temp dir mounted at `/feedback` in the sandbox."""
    return Path(tempfile.mkdtemp(prefix="toolbox-fb-"))


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    encoded = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix=".fb.", suffix=".tmp", dir=str(path.parent))
    try:
        os.write(fd, encoded)
        os.fchmod(fd, 0o600)
    finally:
        os.close(fd)
    os.replace(tmp_name, path)


def ingest_turn_feedback(
    feedback_dir: Path | None,
    *,
    app_key: str,
    allowlist_file: Path | str | None = None,
    outbox_dir: Path | str | None = None,
    release: str = "",
    model: str = "",
    user_role: str = "",
    active_tab: str = "",
    max_per_turn: int = 3,
) -> int:
    """Read `/feedback/events.jsonl` from a finished turn, scrub PII, spool to outbox, and clean up.

    Never raises so feedback capture can never break an app's chat turn.
    """
    if feedback_dir is None:
        return 0
    written = 0
    try:
        events_file = feedback_dir / "events.jsonl"
        if not events_file.is_file():
            return 0
        clean_app = (app_key or "").strip().lower()
        if not APP_KEY_RE.match(clean_app):
            return 0

        raw_lines = events_file.read_text(encoding="utf-8", errors="replace").splitlines()
        target_outbox = resolve_outbox_dir(allowlist_file=allowlist_file, explicit_outbox=outbox_dir)
        role_norm = (user_role or "").strip().lower()
        if role_norm not in {"admin", "member"}:
            role_norm = ""

        for raw_line in raw_lines:
            if written >= max_per_turn:
                break
            line = raw_line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(entry, dict):
                continue

            category = str(entry.get("category") or "").strip().lower()
            if category not in VALID_CATEGORIES:
                continue
            severity = str(entry.get("severity") or "medium").strip().lower()
            if severity not in VALID_SEVERITIES:
                severity = "medium"
            trigger = str(entry.get("trigger") or "agent_observation").strip().lower()
            if trigger not in VALID_TRIGGERS:
                trigger = "agent_observation"

            title = scrub_feedback_text(entry.get("title"), max_len=140)
            detail = scrub_feedback_text(entry.get("detail"), max_len=1600)
            if len(title) < 3 or len(detail) < 5:
                continue

            now = datetime.now(UTC)
            ts_iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")
            ts_slug = now.strftime("%Y%m%dT%H%M%SZ")
            event_id = f"ev_{secrets.token_hex(10)}"

            record = {
                "event_id": event_id,
                "app_key": clean_app,
                "category": category,
                "severity": severity,
                "trigger": trigger,
                "title": title,
                "detail": detail,
                "user_context": scrub_feedback_text(entry.get("user_context"), max_len=600),
                "suggested_fix": scrub_feedback_text(entry.get("suggested_fix"), max_len=800),
                "created_at": ts_iso,
                "meta": {
                    "model": scrub_feedback_text(model, max_len=64),
                    "release": scrub_feedback_text(release, max_len=64),
                    "user_role": role_norm,
                    "active_tab": scrub_feedback_text(active_tab, max_len=48),
                },
            }
            _atomic_write_json(target_outbox / f"{ts_slug}-{clean_app}-{event_id}.json", record)
            written += 1
    except Exception:
        logger.exception("Failed ingesting turn feedback for %s", app_key)
    finally:
        shutil.rmtree(feedback_dir, ignore_errors=True)
    return written


def read_local_outbox(outbox_dir: Path) -> list[dict[str, Any]]:
    if not outbox_dir.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for path in sorted(outbox_dir.glob("*.json")):
        if path.name.startswith("."):
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                out.append(data)
        except (OSError, json.JSONDecodeError):
            continue
    return out


def _read_sync_env_file(path: Path = Path("/etc/wake-hub/sync.env")) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            k, v = s.split("=", 1)
            values[k.strip()] = v.strip().strip('"').strip("'")
    except OSError:
        return {}
    return values


def resolve_sync_credentials() -> tuple[str, str]:
    hub_url = os.environ.get("WAKE_HUB_URL", "").strip()
    sync_token = os.environ.get("SYNC_TOKEN", "").strip()
    if not hub_url or not sync_token:
        file_env = _read_sync_env_file()
        hub_url = hub_url or file_env.get("WAKE_HUB_URL", "").strip()
        sync_token = sync_token or file_env.get("SYNC_TOKEN", "").strip()
    return hub_url.rstrip("/"), sync_token


def fetch_remote_feedback(
    *,
    hub_url: str,
    sync_token: str,
    status: str = "open",
    app_key: str = "",
    category: str = "",
    trigger: str = "",
    limit: int = 100,
    timeout_sec: float = 10.0,
) -> dict[str, Any]:
    params: dict[str, str] = {}
    if status and status != "all":
        params["status"] = status
    if app_key:
        params["app_key"] = app_key
    if category:
        params["category"] = category
    if trigger:
        params["trigger"] = trigger
    if limit > 0:
        params["limit"] = str(limit)

    qs = urllib.parse.urlencode(params)
    url = f"{hub_url.rstrip('/')}/internal/feedback" + (f"?{qs}" if qs else "")
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {sync_token}",
            "Accept": "application/json",
            "User-Agent": "toolbox-cli/1.0",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Feedback fetch HTTP {exc.code}: {exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Feedback fetch network error: {exc.reason}") from exc
