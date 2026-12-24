from __future__ import annotations

from datetime import date
from pathlib import Path

from app.db import Database
from app.portfolio_engine import (
    analyze_whatif_scenario,
    apply_completed_plan_as_interim_snapshots,
    compute_portfolio_overview,
    generate_rebalance_plan,
)
from app.privacy import parse_bond_metadata
from app.reminders import compute_review_status, generate_review_ics


def _seed_portfolio(tmp_path: Path) -> tuple[Database, str, dict[str, str]]:
    db = Database(tmp_path / "test.db")
    user = db.upsert_user(email="solo@example.com", name="Solo", picture="", role="admin")
    uid = user["id"]

    acc_tax = db.create_account(
        uid, name="Fidelity Brokerage", institution="Fidelity", account_mask="****1111", account_type="taxable_brokerage", tax_bucket="taxable"
    )
    acc_roth = db.create_account(
        uid, name="Fidelity Roth IRA", institution="Fidelity", account_mask="****2222", account_type="roth_ira", tax_bucket="tax_free"
    )
    acc_401k = db.create_account(
        uid, name="Vanguard 401k", institution="Vanguard", account_mask="****3333", account_type="401k", tax_bucket="tax_deferred"
    )

    # Heavily overweight US Equities (~73% vs 55% target), underweight Intl (~8% vs 20%) & Bonds (~7% vs 15%)
    db.create_snapshot(
        uid,
        account_id=acc_tax["id"],
        as_of_date="2026-12-01",
        holdings=[
            {"ticker": "VTI", "name": "Vanguard Total Stock Market ETF", "shares": 400, "price_usd": 300.0, "market_value_usd": 120000.0, "cost_basis_usd": 70000.0},
            {"ticker": "QQQ", "name": "Invesco QQQ Trust", "shares": 40, "price_usd": 500.0, "market_value_usd": 20000.0, "cost_basis_usd": 24000.0},  # Unrealized loss!
            {"ticker": "SPAXX", "name": "Fidelity Money Market", "shares": 10000, "price_usd": 1.0, "market_value_usd": 10000.0, "cost_basis_usd": 10000.0, "is_cash": True},
        ],
    )
    db.create_snapshot(
        uid,
        account_id=acc_roth["id"],
        as_of_date="2026-12-01",
        holdings=[
            {"ticker": "VTI", "name": "Vanguard Total Stock Market ETF", "shares": 100, "price_usd": 300.0, "market_value_usd": 30000.0, "cost_basis_usd": 18000.0},
            {"ticker": "VXUS", "name": "Vanguard Total International ETF", "shares": 250, "price_usd": 60.0, "market_value_usd": 15000.0, "cost_basis_usd": 14000.0},
        ],
    )
    db.create_snapshot(
        uid,
        account_id=acc_401k["id"],
        as_of_date="2026-12-01",
        holdings=[
            {"ticker": "VFIFX", "name": "Vanguard Target Retirement 2050", "shares": 400, "price_usd": 50.0, "market_value_usd": 20000.0},
            {"ticker": "BND", "name": "Vanguard Total Bond Market ETF", "shares": 200, "price_usd": 75.0, "market_value_usd": 15000.0},
        ],
    )
    return db, uid, {"tax": acc_tax["id"], "roth": acc_roth["id"], "401k": acc_401k["id"]}


def test_overview_lookthrough_drift_and_live_pricing(tmp_path: Path) -> None:
    db, uid, _ = _seed_portfolio(tmp_path)
    latest = db.get_latest_snapshots_per_account(uid)
    buckets = db.list_target_buckets(uid)
    policy = db.get_policy(uid)

    stmt_ov = compute_portfolio_overview(
        latest_account_snaps=latest,
        all_snapshots=db.list_snapshots(uid),
        target_buckets=buckets,
        classifications={},
        policy=policy,
        market_cache={},
        pricing_mode="statement",
    )
    assert stmt_ov["total_value_usd"] == 230000.0
    assert stmt_ov["drift_count"] >= 2

    by_slug = {b["slug"]: b for b in stmt_ov["leaf_allocations"]}
    # VFIFX ($20k) contributes 54% ($10.8k) US, 36% ($7.2k) Intl, 10% ($2k) Bonds!
    assert by_slug["us_equity"]["actual_usd"] == 180800.0
    assert by_slug["intl_equity"]["actual_usd"] == 22200.0
    assert by_slug["bonds"]["actual_usd"] == 17000.0
    assert by_slug["cash"]["actual_usd"] == 10000.0

    # Live pricing updates VTI (500 total shares * $320 = +$10,000 delta) while unquoted VFIFX falls back cleanly
    live_ov = compute_portfolio_overview(
        latest_account_snaps=latest,
        all_snapshots=db.list_snapshots(uid),
        target_buckets=buckets,
        classifications={},
        policy=policy,
        market_cache={"VTI": {"quote_price": 320.0, "quote_as_of": "2026-12-23T17:00:00Z"}},
        pricing_mode="live",
    )
    assert live_ov["total_value_usd"] == 240000.0
    assert live_ov["live_delta_usd"] == 10000.0
    assert live_ov["live_priced_count"] == 2


