from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


def _csv_emails(raw: str | None) -> frozenset[str]:
    if not raw:
        return frozenset()
    return frozenset(item.strip().lower() for item in raw.split(",") if item.strip())


@dataclass(frozen=True)
class Settings:
    public_origin: str
    hub_title: str
    google_oauth_client_id: str
    app_secret_key: str
    super_admin_emails: frozenset[str]
    sync_token: str
    gcs_bucket: str
    gcs_object: str
    local_config_file: Path
    vm_project: str
    vm_zone: str
    vm_instance: str
    health_probe_timeout_sec: float = 2.0
    config_cache_ttl_sec: float = 30.0
    dev_bypass_email: str = ""
    gcs_feedback_object: str = "feedback.json"
    local_feedback_file: Path | None = None

    @property
    def effective_local_feedback_file(self) -> Path:
        if self.local_feedback_file is not None:
            return self.local_feedback_file
        return self.local_config_file.parent / "feedback.json"

    @property
    def secure_cookies(self) -> bool:
        return self.public_origin.startswith("https://")

    def is_super_admin(self, email: str) -> bool:
        return email.strip().lower() in self.super_admin_emails

    def validate_runtime(self) -> None:
        weak_keys = {"", "dev-insecure-change-me", "replace-me"}
        if self.secure_cookies and (
            self.app_secret_key in weak_keys or len(self.app_secret_key) < 16
        ):
            raise RuntimeError(
                "Refusing to start on HTTPS with a missing or default APP_SECRET_KEY. "
                'Generate one with: python3 -c "import secrets; print(secrets.token_hex(32))"'
            )
        if self.secure_cookies and self.dev_bypass_email:
            raise RuntimeError(
                "Refusing to start on HTTPS with WAKE_HUB_DEV_BYPASS_EMAIL enabled."
            )


def load_settings(root_dir: Path | None = None) -> Settings:
    root = (root_dir or Path(__file__).resolve().parents[1]).resolve()
    env_file = root / ".env"
    if env_file.is_file():
        load_dotenv(env_file, override=False)

    public_origin = os.environ.get("PUBLIC_ORIGIN", "http://127.0.0.1:8080").strip().rstrip("/")
    vm_project = (
        os.environ.get("VM_PROJECT") or os.environ.get("DEVBOX_PROJECT") or ""
    ).strip()
    vm_zone = (
        os.environ.get("VM_ZONE") or os.environ.get("DEVBOX_ZONE") or "us-central1-a"
    ).strip()
    vm_instance = (
        os.environ.get("VM_INSTANCE") or os.environ.get("DEVBOX_INSTANCE") or ""
    ).strip()
    local_config = Path(
        os.environ.get("LOCAL_CONFIG_FILE") or str(root / "data" / "apps.json")
    ).expanduser()
    local_feedback = Path(
        os.environ.get("LOCAL_FEEDBACK_FILE") or str(local_config.parent / "feedback.json")
    ).expanduser()

    return Settings(
        public_origin=public_origin,
        hub_title=os.environ.get("HUB_TITLE", "Wake Hub").strip() or "Wake Hub",
        google_oauth_client_id=os.environ.get("GOOGLE_OAUTH_CLIENT_ID", "").strip(),
        app_secret_key=os.environ.get("APP_SECRET_KEY", "dev-insecure-change-me").strip(),
        super_admin_emails=_csv_emails(os.environ.get("SUPER_ADMIN_EMAILS")),
        sync_token=os.environ.get("SYNC_TOKEN", "").strip(),
        gcs_bucket=os.environ.get("GCS_BUCKET", "").strip(),
        gcs_object=os.environ.get("GCS_OBJECT", "apps.json").strip() or "apps.json",
        gcs_feedback_object=(
            os.environ.get("GCS_FEEDBACK_OBJECT", "feedback.json").strip() or "feedback.json"
        ),
        local_config_file=local_config,
        local_feedback_file=local_feedback,
        vm_project=vm_project,
        vm_zone=vm_zone,
        vm_instance=vm_instance,
        health_probe_timeout_sec=float(
            os.environ.get("HEALTH_PROBE_TIMEOUT_SEC", "2.0") or "2.0"
        ),
        config_cache_ttl_sec=float(os.environ.get("CONFIG_CACHE_TTL_SEC", "30.0") or "30.0"),
        dev_bypass_email=os.environ.get("WAKE_HUB_DEV_BYPASS_EMAIL", "").strip().lower(),
    )
