from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from dotenv import load_dotenv

logger = logging.getLogger("spending_tracker.config")


class _AllowlistCache:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.mtime_ns: int | None = None
        self.size: int | None = None
        self.admins: frozenset[str] | None = None
        self.members: frozenset[str] | None = None
        self.limits: dict[str, int | float] = {}
        self.model_defaults: dict[str, str] = {}


def _csv_emails(raw: str | None) -> frozenset[str]:
    if not raw:
        return frozenset()
    return frozenset(item.strip().lower() for item in raw.split(",") if item.strip())


def _detect_release(root: Path) -> str:
    explicit = os.environ.get("SENTRY_RELEASE", "").strip()
    if explicit:
        return explicit
    try:
        sha = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=root,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=2,
        ).strip()
        if sha:
            return f"spending-tracker@{sha}"
    except (OSError, subprocess.SubprocessError):
        pass
    return "spending-tracker@0.1.0"


@dataclass(frozen=True)
class Settings:
    root_dir: Path
    data_dir: Path
    spending_origin: str
    wake_origin: str
    google_oauth_client_id: str
    app_secret_key: str
    admin_emails: frozenset[str]
    member_emails: frozenset[str]
    gemini_api_key: str
    member_default_model: str
    member_default_effort: str
    admin_default_model: str
    admin_default_effort: str
    member_monthly_token_limit: int
    admin_gemini_dir: Path
    agent_image: str
    sandbox_network: str
    activity_touch_path: Path
    dev_bypass_email: str
    categorize_model: str = "gemini-helium-low"
    categorize_max_workers: int = 4
    categorize_chunk_size: int = 25
    portfolio_bridge_url: str = ""
    portfolio_bridge_token: str = ""
    internal_context_token: str = ""
    member_monthly_usd_limit: float = 0.0
    app_monthly_token_limit: int = 0
    app_monthly_usd_limit: float = 0.0
    admin_chat_model: str = ""
    admin_heavy_model: str = ""
    member_chat_model: str = ""
    member_heavy_model: str = ""
    admin_auth_mode: str = "antigravity"
    sentry_backend_dsn: str = ""
    sentry_frontend_dsn: str = ""
    sentry_environment: str = "development"
    sentry_release: str = "spending-tracker@0.1.0"
    allowlist_file: Path | None = None
    _allowlist_cache: _AllowlistCache = field(
        default_factory=_AllowlistCache, init=False, repr=False, compare=False
    )

    @property
    def db_path(self) -> Path:
        return self.data_dir / "spending.db"

    @property
    def users_dir(self) -> Path:
        return self.data_dir / "users"

    @property
    def secure_cookies(self) -> bool:
        return self.spending_origin.startswith("https://")

    def user_workspace_dir(self, user_id: str) -> Path:
        path = self.users_dir / user_id / "workspace"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def user_jobs_dir(self, user_id: str) -> Path:
        path = self.users_dir / user_id / "categorize-jobs"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def effective_policy(
        self,
    ) -> tuple[frozenset[str], frozenset[str], dict[str, int | float], dict[str, str]]:
        if self.allowlist_file is None:
            return self.admin_emails, self.member_emails, {}, {}
        cache = self._allowlist_cache
        with cache.lock:
            try:
                st = self.allowlist_file.stat()
            except OSError as exc:
                logger.warning("Allowlist file %s unavailable: %s", self.allowlist_file, exc)
                if cache.admins is not None and cache.members is not None:
                    return cache.admins, cache.members, dict(cache.limits), dict(cache.model_defaults)
                return self.admin_emails, self.member_emails, {}, {}

            if (
                cache.mtime_ns == st.st_mtime_ns
                and cache.size == st.st_size
                and cache.admins is not None
                and cache.members is not None
            ):
                return cache.admins, cache.members, dict(cache.limits), dict(cache.model_defaults)

            try:
                raw = json.loads(self.allowlist_file.read_text(encoding="utf-8"))
                if not isinstance(raw, dict):
                    raise TypeError("Allowlist JSON root must be an object.")
                raw_admins = raw.get("admins", [])
                raw_members = raw.get("members", [])
                if not isinstance(raw_admins, list) or not isinstance(raw_members, list):
                    raise TypeError("Allowlist JSON 'admins' and 'members' must be lists.")
                admins = frozenset(str(e).strip().lower() for e in raw_admins if str(e).strip())
                members = (
                    frozenset(str(e).strip().lower() for e in raw_members if str(e).strip()) - admins
                )
                raw_limits = raw.get("limits") if isinstance(raw.get("limits"), dict) else {}
                limits: dict[str, int | float] = {}
                for k in ("member_monthly_token_limit", "app_monthly_token_limit"):
                    if k in raw_limits and raw_limits[k] not in (None, ""):
                        limits[k] = max(0, int(raw_limits[k]))
                for k in ("member_monthly_usd_limit", "app_monthly_usd_limit"):
                    if k in raw_limits and raw_limits[k] not in (None, ""):
                        limits[k] = max(0.0, float(raw_limits[k]))
                raw_models = (
                    raw.get("model_defaults") if isinstance(raw.get("model_defaults"), dict) else {}
                )
                model_defaults = {
                    str(k): str(v).strip()
                    for k, v in raw_models.items()
                    if k in {"admin_chat", "admin_heavy", "member_chat", "member_heavy"}
                    and str(v or "").strip()
                }
            except (OSError, ValueError, TypeError) as exc:
                logger.warning("Failed to parse allowlist file %s: %s", self.allowlist_file, exc)
                if cache.admins is not None and cache.members is not None:
                    return cache.admins, cache.members, dict(cache.limits), dict(cache.model_defaults)
                return self.admin_emails, self.member_emails, {}, {}

            cache.mtime_ns = st.st_mtime_ns
            cache.size = st.st_size
            cache.admins = admins
            cache.members = members
            cache.limits = limits
            cache.model_defaults = model_defaults
            return admins, members, dict(limits), dict(model_defaults)

    def effective_allowlists(self) -> tuple[frozenset[str], frozenset[str]]:
        admins, members, _, _ = self.effective_policy()
        return admins, members

    def effective_limits(self) -> dict[str, int | float]:
        _, _, file_limits, _ = self.effective_policy()
        return {
            "member_monthly_token_limit": int(
                file_limits.get("member_monthly_token_limit") or self.member_monthly_token_limit or 0
            ),
            "member_monthly_usd_limit": float(
                file_limits.get("member_monthly_usd_limit") or self.member_monthly_usd_limit or 0.0
            ),
            "app_monthly_token_limit": int(
                file_limits.get("app_monthly_token_limit") or self.app_monthly_token_limit or 0
            ),
            "app_monthly_usd_limit": float(
                file_limits.get("app_monthly_usd_limit") or self.app_monthly_usd_limit or 0.0
            ),
        }

    def effective_model_defaults(self) -> dict[str, str]:
        _, _, _, file_models = self.effective_policy()
        return {
            "admin_chat": file_models.get("admin_chat") or self.admin_chat_model or "gemini-4-neon-medium",
            "admin_heavy": file_models.get("admin_heavy") or self.admin_heavy_model or "gemini-4-neon-high",
            "member_chat": file_models.get("member_chat") or self.member_chat_model or "gemini-helium-high",
            "member_heavy": file_models.get("member_heavy") or self.member_heavy_model or "gemini-4-neon-high",
        }

    def resolve_auto_model(self, role: str, workflow: str = "chat") -> str:
        defaults = self.effective_model_defaults()
        is_admin_sub = role == "admin" and self.admin_auth_mode != "api_key"
        if is_admin_sub:
            return defaults["admin_chat"] if workflow == "chat" else defaults["admin_heavy"]
        return defaults["member_chat"] if workflow == "chat" else defaults["member_heavy"]

    def role_for_email(self, email: str) -> str | None:
        normalized = email.strip().lower()
        admins, members = self.effective_allowlists()
        if normalized in admins:
            return "admin"
        if normalized in members:
            return "member"
        return None

    def validate_runtime(self) -> None:
        weak_keys = {"", "dev-insecure-change-me", "replace-me"}
        if self.secure_cookies and (self.app_secret_key in weak_keys or len(self.app_secret_key) < 16):
            raise RuntimeError(
                "Refusing to start on HTTPS with a missing or default APP_SECRET_KEY. "
                'Generate one with: python3 -c "import secrets; print(secrets.token_hex(32))"'
            )
        if self.secure_cookies and self.dev_bypass_email:
            raise RuntimeError(
                "Refusing to start on HTTPS with SPENDING_DEV_BYPASS_EMAIL enabled. "
                "Remove SPENDING_DEV_BYPASS_EMAIL from .env before serving over HTTPS."
            )


