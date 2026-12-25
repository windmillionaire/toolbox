from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import tempfile
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

logger = logging.getLogger("wake_hub.store")

APP_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
RESERVED_APP_KEYS = frozenset({"admin", "api", "internal", "static", "healthz", "auth", "feedback"})


class ConfigValidationError(ValueError):
    pass


class ConflictError(RuntimeError):
    pass


def normalize_email(raw: str) -> str:
    email = raw.strip().lower()
    if not email or not EMAIL_RE.match(email):
        raise ConfigValidationError(f"Invalid email address: {raw!r}")
    return email


def _validate_url(raw: str, field_name: str, *, strict: bool = True) -> str:
    url = raw.strip().rstrip("/")
    if not url:
        raise ConfigValidationError(
            f"{field_name} must be a valid https:// URL (or http://localhost for local dev)."
        )
    if any(ch.isspace() for ch in url):
        if strict:
            raise ConfigValidationError(f"{field_name} must not contain whitespace.")
        cleaned = re.sub(r"\s+", "", url).rstrip("/")
        logger.warning(
            "Stripped legacy whitespace from %s (%r -> %r)",
            field_name,
            url,
            cleaned,
        )
        url = cleaned
    parsed = urlparse(url)
    if parsed.scheme == "https" and parsed.netloc and parsed.hostname:
        return url
    if parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost"}:
        return url
    raise ConfigValidationError(
        f"{field_name} must be a valid https:// URL (or http://localhost for local dev)."
    )


MODEL_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
LIMIT_INT_KEYS = ("member_monthly_token_limit", "app_monthly_token_limit")
LIMIT_FLOAT_KEYS = ("member_monthly_usd_limit", "app_monthly_usd_limit")
MODEL_DEFAULT_KEYS = ("admin_chat", "admin_heavy", "member_chat", "member_heavy")


def _validate_limits(raw: Any, app_key: str) -> dict[str, int | float]:
    out: dict[str, int | float] = {
        "member_monthly_token_limit": 0,
        "member_monthly_usd_limit": 0.0,
        "app_monthly_token_limit": 0,
        "app_monthly_usd_limit": 0.0,
    }
    if raw is None or raw == {}:
        return out
    if not isinstance(raw, dict):
        raise ConfigValidationError(f"App {app_key!r} limits must be a JSON object.")
    for k in LIMIT_INT_KEYS:
        val = raw.get(k, 0)
        if val in (None, ""):
            val = 0
        try:
            num = int(val)
        except (TypeError, ValueError) as exc:
            raise ConfigValidationError(f"App {app_key!r} {k} must be a non-negative integer.") from exc
        if num < 0 or num > 10_000_000_000:
            raise ConfigValidationError(f"App {app_key!r} {k} out of valid range.")
        out[k] = num
    for k in LIMIT_FLOAT_KEYS:
        val = raw.get(k, 0.0)
        if val in (None, ""):
            val = 0.0
        try:
            num = round(float(val), 2)
        except (TypeError, ValueError) as exc:
            raise ConfigValidationError(f"App {app_key!r} {k} must be a non-negative number.") from exc
        if num < 0 or num > 100_000.0:
            raise ConfigValidationError(f"App {app_key!r} {k} out of valid range.")
        out[k] = num
    return out


def _validate_model_defaults(raw: Any, app_key: str) -> dict[str, str]:
    out: dict[str, str] = {k: "" for k in MODEL_DEFAULT_KEYS}
    if raw is None or raw == {}:
        return out
    if not isinstance(raw, dict):
        raise ConfigValidationError(f"App {app_key!r} model_defaults must be a JSON object.")
    for k in MODEL_DEFAULT_KEYS:
        val = str(raw.get(k) or "").strip()
        if val and not MODEL_ID_RE.match(val):
            raise ConfigValidationError(f"App {app_key!r} model_defaults.{k} has invalid model ID {val!r}.")
        out[k] = val
    return out


def _compact_limits(limits: dict[str, Any] | None) -> dict[str, int | float]:
    if not isinstance(limits, dict):
        return {}
    return {k: v for k, v in limits.items() if v and float(v) > 0}


def _compact_model_defaults(defaults: dict[str, Any] | None) -> dict[str, str]:
    if not isinstance(defaults, dict):
        return {}
    return {k: v for k, v in defaults.items() if isinstance(v, str) and v.strip()}


