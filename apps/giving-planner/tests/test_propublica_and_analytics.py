from __future__ import annotations

from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from app.analytics import compute_overview
from app.db import Database
from app.propublica import ProPublicaError, fetch_org_990, search_nonprofits


def test_propublica_search_and_990_parsing() -> None:
    mock_search_resp = MagicMock(status_code=200)
    mock_search_resp.json.return_value = {
        "organizations": [
            {
                "ein": 910000101,
                "strein": "91-0000101",
                "name": "MERIDIAN GLOBAL HEALTH FUND",
                "city": "Oakland",
                "state": "CA",
                "ntee_code": "Q33",
                "subseccd": 3,
            }
        ]
    }
    with patch("app.propublica.requests.get", return_value=mock_search_resp):
        hits = search_nonprofits("Meridian Global")
    assert len(hits) == 1
    assert hits[0]["ein"] == "910000101"
    assert hits[0]["ein_formatted"] == "91-0000101"

    mock_org_resp = MagicMock(status_code=200)
    mock_org_resp.json.return_value = {
        "organization": {
            "name": "MERIDIAN GLOBAL HEALTH FUND",
            "city": "Oakland",
            "state": "CA",
            "ntee_code": "Q33",
            "subseccd": 3,
        },
        "filings_with_data": [
            {
                "tax_prd_yr": 2025,
                "tax_prd": 202512,
                "formtype": 0,
                "totrevenue": 12_000_000,
                "totfuncexpns": 10_000_000,
                "totassetsend": 40_000_000,
                "totliabend": 5_000_000,
                "compnsatncurrofcr": 400_000,
                "pdf_url": "https://example.org/990.pdf",
            }
        ],
    }
    with patch("app.propublica.requests.get", return_value=mock_org_resp):
        res = fetch_org_990("91-0000101")
    assert res["ein"] == "910000101"
    assert len(res["filings"]) == 1
    f = res["filings"][0]
    assert f["net_assets_end_usd"] == 35_000_000.0
    # 35M / (10M / 12) = 42.0 months of reserves
    assert f["months_reserves"] == 42.0

    mock_404 = MagicMock(status_code=404)
    with patch("app.propublica.requests.get", return_value=mock_404):
        with pytest.raises(ProPublicaError) as exc_info:
            fetch_org_990("999999999")
    assert exc_info.value.status_code == 404


def test_analytics_pacing_cadence_reserves_and_portfolio_bridge(tmp_path: Path) -> None:
    db = Database(tmp_path / "giving.db")
    user = db.upsert_user(email="donor@example.com", name="Donor", picture="", role="admin")
    db.seed_sample_data(user["id"])

    ov = compute_overview(
        orgs=db.list_orgs(user["id"]),
        causes=db.list_causes(user["id"]),
        all_grants=db.list_grants(user["id"]),
        all_contributions=db.list_contributions(user["id"]),
        checkpoints=db.list_daf_checkpoints(user["id"]),
        slates=db.list_slates(user["id"]),
        settings=db.get_user_settings(user["id"]),
        portfolio_context={
            "found": True,
            "as_of_date": date.today().isoformat(),
            "total_investable_usd": 2_000_000.0,
            "legacy_value_usd": 450_000.0,
            "tax_buckets": [{"key": "taxable", "value_usd": 1_200_000.0}],
            "life_context": {"annual_spending_usd": 120_000.0},
        },
        timeframe="12m",
    )
    kpis = ov["kpis"]
    assert kpis["total_granted_usd"] > 0
    assert kpis["total_contributed_usd"] > 0
    assert kpis["avoided_gain_usd"] > 0
    assert kpis["est_total_tax_leverage_usd"] > kpis["est_deduction_savings_usd"]
    assert kpis["daf_balance_usd"] == 24850.0
    assert kpis["overdue_orgs_count"] >= 2
    assert ov["portfolio_bridge"]["found"] is True
    assert ov["portfolio_bridge"]["giving_pct_of_portfolio"] > 0

    # Check monthly cadence detected and high-reserve org flagged
    legacy = next(o for o in ov["organizations"] if "Legacy Wildlife" in o["name"])
    assert legacy["cadence"] == "monthly"
    assert any("High reserves" in fl for fl in legacy["flags"])
    assert any("Overdue" in fl for fl in legacy["flags"])


def test_estimated_date_contributions_excluded_from_monthly_bars_but_kept_in_kpis(tmp_path: Path) -> None:
    db = Database(tmp_path / "giving_est.db")
    user = db.upsert_user(email="donor@example.com", name="Donor", picture="", role="admin")
    org, _ = db.find_or_create_org(user["id"], name="Meridian Health Fund")
    db.create_grant(user["id"], org_id=org["id"], grant_date="2026-12-01", amount_usd=2000.0)
    db.create_contribution(
        user["id"],
        contrib_date="2026-12-24",
        raw_date="2001-01-01",
        date_estimated=True,
        symbol="ACME",
        shares=15.0,
        fmv_usd=45000.0,
    )
    ov = compute_overview(
        orgs=db.list_orgs(user["id"]),
        causes=db.list_causes(user["id"]),
        all_grants=db.list_grants(user["id"]),
        all_contributions=db.list_contributions(user["id"]),
        checkpoints=[],
        slates=[],
        settings=db.get_user_settings(user["id"]),
        timeframe="full_year",
        year=2026,
        reference_date=date(2026, 12, 25),
    )
    assert ov["kpis"]["total_contributed_usd"] == 45000.0
    assert ov["kpis"]["estimated_date_contribs"] == 1
    assert ov["kpis"]["estimated_date_contribs_usd"] == 45000.0
    dec_row = next(m for m in ov["monthly_trend"] if m["month"] == "2026-12")
    assert dec_row["granted_usd"] == 2000.0
    assert dec_row["contributed_usd"] == 0.0
