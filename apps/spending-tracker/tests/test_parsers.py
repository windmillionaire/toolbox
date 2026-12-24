from __future__ import annotations

from app.db import DEFAULT_CATEGORIES, new_id
from app.parsers import is_generic_rule_pattern, normalize_merchant, parse_transactions_csv, scrub_text


def _default_cats() -> list[dict]:
    return [{**c, "id": new_id("cat")} for c in DEFAULT_CATEGORIES]


def test_pii_scrubbing_and_merchant_normalization() -> None:
    scrubbed = scrub_text("ORIG CO NAME:ACME LLC ACCT 123456789012 CALL 555-123-4567 a@b.com SSN 123-45-6789")
    assert "123-45-6789" not in scrubbed
    assert "555-123-4567" not in scrubbed
    assert "a@b.com" not in scrubbed
    assert "123456789012" not in scrubbed
    assert "****9012" in scrubbed

    name, key = normalize_merchant("ORIG CO NAME:AMAZON WEB SERVICES ORIG ID:1234567890 DESC DATE:260301")
    assert key == "AMAZON WEB SERVICES"
    assert "Amazon" in name

    _, key2 = normalize_merchant("AMZN MKTP US*AB12CD34")
    assert key2 == "AMZN MKTP US"

    # Paper checks preserve their check numbers and generic rail patterns are blocked from saving rules
    cname, ckey = normalize_merchant("CHECK PAID #1042")
    assert cname == "Check #1042" and ckey == "CHECK 1042"
    assert is_generic_rule_pattern("CHECK PAID") is True
    assert is_generic_rule_pattern("Check #1042") is True
    assert is_generic_rule_pattern("ELECTRONIC WITHDRAWAL") is True
    assert is_generic_rule_pattern("ZELLE") is True
    assert is_generic_rule_pattern("CITYPROPTAX") is False
    assert is_generic_rule_pattern("APTRENT") is False

    # Chase Zelle payments to the same named person strip unique JPM99... confirmation IDs and group cleanly
    z1_name, z1_key = normalize_merchant("Zelle payment to Jane Doe JPM99ab1cd23")
    z2_name, z2_key = normalize_merchant("Zelle payment to Jane Doe JPM99xy4zw89")
    assert z1_key == z2_key == "ZELLE JANE DOE"
    assert z1_name == z2_name == "Zelle: Jane Doe"
    assert is_generic_rule_pattern(z1_key) is False

    # Star-prefixed product names like GOOGLE *CLOUD AB12CD keep "Cloud" while stripping the random code
    g_name, g_key = normalize_merchant("GOOGLE *CLOUD AB12CD")
    assert g_key == "GOOGLE CLOUD" and g_name == "Google Cloud"