def load_settings(root_dir: Path | None = None) -> Settings:
    root = (root_dir or Path(__file__).resolve().parents[1]).resolve()
    env_file = root / ".env"
    if env_file.is_file():
        load_dotenv(env_file, override=False)

    data_dir = Path(os.environ.get("SPENDING_DATA_DIR") or (root / "data")).expanduser().resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "users").mkdir(parents=True, exist_ok=True)

    raw_admin_auth = os.environ.get("ADMIN_AUTH_MODE", "antigravity").strip().lower()
    admin_auth_mode = "api_key" if raw_admin_auth in {"api_key", "api-key", "gemini"} else "antigravity"

    spending_origin = os.environ.get("SPENDING_ORIGIN", "http://127.0.0.1:8110").rstrip("/")
    allowlist_raw = os.environ.get("ALLOWLIST_FILE", "").strip()
    allowlist_file = Path(allowlist_raw).expanduser().resolve() if allowlist_raw else None

    return Settings(
        root_dir=root,
        data_dir=data_dir,
        spending_origin=spending_origin,
        wake_origin=os.environ.get("WAKE_ORIGIN", "").rstrip("/"),
        google_oauth_client_id=os.environ.get("GOOGLE_OAUTH_CLIENT_ID", "").strip(),
        app_secret_key=os.environ.get("APP_SECRET_KEY", "dev-insecure-change-me").strip(),
        admin_emails=_csv_emails(os.environ.get("ADMIN_EMAILS")),
        member_emails=_csv_emails(os.environ.get("MEMBER_EMAILS")),
        gemini_api_key=os.environ.get("GEMINI_API_KEY", "").strip(),
        member_default_model=os.environ.get("MEMBER_DEFAULT_MODEL", "gemini-helium-high").strip(),
        member_default_effort=os.environ.get("MEMBER_DEFAULT_EFFORT", "high").strip(),
        admin_default_model=os.environ.get("ADMIN_DEFAULT_MODEL", "gemini-4-neon-high").strip(),
        admin_default_effort=os.environ.get("ADMIN_DEFAULT_EFFORT", "high").strip(),
        member_monthly_token_limit=int(os.environ.get("MEMBER_MONTHLY_TOKEN_LIMIT", "0") or 0),
        member_monthly_usd_limit=float(os.environ.get("MEMBER_MONTHLY_USD_LIMIT", "0") or 0.0),
        app_monthly_token_limit=int(os.environ.get("APP_MONTHLY_TOKEN_LIMIT", "0") or 0),
        app_monthly_usd_limit=float(os.environ.get("APP_MONTHLY_USD_LIMIT", "0") or 0.0),
        admin_chat_model=os.environ.get("ADMIN_CHAT_MODEL", "").strip(),
        admin_heavy_model=os.environ.get("ADMIN_HEAVY_MODEL", "").strip(),
        member_chat_model=os.environ.get("MEMBER_CHAT_MODEL", "").strip(),
        member_heavy_model=os.environ.get("MEMBER_HEAVY_MODEL", "").strip(),
        admin_auth_mode=admin_auth_mode,
        admin_gemini_dir=Path(os.environ.get("ADMIN_GEMINI_DIR", "~/.gemini-study-admin")).expanduser(),
        agent_image=os.environ.get("SPENDING_AGENT_IMAGE", "study-agent:latest").strip(),
        sandbox_network=os.environ.get("SPENDING_SANDBOX_NETWORK", "study_sandbox_net").strip(),
        activity_touch_path=Path(
            os.environ.get("SPENDING_ACTIVITY_FILE", "/run/spending-tracker/last-active")
        ),
        dev_bypass_email=os.environ.get("SPENDING_DEV_BYPASS_EMAIL", "").strip().lower(),
        categorize_model=os.environ.get("CATEGORIZE_MODEL", "gemini-helium-low").strip()
        or "gemini-helium-low",
        categorize_max_workers=max(1, min(8, int(os.environ.get("CATEGORIZE_MAX_WORKERS", "4") or 4))),
        categorize_chunk_size=max(5, min(60, int(os.environ.get("CATEGORIZE_CHUNK_SIZE", "25") or 25))),
        portfolio_bridge_url=os.environ.get("PORTFOLIO_BRIDGE_URL", "").strip(),
        portfolio_bridge_token=os.environ.get("PORTFOLIO_BRIDGE_TOKEN", "").strip(),
        internal_context_token=os.environ.get("INTERNAL_CONTEXT_TOKEN", "").strip(),
        sentry_backend_dsn=os.environ.get("SENTRY_BACKEND_DSN", "").strip(),
        sentry_frontend_dsn=os.environ.get("SENTRY_FRONTEND_DSN", "").strip(),
        sentry_environment=os.environ.get("SENTRY_ENVIRONMENT", "development").strip(),
        sentry_release=_detect_release(root),
        allowlist_file=allowlist_file,
    )


