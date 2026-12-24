from __future__ import annotations

import sentry_sdk

from app.config import Settings


def init_sentry(settings: Settings) -> None:
    if not settings.sentry_backend_dsn:
        return
    sentry_sdk.init(
        dsn=settings.sentry_backend_dsn,
        environment=settings.sentry_environment,
        release=settings.sentry_release,
        traces_sample_rate=0.05,
        send_default_pii=False,
    )