def validate_apps_payload(raw_apps: Any, *, strict: bool = True) -> dict[str, dict[str, Any]]:
    if not isinstance(raw_apps, dict):
        raise ConfigValidationError("'apps' must be a JSON object keyed by app slug.")
    if len(raw_apps) > 50:
        raise ConfigValidationError("At most 50 apps are supported.")

    cleaned: dict[str, dict[str, Any]] = {}
    for raw_key, entry in raw_apps.items():
        if not isinstance(raw_key, str):
            raise ConfigValidationError("App keys must be strings.")
        key = raw_key.strip().lower()
        if not APP_KEY_RE.match(key) or key in RESERVED_APP_KEYS:
            raise ConfigValidationError(
                f"Invalid app key {raw_key!r}. Use lowercase letters, digits, and hyphens."
            )
        if key in cleaned:
            raise ConfigValidationError(f"Duplicate app key: {key!r}")
        if not isinstance(entry, dict):
            raise ConfigValidationError(f"App {key!r} must be an object.")

        name = str(entry.get("name") or "").strip()
        if not name or len(name) > 80:
            raise ConfigValidationError(f"App {key!r} requires a name (1–80 characters).")

        description = str(entry.get("description") or "").strip()
        if len(description) > 240:
            raise ConfigValidationError(f"App {key!r} description must be 240 characters or less.")

        url = _validate_url(str(entry.get("url") or ""), f"App {key!r} url", strict=strict)
        raw_health = str(entry.get("health_url") or "").strip()
        health_url = (
            _validate_url(raw_health, f"App {key!r} health_url", strict=strict)
            if raw_health
            else f"{url}/healthz"
        )

        raw_admins = entry.get("admins", [])
        raw_members = entry.get("members", [])
        if not isinstance(raw_admins, list) or not isinstance(raw_members, list):
            raise ConfigValidationError(f"App {key!r} admins and members must be lists of emails.")

        admins = sorted({normalize_email(str(e)) for e in raw_admins if str(e).strip()})
        admin_set = set(admins)
        members = sorted(
            {
                normalize_email(str(e))
                for e in raw_members
                if str(e).strip() and normalize_email(str(e)) not in admin_set
            }
        )

        limits = _validate_limits(entry.get("limits"), key)
        model_defaults = _validate_model_defaults(entry.get("model_defaults"), key)

        cleaned[key] = {
            "name": name,
            "description": description,
            "url": url,
            "health_url": health_url,
            "admins": admins,
            "members": members,
            "limits": limits,
            "model_defaults": model_defaults,
        }

    return cleaned


def default_config_doc() -> dict[str, Any]:
    return {
        "version": 1,
        "updated_at": "",
        "updated_by": "",
        "apps": {},
    }