def test_rebalance_three_modes_tax_priority_and_interim_snapshot(tmp_path: Path) -> None:
    db, uid, _ = _seed_portfolio(tmp_path)
    buckets = db.list_target_buckets(uid)
    policy = db.get_policy(uid)
    overview = compute_portfolio_overview(
        latest_account_snaps=db.get_latest_snapshots_per_account(uid),
        all_snapshots=db.list_snapshots(uid),
        target_buckets=buckets,
        classifications={},
        policy=policy,
        market_cache={},
        pricing_mode="statement",
    )

    # 1. Buy-only deploys new cash with $0 tax and zero sells
    buy_only = generate_rebalance_plan(
        overview=overview, target_buckets=buckets, policy=policy, market_cache={}, mode="buy_only", new_cash_usd=10000.0
    )
    assert all(a["action"] == "buy" for a in buy_only["actions"])
    assert buy_only["summary"]["total_buy_usd"] == 10000.0
    assert buy_only["summary"]["est_total_tax_usd"] == 0.0

    # 2. Tax-advantaged-only rebalances inside Roth IRA ($30k VTI -> VXUS/BND) with $0 tax
    tax_adv = generate_rebalance_plan(
        overview=overview, target_buckets=buckets, policy=policy, market_cache={}, mode="tax_advantaged_only", new_cash_usd=0.0
    )
    assert len(tax_adv["actions"]) >= 2
    assert all(a["tax_bucket"] != "taxable" for a in tax_adv["actions"])
    assert tax_adv["summary"]["est_total_tax_usd"] == 0.0

    # 3. Full tax-aware uses Roth first, then harvests QQQ taxable loss BEFORE selling appreciated VTI!
    full = generate_rebalance_plan(
        overview=overview, target_buckets=buckets, policy=policy, market_cache={}, mode="full_tax_aware", new_cash_usd=0.0
    )
    taxable_sells = [a for a in full["actions"] if a["tax_bucket"] == "taxable" and a["action"] == "sell"]
    assert len(taxable_sells) >= 1
    assert taxable_sells[0]["ticker"] == "QQQ"
    assert taxable_sells[0]["est_tax_usd"] == 0.0
    assert "loss" in taxable_sells[0]["tax_note"].lower()

    # Save plan, check off Roth actions, and apply as interim snapshot
    saved = db.create_rebalance_plan(
        uid,
        title="Test Rebalance",
        mode="tax_advantaged_only",
        new_cash_usd=0.0,
        min_trade_usd=250.0,
        pricing_mode="statement",
        summary=tax_adv["summary"],
        actions=tax_adv["actions"],
    )
    for act in saved["actions"]:
        db.update_rebalance_action(uid, act["id"], {"is_completed": True})
    snaps = apply_completed_plan_as_interim_snapshots(db, uid, saved["id"])
    assert len(snaps) >= 1
    assert snaps[0]["source_type"] == "interim_rebalance"