def test_chase_checking_trailing_comma_transfers_taxes_and_opaque() -> None:
    cats = _default_cats()
    acct = {"id": "acc_p", "institution": "Chase", "account_type": "checking", "entity_scope": "personal"}
    csv_text = "\n".join(
        [
            "Details,Posting Date,Description,Amount,Type,Balance,Check or Slip #",
            "CREDIT,03/05/2026,CHARLES SCHWAB MONEYLINK TRANSFER,10000.00,ACH_CREDIT,25000.00,,",
            "DEBIT,03/08/2026,ONLINE TRANSFER TO BUSINESS LLC CHK 7734,-4000.00,ACCT_XFER,21000.00,,",
            "DEBIT,03/10/2026,PAYMENT TO CHASE CARD ENDING IN 8891,-2500.00,ACH_DEBIT,18500.00,,",
            "DEBIT,03/15/2026,IRS USATAXPYMT ESTIMATED TAX,-12000.00,ACH_DEBIT,6500.00,,",
            "CHECK,03/18/2026,CHECK #1042,-650.00,CHECK_PAID,5850.00,1042,",
            "DEBIT,03/19/2026,ZELLE PAYMENT TO JANE DOE,-300.00,QUICKPAY_DEBIT,5550.00,,",
            "DEBIT,03/20/2026,DUKE ENERGY ELECTRIC CO,-180.55,ACH_DEBIT,5369.45,,",
        ]
    )
    res = parse_transactions_csv(csv_text, account=acct, categories=cats, rules=[])
    assert res["detected_format"] == "chase_checking"
    assert len(res["parsed_rows"]) == 7

    by_desc = {r["raw_description"]: r for r in res["parsed_rows"]}
    assert by_desc["CHARLES SCHWAB MONEYLINK TRANSFER"]["flow_kind"] == "transfer"
    assert by_desc["CHARLES SCHWAB MONEYLINK TRANSFER"]["transfer_subtype"] == "schwab_draw"
    assert by_desc["ONLINE TRANSFER TO BUSINESS LLC CHK 7734"]["flow_kind"] == "transfer"
    assert by_desc["ONLINE TRANSFER TO BUSINESS LLC CHK 7734"]["transfer_subtype"] == "llc_funding"
    assert by_desc["PAYMENT TO CHASE CARD ENDING IN 8891"]["flow_kind"] == "transfer"
    assert by_desc["PAYMENT TO CHASE CARD ENDING IN 8891"]["transfer_subtype"] == "cc_payment"
    assert by_desc["IRS USATAXPYMT ESTIMATED TAX"]["flow_kind"] == "tax"
    assert by_desc["CHECK #1042"]["is_opaque"] is True

    # Schwab-style IRS Treasury refund with ellipsis dots must classify as tax (not income)
    irs_ref = parse_transactions_csv(
        "Date,Type,Check #,Description,Withdrawal,Deposit,RunningBalance\n"
        '04/15/2026,ACH,,"IRS TREAS ...310 TAX REF 041526 REF",,$4500.00,$25000.00\n',
        account={"id": "acc_sw", "institution": "Schwab", "account_type": "checking", "entity_scope": "personal"},
        categories=cats,
        rules=[],
    )
    assert len(irs_ref["parsed_rows"]) == 1
    assert irs_ref["parsed_rows"][0]["flow_kind"] == "tax"
    assert by_desc["CHECK #1042"]["check_number"] == "1042"
    assert by_desc["ZELLE PAYMENT TO JANE DOE"]["is_opaque"] is True
    assert by_desc["DUKE ENERGY ELECTRIC CO"]["flow_kind"] == "expense"
    assert by_desc["DUKE ENERGY ELECTRIC CO"]["category_id"] is not None


def test_chase_credit_card_categories_refunds_and_same_day_duplicate_preservation() -> None:
    cats = _default_cats()
    cat_by_id = {c["id"]: c["slug"] for c in cats}
    acct = {"id": "acc_cc", "institution": "Chase", "account_type": "credit_card", "entity_scope": "personal"}
    csv_text = "\n".join(
        [
            "Transaction Date,Post Date,Description,Category,Type,Amount,Memo",
            "04/02/2026,04/03/2026,BLUE BOTTLE COFFEE,Food & Drink,Sale,-6.50,",
            "04/02/2026,04/03/2026,BLUE BOTTLE COFFEE,Food & Drink,Sale,-6.50,",
            "04/05/2026,04/06/2026,DELTA AIR LINES,Travel,Return,210.00,",
            "04/10/2026,04/10/2026,AUTOMATIC PAYMENT - THANK,,Payment,3400.00,",
        ]
    )
    res = parse_transactions_csv(csv_text, account=acct, categories=cats, rules=[])
    assert res["detected_format"] == "chase_credit_card"
    rows = res["parsed_rows"]
    assert len(rows) == 4
    # Two identical same-day coffees must have DISTINCT occurrence-indexed fingerprints!
    # Unrecognized CC merchants stay uncategorized (keeping Chase's noisy source_category only as a hint for AI)
    coffees = [r for r in rows if "BLUE BOTTLE" in r["raw_description"]]
    assert len(coffees) == 2
    assert coffees[0]["tx_fingerprint"] != coffees[1]["tx_fingerprint"]
    assert coffees[0]["category_id"] is None
    assert coffees[0]["source_category"] == "Food & Drink"

    # Re-parsing identical CSV produces identical fingerprints (for dedup on overlapping imports)
    res2 = parse_transactions_csv(csv_text, account=acct, categories=cats, rules=[])
    assert {r["tx_fingerprint"] for r in res["parsed_rows"]} == {r["tx_fingerprint"] for r in res2["parsed_rows"]}

    refund = next(r for r in rows if "DELTA" in r["raw_description"])
    assert refund["flow_kind"] == "refund"
    assert cat_by_id[refund["category_id"]] == "travel"

    pmt = next(r for r in rows if "AUTOMATIC PAYMENT" in r["raw_description"])
    assert pmt["flow_kind"] == "transfer"
    assert pmt["transfer_subtype"] == "cc_payment"


