from __future__ import annotations

from app.db import DEFAULT_TARGET_BUCKETS
from app.market_data import _is_quotable_symbol
from app.privacy import is_cusip_symbol, parse_csv_statement, scrub_pii, suggest_classification


def _sample_buckets() -> list[dict]:
    return [
        {
            "id": f"bkt_{b['slug']}",
            "parent_id": None,
            **b,
        }
        for b in DEFAULT_TARGET_BUCKETS
    ]


def test_pii_scrubber_masks_sensitive_fields_and_keeps_last_4() -> None:
    raw = (
        "Statement Date: 20251231\n"
        "Account Number: Z12-98765432\n"
        "SSN: 123-45-6789\n"
        "Routing Number: 021000021\n"
        "1234 Oak Valley Ave Apt 4B\n"
        "Contact: investor@example.com or (555) 234-5678\n"
        "VTI Shares: 100.00 Value: $28,500.00\n"
    )
    cleaned, counts = scrub_pii(raw)
    assert "123-45-6789" not in cleaned
    assert "[REDACTED-SSN]" in cleaned
    assert "98765432" not in cleaned
    assert "****5432" in cleaned
    assert "021000021" not in cleaned
    assert "investor@example.com" not in cleaned
    assert "234-5678" not in cleaned
    assert "1234 Oak Valley Ave" not in cleaned
    assert "20251231" in cleaned  # Dates must not be falsely scrubbed
    assert "$28,500.00" in cleaned
    assert counts["ssn"] == 1
    assert counts["account_numbers"] >= 1
    assert counts["emails"] == 1
    assert counts["phones"] == 1
    assert counts["addresses"] == 1


def test_parse_multi_account_fidelity_csv() -> None:
    csv_text = """Account Number,Account Name,Symbol,Description,Quantity,Last Price,Current Value,Cost Basis Total
Z12345678,Individual Brokerage,VTI,VANGUARD TOTAL STOCK MKT ETF,200,$300.00,"$60,000.00","$42,000.00"
Z12345678,Individual Brokerage,SPAXX**,FIDELITY GOVERNMENT MONEY MARKET,5000,$1.00,"$5,000.00","$5,000.00"
Z98765432,Roth IRA,VXUS,VANGUARD TOTAL INTL STOCK ETF,300,$60.00,"$18,000.00","$15,000.00"
"""
    parsed = parse_csv_statement(csv_text.encode("utf-8"), filename="Portfolio_Positions_2025-12-31.csv")
    assert parsed["parser_mode"] == "local_csv"
    assert len(parsed["accounts"]) == 2
    by_name = {a["account_name"]: a for a in parsed["accounts"]}

    tax = by_name["Individual Brokerage"]
    assert tax["institution"] == "Fidelity"
    assert tax["account_mask"] == "****5678"
    assert tax["tax_bucket"] == "taxable"
    assert tax["computed_total_usd"] == 65000.0
    assert len(tax["holdings"]) == 2
    spaxx = next(h for h in tax["holdings"] if h["ticker"] == "SPAXX")
    assert spaxx["is_cash"] is True

    roth = by_name["Roth IRA"]
    assert roth["account_mask"] == "****5432"
    assert roth["tax_bucket"] == "tax_free"
    assert roth["computed_total_usd"] == 18000.0


def test_parse_schwab_preamble_csv_with_reported_total() -> None:
    csv_text = """"Positions for account Individual ...9912 as of 12/31/2025"

"Symbol","Description","Quantity","Price","Market Value","Cost Basis"
"SWTSX","SCHWAB TOTAL STOCK MARKET INDEX","400","$90.00","$36,000.00","$28,000.00"
"Cash & Cash Investments","Cash & Cash Investments","","","$4,000.00","--"
"Account Total","","","","$40,000.00","$28,000.00"
"""
    parsed = parse_csv_statement(csv_text.encode("utf-8"), filename="schwab_positions.csv")
    assert len(parsed["accounts"]) == 1
    acc = parsed["accounts"][0]
    assert acc["institution"] == "Charles Schwab"
    assert acc["as_of_date"] == "2025-12-31"
    assert acc["computed_total_usd"] == 40000.0
    assert acc["reported_total_usd"] == 40000.0
    assert len(acc["holdings"]) == 2
    assert any(h["is_cash"] and h["market_value_usd"] == 4000.0 for h in acc["holdings"])


