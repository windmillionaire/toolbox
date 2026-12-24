from __future__ import annotations

import os

import uvicorn

from app.config import load_settings
from app.main import create_portfolio_app
from app.sentry_setup import init_sentry


def main() -> None:
    settings = load_settings()
    settings.validate_runtime()
    init_sentry(settings)
    port = int(os.environ.get("PORTFOLIO_PORT", "8100"))
    uvicorn.run(
        create_portfolio_app(settings),
        host="127.0.0.1",
        port=port,
        log_level="info",
        proxy_headers=True,
        forwarded_allow_ips="127.0.0.1",
        timeout_graceful_shutdown=3,
    )


if __name__ == "__main__":
    main()
