"""Tests for optional drop-in local bank CSV parser hooks (data/custom_parsers.py)."""

from __future__ import annotations

from pathlib import Path

from app.parsers import parse_transactions_csv


def test_custom_bank_parser_dialect_and_hints(tmp_path: Path, monkeypatch) -> None:
    hook = tmp_path / "custom_parsers.py"
    hook.write_text(
        """
import re
from app.parsers import parse_date, parse_money

def _match_amex(cols):
    return {"date", "description", "card member", "amount"}.issubset(cols)

def _parse_amex(rec):
    d = parse_date(rec.get("date", ""))
    a = parse_money(rec.get("amount"))
    if not d or a is None:
        return None
    return {
        "tx_date": d,
        "posted_date": d,
        "raw_description": rec.get("description", ""),
        "amount_usd": round(-a, 2),
        "source_category": rec.get("category", ""),
        "source_type": "",
        "memo": "",
        "check_number": "",
    }

CUSTOM_CSV_DIALECTS = [{"name": "amex_test", "match": _match_amex, "parse_row": _parse_amex}]
CUSTOM_NOISE_PREFIXES = [r"^APLPAY\\s+"]
CUSTOM_TRANSFER_PATTERNS = [re.compile(r"(?i)\\bamex\\s+epayment\\b")]
CUSTOM_MERCHANT_HINTS = {"personal": [(re.compile(r"(?i)\\blocal\\s+roasters\\b"), "dining")]}
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("SPENDING_CUSTOM_PARSERS_FILE", str(hook))

    csv_text = (
        "Date,Description,Card Member,Amount,Category\n"
        "12/01/2026,APLPAY LOCAL ROASTERS,ALICE,12.50,Dining\n"
        "12/05/2026,AMEX EPAYMENT,ALICE,-500.00,Payment\n"
    )
    account = {"id": "acc_1", "entity_scope": "personal", "account_type": "credit_card", "institution": "Amex"}
    categories = [{"id": "cat_dining", "slug": "dining", "name": "Dining", "entity_scope": "personal"}]

    parsed = parse_transactions_csv(csv_text, account=account, categories=categories, rules=[])
    assert parsed["detected_format"] == "custom:amex_test"
    rows = {r["raw_description"]: r for r in parsed["parsed_rows"]}
    coffee = rows["APLPAY LOCAL ROASTERS"]
    assert coffee["amount_usd"] == -12.50
    assert coffee["merchant_name"] == "Local Roasters"
    assert coffee["category_id"] == "cat_dining"
    assert coffee["flow_kind"] == "expense"

    pay = rows["AMEX EPAYMENT"]
    assert pay["amount_usd"] == 500.00
    assert pay["flow_kind"] == "transfer"
