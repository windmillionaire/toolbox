"""Tests for privacy-safe CSV structure inspector and custom hook validation."""

from __future__ import annotations

import json
from pathlib import Path

from suite.customize import inspect_csv_structure, validate_custom_hooks


def test_inspect_csv_leaks_zero_merchants_amounts_or_account_numbers(tmp_path: Path) -> None:
    sample = tmp_path / "amex.csv"
    sample.write_text(
        "Date,Description,Card Member,Account #,Amount,Extended Details,Category\n"
        "12/01/2026,SUPER SECRET COFFEE SHOP #9941,JANE DOE,-12345,47.83,Secret memo 9876543210,Restaurant-Cafe\n"
        "12/03/2026,AUTOPAY PAYMENT - THANK YOU,JANE DOE,-12345,-1250.00,Online payment,Payment\n",
        encoding="utf-8",
    )
    report = inspect_csv_structure(sample)
    assert report["ok"] is True
    assert report["header_row_index"] == 0
    assert report["total_data_rows"] == 2
    assert report["detected_date_formats"] == {"MM/DD/YYYY": 2}
    assert report["amount_layout"] == "single_signed"
    assert report["amount_column_sign_counts"]["amount"] == {"positive": 1, "negative": 1}
    assert report["needs_custom_spending_parser"] is True

    # Ensure zero real descriptions, names, account digits, or amounts appear anywhere in output
    dumped = json.dumps(report)
    for sensitive in ("SUPER SECRET COFFEE", "JANE DOE", "9876543210", "47.83", "1250.00", "12345"):
        assert sensitive not in dumped


def test_validate_custom_hooks_handles_valid_and_invalid_modules(tmp_path: Path) -> None:
    spending_hook = tmp_path / "apps" / "spending-tracker" / "data" / "custom_parsers.py"
    spending_hook.parent.mkdir(parents=True)
    spending_hook.write_text(
        "CUSTOM_CSV_DIALECTS = [{'name': 'amex', 'match': lambda c: 'card member' in c, 'parse_row': lambda r: None}]\n",
        encoding="utf-8",
    )
    res = validate_custom_hooks(tmp_path, app_key="spending")
    assert res["ok"] is True
    assert res["hooks"]["spending"]["status"] == "ok"
    assert res["hooks"]["spending"]["parser_count"] == 1

    # Broken export shape caught
    spending_hook.write_text("CUSTOM_CSV_DIALECTS = 'not-a-list'\n", encoding="utf-8")
    res_bad = validate_custom_hooks(tmp_path, app_key="spending")
    assert res_bad["ok"] is False
    assert res_bad["hooks"]["spending"]["status"] == "error"


def test_inspect_csv_detects_schwab_daf_exports_without_leaking_pii(tmp_path: Path) -> None:
    grants_csv = tmp_path / "schwab_grants.csv"
    grants_csv.write_text(
        "Requested Date,Status,Charity Name,Amount,Submitted By\n"
        '12/01/2026,Approved,"Direct Cash Foundation","$1,250.00",Alex Donor\n',
        encoding="utf-8",
    )
    rep = inspect_csv_structure(grants_csv)
    assert rep["ok"] is True
    assert rep["builtin_matches"]["giving_planner"] == "schwab_daf_grants"
    dumped = json.dumps(rep)
    for sensitive in ("Direct Cash Foundation", "Alex Donor", "1,250.00"):
        assert sensitive not in dumped

    contribs_csv = tmp_path / "schwab_contribs.csv"
    contribs_csv.write_text(
        "Requested Date,Status,Asset Source,Quantity,Symbol,Asset Description,Asset Type,Fair Market Value,Attributed to\n"
        '01/01/2001,Complete,Journal,15,ACME,ACME CORP,Security,"$4,500.00",Alex Donor\n',
        encoding="utf-8",
    )
    rep_c = inspect_csv_structure(contribs_csv)
    assert rep_c["builtin_matches"]["giving_planner"] == "schwab_daf_contributions"
    assert "ACME CORP" not in json.dumps(rep_c)