def _compute_etag(doc: dict[str, Any]) -> str:
    canonical = json.dumps(doc, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return f'"{hashlib.sha256(canonical).hexdigest()[:24]}"'


@dataclass(frozen=True)
class ConfigSnapshot:
    doc: dict[str, Any]
    generation: str
    etag: str

    @property
    def apps(self) -> dict[str, dict[str, Any]]:
        return self.doc["apps"]

    def role_for_app(self, app_key: str, email: str) -> str | None:
        entry = self.apps.get(app_key)
        if not entry:
            return None
        norm = email.strip().lower()
        if norm in entry["admins"]:
            return "admin"
        if norm in entry["members"]:
            return "member"
        return None

    def apps_for_user(self, email: str) -> list[dict[str, Any]]:
        norm = email.strip().lower()
        visible: list[dict[str, Any]] = []
        for key, entry in self.apps.items():
            if norm in entry["admins"]:
                role = "admin"
            elif norm in entry["members"]:
                role = "member"
            else:
                continue
            visible.append(
                {
                    "key": key,
                    "name": entry["name"],
                    "description": entry["description"],
                    "url": entry["url"],
                    "role": role,
                }
            )
        return visible

    def is_user_in_any_app(self, email: str) -> bool:
        norm = email.strip().lower()
        return any(
            norm in entry["admins"] or norm in entry["members"] for entry in self.apps.values()
        )

    def allowlists_payload(self) -> dict[str, Any]:
        apps_out: dict[str, dict[str, Any]] = {}
        for key, entry in self.apps.items():
            item: dict[str, Any] = {
                "admins": list(entry["admins"]),
                "members": list(entry["members"]),
            }
            compact_lim = _compact_limits(entry.get("limits"))
            if compact_lim:
                item["limits"] = compact_lim
            compact_mod = _compact_model_defaults(entry.get("model_defaults"))
            if compact_mod:
                item["model_defaults"] = compact_mod
            apps_out[key] = item
        return {
            "version": self.doc.get("version", 1),
            "updated_at": self.doc.get("updated_at", ""),
            "apps": apps_out,
        }


class AppConfigStore:
    """Stores canonical apps.json in GCS (with generation locking) or a local JSON file."""

    def __init__(
        self,
        *,
        gcs_bucket: str = "",
        gcs_object: str = "apps.json",
        local_path: Path | None = None,
        cache_ttl_sec: float = 30.0,
    ) -> None:
        self._gcs_bucket = gcs_bucket.strip()
        self._gcs_object = gcs_object.strip() or "apps.json"
        self._local_path = local_path
        self._cache_ttl_sec = max(0.0, cache_ttl_sec)
        self._lock = threading.Lock()
        self._cached: ConfigSnapshot | None = None
        self._cached_at: float = 0.0
        self._gcs_client: Any = None

    def _get_gcs_blob(self) -> Any:
        if self._gcs_client is None:
            from google.cloud import storage

            self._gcs_client = storage.Client()
        return self._gcs_client.bucket(self._gcs_bucket).blob(self._gcs_object)

    def _parse_doc(self, raw_bytes: bytes) -> dict[str, Any]:
        parsed = json.loads(raw_bytes.decode("utf-8"))
        if not isinstance(parsed, dict):
            raise ConfigValidationError("Config root must be a JSON object.")
        apps = validate_apps_payload(parsed.get("apps", {}), strict=False)
        return {
            "version": int(parsed.get("version", 1)),
            "updated_at": str(parsed.get("updated_at") or ""),
            "updated_by": str(parsed.get("updated_by") or ""),
            "apps": apps,
        }

    def _read_uncached(self) -> ConfigSnapshot:
        if self._gcs_bucket:
            from google.api_core.exceptions import NotFound

            blob = self._get_gcs_blob()
            try:
                raw = blob.download_as_bytes()
                generation = str(blob.generation or 0)
                doc = self._parse_doc(raw)
                return ConfigSnapshot(doc=doc, generation=generation, etag=_compute_etag(doc))
            except NotFound:
                doc = default_config_doc()
                return ConfigSnapshot(doc=doc, generation="0", etag=_compute_etag(doc))

        assert self._local_path is not None
        if not self._local_path.is_file():
            doc = default_config_doc()
            return ConfigSnapshot(doc=doc, generation="0", etag=_compute_etag(doc))
        raw = self._local_path.read_bytes()
        doc = self._parse_doc(raw)
        generation = hashlib.sha256(raw).hexdigest()[:16]
        return ConfigSnapshot(doc=doc, generation=generation, etag=_compute_etag(doc))

    def load(self, *, force_refresh: bool = False) -> ConfigSnapshot:
        with self._lock:
            now = time.monotonic()
            if (
                not force_refresh
                and self._cached is not None
                and (now - self._cached_at) < self._cache_ttl_sec
            ):
                return self._cached
            snap = self._read_uncached()
            self._cached = snap
            self._cached_at = now
            return snap

    def save(
        self,
        *,
        apps: Any,
        updated_by: str,
        expected_generation: str | None = None,
    ) -> ConfigSnapshot:
        cleaned_apps = validate_apps_payload(apps, strict=True)
        doc = {
            "version": 1,
            "updated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "updated_by": updated_by.strip().lower(),
            "apps": cleaned_apps,
        }
        payload = (json.dumps(doc, indent=2, sort_keys=True) + "\n").encode("utf-8")

        with self._lock:
            if self._gcs_bucket:
                from google.api_core.exceptions import PreconditionFailed

                blob = self._get_gcs_blob()
                kwargs: dict[str, Any] = {"content_type": "application/json"}
                if expected_generation is not None and expected_generation != "":
                    kwargs["if_generation_match"] = int(expected_generation)
                try:
                    blob.upload_from_string(payload, **kwargs)
                except PreconditionFailed as exc:
                    raise ConflictError(
                        "Configuration was modified by another request. Reload and try again."
                    ) from exc
                snap = ConfigSnapshot(
                    doc=doc,
                    generation=str(blob.generation or 0),
                    etag=_compute_etag(doc),
                )
            else:
                assert self._local_path is not None
                current = self._read_uncached()
                if (
                    expected_generation is not None
                    and expected_generation != ""
                    and expected_generation != current.generation
                ):
                    raise ConflictError(
                        "Configuration was modified by another request. Reload and try again."
                    )
                self._local_path.parent.mkdir(parents=True, exist_ok=True)
                fd, tmp_name = tempfile.mkstemp(
                    prefix=".apps.", suffix=".tmp", dir=str(self._local_path.parent)
                )
                try:
                    os.write(fd, payload)
                    os.fchmod(fd, 0o600)
                finally:
                    os.close(fd)
                os.replace(tmp_name, self._local_path)
                generation = hashlib.sha256(payload).hexdigest()[:16]
                snap = ConfigSnapshot(doc=doc, generation=generation, etag=_compute_etag(doc))

            self._cached = snap
            self._cached_at = time.monotonic()
            return snap