def test_whatif_mu_flyer_overlap_risk_and_stress_tests(tmp_path: Path) -> None:
    db, uid, acc_ids = _seed_portfolio(tmp_path)
    buckets = db.list_target_buckets(uid)
    policy = db.get_policy(uid)

    # Synthetic 30-week return series to verify deterministic numpy volatility & correlation math
    dates = [f"2026-01-{d:02d}" for d in range(1, 31)]
    vti_rets = [{"d": d, "r": 0.015 if i % 2 == 0 else -0.008} for i, d in enumerate(dates)]
    qqq_rets = [{"d": d, "r": 0.022 if i % 2 == 0 else -0.012} for i, d in enumerate(dates)]
    bnd_rets = [{"d": d, "r": -0.002 if i % 2 == 0 else 0.003} for i, d in enumerate(dates)]
    mu_rets = [{"d": d, "r": 0.055 if i % 2 == 0 else -0.042} for i, d in enumerate(dates)]

    market_cache = {
        "VTI": {"quote_price": 300.0, "returns": vti_rets},
        "QQQ": {"quote_price": 500.0, "returns": qqq_rets},
        "BND": {"quote_price": 75.0, "returns": bnd_rets},
        "MU": {
            "quote_price": 100.0,
            "name": "Micron Technology, Inc.",
            "sector": "Technology",
            "industry": "Semiconductors",
            "beta": 1.45,
            "annual_vol_pct": 48.5,
            "max_drawdown_pct": -54.0,
            "returns": mu_rets,
        },
    }

    overview = compute_portfolio_overview(
        latest_account_snaps=db.get_latest_snapshots_per_account(uid),
        all_snapshots=db.list_snapshots(uid),
        target_buckets=buckets,
        classifications={},
        policy=policy,
        market_cache=market_cache,
        pricing_mode="statement",
    )

    res = analyze_whatif_scenario(
        overview=overview,
        target_buckets=buckets,
        policy=policy,
        market_cache=market_cache,
        ticker="MU",
        funding_source="new_cash",
        target_account_id=acc_ids["roth"],
        sizing_mode="pct_portfolio",
        sizing_value=2.0,
    )
    assert res["ticker"] == "MU"
    assert res["trade_pct_portfolio"] == 2.0
    assert res["est_shares"] is not None and res["est_shares"] > 40
    # Indirect overlap should catch MU inside VTI ($150k * 0.24% = $360) and QQQ ($20k * 0.78% = $156)
    assert res["overlap"]["indirect_etf_usd"] > 400.0
    assert len(res["overlap"]["indirect_sources"]) >= 2
    assert res["risk_metrics"]["available"] is True
    assert res["risk_metrics"]["portfolio_vol_after_pct"] > res["risk_metrics"]["portfolio_vol_before_pct"]
    assert res["risk_metrics"]["correlation_to_portfolio"] is not None
    # Stress tests include historical -54% drawdown and +100% doubling
    assert any("Historical Max Drawdown" in s["label"] for s in res["stress_tests"])
    assert any(s["move_pct"] == -50.0 and s["flyer_delta_usd"] < 0 for s in res["stress_tests"])
    assert any(s["move_pct"] == 100.0 and s["flyer_delta_usd"] > 0 for s in res["stress_tests"])


def test_review_status_and_ics_reminder() -> None:
    policy = {"review_cadence": "quarterly", "last_reviewed_at": "2026-01-01"}
    status = compute_review_status(policy, [])
    assert status["cadence"] == "quarterly"
    assert status["status"] == "overdue"
    ics = generate_review_ics(policy=policy, app_origin="https://portfolio.example.com")
    assert "BEGIN:VCALENDAR" in ics
    assert "RRULE:FREQ=MONTHLY;INTERVAL=3" in ics
    assert "https://portfolio.example.com" in ics
    assert "BEGIN:VALARM" in ics


def test_short_term_override_deferred_behind_ltcg_and_nested_buckets(tmp_path: Path) -> None:
    db = Database(tmp_path / "nested.db")
    user = db.upsert_user(email="nested@example.com", name="Nested", picture="", role="admin")
    uid = user["id"]

    # Create nested hierarchy: Equities -> (US Large 45%, US Small 15%, Intl 20%) + Bonds 20%
    buckets = db.replace_target_buckets(
        uid,
        [
            {"slug": "equities", "name": "Equities", "target_pct": 80.0, "color": "#1c6b5e"},
            {"slug": "us_large", "parent_slug": "equities", "name": "US Large", "target_pct": 45.0, "proxy_tickers": ["VOO"], "color": "#1c6b5e"},
            {"slug": "us_small", "parent_slug": "equities", "name": "US Small", "target_pct": 15.0, "proxy_tickers": ["AVUV"], "color": "#2d8a7b"},
            {"slug": "intl_equity", "parent_slug": "equities", "name": "Intl Equity", "target_pct": 20.0, "proxy_tickers": ["VXUS"], "color": "#2f7da3"},
            {"slug": "bonds", "name": "Bonds", "target_pct": 20.0, "proxy_tickers": ["BND"], "color": "#7c65a9"},
        ],
    )
    by_slug = {b["slug"]: b["id"] for b in buckets}
    db.upsert_classification(uid, symbol_key="VOO", asset_kind="etf", splits=[{"bucket_id": by_slug["us_large"], "weight_pct": 100.0}])
    db.upsert_classification(uid, symbol_key="SPY", asset_kind="etf", splits=[{"bucket_id": by_slug["us_large"], "weight_pct": 100.0}])

    acc = db.create_account(uid, name="Taxable", institution="Fidelity", tax_bucket="taxable")
    db.create_snapshot(
        uid,
        account_id=acc["id"],
        as_of_date="2026-12-01",
        holdings=[
            # VOO is flagged short-term (<1 yr) with tiny gain, SPY is LTCG with slightly higher gain -> SPY must be sold BEFORE short-term VOO!
            {"ticker": "VOO", "name": "Vanguard S&P 500", "shares": 100, "price_usd": 500.0, "market_value_usd": 50000.0, "cost_basis_usd": 49000.0, "has_short_term_lots": True},
            {"ticker": "SPY", "name": "SPDR S&P 500", "shares": 100, "price_usd": 500.0, "market_value_usd": 50000.0, "cost_basis_usd": 45000.0, "has_short_term_lots": False},
        ],
    )
    ov = compute_portfolio_overview(
        latest_account_snaps=db.get_latest_snapshots_per_account(uid),
        all_snapshots=db.list_snapshots(uid),
        target_buckets=buckets,
        classifications=db.list_classifications(uid),
        policy=db.get_policy(uid),
        market_cache={},
    )
    # Parent Equities bucket should roll up 100% actual vs 80% target
    parent_row = next(r for r in ov["allocations"] if r["slug"] == "equities")
    assert parent_row["is_leaf"] is False
    assert parent_row["actual_pct"] == 100.0
    assert parent_row["target_pct"] == 80.0

    plan = generate_rebalance_plan(
        overview=ov, target_buckets=buckets, policy=db.get_policy(uid), market_cache={}, mode="full_tax_aware"
    )
    sells = [a for a in plan["actions"] if a["action"] == "sell"]
    assert sells[0]["ticker"] == "SPY"  # LTCG sold first before short-term VOO!


