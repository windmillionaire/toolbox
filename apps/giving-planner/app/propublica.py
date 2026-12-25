from __future__ import annotations

import logging
from typing import Any

import requests

from app.db import format_ein, normalize_ein

logger = logging.getLogger("giving_planner.propublica")

PROPUBLICA_API_BASE = "https://projects.propublica.org/nonprofits/api/v2"
USER_AGENT = "PersonalToolbox-GivingPlanner/0.1 (nonprofit-990-research)"


class ProPublicaError(RuntimeError):
    def __init__(self, message: str, *, status_code: int = 502) -> None:
        super().__init__(message)
        self.status_code = status_code


def _to_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        return round(float(val), 2)
    except (TypeError, ValueError):
        return None


def _form_type_label(raw: Any) -> str:
    s = str(raw if raw is not None else "0").strip()
    return {"0": "990", "1": "990-EZ", "2": "990-PF"}.get(s, s or "990")


def search_nonprofits(query: str, *, state: str = "", limit: int = 12) -> list[dict[str, Any]]:
    """Search ProPublica Nonprofit Explorer API v2 by organization name or keyword (keyless)."""
    q = " ".join(str(query or "").split()).strip()
    if len(q) < 2:
        return []
    params: dict[str, Any] = {"q": q}
    if state.strip():
        params["state[id]"] = state.strip().upper()[:2]

    try:
        resp = requests.get(
            f"{PROPUBLICA_API_BASE}/search.json",
            params=params,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            timeout=10.0,
        )
    except requests.RequestException as exc:
        logger.warning("ProPublica search failed: %s", exc)
        raise ProPublicaError("Could not reach ProPublica Nonprofit Explorer API.", status_code=503) from exc

    if resp.status_code == 404:
        return []
    if resp.status_code != 200:
        raise ProPublicaError(
            f"ProPublica search returned HTTP {resp.status_code}.", status_code=502
        )

    try:
        data = resp.json()
    except ValueError as exc:
        raise ProPublicaError("ProPublica search returned invalid JSON.", status_code=502) from exc

    orgs = data.get("organizations") or []
    results: list[dict[str, Any]] = []
    for item in orgs[:limit]:
        if not isinstance(item, dict):
            continue
        ein = normalize_ein(item.get("ein") or item.get("strein"))
        if not ein:
            continue
        results.append(
            {
                "ein": ein,
                "ein_formatted": format_ein(ein),
                "name": str(item.get("name") or "").strip(),
                "city": str(item.get("city") or "").strip(),
                "state": str(item.get("state") or "").strip(),
                "ntee_code": str(item.get("ntee_code") or "").strip(),
                "subseccd": item.get("subseccd"),
                "score": item.get("score"),
            }
        )
    return results


def fetch_org_990(ein: str) -> dict[str, Any]:
    """Fetch organization metadata and multi-year IRS Form 990 filings from ProPublica API v2."""
    norm = normalize_ein(ein)
    if not norm:
        raise ProPublicaError("Valid 9-digit EIN is required for Form 990 lookup.", status_code=400)

    try:
        resp = requests.get(
            f"{PROPUBLICA_API_BASE}/organizations/{norm}.json",
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            timeout=12.0,
        )
    except requests.RequestException as exc:
        logger.warning("ProPublica 990 fetch failed for EIN %s: %s", norm, exc)
        raise ProPublicaError("Could not reach ProPublica Nonprofit Explorer API.", status_code=503) from exc

    if resp.status_code == 404:
        raise ProPublicaError(
            f"No IRS Form 990 record found on ProPublica for EIN {format_ein(norm)} "
            "(churches, foreign charities, or very new nonprofits may be exempt from filing Form 990).",
            status_code=404,
        )
    if resp.status_code != 200:
        raise ProPublicaError(
            f"ProPublica returned HTTP {resp.status_code} for EIN {format_ein(norm)}.",
            status_code=502,
        )

    try:
        payload = resp.json()
    except ValueError as exc:
        raise ProPublicaError("ProPublica returned invalid JSON.", status_code=502) from exc

    org_raw = payload.get("organization") or {}
    org_meta = {
        "ein": norm,
        "ein_formatted": format_ein(norm),
        "name": str(org_raw.get("name") or "").strip(),
        "city": str(org_raw.get("city") or "").strip(),
        "state": str(org_raw.get("state") or "").strip(),
        "ntee_code": str(org_raw.get("ntee_code") or "").strip(),
        "subseccd": org_raw.get("subseccd"),
        "ruling_date": str(org_raw.get("ruling_date") or "").strip(),
        "propublica_url": f"https://projects.propublica.org/nonprofits/organizations/{norm}",
    }

    filings_raw = payload.get("filings_with_data") or []
    filings: list[dict[str, Any]] = []
    for f in filings_raw[:6]:
        if not isinstance(f, dict):
            continue
        yr = f.get("tax_prd_yr")
        if not yr:
            prd = str(f.get("tax_prd") or "")
            if len(prd) >= 4 and prd[:4].isdigit():
                yr = int(prd[:4])
            else:
                continue

        rev = _to_float(f.get("totrevenue") if f.get("totrevenue") is not None else f.get("totrev"))
        exp = _to_float(f.get("totfuncexpns"))
        assets = _to_float(f.get("totassetsend"))
        liab = _to_float(f.get("totliabend"))
        net_assets = _to_float(f.get("netassetsend"))
        if net_assets is None and assets is not None and liab is not None:
            net_assets = round(assets - liab, 2)
        elif net_assets is None and assets is not None:
            net_assets = assets

        officer_comp = _to_float(f.get("compnsatncurrofcr"))
        # Note: ProPublica API extract always includes totfuncexpns/totrevenue/assets/liab/officer_comp;
        # functional program/admin/fundraising split may or may not be present depending on IRS extract schema.
        prog_exp = _to_float(f.get("totprgmexpns") or f.get("program_expenses"))
        admin_exp = _to_float(f.get("totmgmtexpns") or f.get("admin_expenses"))
        fund_exp = _to_float(f.get("totfundexpns") or f.get("fundraising_expenses"))

        months_reserves: float | None = None
        if net_assets is not None and exp is not None and exp > 0:
            months_reserves = round(net_assets / (exp / 12.0), 1)

        filings.append(
            {
                "tax_year": int(yr),
                "tax_prd": str(f.get("tax_prd") or f"{yr}12"),
                "form_type": _form_type_label(f.get("formtype")),
                "total_revenue_usd": rev,
                "total_expenses_usd": exp,
                "program_expenses_usd": prog_exp,
                "admin_expenses_usd": admin_exp,
                "fundraising_expenses_usd": fund_exp,
                "officer_comp_usd": officer_comp,
                "total_assets_end_usd": assets,
                "total_liabilities_end_usd": liab,
                "net_assets_end_usd": net_assets,
                "months_reserves": months_reserves,
                "pdf_url": str(f.get("pdf_url") or "").strip(),
                "raw": {
                    "tax_prd": f.get("tax_prd"),
                    "totcntrbgfts": f.get("totcntrbgfts"),
                    "totprgmrevnue": f.get("totprgmrevnue"),
                    "invstmntinc": f.get("invstmntinc"),
                    "pct_compnsatncurrofcr": f.get("pct_compnsatncurrofcr"),
                },
            }
        )

    return {"ein": norm, "org_meta": org_meta, "filings": filings}
