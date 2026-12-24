from __future__ import annotations

import asyncio
import os

import uvicorn

from app.artifact_server import create_artifact_app
from app.config import load_settings
from app.main import create_studio_app
from app.sentry_setup import init_sentry


async def main() -> None:
    settings = load_settings()
    settings.validate_runtime()
    init_sentry(settings)
    studio_port = int(os.environ.get("STUDIO_PORT", "8080"))
    artifact_port = int(os.environ.get("ARTIFACT_PORT", "8081"))

    studio_server = uvicorn.Server(
        uvicorn.Config(
            create_studio_app(settings),
            host="127.0.0.1",
            port=studio_port,
            log_level="info",
            proxy_headers=True,
            forwarded_allow_ips="127.0.0.1",
        )
    )
    artifact_server = uvicorn.Server(
        uvicorn.Config(
            create_artifact_app(settings),
            host="127.0.0.1",
            port=artifact_port,
            log_level="info",
            proxy_headers=True,
            forwarded_allow_ips="127.0.0.1",
        )
    )
    await asyncio.gather(studio_server.serve(), artifact_server.serve())


if __name__ == "__main__":
    asyncio.run(main())