def test_legacy_carveout_daf_cash_swap_attrition_and_carry_forward(tmp_path: Path) -> None:
    db = Database(tmp_path / "legacy_daf.db")
    user = db.upsert_user(email="legacy@example.com", name="Legacy", picture="", role="admin")
    uid = user["id"]
    buckets = db.list_target_buckets(uid)
    policy = db.get_policy(uid)
    assert policy["legacy_handling_mode"] == "carve_out"
    assert policy["whatif_basis"] == "core"

    acc = db.create_account(uid, name="Fidelity Taxable", institution="Fidelity", tax_bucket="taxable")
    # $500k concentrated low-basis GOOGL (Legacy + DAF Priority) + $100k Manageable Core
    db.create_snapshot(
        uid,
        account_id=acc["id"],
        as_of_date="2025-12-31",
        holdings=[
            {
                "ticker": "GOOGL",
                "name": "Alphabet Inc Class A",
                "shares": 2500,
                "price_usd": 200.0,
                "market_value_usd": 500000.0,
                "cost_basis_usd": 100000.0,
                "rebalance_policy": "attrition_only",
                "daf_priority": True,
            },
            {"ticker": "VTI", "name": "Vanguard Total Stock ETF", "shares": 250, "price_usd": 300.0, "market_value_usd": 75000.0, "cost_basis_usd": 55000.0},
            {"ticker": "VXUS", "name": "Vanguard Total Intl ETF", "shares": 250, "price_usd": 60.0, "market_value_usd": 15000.0, "cost_basis_usd": 14000.0},
            {"ticker": "BND", "name": "Vanguard Total Bond ETF", "shares": 133.33, "price_usd": 75.0, "market_value_usd": 10000.0, "cost_basis_usd": 10000.0},
        ],
    )

    # New statement snapshot does NOT explicitly pass rebalance_policy/daf_priority -> MUST carry forward!
    snap2 = db.create_snapshot(
        uid,
        account_id=acc["id"],
        as_of_date="2026-12-01",
        holdings=[
            {"ticker": "GOOGL", "name": "Alphabet Inc Class A", "shares": 2400, "price_usd": 200.0, "market_value_usd": 480000.0, "cost_basis_usd": 96000.0},
            {"ticker": "VTI", "name": "Vanguard Total Stock ETF", "shares": 300, "price_usd": 300.0, "market_value_usd": 90000.0, "cost_basis_usd": 65000.0},
            {"ticker": "VXUS", "name": "Vanguard Total Intl ETF", "shares": 250, "price_usd": 60.0, "market_value_usd": 15000.0, "cost_basis_usd": 14000.0},
            {"ticker": "BND", "name": "Vanguard Total Bond ETF", "shares": 200, "price_usd": 75.0, "market_value_usd": 15000.0, "cost_basis_usd": 15000.0},
        ],
    )
    googl_h = next(h for h in snap2["holdings"] if h["ticker"] == "GOOGL")
    assert googl_h["rebalance_policy"] == "attrition_only"
    assert googl_h["daf_priority"] is True

    ov = compute_portfolio_overview(
        latest_account_snaps=db.get_latest_snapshots_per_account(uid),
        all_snapshots=db.list_snapshots(uid),
        target_buckets=buckets,
        classifications={},
        policy=policy,
        market_cache={},
    )
    assert ov["total_value_usd"] == 600000.0
    assert ov["core_value_usd"] == 120000.0
    assert ov["legacy_value_usd"] == 480000.0
    assert ov["legacy_pct_of_total"] == 80.0
    # Attrition trend from 500/600 (83.33%) -> 480/600 (80.0%) = -3.33%
    assert ov["legacy_summary"]["attrition_delta_pct"] == -3.33
    # Core single-stock guardrail must NOT falsely breach on Legacy GOOGL!
    ss_gr = next(g for g in ov["guardrails"] if g["key"] == "single_stock")
    assert ss_gr["status"] == "pass"

    # 1. Normal full_tax_aware rebalance NEVER auto-sells Legacy GOOGL!
    normal_plan = generate_rebalance_plan(
        overview=ov, target_buckets=buckets, policy=policy, market_cache={}, mode="full_tax_aware"
    )
    assert not any(a["ticker"] == "GOOGL" for a in normal_plan["actions"])

    # 2. DAF Gift ($20k) + Cash Swap donates GOOGL tax-free AND invests $20k cash into underweight Core buckets!
    daf_plan = generate_rebalance_plan(
        overview=ov,
        target_buckets=buckets,
        policy=policy,
        market_cache={},
        mode="buy_only",
        daf_gift_usd=20000.0,
        daf_swap_cash=True,
    )
    daf_actions = [a for a in daf_plan["actions"] if a["action"] == "donate_daf"]
    assert len(daf_actions) == 1
    assert daf_actions[0]["ticker"] == "GOOGL"
    assert daf_actions[0]["amount_usd"] == 20000.0
    assert daf_actions[0]["est_tax_usd"] == 0.0
    # $20k of GOOGL has 80% embedded gain ($16k) -> at 15% LTCG = $2,400 tax permanently avoided!
    assert daf_plan["summary"]["est_tax_avoided_usd"] == 2400.0
    assert daf_plan["summary"]["total_buy_usd"] == 20000.0
    assert daf_plan["summary"]["legacy_pct_after"] < daf_plan["summary"]["legacy_pct_before"]

    # 3. Cash Withdrawal ($10k) prefers selling Legacy GOOGL first!
    wd_plan = generate_rebalance_plan(
        overview=ov,
        target_buckets=buckets,
        policy=policy,
        market_cache={},
        mode="buy_only",
        cash_withdraw_usd=10000.0,
    )
    wd_sells = [a for a in wd_plan["actions"] if a["action"] == "sell"]
    assert len(wd_sells) == 1
    assert wd_sells[0]["ticker"] == "GOOGL"
    assert wd_sells[0]["target_ticker"] == "CASH"

    # 4. Apply completed DAF donation as interim snapshot reduces GOOGL without adding cash!
    saved = db.create_rebalance_plan(
        uid,
        title="DAF Test",
        mode="buy_only",
        new_cash_usd=0.0,
        daf_gift_usd=20000.0,
        min_trade_usd=250.0,
        pricing_mode="statement",
        summary=daf_plan["summary"],
        actions=daf_actions,
    )
    db.update_rebalance_action(uid, saved["actions"][0]["id"], {"is_completed": True})
    snaps = apply_completed_plan_as_interim_snapshots(db, uid, saved["id"])
    googl_after = next(h for h in snaps[0]["holdings"] if h["ticker"] == "GOOGL")
    assert googl_after["market_value_usd"] == 460000.0
    assert not any(h["is_cash"] for h in snaps[0]["holdings"])

    # 5. What-If Flyer Lab sizes MU against Manageable Core ($120k), NOT $600k total net worth!
    wif = analyze_whatif_scenario(
        overview=ov,
        target_buckets=buckets,
        policy=policy,
        market_cache={"MU": {"quote_price": 100.0, "sector": "Technology"}},
        ticker="MU",
        funding_source="new_cash",
        sizing_mode="pct_portfolio",
        sizing_value=2.0,
    )
    assert wif["whatif_basis"] == "core"
    assert wif["has_legacy_carveout"] is True
    assert 2000.0 < wif["trade_usd"] < 3000.0  # ~2% of $120k Core, NOT ~$12k!
    assert wif["trade_pct_portfolio"] == 2.0
    assert wif["trade_pct_total_net_worth"] < 0.5