def test_suggest_classification_lookthrough_and_flyer() -> None:
    buckets = _sample_buckets()
    vt = suggest_classification("VT", "Vanguard Total World Stock ETF", False, buckets)
    assert len(vt["splits"]) == 2
    assert sum(s["weight_pct"] for s in vt["splits"]) == 100.0

    td = suggest_classification("VFIFX", "Vanguard Target Retirement 2050", False, buckets)
    assert td["asset_kind"] == "target_date"
    assert len(td["splits"]) == 3

    mu = suggest_classification("MU", "Micron Technology Inc", False, buckets)
    assert mu["asset_kind"] == "stock"
    assert mu["splits"][0]["bucket_id"] == "bkt_flyers"


def test_parse_schwab_all_accounts_csv_with_daf_skip_and_auto_rebalance() -> None:
    csv_text = """"Positions for All-Accounts as of 12/31/2025"

"Individual ...1111"
"Symbol","Description","Qty (Quantity)","Price","Mkt Val (Market Value)","Cost Basis"
"SCHV","SCHWAB US LARGE-CAP VALUE ETF","100","$80.00","$8,000.00","$6,000.00"
"Cash & Cash Investments","--","","","$2,000.00","--"
"Account Total","","","","$10,000.00","$6,000.00"

"Roth IRA ...2222"
"Symbol","Description","Qty (Quantity)","Price","Mkt Val (Market Value)","Cost Basis"
"AVUV","AVANTIS US SMALL CAP VALUE ETF","200","$100.00","$20,000.00","$15,000.00"
"Account Total","","","","$20,000.00","$15,000.00"

"Schwab Intelligent Portfolios ...3333"
"Symbol","Description","Qty (Quantity)","Price","Mkt Val (Market Value)","Cost Basis"
"SCHP","SCHWAB US TIPS ETF","300","$50.00","$15,000.00","$14,500.00"
"Account Total","","","","$15,000.00","$14,500.00"

"Schwab Charitable DAF ...4444"
"Symbol","Description","Qty (Quantity)","Price","Mkt Val (Market Value)","Cost Basis"
"SWTSX","SCHWAB TOTAL STOCK MARKET","100","$90.00","$9,000.00","$5,000.00"
"Account Total","","","","$9,000.00","$5,000.00"

"Positions Total","","","","$54,000.00","$40,500.00"
"""
    parsed = parse_csv_statement(csv_text.encode("utf-8"), filename="All-Accounts-Positions-2025-12-31.csv")
    assert len(parsed["accounts"]) == 4
    by_mask = {a["account_mask"]: a for a in parsed["accounts"]}

    indiv = by_mask["****1111"]
    assert indiv["institution"] == "Charles Schwab"
    assert indiv["as_of_date"] == "2025-12-31"
    assert indiv["tax_bucket"] == "taxable"
    assert indiv["is_auto_rebalancing"] is False
    assert indiv["include_in_import"] is True
    assert indiv["computed_total_usd"] == 10000.0
    assert indiv["reported_total_usd"] == 10000.0
    cash_row = next(h for h in indiv["holdings"] if h["is_cash"])
    assert cash_row["name"] == "Cash & Money Market"

    roth = by_mask["****2222"]
    assert roth["tax_bucket"] == "tax_free"
    assert roth["include_in_import"] is True

    robo = by_mask["****3333"]
    assert robo["is_auto_rebalancing"] is True
    assert robo["include_in_import"] is True
    assert robo["reported_total_usd"] == 15000.0

    daf = by_mask["****4444"]
    assert daf["include_in_import"] is False
    # Grand "Positions Total" ($54,000) must NOT clobber the last account's $9,000 reported total!
    assert daf["reported_total_usd"] == 9000.0


