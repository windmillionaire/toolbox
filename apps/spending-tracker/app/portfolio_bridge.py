from __future__ import annotations

import logging
from typing import Any

import requests

from app.config import Settings

logger = logging.getLogger("spending_tracker.portfolio_bridge")


def fetch_portfolio_context(settings: Settings, email: str) -> dict[str, Any]:
    """Read-only localhost fetch of the user's Portfolio Planner summary. Degrades gracefully."""
    url = (settings.portfolio_bridge_url or "").strip()
    token = (settings.portfolio_bridge_token or "").strip()
    if not url or not token:
        return {
            "configured": False,
            "connected": False,
            "found": False,
            "reason": "Portfolio Planner bridge is not configured.",
        }

    try:
        resp = requests.get(
            url,
            params={"email": email.strip().lower()},
            headers={"Authorization": f"Bearer {token}"},
            timeout=3.0,
        )
        if resp.status_code != 200:
            logger.warning("Portfolio bridge HTTP %s for %s", resp.status_code, email)
            return {
                "configured": True,
                "connected": False,
                "found": False,
                "reason": f"Portfolio Planner returned HTTP {resp.status_code}.",
            }
        data = resp.json()
        if not isinstance(data, dict) or not data.get("found"):
            return {
                "configured": True,
                "connected": True,
                "found": False,
                "reason": "No matching user data found in Portfolio Planner yet.",
            }
        return {
            "configured": True,
            "connected": True,
            "found": True,
            **data,
        }
    except Exception as exc:
        logger.warning("Portfolio bridge unreachable: %s", exc)
        return {
            "configured": True,
            "connected": False,
            "found": False,
            "reason": "Portfolio Planner is currently unreachable.",
        }
