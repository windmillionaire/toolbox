from __future__ import annotations

from pathlib import Path
from typing import Any

from app.db import Database
from app.market_data import (
    _NOMINAL_TAG_MAP,
    _REAL_TAG_MAP,
    MarketDataService,
    _parse_treasury_xml,
)
from app.prompts import build_advisor_prompt

_SAMPLE_NOMINAL_XML = b"""<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"
      xmlns:d="http://schemas.microsoft.com/ado/2007/08/dataservices"
      xmlns:m="http://schemas.microsoft.com/ado/2007/08/dataservices/metadata">
  <entry>
    <content type="application/xml">
      <m:properties>
        <d:NEW_DATE>2026-12-23T00:00:00</d:NEW_DATE>
        <d:BC_1MONTH>4.35</d:BC_1MONTH>
        <d:BC_2YEAR>4.86</d:BC_2YEAR>
        <d:BC_5YEAR>4.87</d:BC_5YEAR>
        <d:BC_10YEAR>5.03</d:BC_10YEAR>
      </m:properties>
    </content>
  </entry>
</feed>
"""

_SAMPLE_REAL_XML = b"""<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"
      xmlns:d="http://schemas.microsoft.com/ado/2007/08/dataservices"
      xmlns:m="http://schemas.microsoft.com/ado/2007/08/dataservices/metadata">
  <entry>
    <content type="application/xml">
      <m:properties>
        <d:NEW_DATE>2026-12-23T00:00:00</d:NEW_DATE>
        <d:TC_5YEAR>2.69</d:TC_5YEAR>
        <d:TC_10YEAR>2.86</d:TC_10YEAR>
      </m:properties>
    </content>
  </entry>
</feed>
"""


def test_treasury_xml_parsing_breakevens_and_advisor_prompt(tmp_path: Path) -> None:
    nom_date, nom = _parse_treasury_xml(_SAMPLE_NOMINAL_XML, _NOMINAL_TAG_MAP)
    assert nom_date == "2026-12-23"
    assert nom["2Y"] == 4.86
    assert nom["10Y"] == 5.03

    real_date, real = _parse_treasury_xml(_SAMPLE_REAL_XML, _REAL_TAG_MAP)
    assert real_date == "2026-12-23"
    assert real["5Y"] == 2.69
    assert real["10Y"] == 2.86

    db = Database(tmp_path / "mkt.db")
    svc = MarketDataService(db)
    calls: list[str] = []

    def fake_get_bytes(url: str, timeout: int = 8) -> bytes:
        calls.append(url)
        if "daily_treasury_real_yield_curve" in url:
            return _SAMPLE_REAL_XML
        return _SAMPLE_NOMINAL_XML

    svc._http_get_bytes = fake_get_bytes  # type: ignore[method-assign]
    curve = svc.get_treasury_yield_curve()
    assert curve["available"] is True
    assert curve["as_of_date"] == "2026-12-23"
    assert curve["breakeven_inflation_pct"]["5Y"] == 2.18
    assert curve["breakeven_inflation_pct"]["10Y"] == 2.17
    assert len(calls) == 2

    # Second call uses 6h memory cache
    curve2 = svc.get_treasury_yield_curve()
    assert curve2["as_of_date"] == "2026-12-23"
    assert len(calls) == 2

    prompt = build_advisor_prompt(
        user_message="Compare these Schwab bonds",
        overview={"total_value_usd": 100000.0, "leaf_allocations": [], "tax_buckets": [], "accounts": [], "holdings": [], "guardrails": []},
        policy={"drift_abs_threshold_pct": 3.0, "drift_rel_threshold_pct": 25.0},
        target_buckets=[],
        active_plan=None,
        client_context={},
        treasury_curve=curve,
    )
    assert "Official U.S. Treasury Benchmark Yields" in prompt
    assert "5Y: 2.69%" in prompt
    assert "10Y: 2.17%" in prompt


def test_tiingo_primary_provider_quotes_and_weekly_analytics(tmp_path: Path) -> None:
    db = Database(tmp_path / "tiingo.db")
    svc = MarketDataService(db, tiingo_api_key="test-tiingo-token")
    assert svc.primary_provider == "tiingo"

    weekly_rows = [
        {"date": f"2026-01-{d:02d}T00:00:00.000Z", "close": 280.0 + d * 1.1, "adjClose": 280.0 + d * 1.1}
        for d in range(1, 21)
    ]

    def fake_get_json(url: str, headers: dict[str, str], timeout: int = 8) -> Any:
        assert headers["Authorization"] == "Token test-tiingo-token"
        if "/iex/" in url:
            return [{"ticker": "VTI", "tngoLast": 312.45}]
        if "/tiingo/daily/VTI/prices" in url:
            return weekly_rows
        if "/tiingo/daily/VTI" in url:
            return {"ticker": "VTI", "name": "Vanguard Total Stock Market ETF"}
        if "/tiingo/daily/SWTSX/prices" in url:
            return [{"date": "2026-12-22T00:00:00.000Z", "close": 91.25, "adjClose": 91.25}]
        if "/tiingo/daily/SWTSX" in url:
            return {"ticker": "SWTSX", "name": "Schwab Total Stock Market Index Fund"}
        raise AssertionError(f"Unexpected Tiingo URL: {url}")

    svc._http_get_json = fake_get_json  # type: ignore[method-assign]
    # Refresh VTI (ETF on IEX + weekly returns + curated fallback profile) and SWTSX (mutual fund EOD close)
    res = svc.refresh_symbols(["VTI", "SWTSX", "91282C001"], force=True, include_analytics=True)
    assert "91282C001" not in res  # Bond CUSIP skipped!
    assert res["VTI"]["quote_price"] == 312.45
    assert res["VTI"]["name"] == "Vanguard Total Stock Market ETF"
    assert res["VTI"]["annual_vol_pct"] is not None
    assert len(res["VTI"]["returns"]) >= 15
    assert res["VTI"]["sector_weights"]  # Curated fallback profile preserved!
    assert res["SWTSX"]["quote_price"] == 91.25
    assert res["SWTSX"]["name"] == "Schwab Total Stock Market Index Fund"