def test_auto_rebalancing_account_included_in_totals_excluded_from_manual_trades(tmp_path: Path) -> None:
    db = Database(tmp_path / "auto_rebal.db")
    user = db.upsert_user(email="schwab@example.com", name="Schwab User", picture="", role="admin")
    uid = user["id"]
    buckets = db.list_target_buckets(uid)
    policy = db.get_policy(uid)

    acc_manual = db.create_account(
        uid, name="Schwab Individual", institution="Charles Schwab", tax_bucket="taxable", is_auto_rebalancing=False
    )
    acc_auto = db.create_account(
        uid,
        name="Schwab Intelligent Portfolios",
        institution="Charles Schwab",
        tax_bucket="tax_deferred",
        is_auto_rebalancing=True,
    )
    assert acc_auto["is_auto_rebalancing"] is True

    # Auto-rebalancing IRA holds $100k heavily overweight VTI; manual taxable holds $50k VTI + $50k VXUS.
    db.create_snapshot(
        uid,
        account_id=acc_manual["id"],
        as_of_date="2026-12-01",
        holdings=[
            {"ticker": "VTI", "name": "Vanguard Total Stock", "shares": 200, "price_usd": 250.0, "market_value_usd": 50000.0, "cost_basis_usd": 40000.0},
            {"ticker": "VXUS", "name": "Vanguard Total Intl", "shares": 500, "price_usd": 100.0, "market_value_usd": 50000.0, "cost_basis_usd": 45000.0},
        ],
    )
    db.create_snapshot(
        uid,
        account_id=acc_auto["id"],
        as_of_date="2026-12-01",
        holdings=[
            {"ticker": "VTI", "name": "Vanguard Total Stock", "shares": 400, "price_usd": 250.0, "market_value_usd": 100000.0, "cost_basis_usd": 80000.0},
        ],
    )

    ov = compute_portfolio_overview(
        latest_account_snaps=db.get_latest_snapshots_per_account(uid),
        all_snapshots=db.list_snapshots(uid),
        target_buckets=buckets,
        classifications={},
        policy=policy,
        market_cache={},
    )
    # Auto-rebalancing account MUST be included in total/core value and US equity allocation ($150k / $200k = 75%)
    assert ov["total_value_usd"] == 200000.0
    assert ov["core_value_usd"] == 200000.0
    us_bucket = next(b for b in ov["leaf_allocations"] if b["slug"] == "us_equity")
    assert us_bucket["actual_usd"] == 150000.0
    assert us_bucket["actual_pct"] == 75.0

    # Tax-advantaged-only mode must NOT touch the auto-rebalancing IRA even though it is the only tax-advantaged account!
    tax_adv_plan = generate_rebalance_plan(
        overview=ov, target_buckets=buckets, policy=policy, market_cache={}, mode="tax_advantaged_only"
    )
    assert not any(a["account_id"] == acc_auto["id"] for a in tax_adv_plan["actions"])
    assert any("auto-rebalancing" in n.lower() for n in tax_adv_plan["summary"]["notes"])

    # Full tax-aware + cash withdrawal must ONLY generate trades inside the manual account!
    full_plan = generate_rebalance_plan(
        overview=ov,
        target_buckets=buckets,
        policy=policy,
        market_cache={},
        mode="full_tax_aware",
        new_cash_usd=5000.0,
        cash_withdraw_usd=2000.0,
    )
    assert len(full_plan["actions"]) >= 1
    assert all(a["account_id"] == acc_manual["id"] for a in full_plan["actions"])

    # Replacing target buckets clears stale auto-classifications so granular sleeves take effect immediately
    default_bonds_id = next(b["id"] for b in buckets if b["slug"] == "bonds")
    db.upsert_classification(
        uid,
        symbol_key="SCHP",
        asset_kind="bond",
        splits=[{"bucket_id": default_bonds_id, "weight_pct": 100.0}],
        source="auto",
    )
    new_buckets = db.replace_target_buckets(
        uid,
        [
            {"slug": "equities", "name": "Equities", "target_pct": 70.0},
            {"slug": "us_equity", "parent_slug": "equities", "name": "US Equity", "target_pct": 70.0, "proxy_tickers": ["VTI"]},
            {"slug": "bonds", "name": "Bonds", "target_pct": 30.0},
            {"slug": "tips", "parent_slug": "bonds", "name": "TIPS", "target_pct": 30.0, "proxy_tickers": ["SCHP"]},
        ],
    )
    assert "SCHP" not in db.list_classifications(uid)
    assert any(b["slug"] == "tips" and b["parent_id"] for b in new_buckets)