def test_suggest_classification_granular_factor_reit_tips_buckets() -> None:
    buckets = [
        {"id": "p_eq", "parent_id": None, "slug": "equities", "name": "Equities", "target_pct": 70.0, "proxy_tickers": []},
        {"id": "b_uslv", "parent_id": "p_eq", "slug": "us_large_value", "name": "US Large Cap Value", "target_pct": 7.0, "proxy_tickers": ["SCHV"]},
        {"id": "b_ussv", "parent_id": "p_eq", "slug": "us_small_value", "name": "US Small Cap Value", "target_pct": 7.0, "proxy_tickers": ["AVUV"]},
        {"id": "b_isv", "parent_id": "p_eq", "slug": "intl_small_value", "name": "Intl Small Cap Value", "target_pct": 6.3, "proxy_tickers": ["AVDV"]},
        {"id": "b_usreit", "parent_id": "p_eq", "slug": "us_reit", "name": "US REIT", "target_pct": 3.5, "proxy_tickers": ["SCHH"]},
        {"id": "b_glreit", "parent_id": "p_eq", "slug": "global_reit", "name": "Global REIT", "target_pct": 3.5, "proxy_tickers": ["VNQI"]},
        {"id": "p_bd", "parent_id": None, "slug": "bonds", "name": "Bonds", "target_pct": 30.0, "proxy_tickers": []},
        {"id": "b_tips", "parent_id": "p_bd", "slug": "tips", "name": "TIPS", "target_pct": 15.0, "proxy_tickers": ["SCHP"]},
        {"id": "b_it", "parent_id": "p_bd", "slug": "intermediate_treasuries", "name": "Intermediate-Term Treasuries", "target_pct": 7.5, "proxy_tickers": ["IEF"]},
        {"id": "b_st", "parent_id": "p_bd", "slug": "short_term_treasuries", "name": "Short-Term Treasuries", "target_pct": 7.5, "proxy_tickers": ["VGSH"]},
    ]
    assert suggest_classification("SCHV", "Schwab US Large Cap Value", False, buckets)["splits"][0]["bucket_id"] == "b_uslv"
    assert suggest_classification("AVUV", "Avantis US Small Cap Value", False, buckets)["splits"][0]["bucket_id"] == "b_ussv"
    assert suggest_classification("AVDV", "Avantis Intl Small Cap Value", False, buckets)["splits"][0]["bucket_id"] == "b_isv"
    assert suggest_classification("SCHH", "Schwab US REIT", False, buckets)["splits"][0]["bucket_id"] == "b_usreit"
    assert suggest_classification("VNQI", "Vanguard Global ex-US Real Estate", False, buckets)["splits"][0]["bucket_id"] == "b_glreit"
    assert suggest_classification("SCHP", "Schwab US TIPS ETF", False, buckets)["splits"][0]["bucket_id"] == "b_tips"
    assert suggest_classification("IEF", "iShares 7-10 Year Treasury", False, buckets)["splits"][0]["bucket_id"] == "b_it"
    assert suggest_classification("VGSH", "Vanguard Short-Term Treasury", False, buckets)["splits"][0]["bucket_id"] == "b_st"


def test_individual_treasury_cusips_classification_and_maturity_routing() -> None:
    assert is_cusip_symbol("91282C001") is True
    assert is_cusip_symbol("91282C002") is True
    assert is_cusip_symbol("SCHP") is False
    assert is_cusip_symbol("BRK.B") is False
    assert _is_quotable_symbol("91282C001") is False
    assert _is_quotable_symbol("SCHR") is True

    buckets = [
        {"id": "p_eq", "parent_id": None, "slug": "equities", "name": "Equities", "target_pct": 70.0, "proxy_tickers": []},
        {"id": "b_us", "parent_id": "p_eq", "slug": "us_large", "name": "US Large Cap", "target_pct": 70.0, "proxy_tickers": ["SCHX"]},
        {"id": "p_bd", "parent_id": None, "slug": "bonds", "name": "Bonds", "target_pct": 30.0, "proxy_tickers": []},
        {"id": "b_tips", "parent_id": "p_bd", "slug": "tips", "name": "TIPS", "target_pct": 15.0, "proxy_tickers": ["SCHP"]},
        {"id": "b_it", "parent_id": "p_bd", "slug": "intermediate_treasuries", "name": "Intermediate-Term Treasuries", "target_pct": 7.5, "proxy_tickers": ["SCHR"]},
        {"id": "b_st", "parent_id": "p_bd", "slug": "short_term_treasuries", "name": "Short-Term Treasuries", "target_pct": 7.5, "proxy_tickers": ["SCHO"]},
    ]
    # Short-dated Schwab truncated Treasury Note -> Short-Term Treasuries
    short_note = suggest_classification("91282C001", "US TREASU NT 4.000%10/27", False, buckets)
    assert short_note["asset_kind"] == "bond"
    assert short_note["splits"][0]["bucket_id"] == "b_st"

    # Intermediate-dated Schwab truncated Treasury Note -> Intermediate-Term Treasuries
    inter_note = suggest_classification("91282C002", "US TREASUR NT 3.5%09/32", False, buckets)
    assert inter_note["asset_kind"] == "bond"
    assert inter_note["splits"][0]["bucket_id"] == "b_it"

    # TIPS Treasury Note -> TIPS
    tips_note = suggest_classification("91282C003", "US TREASU II 1.75%01/34", False, buckets)
    assert tips_note["asset_kind"] == "bond"
    assert tips_note["splits"][0]["bucket_id"] == "b_tips"

    # Fallback cleanly to coarse 'bonds' bucket when only default buckets exist
    coarse = suggest_classification("91282C001", "US TREASU NT 4.000%10/27", False, _sample_buckets())
    assert coarse["asset_kind"] == "bond"
    assert coarse["splits"][0]["bucket_id"] == "bkt_bonds"


