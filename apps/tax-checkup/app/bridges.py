from __future__ import annotations

import logging
from typing import Any

import requests

from app.config import Settings

logger = logging.getLogger("tax_checkup.bridges")


def _fetch_bridge(
    *,
    name: str,
    url: str,
    token: str,
    email: str,
    tax_year: int | None = None,
) -> dict[str, Any]:
    clean_url = (url or "").strip()
    clean_tok = (token or "").strip()
    if not clean_url or not clean_tok:
        return {
            "name": name,
            "configured": False,
            "connected": False,
            "found": False,
            "reason": f"{name} bridge is not configured.",
        }

    params: dict[str, Any] = {"email": email.strip().lower()}
    if tax_year is not None:
        params["tax_year"] = int(tax_year)

    try:
        resp = requests.get(
            clean_url,
            params=params,
            headers={"Authorization": f"Bearer {clean_tok}"},
            timeout=2.5,
        )
        if resp.status_code != 200:
            logger.warning("%s bridge HTTP %s for %s", name, resp.status_code, email)
            return {
                "name": name,
                "configured": True,
                "connected": False,
                "found": False,
                "reason": f"{name} returned HTTP {resp.status_code}.",
            }
        data = resp.json()
        if not isinstance(data, dict) or not data.get("found"):
            return {
                "name": name,
                "configured": True,
                "connected": True,
                "found": False,
                "reason": f"No matching user data found in {name} yet.",
            }
        return {"name": name, "configured": True, "connected": True, "found": True, **data}
    except Exception as exc:
        logger.warning("%s bridge unreachable: %s", name, exc)
        return {
            "name": name,
            "configured": True,
            "connected": False,
            "found": False,
            "reason": f"{name} is currently unreachable.",
        }


def fetch_all_bridges(settings: Settings, email: str, tax_year: int) -> dict[str, dict[str, Any]]:
    """Read-only localhost fetch of sibling Portfolio, Giving, and Spending summaries."""
    return {
        "portfolio": _fetch_bridge(
            name="Portfolio Planner",
            url=settings.portfolio_bridge_url,
            token=settings.portfolio_bridge_token,
            email=email,
            tax_year=None,
        ),
        "giving": _fetch_bridge(
            name="Giving Planner",
            url=settings.giving_bridge_url,
            token=settings.giving_bridge_token,
            email=email,
            tax_year=tax_year,
        ),
        "spending": _fetch_bridge(
            name="Spending Tracker",
            url=settings.spending_bridge_url,
            token=settings.spending_bridge_token,
            email=email,
            tax_year=tax_year,
        ),
    }