def test_individual_bond_cusip_rebalance_prefers_etfs_and_avoids_single_stock_breach(tmp_path: Path) -> None:
    db = Database(tmp_path / "cusip_bonds.db")
    user = db.upsert_user(email="bonds@example.com", name="Bonds User", picture="", role="admin")
    uid = user["id"]
    buckets = db.replace_target_buckets(
        uid,
        [
            {"slug": "equities", "name": "Equities", "target_pct": 70.0},
            {"slug": "us_large", "parent_slug": "equities", "name": "US Large Cap", "target_pct": 70.0, "proxy_tickers": ["SCHX"]},
            {"slug": "bonds", "name": "Bonds", "target_pct": 30.0},
            {"slug": "intermediate_treasuries", "parent_slug": "bonds", "name": "Intermediate-Term Treasuries", "target_pct": 30.0, "proxy_tickers": ["SCHR"]},
        ],
    )
    policy = db.get_policy(uid)
    acc = db.create_account(uid, name="Schwab IRA", institution="Charles Schwab", tax_bucket="tax_deferred")

    # Overweight Intermediate Treasuries (60% vs 30% target) split between individual CUSIP ($40k) & liquid ETF SCHR ($20k)
    db.create_snapshot(
        uid,
        account_id=acc["id"],
        as_of_date="2026-12-01",
        holdings=[
            {"ticker": "SCHX", "name": "Schwab US Large-Cap ETF", "shares": 800, "price_usd": 50.0, "market_value_usd": 40000.0},
            {"ticker": "91282C002", "name": "US TREASUR NT 3.5%09/32", "shares": 40000, "price_usd": 100.0, "market_value_usd": 40000.0},
            {"ticker": "SCHR", "name": "Schwab Intermediate-Term US Treasury ETF", "shares": 400, "price_usd": 50.0, "market_value_usd": 20000.0},
        ],
    )
    ov = compute_portfolio_overview(
        latest_account_snaps=db.get_latest_snapshots_per_account(uid),
        all_snapshots=db.list_snapshots(uid),
        target_buckets=buckets,
        classifications={},
        policy=policy,
        market_cache={},
    )
    # 91282C002 must NOT count as a single stock or quotable equity ticker
    assert ov["total_quoted_eligible"] == 2  # SCHX & SCHR only, not 91282C002
    ss_gr = next(g for g in ov["guardrails"] if g["key"] == "single_stock")
    assert ss_gr["status"] == "pass"

    # Rebalance trimming $30k of Intermediate Treasuries must sell SCHR ($20k) FIRST before touching 91282C002 ($10k)
    plan = generate_rebalance_plan(
        overview=ov, target_buckets=buckets, policy=policy, market_cache={}, mode="tax_advantaged_only"
    )
    sells = [a for a in plan["actions"] if a["action"] == "sell"]
    assert len(sells) == 2
    assert sells[0]["ticker"] == "SCHR"
    assert sells[0]["amount_usd"] == 20000.0
    assert sells[1]["ticker"] == "91282C002"
    assert sells[1]["est_shares"] is None
    assert "$1,000 par" in sells[1]["tax_note"]

    # Buying into underweight Intermediate Treasuries when ONLY a CUSIP is held must pick proxy ETF SCHR, never the CUSIP!
    db.create_snapshot(
        uid,
        account_id=acc["id"],
        as_of_date="2026-12-10",
        holdings=[
            {"ticker": "SCHX", "name": "Schwab US Large-Cap ETF", "shares": 1800, "price_usd": 50.0, "market_value_usd": 90000.0},
            {"ticker": "91282C002", "name": "US TREASUR NT 3.5%09/32", "shares": 10000, "price_usd": 100.0, "market_value_usd": 10000.0},
        ],
    )
    ov2 = compute_portfolio_overview(
        latest_account_snaps=db.get_latest_snapshots_per_account(uid),
        all_snapshots=db.list_snapshots(uid),
        target_buckets=buckets,
        classifications={},
        policy=policy,
        market_cache={},
    )
    buy_plan = generate_rebalance_plan(
        overview=ov2, target_buckets=buckets, policy=policy, market_cache={}, mode="buy_only", new_cash_usd=5000.0
    )
    assert buy_plan["actions"][0]["ticker"] == "SCHR"


