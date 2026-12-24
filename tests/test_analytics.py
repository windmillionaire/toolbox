from __future__ import annotations

from app.analytics import compute_overview
from app.db import DEFAULT_CATEGORIES, new_id


def test_overview_baseline_vs_oneoff_taxes_entity_split_and_transfer_pair_dedup() -> None:
    cats = [{**c, "id": new_id("cat")} for c in DEFAULT_CATEGORIES]
    cat_id = {c["slug"]: c["id"] for c in cats}
    accounts = [
        {"id": "a_pchk", "name": "Chase Personal", "entity_scope": "personal", "notes": ""},
        {"id": "a_llc", "name": "Chase LLC", "entity_scope": "llc", "notes": ""},
        {"id": "a_sw", "name": "Schwab Checking", "entity_scope": "personal", "notes": ""},
    ]

    txs = [
        # Personal baseline expense ($1,000) + refund ($100) => $900 net baseline
        {"id": "t1", "account_id": "a_pchk", "account_name": "Chase Personal", "tx_date": "2026-03-05", "raw_description": "WHOLE FOODS", "merchant_name": "Whole Foods", "merchant_key": "WHOLE FOODS", "amount_usd": -1000.0, "flow_kind": "expense", "transfer_subtype": "", "entity_scope": "personal", "category_id": cat_id["groceries"], "is_one_off": False, "is_opaque": False, "triage_reviewed": True},
        {"id": "t2", "account_id": "a_pchk", "account_name": "Chase Personal", "tx_date": "2026-03-08", "raw_description": "WHOLE FOODS REFUND", "merchant_name": "Whole Foods", "merchant_key": "WHOLE FOODS", "amount_usd": 100.0, "flow_kind": "refund", "transfer_subtype": "", "entity_scope": "personal", "category_id": cat_id["groceries"], "is_one_off": False, "is_opaque": False, "triage_reviewed": True},
        # Personal one-off ($5,000)
        {"id": "t3", "account_id": "a_pchk", "account_name": "Chase Personal", "tx_date": "2026-03-10", "raw_description": "APEX ROOFING", "merchant_name": "Apex Roofing", "merchant_key": "APEX ROOFING", "amount_usd": -5000.0, "flow_kind": "expense", "transfer_subtype": "", "entity_scope": "personal", "category_id": cat_id["home"], "is_one_off": True, "is_opaque": False, "triage_reviewed": True},
        # LLC expense ($4,000)
        {"id": "t4", "account_id": "a_llc", "account_name": "Chase LLC", "tx_date": "2026-03-12", "raw_description": "AWS", "merchant_name": "AWS", "merchant_key": "AWS", "amount_usd": -4000.0, "flow_kind": "expense", "transfer_subtype": "", "entity_scope": "llc", "category_id": cat_id["llc_software"], "is_one_off": False, "is_opaque": False, "triage_reviewed": True},
        # Tax payment ($10,000) + Tax refund (+$2,500) => $7,500 net taxes, tracked separately from living spend!
        {"id": "t5", "account_id": "a_pchk", "account_name": "Chase Personal", "tx_date": "2026-03-15", "raw_description": "IRS USATAXPYMT", "merchant_name": "IRS", "merchant_key": "IRS", "amount_usd": -10000.0, "flow_kind": "tax", "transfer_subtype": "", "entity_scope": "personal", "category_id": None, "is_one_off": False, "is_opaque": False, "triage_reviewed": True},
        {"id": "t5b", "account_id": "a_sw", "account_name": "Schwab Checking", "tx_date": "2026-03-28", "raw_description": "IRS TREAS ...310 TAX REF", "merchant_name": "IRS Refund", "merchant_key": "IRS REFUND", "amount_usd": 2500.0, "flow_kind": "tax", "transfer_subtype": "", "entity_scope": "personal", "category_id": None, "is_one_off": False, "is_opaque": False, "triage_reviewed": True},
        # Matched Schwab -> Chase draw ($12,000) imported in BOTH Schwab and Chase CSVs (must count ONCE!)
        {"id": "t6", "account_id": "a_sw", "account_name": "Schwab Checking", "tx_date": "2026-03-01", "raw_description": "CHASE TRANSFER", "merchant_name": "Chase", "merchant_key": "CHASE", "amount_usd": -12000.0, "flow_kind": "transfer", "transfer_subtype": "schwab_draw", "entity_scope": "personal", "category_id": None, "is_one_off": False, "is_opaque": False, "triage_reviewed": True},
        {"id": "t7", "account_id": "a_pchk", "account_name": "Chase Personal", "tx_date": "2026-03-03", "raw_description": "SCHWAB TRANSFER", "merchant_name": "Schwab", "merchant_key": "SCHWAB", "amount_usd": 12000.0, "flow_kind": "transfer", "transfer_subtype": "schwab_draw", "entity_scope": "personal", "category_id": None, "is_one_off": False, "is_opaque": False, "triage_reviewed": True},
        # Matched Personal -> LLC funding ($4,200) imported in BOTH accounts (must count ONCE!)
        {"id": "t8", "account_id": "a_pchk", "account_name": "Chase Personal", "tx_date": "2026-03-04", "raw_description": "XFER TO LLC", "merchant_name": "LLC Transfer", "merchant_key": "LLC XFER", "amount_usd": -4200.0, "flow_kind": "transfer", "transfer_subtype": "llc_funding", "entity_scope": "personal", "category_id": None, "is_one_off": False, "is_opaque": False, "triage_reviewed": True},
        {"id": "t9", "account_id": "a_llc", "account_name": "Chase LLC", "tx_date": "2026-03-04", "raw_description": "XFER FROM PERSONAL", "merchant_name": "Personal Transfer", "merchant_key": "PERS XFER", "amount_usd": 4200.0, "flow_kind": "transfer", "transfer_subtype": "llc_funding", "entity_scope": "llc", "category_id": None, "is_one_off": False, "is_opaque": False, "triage_reviewed": True},
        # Direct Brokerage -> LLC funding ($5,000) counts in BOTH Net Brokerage Draw (LLC slice) and Net LLC Funding!
        {"id": "t9b", "account_id": "a_llc", "account_name": "Chase LLC", "tx_date": "2026-03-06", "raw_description": "ORIG CO NAME:SCHWAB BROKERAGE", "merchant_name": "Schwab Brokerage", "merchant_key": "SCHWAB BROKERAGE", "amount_usd": 5000.0, "flow_kind": "transfer", "transfer_subtype": "schwab_draw", "entity_scope": "llc", "category_id": None, "is_one_off": False, "is_opaque": False, "triage_reviewed": True},
        # Large opaque Check ($600) uncategorized -> must surface in triage
        {"id": "t10", "account_id": "a_pchk", "account_name": "Chase Personal", "tx_date": "2026-03-20", "raw_description": "CHECK #1099", "merchant_name": "Check #1099", "merchant_key": "CHECK 1099", "amount_usd": -600.0, "flow_kind": "expense", "transfer_subtype": "", "entity_scope": "personal", "category_id": None, "is_one_off": False, "is_opaque": True, "triage_reviewed": False},
        # Small opaque ATM ($60 < $250 threshold), already categorized -> must NOT clutter triage
        {"id": "t11", "account_id": "a_pchk", "account_name": "Chase Personal", "tx_date": "2026-03-21", "raw_description": "ATM WITHDRAWAL", "merchant_name": "ATM", "merchant_key": "ATM", "amount_usd": -60.0, "flow_kind": "expense", "transfer_subtype": "", "entity_scope": "personal", "category_id": cat_id["misc"], "is_one_off": False, "is_opaque": True, "triage_reviewed": False},
    ]

    ov = compute_overview(
        all_transactions=txs,
        accounts=accounts,
        categories=cats,
        user_settings={"opaque_threshold_usd": 250.0},
        scope="combined",
        timeframe="12m",
    )

    # Combined baseline: $900 personal groceries + $4,000 LLC AWS + $600 check + $60 ATM = $5,560
    assert ov["kpis"]["baseline_spend_usd"] == 5560.0
    assert ov["kpis"]["one_off_spend_usd"] == 5000.0
    assert ov["kpis"]["total_spend_usd"] == 10560.0
    assert ov["kpis"]["taxes_usd"] == 7500.0
    assert ov["kpis"]["taxes_paid_gross_usd"] == 10000.0
    assert ov["kpis"]["tax_refunds_usd"] == 2500.0
    # Deduped cross-account transfers + direct Brokerage -> LLC funding
    assert ov["kpis"]["net_schwab_draw_usd"] == 17000.0
    assert ov["kpis"]["schwab_draws_personal_usd"] == 12000.0
    assert ov["kpis"]["schwab_draws_llc_usd"] == 5000.0
    assert ov["kpis"]["net_llc_funding_usd"] == 9200.0
    assert ov["kpis"]["llc_from_brokerage_usd"] == 5000.0
    assert ov["kpis"]["llc_from_personal_usd"] == 4200.0
    # Personal vs LLC split
    assert ov["entity_split"]["personal"]["baseline_usd"] == 1560.0
    assert ov["entity_split"]["personal"]["one_off_usd"] == 5000.0
    assert ov["entity_split"]["llc"]["total_usd"] == 4000.0
    # Triage contains ONLY the $600 check, NOT the $60 categorized ATM
    assert ov["triage"]["total_count"] == 1
    assert ov["triage"]["items"][0]["id"] == "t10"

    # Monthly trend includes per-month top_categories sorted by spend descending
    assert len(ov["monthly_trend"]) == 1
    m_cats = ov["monthly_trend"][0]["top_categories"]
    assert m_cats[0]["slug"] == "home" and m_cats[0]["total_usd"] == 5000.0
    assert m_cats[1]["slug"] == "llc_software" and m_cats[1]["total_usd"] == 4000.0

    # LLC-only scope excludes personal spend cleanly
    ov_llc = compute_overview(
        all_transactions=txs,
        accounts=accounts,
        categories=cats,
        user_settings={"opaque_threshold_usd": 250.0},
        scope="llc",
        timeframe="12m",
    )
    assert ov_llc["kpis"]["total_spend_usd"] == 4000.0
    assert ov_llc["kpis"]["taxes_usd"] == 0.0
