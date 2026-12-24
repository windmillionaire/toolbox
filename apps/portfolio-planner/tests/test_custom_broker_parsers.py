"""Tests for optional drop-in local brokerage CSV parser hooks (data/custom_broker_parsers.py)."""

from __future__ import annotations

from pathlib import Path

from app.privacy import parse_csv_statement


def test_custom_broker_parser_hook(tmp_path: Path, monkeypatch) -> None:
    hook = tmp_path / "custom_broker_parsers.py"
    hook.write_text(
        """
def parse_ibkr(raw_bytes, filename):
    text = raw_bytes.decode("utf-8", errors="replace")
    if "IBKR-CUSTOM-HEADER" not in text:
        return None
    return {
        "institution": "Interactive Brokers",
        "statement_date": "2026-12-20",
        "accounts": [
            {
                "name": "IBKR Individual",
                "account_number_mask": "****9999",
                "holdings": [
                    {"ticker": "VT", "name": "Vanguard Total World", "shares": 10.0, "price_usd": 120.0, "market_value_usd": 1200.0}
                ],
            }
        ],
        "warnings": [],
    }

CUSTOM_BROKER_CSV_PARSERS = [parse_ibkr]
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("PORTFOLIO_CUSTOM_PARSERS_FILE", str(hook))

    res = parse_csv_statement(b"IBKR-CUSTOM-HEADER\nVT,10,120\n", "ibkr.csv")
    assert res["institution"] == "Interactive Brokers"
    assert res["accounts"][0]["holdings"][0]["ticker"] == "VT"