def test_parse_full_16col_schwab_single_account_csv_ignores_pct_of_acct_column() -> None:
    """Regression test: Schwab's '% of Acct (% of Account)' column must NOT split holdings into separate accounts!"""
    csv_text = """"Positions for Retirement ...4321 as of 03:05 PM ET, 2026/12/23"

"Symbol","Description","Qty (Quantity)","Price","Price Chng $ (Price Change $)","Price Chng % (Price Change %)","Mkt Val (Market Value)","Day Chng $ (Day Change $)","Day Chng % (Day Change %)","Cost Basis","Gain $ (Gain/Loss $)","Gain % (Gain/Loss %)","Reinvest?","Reinvest Capital Gains?","% of Acct (% of Account)","Security Type"
"DFAS","U.S. SMALL CAP PORTFOLIO-ETF CLASS SHARES","200","$75.00","+$0.10","+0.13%","$15,000.00","+$20.00","+0.13%","$10,000.00","+$5,000.00","+50.00%","Yes","Yes","30.00%","ETFs & Closed End Funds"
"DFEM","DIMENSIONAL EMERGING MARKETS CORE EQUITY 2 ETF","1000","$30.00","-$0.05","-0.17%","$30,000.00","-$50.00","-0.17%","$22,000.00","+$8,000.00","+36.36%","Yes","Yes","60.00%","ETFs & Closed End Funds"
"Cash & Cash Investments","--","--","--","--","--","$5,000.00","--","--","--","--","--","--","--","10.00%","Cash and Money Market"
"Account Total","","--","--","--","--","$50,000.00","-$30.00","-0.06%","$32,000.00","+$13,000.00","+40.63%","--","--","100%","--"
"""
    parsed = parse_csv_statement(csv_text.encode("utf-8"), filename="Retirement-Positions-2026-12-23-150503.csv")
    assert len(parsed["accounts"]) == 1
    acc = parsed["accounts"][0]
    assert acc["account_name"] == "Retirement"
    assert acc["account_mask"] == "****4321"
    assert acc["tax_bucket"] == "tax_deferred"
    assert acc["as_of_date"] == "2026-12-23"
    assert len(acc["holdings"]) == 3
    assert acc["computed_total_usd"] == 50000.0
    assert acc["reported_total_usd"] == 50000.0

    # Dimensional ETFs map straight to their granular sleeves
    buckets = [
        {"id": "b_uss", "parent_id": None, "slug": "us_small", "name": "US Small Cap", "target_pct": 50.0, "proxy_tickers": []},
        {"id": "b_em", "parent_id": None, "slug": "emerging_markets", "name": "Emerging Markets", "target_pct": 50.0, "proxy_tickers": []},
    ]
    assert suggest_classification("DFAS", "U.S. SMALL CAP PORTFOLIO-ETF CLASS SHARES", False, buckets)["splits"][0]["bucket_id"] == "b_uss"
    assert suggest_classification("DFEM", "DIMENSIONAL EMERGING MARKETS CORE EQUITY 2 ETF", False, buckets)["splits"][0]["bucket_id"] == "b_em"



