from __future__ import annotations

from pathlib import Path

from app.parsers import parse_giving_csv, scrub_text


def test_parse_schwab_daf_grants_csv_with_footer_and_quoted_names() -> None:
    csv_text = (
        "Requested Date,Status,Charity Name,Amount,Submitted By\n"
        '12/24/2026,Approved,Meridian Health Fund,"$2,000.00",Alex Donor\n'
        '12/01/2026,Approved,"Direct Relief, Inc.","$250.00",Alex Donor\n'
        '11/15/2026,Cancelled,Skipped Charity,"$100.00",Alex Donor\n'
        "\n\n"
        "Grant History for account ...000 as of 12/24/2026 20:04:27\n"
    )
    res = parse_giving_csv(csv_text, filename="grants.csv")
    assert res["detected_format"] == "schwab_daf_grants"
    assert res["as_of_date"] == "2026-12-24"
    assert len(res["grants"]) == 2
    assert res["grants"][0]["grant_date"] == "2026-12-01"
    assert res["grants"][0]["org_name"] == "Direct Relief, Inc."
    assert res["grants"][0]["amount_usd"] == 250.0
    assert res["grants"][1]["amount_usd"] == 2000.0
    # Donor PII not stored in memo/designation
    assert "Alex Donor" not in str(res["grants"])


def test_parse_schwab_daf_contributions_handles_2001_sentinel_date() -> None:
    csv_text = (
        "Requested Date,Status,Asset Source,Quantity,Symbol,Asset Description,Asset Type,Fair Market Value,Attributed to\n"
        '01/01/2001,Complete,Journal,15,ACME,ACME CORP,Security,"$4,957.71",Alex Donor\n'
        '01/01/2001,Complete,Journal,15,ACME,ACME CORP,Security,"$4,957.71",Alex Donor\n'
        '01/01/2001,Complete,Journal,14,ACME,ACME CORP,Security,"$5,322.86",Alex Donor\n'
        "\n\n"
        "Contribution History for account ...000 as of 12/24/2026 20:03:58\n"
    )
    res = parse_giving_csv(csv_text, filename="contributions.csv")
    assert res["detected_format"] == "schwab_daf_contributions"
    assert res["as_of_date"] == "2026-12-24"
    assert res["estimated_date_count"] == 3
    assert len(res["contributions"]) == 3
    assert len(res["warnings"]) == 1
    assert "01/01/2001" in res["warnings"][0]

    # Dates fall back to export as_of_date while marking date_estimated=True
    for c in res["contributions"]:
        assert c["contrib_date"] == "2026-12-24"
        assert c["raw_date"] == "2001-01-01"
        assert c["date_estimated"] is True
        assert c["symbol"] == "ACME"
        assert c["asset_kind"] == "stock"

    # Identical same-day/same-amount contributions get distinct occurrence-indexed fingerprints
    fps = [c["fingerprint"] for c in res["contributions"]]
    assert len(set(fps)) == 3

    # Re-parsing produces identical fingerprints (idempotent re-import)
    res2 = parse_giving_csv(csv_text, filename="contributions.csv")
    assert [c["fingerprint"] for c in res2["contributions"]] == fps


def test_parse_schwab_daf_positions_csv_with_trailing_commas() -> None:
    csv_text = (
        '"Positions for account DAF ...000 as of 11:04 PM ET, 2026/12/24"\n\n'
        '"Symbol","Description","Mkt Val (Market Value)","Price","Qty (Quantity)","Day Chng % (Day Change %)","Day Chng $ (Day Change $)","Asset Type",\n'
        '"SCBP1","TOTAL MARKET EQUITY INDEX POOL","$22,107.33","70.85","312.03","0.68%","$149.77","Mutual Fund",\n'
        '"Cash & Cash Investments","--","$0.00","--","--","0%","$0.00","Cash and Money Market",\n'
        '"Positions Total","","$22,107.33","--","--","0.68%","$149.77","--",\n'
    )
    res = parse_giving_csv(csv_text, filename="positions.csv")
    assert res["detected_format"] == "schwab_daf_positions"
    ckpt = res["checkpoint"]
    assert ckpt is not None
    assert ckpt["as_of_date"] == "2026-12-24"
    assert ckpt["balance_usd"] == 22107.33
    assert len(ckpt["holdings"]) == 2
    assert ckpt["holdings"][0]["symbol"] == "SCBP1"
    assert ckpt["holdings"][1]["symbol"] == "CASH"


def test_parse_schwab_brokerage_charitable_share_transfers() -> None:
    csv_text = (
        '"Date","Action","Symbol","Description","Quantity","Price","Fees & Comm","Amount"\n'
        '"10/15/2026","Journaled Shares","ACME","ACME CORP TO SCHWAB CHARITABLE","-15","$330.50","",""\n'
        '"10/10/2026","Buy","VTI","VANGUARD TOTAL STOCK","10","$280.00","","-$2,800.00"\n'
    )
    res = parse_giving_csv(csv_text, filename="brokerage.csv")
    assert res["detected_format"] == "schwab_brokerage_daf_transfers"
    assert len(res["contributions"]) == 1
    c = res["contributions"][0]
    assert c["contrib_date"] == "2026-10-15"
    assert c["date_estimated"] is False
    assert c["symbol"] == "ACME"
    assert c["shares"] == 15.0
    assert c["fmv_usd"] == 4957.50


def test_unrecognized_csv_and_column_map_and_custom_hook(tmp_path: Path, monkeypatch) -> None:
    weird_csv = "When,PayeeName,Dollars\n2026-09-01,Local Food Bank,350.00\n"
    unrec = parse_giving_csv(weird_csv)
    assert unrec["needs_mapping"] is True
    assert unrec["headers"] == ["When", "PayeeName", "Dollars"]

    mapped = parse_giving_csv(
        weird_csv,
        column_map={"entry_kind": "grant", "date": "When", "organization": "PayeeName", "amount": "Dollars"},
    )
    assert mapped["detected_format"] == "mapped_csv"
    assert len(mapped["grants"]) == 1
    assert mapped["grants"][0]["amount_usd"] == 350.0

    # Drop-in custom parser hook
    hook = tmp_path / "custom_parsers.py"
    hook.write_text(
        "CUSTOM_GIVING_DIALECTS = [{\n"
        "  'name': 'custom_daf',\n"
        "  'match': lambda cols: {'when', 'payeename', 'dollars'}.issubset(cols),\n"
        "  'parse_row': lambda r: {\n"
        "    'kind': 'grant', 'grant_date': r['when'], 'org_name': r['payeename'],\n"
        "    'amount_usd': float(r['dollars']), 'ein': '', 'channel': 'daf', 'status': 'paid',\n"
        "    'paid_date': '', 'designation': '', 'external_ref': '', 'memo': ''\n"
        "  }\n"
        "}]\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("GIVING_CUSTOM_PARSERS_FILE", str(hook))
    res_hook = parse_giving_csv(weird_csv)
    assert res_hook["detected_format"] == "custom:custom_daf"
    assert len(res_hook["grants"]) == 1


def test_scrub_text_redacts_pii() -> None:
    raw = "Acct 123456789012 contact alice@example.com 555-123-4567 SSN 123-45-6789 on 20261201"
    cleaned = scrub_text(raw)
    assert "alice@example.com" not in cleaned
    assert "555-123-4567" not in cleaned
    assert "123-45-6789" not in cleaned
    assert "123456789012" not in cleaned
    assert "****9012" in cleaned
    assert "20261201" in cleaned