_SUITE_APP_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")

KNOWN_SUITE_APPS: dict[str, dict[str, Any]] = {
    "focus":     {"name": "Focus",     "color_light": "#4a3b96", "color_dark": "#a89cf2", "order": 1},
    "health":    {"name": "Health",    "color_light": "#11645c", "color_dark": "#5cd3c5", "order": 2},
    "portfolio": {"name": "Portfolio", "color_light": "#1e663b", "color_dark": "#6ed494", "order": 3},
    "spending":  {"name": "Spending",  "color_light": "#7d2e5c", "color_dark": "#e38ec0", "order": 4},
    "study":     {"name": "Study",     "color_light": "#1e4e79", "color_dark": "#6cb2eb", "order": 5},
    "travel":    {"name": "Travel",    "color_light": "#a84624", "color_dark": "#f09471", "order": 6},
    "language":  {"name": "Language",  "color_light": "#8f510c", "color_dark": "#f0b35c", "order": 7},
    "giving":    {"name": "Giving",    "color_light": "#4a6318", "color_dark": "#add468", "order": 8},
    "tax":       {"name": "Tax",       "color_light": "#96233a", "color_dark": "#f08da0", "order": 9},
}


def derive_suite_app_url(wake_origin: str, app_key: str) -> str:
    """Derive https://<app_key>.<base-domain> from WAKE_ORIGIN (replacing leading 'wake.').

    Returns empty string if wake_origin is unset or does not start with 'wake.' host label.
    """
    clean = (wake_origin or "").strip().rstrip("/")
    key = (app_key or "").strip().lower()
    if not clean or not _SUITE_APP_KEY_RE.match(key):
        return ""
    parsed = urlsplit(clean)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return ""
    host = parsed.hostname.lower()
    if not host.startswith("wake."):
        return ""
    base_domain = host[len("wake."):]
    if not base_domain or "." not in base_domain:
        return ""
    port = f":{parsed.port}" if parsed.port else ""
    return f"{parsed.scheme}://{key}.{base_domain}{port}"