def test_bond_maturity_metadata_parsing_and_overview_fields(tmp_path: Path) -> None:
    as_of = date(2026, 12, 24)

    m1 = parse_bond_metadata("US TREASU NT 4.125%10/31/27", as_of=as_of)
    assert m1["maturity_date"] == "2027-10-31"
    assert m1["coupon_pct"] == 4.125
    assert m1["maturity_years"] is not None and 0.8 <= m1["maturity_years"] <= 0.9

    m2 = parse_bond_metadata("US TREASUR NT 3.5%09/32", as_of=as_of)
    assert m2["maturity_date"] == "2032-09-15"
    assert m2["coupon_pct"] == 3.5
    assert m2["maturity_years"] is not None and 5.5 <= m2["maturity_years"] <= 6.0

    m3 = parse_bond_metadata("US TREASU II 1.75%01/34", as_of=as_of)
    assert m3["maturity_date"] == "2034-01-15"
    assert m3["coupon_pct"] == 1.75

    m4 = parse_bond_metadata("US TREASURY BILL 0.00% 02/15/2027", as_of=as_of)
    assert m4["maturity_date"] == "2027-02-15"
    assert m4["coupon_pct"] == 0.0

    m5 = parse_bond_metadata("US TREASURY NOTE 4.25% 2028-05-15", as_of=as_of)
    assert m5["maturity_date"] == "2028-05-15"
    assert m5["coupon_pct"] == 4.25

    # Out-of-range day clamps to end of month instead of failing
    m6 = parse_bond_metadata("US TREASU NT 4.0%02/31/27", as_of=as_of)
    assert m6["maturity_date"] == "2027-02-28"
    assert m6["coupon_pct"] == 4.0

    # Non-dated ETF description returns None fields
    m_etf = parse_bond_metadata("Vanguard Total Bond Market ETF", as_of=as_of)
    assert m_etf == {"maturity_date": None, "maturity_years": None, "coupon_pct": None}

    # Verify compute_portfolio_overview attaches maturity fields ONLY to bond/CUSIP holdings
    db = Database(tmp_path / "bond_ladder.db")
    user = db.upsert_user(email="ladder@example.com", name="Ladder", picture="", role="admin")
    uid = user["id"]
    buckets = db.list_target_buckets(uid)
    policy = db.get_policy(uid)

    acc_tax = db.create_account(uid, name="Schwab Taxable", institution="Charles Schwab", tax_bucket="taxable")
    acc_ira = db.create_account(uid, name="Schwab IRA", institution="Charles Schwab", tax_bucket="tax_deferred")

    db.create_snapshot(
        uid,
        account_id=acc_tax["id"],
        as_of_date="2026-12-24",
        holdings=[
            {"ticker": "VTI", "name": "Vanguard Total Stock 500 01/30", "shares": 100, "price_usd": 300.0, "market_value_usd": 30000.0, "cost_basis_usd": 20000.0},
            {"ticker": "91282C001", "name": "US TREASU NT 4.125%10/31/27", "shares": 25000, "price_usd": 100.0, "market_value_usd": 25000.0, "cost_basis_usd": 24800.0},
            {"ticker": "912797AB1", "name": "US TREASURY BILL 0.00% 02/15/2027", "shares": 15000, "price_usd": 99.5, "market_value_usd": 14925.0, "cost_basis_usd": 14800.0},
        ],
    )
    db.create_snapshot(
        uid,
        account_id=acc_ira["id"],
        as_of_date="2026-12-24",
        holdings=[
            {"ticker": "91282C002", "name": "US TREASUR NT 3.5%09/32", "shares": 20000, "price_usd": 98.0, "market_value_usd": 19600.0, "cost_basis_usd": 19500.0},
            {"ticker": "BND", "name": "Vanguard Total Bond Market ETF", "shares": 100, "price_usd": 75.0, "market_value_usd": 7500.0},
        ],
    )

    ov = compute_portfolio_overview(
        latest_account_snaps=db.get_latest_snapshots_per_account(uid),
        all_snapshots=db.list_snapshots(uid),
        target_buckets=buckets,
        classifications={},
        policy=policy,
        market_cache={},
    )
    by_tkr = {h["ticker"]: h for h in ov["holdings"]}

    # Equity ETF never parses bond maturity metadata
    assert by_tkr["VTI"]["is_cusip"] is False
    assert by_tkr["VTI"]["maturity_date"] is None
    assert by_tkr["VTI"]["maturity_years"] is None
    assert by_tkr["VTI"]["coupon_pct"] is None

    # Undated bond ETF has None maturity fields
    assert by_tkr["BND"]["is_cusip"] is False
    assert by_tkr["BND"]["maturity_date"] is None
    assert by_tkr["BND"]["coupon_pct"] is None

    # Dated Treasury CUSIPs expose full parsed maturity & coupon metadata
    assert by_tkr["91282C001"]["is_cusip"] is True
    assert by_tkr["91282C001"]["maturity_date"] == "2027-10-31"
    assert by_tkr["91282C001"]["maturity_years"] is not None
    assert by_tkr["91282C001"]["coupon_pct"] == 4.125

    assert by_tkr["912797AB1"]["is_cusip"] is True
    assert by_tkr["912797AB1"]["maturity_date"] == "2027-02-15"
    assert by_tkr["912797AB1"]["coupon_pct"] == 0.0

    assert by_tkr["91282C002"]["is_cusip"] is True
    assert by_tkr["91282C002"]["maturity_date"] == "2032-09-15"
    assert by_tkr["91282C002"]["coupon_pct"] == 3.5

    # Asset-location tax_breakdown sums across taxable & tax_deferred bonds
    bonds_leaf = next(b for b in ov["leaf_allocations"] if b["slug"] == "bonds")
    assert bonds_leaf["tax_breakdown"]["taxable"] == 25000.0
    assert bonds_leaf["tax_breakdown"]["tax_deferred"] == 27100.0