def test_schwab_checking_and_brokerage_cash_parsers() -> None:
    cats = _default_cats()
    acct_chk = {"id": "acc_sw", "institution": "Schwab", "account_type": "checking", "entity_scope": "personal"}
    schwab_chk_csv = "\n".join(
        [
            '"Transactions for account Checking ****3055"',
            "",
            "Date,Status,Type,CheckNumber,Description,Withdrawal,Deposit,RunningBalance",
            "05/01/2026,Pending,ACH,,PENDING ITEM,$50.00,,$9950.00",
            "05/02/2026,Posted,ACH,,CHASE PERSONAL CHK TRANSFER,$8000.00,,$10000.00",
            "05/04/2026,Posted,DEBIT,,WHOLE FOODS MARKET,$142.30,,$9857.70",
        ]
    )
    r_chk = parse_transactions_csv(schwab_chk_csv, account=acct_chk, categories=cats, rules=[])
    assert r_chk["detected_format"] == "schwab_checking"
    assert r_chk["rows_skipped"] == 1
    assert len(r_chk["parsed_rows"]) == 2
    xfer = next(r for r in r_chk["parsed_rows"] if "CHASE" in r["raw_description"])
    assert xfer["flow_kind"] == "transfer"
    assert xfer["transfer_subtype"] == "schwab_draw"
    assert xfer["amount_usd"] == -8000.0

    acct_brk = {"id": "acc_swb", "institution": "Schwab", "account_type": "brokerage_cash", "entity_scope": "personal"}
    schwab_brk_csv = "\n".join(
        [
            '"Transactions for account Schwab One ****1234"',
            "Date,Action,Symbol,Description,Quantity,Price,Fees & Comm,Amount",
            "05/01/2026,Buy,VTI,VANGUARD TOTAL STOCK MARKET,10,$280.00,,-$2800.00",
            "05/02/2026,MoneyLink Transfer,,CHASE CHECKING TRANSFER,,,,-$5000.00",
        ]
    )
    r_brk = parse_transactions_csv(schwab_brk_csv, account=acct_brk, categories=cats, rules=[])
    assert r_brk["detected_format"] == "schwab_brokerage_cash"
    assert r_brk["rows_skipped"] == 1
    assert len(r_brk["parsed_rows"]) == 1
    assert r_brk["parsed_rows"][0]["transfer_subtype"] == "schwab_draw"


def test_llc_account_uses_llc_hints_and_leaves_unknown_vendor_uncategorized() -> None:
    cats = _default_cats()
    cat_by_id = {c["id"]: c["slug"] for c in cats}
    acct = {"id": "acc_llc", "institution": "Chase", "account_type": "checking", "entity_scope": "llc"}
    csv_text = "\n".join(
        [
            "Details,Posting Date,Description,Amount,Type,Balance,Check or Slip #",
            "DEBIT,06/01/2026,ORIG CO NAME:ANTHROPIC API,-500.00,ACH_DEBIT,9500.00,",
            "DEBIT,06/03/2026,ORIG CO NAME:MYSTERY WIDGET FOUNDRY LLC,-1250.00,ACH_DEBIT,8250.00,",
            "CREDIT,06/04/2026,ONLINE TRANSFER FROM PERSONAL CHK 4120,4000.00,ACCT_XFER,12250.00,",
        ]
    )
    res = parse_transactions_csv(csv_text, account=acct, categories=cats, rules=[])
    by_desc = {r["raw_description"]: r for r in res["parsed_rows"]}
    assert cat_by_id[by_desc["ORIG CO NAME:ANTHROPIC API"]["category_id"]] == "llc_software"
    assert by_desc["ORIG CO NAME:MYSTERY WIDGET FOUNDRY LLC"]["category_id"] is None
    assert by_desc["ORIG CO NAME:MYSTERY WIDGET FOUNDRY LLC"]["categorized_by"] == "uncategorized"
    assert by_desc["ONLINE TRANSFER FROM PERSONAL CHK 4120"]["transfer_subtype"] == "llc_funding"