def get_suite_apps_for_user(
    email: str,
    allowlist_file: Path | str | None,
    wake_origin: str,
    current_app_key: str,
) -> dict[str, Any]:
    """Scan sibling allowlist JSONs and return only apps the user is authorized to open."""
    clean_wake = (wake_origin or "").strip().rstrip("/")
    norm_email = (email or "").strip().lower()
    cur_key = (current_app_key or "").strip().lower()
    empty = {"suite_apps": [], "wake_origin": clean_wake, "is_admin": False}
    if not norm_email or not allowlist_file:
        return empty

    allowlist_dir = Path(allowlist_file).expanduser().parent
    if not allowlist_dir.is_dir():
        return empty

    try:
        candidates = sorted(allowlist_dir.glob("*.json"))
    except OSError:
        return empty

    apps: list[dict[str, Any]] = []
    is_admin = False
    for path in candidates:
        if path.name.startswith("."):
            continue
        key = path.stem.lower()
        if not _SUITE_APP_KEY_RE.match(key):
            continue
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, TypeError):
            continue
        if not isinstance(doc, dict):
            continue

        admins = {str(e).strip().lower() for e in (doc.get("admins") or []) if str(e).strip()}
        members = {str(e).strip().lower() for e in (doc.get("members") or []) if str(e).strip()}
        if norm_email not in admins and norm_email not in members:
            continue

        role = "admin" if norm_email in admins else "member"
        if role == "admin":
            is_admin = True

        url = derive_suite_app_url(clean_wake, key)
        if not url:
            continue

        meta = KNOWN_SUITE_APPS.get(key)
        apps.append(
            {
                "key": key,
                "name": meta["name"] if meta else key.replace("-", " ").title(),
                "url": url,
                "color_light": meta["color_light"] if meta else "#5c626b",
                "color_dark": meta["color_dark"] if meta else "#9aa3b2",
                "current": key == cur_key,
                "role": role,
                "_sort": (meta["order"] if meta else 999, key),
            }
        )

    apps.sort(key=lambda item: item["_sort"])
    for item in apps:
        item.pop("_sort", None)

    return {
        "suite_apps": apps,
        "wake_origin": clean_wake,
        "is_admin": is_admin,
    }
