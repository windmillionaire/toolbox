from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.analytics import compute_overview
from app.config import Settings
from app.db import DEFAULT_CATEGORIES, new_id
from app.main import create_spending_app


def _make_settings(tmp_path: Path) -> Settings:
    return Settings(
        root_dir=tmp_path,
        data_dir=tmp_path / "data",
        spending_origin="http://testserver",
        wake_origin="https://wake.example.com",
        google_oauth_client_id="",
        app_secret_key="test-secret-key-1234567890abcdef",
        admin_emails=frozenset({"alice@example.com"}),
        member_emails=frozenset({"bob@example.com"}),
        gemini_api_key="",
        member_default_model="gemini-helium-high",
        member_default_effort="high",
        admin_default_model="gemini-4-neon-high",
        admin_default_effort="high",
        member_monthly_token_limit=0,
        admin_gemini_dir=tmp_path / "gemini-admin",
        agent_image="study-agent:latest",
        sandbox_network="study_sandbox_net",
        activity_touch_path=tmp_path / "last-active",
        dev_bypass_email="alice@example.com",
        allowlist_file=None,
    )


def _login(client: TestClient, email: str) -> dict:
    r = client.post("/api/auth/dev-login", json={"email": email})
    assert r.status_code == 200
    return r.json()["user"]


def test_s2_filtered_transactions_summary_totals_beyond_page_limit(tmp_path: Path) -> None:
    app = create_spending_app(_make_settings(tmp_path))
    client = TestClient(app)
    _login(client, "alice@example.com")

    acc = client.post(
        "/api/accounts",
        json={
            "name": "Chase Sapphire",
            "institution": "Chase",
            "account_mask": "****8891",
            "account_type": "credit_card",
            "entity_scope": "personal",
        },
    ).json()["account"]
    cats = client.get("/api/categories").json()["categories"]
    shopping = next(c for c in cats if c["slug"] == "shopping")
    dining = next(c for c in cats if c["slug"] == "dining")

    # 3 Amazon expenses ($100, $200, $300) + 1 Amazon refund (+$50) + 1 Dining ($40) + 1 Transfer (+$500)
    for tx in (
        {"tx_date": "2026-04-01", "merchant_name": "Amazon", "amount_usd": -100.0, "flow_kind": "expense", "category_id": shopping["id"]},
        {"tx_date": "2026-04-05", "merchant_name": "Amazon", "amount_usd": -200.0, "flow_kind": "expense", "category_id": shopping["id"]},
        {"tx_date": "2026-04-10", "merchant_name": "Amazon", "amount_usd": -300.0, "flow_kind": "expense", "category_id": shopping["id"]},
        {"tx_date": "2026-04-12", "merchant_name": "Amazon", "amount_usd": 50.0, "flow_kind": "refund", "category_id": shopping["id"]},
        {"tx_date": "2026-04-14", "merchant_name": "Local Cafe", "amount_usd": -40.0, "flow_kind": "expense", "category_id": dining["id"]},
        {"tx_date": "2026-04-15", "merchant_name": "Card Payment", "amount_usd": 500.0, "flow_kind": "transfer"},
    ):
        r = client.post("/api/transactions", json={"account_id": acc["id"], **tx})
        assert r.status_code == 200

    # Paginated search for "Amazon" with limit=1 must STILL compute summary over all 4 matched rows!
    r_amzn = client.get("/api/transactions", params={"search": "Amazon", "limit": 1})
    assert r_amzn.status_code == 200
    body = r_amzn.json()
    assert body["count"] == 1
    assert body["total_count"] == 4
    s = body["summary"]
    assert s["total_count"] == 4
    assert s["net_spend_usd"] == 550.0  # 100 + 200 + 300 - 50
    assert s["outflows_usd"] == 600.0
    assert s["inflows_usd"] == 50.0
    assert s["expense_count"] == 3
    assert s["avg_expense_usd"] == 200.0

    # All-transactions view excludes the +$500 transfer from net_spend_usd
    r_all = client.get("/api/transactions")
    assert r_all.status_code == 200
    s_all = r_all.json()["summary"]
    assert s_all["total_count"] == 6
    assert s_all["net_spend_usd"] == 590.0  # 550 Amazon + 40 Cafe (transfer excluded!)
    assert s_all["inflows_usd"] == 550.0  # 50 refund + 500 transfer
    assert s_all["avg_expense_usd"] == 160.0  # (100+200+300+40)/4


def test_s3_recurring_detection_cadences_price_creep_and_exclusions() -> None:
    cats = [{**c, "id": new_id("cat")} for c in DEFAULT_CATEGORIES]
    cat_id = {c["slug"]: c["id"] for c in cats}
    accounts = [
        {"id": "a_p", "name": "Chase Personal", "entity_scope": "personal", "notes": ""},
        {"id": "a_l", "name": "Chase LLC", "entity_scope": "llc", "notes": ""},
    ]

    def _tx(tid: str, dt: str, mkey: str, mname: str, amt: float, slug: str, *, scope: str = "personal", one_off: bool = False) -> dict:
        return {
            "id": tid,
            "account_id": "a_l" if scope == "llc" else "a_p",
            "account_name": "Chase LLC" if scope == "llc" else "Chase Personal",
            "tx_date": dt,
            "raw_description": mname.upper(),
            "merchant_name": mname,
            "merchant_key": mkey,
            "amount_usd": amt,
            "flow_kind": "expense",
            "transfer_subtype": "",
            "entity_scope": scope,
            "category_id": cat_id[slug],
            "is_one_off": one_off,
            "is_opaque": False,
            "triage_reviewed": True,
        }

    txs = [
        # Monthly subscription with price hike: $15.99 x 3 -> $19.99 (+$4/mo, +25%)
        _tx("m1", "2026-01-15", "STREAMING CO", "Streaming Co", -15.99, "entertainment"),
        _tx("m2", "2026-02-15", "STREAMING CO", "Streaming Co", -15.99, "entertainment"),
        _tx("m3", "2026-03-15", "STREAMING CO", "Streaming Co", -15.99, "entertainment"),
        _tx("m4", "2026-04-15", "STREAMING CO", "Streaming Co", -19.99, "entertainment"),
        # Quarterly fixed utility: $120 every ~91 days ($40/mo, $480/yr)
        _tx("q1", "2025-10-01", "CITY WATER", "City Water", -120.00, "housing"),
        _tx("q2", "2026-01-01", "CITY WATER", "City Water", -120.00, "housing"),
        _tx("q3", "2026-04-01", "CITY WATER", "City Water", -120.00, "housing"),
        # Annual LLC license: $240 365 days apart ($20/mo, $240/yr)
        _tx("y1", "2025-04-10", "DEV TOOLKIT", "Dev Toolkit", -240.00, "llc_software", scope="llc"),
        _tx("y2", "2026-04-10", "DEV TOOLKIT", "Dev Toolkit", -240.00, "llc_software", scope="llc"),
        # Frequent irregular cafe visits (gaps ~4 days) -> MUST NOT be detected as recurring
        _tx("ir1", "2026-04-01", "CORNER CAFE", "Corner Cafe", -8.50, "dining"),
        _tx("ir2", "2026-04-05", "CORNER CAFE", "Corner Cafe", -14.25, "dining"),
        _tx("ir3", "2026-04-09", "CORNER CAFE", "Corner Cafe", -6.00, "dining"),
        # One-off flagged charges -> MUST NOT be detected as recurring
        _tx("oo1", "2026-02-10", "SPECIAL CONTRACTOR", "Special Contractor", -500.0, "home", one_off=True),
        _tx("oo2", "2026-03-12", "SPECIAL CONTRACTOR", "Special Contractor", -500.0, "home", one_off=True),
        _tx("oo3", "2026-04-11", "SPECIAL CONTRACTOR", "Special Contractor", -500.0, "home", one_off=True),
        # Canceled / stale monthly sub (last seen 6 months before anchor) -> MUST NOT be active
        _tx("st1", "2025-08-05", "OLD GYM", "Old Gym", -45.00, "health"),
        _tx("st2", "2025-09-05", "OLD GYM", "Old Gym", -45.00, "health"),
        _tx("st3", "2025-10-05", "OLD GYM", "Old Gym", -45.00, "health"),
    ]

    ov = compute_overview(
        all_transactions=txs,
        accounts=accounts,
        categories=cats,
        user_settings={},
        scope="combined",
        timeframe="12m",
    )
    rec = ov["recurring"]
    by_key = {item["merchant_key"]: item for item in rec["items"]}

    assert set(by_key.keys()) == {"STREAMING CO", "CITY WATER", "DEV TOOLKIT"}

    stream = by_key["STREAMING CO"]
    assert stream["cadence"] == "monthly"
    assert stream["latest_amount_usd"] == 19.99
    assert stream["median_amount_usd"] == 15.99
    assert stream["price_creep"] is True
    assert stream["price_creep_monthly_usd"] == 4.0
    assert stream["delta_pct"] == 25.0
    assert stream["next_expected_date"] == "2026-05-16"

    water = by_key["CITY WATER"]
    assert water["cadence"] == "quarterly"
    assert water["monthly_equivalent_usd"] == 40.0
    assert water["annual_equivalent_usd"] == 480.0
    assert water["price_creep"] is False

    toolkit = by_key["DEV TOOLKIT"]
    assert toolkit["cadence"] == "annual"
    assert toolkit["entity_scope"] == "llc"
    assert toolkit["monthly_equivalent_usd"] == 20.0
    assert toolkit["annual_equivalent_usd"] == 240.0

    assert rec["price_creep_count"] == 1
    assert rec["monthly_run_rate_usd"] == round(19.99 + 40.0 + 20.0, 2)
    assert rec["annual_run_rate_usd"] == round(19.99 * 12 + 480.0 + 240.0, 2)

    # Scope filtering isolates LLC recurring only
    ov_llc = compute_overview(
        all_transactions=txs,
        accounts=accounts,
        categories=cats,
        user_settings={},
        scope="llc",
        timeframe="12m",
    )
    assert [i["merchant_key"] for i in ov_llc["recurring"]["items"]] == ["DEV TOOLKIT"]


def test_s4_manual_vs_csv_collision_double_charge_and_dismiss(tmp_path: Path) -> None:
    app = create_spending_app(_make_settings(tmp_path))
    client = TestClient(app)
    _login(client, "alice@example.com")

    acc = client.post(
        "/api/accounts",
        json={
            "name": "Chase Sapphire",
            "institution": "Chase",
            "account_mask": "****8891",
            "account_type": "credit_card",
            "entity_scope": "personal",
        },
    ).json()["account"]
    cats = client.get("/api/categories").json()["categories"]
    groceries = next(c for c in cats if c["slug"] == "groceries")

    # 1. User adds a manual receipt entry with a memo for Whole Foods $84.50 on 2026-04-10
    manual_tx = client.post(
        "/api/transactions",
        json={
            "account_id": acc["id"],
            "tx_date": "2026-04-10",
            "merchant_name": "Whole Foods Market",
            "amount_usd": -84.50,
            "flow_kind": "expense",
            "category_id": groceries["id"],
            "memo": "Dinner party groceries",
        },
    ).json()["transaction"]

    # 2. Next month's Chase CC CSV arrives containing:
    #    - Whole Foods -$84.50 on 2026-04-12 (2 days later -> manual_vs_csv collision, even though heuristic auto-categorizes it!)
    #    - Bistro Double -$42.00 on 2026-04-14 and 2026-04-15 (1 day apart -> double_charge!)
    #    - Refunded Cafe -$25.00 on 2026-04-14, -$25.00 on 2026-04-15, AND +$25.00 refund on 2026-04-17 -> offset by refund, MUST NOT flag!
    #    - Weekly Coffee -$6.50 on 2026-04-01 and 2026-04-08 (7 days apart > 3d) -> MUST NOT flag!
    cc_csv = "\n".join(
        [
            "Transaction Date,Post Date,Description,Category,Type,Amount,Memo",
            "04/12/2026,04/13/2026,WHOLE FOODS MARKET 10244,Groceries,Sale,-84.50,",
            "04/14/2026,04/14/2026,BISTRO DOUBLE LLC,Food & Drink,Sale,-42.00,",
            "04/15/2026,04/15/2026,BISTRO DOUBLE LLC,Food & Drink,Sale,-42.00,",
            "04/14/2026,04/14/2026,REFUNDED CAFE,Food & Drink,Sale,-25.00,",
            "04/15/2026,04/15/2026,REFUNDED CAFE,Food & Drink,Sale,-25.00,",
            "04/17/2026,04/17/2026,REFUNDED CAFE,Food & Drink,Return,25.00,",
            "04/01/2026,04/01/2026,WEEKLY COFFEE,Food & Drink,Sale,-6.50,",
            "04/08/2026,04/08/2026,WEEKLY COFFEE,Food & Drink,Sale,-6.50,",
        ]
    ).encode("utf-8")

    r_imp = client.post(
        "/api/imports/csv",
        data={"account_id": acc["id"]},
        files=[("files", ("Chase8891_Activity.csv", cc_csv, "text/csv"))],
    )
    assert r_imp.status_code == 200

    ov = client.get("/api/overview").json()
    dups = ov["triage"]["duplicates"]
    assert len(dups) == 2

    manual_dup = next(d for d in dups if d["kind"] == "manual_vs_csv")
    assert manual_dup["manual_tx"]["id"] == manual_tx["id"]
    assert manual_dup["amount_usd"] == 84.50
    assert manual_dup["day_diff"] == 2

    double_dup = next(d for d in dups if d["kind"] == "double_charge")
    assert double_dup["amount_usd"] == 42.0
    assert double_dup["day_diff"] == 1
    assert "BISTRO DOUBLE" in double_dup["merchant_name"].upper()

    # 2b. Regression: editing/categorizing an imported row (sets manual_lock=1, triage_reviewed=1)
    #     must NOT silently suppress either a double-charge or a manual-vs-CSV collision!
    dining = next(c for c in cats if c["slug"] == "dining")
    assert client.patch(
        f"/api/transactions/{double_dup['first_tx']['id']}",
        json={"category_id": dining["id"]},
    ).status_code == 200
    assert client.patch(
        f"/api/transactions/{double_dup['second_tx']['id']}",
        json={"category_id": dining["id"]},
    ).status_code == 200
    ov_after_edit = client.get("/api/overview").json()
    assert len(ov_after_edit["triage"]["duplicates"]) == 2

    # 2c. Regression: Merge Memo + Remove Manual Dupe followed by Undo must restore the collision!
    imp_id = manual_dup["imported_tx"]["id"]
    assert client.patch(
        f"/api/transactions/{imp_id}",
        json={"memo": manual_tx["memo"], "triage_reviewed": True},
    ).status_code == 200
    assert client.delete(f"/api/transactions/{manual_tx['id']}").status_code == 200
    # Simulate Undo: revert imported memo/flag and recreate manual tx
    assert client.patch(
        f"/api/transactions/{imp_id}",
        json={"memo": "", "triage_reviewed": True},
    ).status_code == 200
    restored_manual = client.post(
        "/api/transactions",
        json={
            "account_id": acc["id"],
            "tx_date": "2026-04-10",
            "merchant_name": "Whole Foods Market",
            "amount_usd": -84.50,
            "flow_kind": "expense",
            "category_id": groceries["id"],
            "memo": "Dinner party groceries",
        },
    ).json()["transaction"]
    ov_after_undo = client.get("/api/overview").json()
    manual_dup_restored = [d for d in ov_after_undo["triage"]["duplicates"] if d["kind"] == "manual_vs_csv"]
    assert len(manual_dup_restored) == 1
    assert manual_dup_restored[0]["manual_tx"]["id"] == restored_manual["id"]

    # 3. Dismissing the double-charge clears it permanently via POST /api/triage/dismiss
    r_dis = client.post("/api/triage/dismiss", json={"tx_ids": double_dup["tx_ids"]})
    assert r_dis.status_code == 200
    assert r_dis.json()["dismissed_count"] == 2

    # 4. Merging manual memo onto imported row & deleting manual dupe resolves the collision
    r_patch = client.patch(
        f"/api/transactions/{imp_id}",
        json={"memo": restored_manual["memo"], "triage_reviewed": True},
    )
    assert r_patch.status_code == 200
    assert r_patch.json()["transaction"]["memo"] == "Dinner party groceries"
    assert client.delete(f"/api/transactions/{restored_manual['id']}").status_code == 200

    ov_after = client.get("/api/overview").json()
    assert ov_after["triage"]["duplicates"] == []
    assert ov_after["triage"]["duplicate_count"] == 0


def test_s6_category_drift_vs_prior_3m_rolling_baseline() -> None:
    cats = [{**c, "id": new_id("cat")} for c in DEFAULT_CATEGORIES]
    cat_id = {c["slug"]: c["id"] for c in cats}
    accounts = [{"id": "a_p", "name": "Chase CC", "entity_scope": "personal", "notes": ""}]

    def _tx(tid: str, dt: str, amt: float, slug: str) -> dict:
        return {
            "id": tid,
            "account_id": "a_p",
            "account_name": "Chase CC",
            "tx_date": dt,
            "raw_description": slug.upper(),
            "merchant_name": slug.title(),
            "merchant_key": slug.upper(),
            "amount_usd": amt,
            "flow_kind": "expense",
            "transfer_subtype": "",
            "entity_scope": "personal",
            "category_id": cat_id[slug],
            "is_one_off": False,
            "is_opaque": False,
            "triage_reviewed": True,
        }

    # 4 months: Jan, Feb, Mar = prior 3M baseline; Apr = current month
    # Dining: $400/mo in Jan-Mar -> $560 in Apr (+40.0%)
    # Groceries: $600/mo in Jan-Mar -> $480 in Apr (-20.0%)
    # Misc: $10/mo in Jan-Mar (<$25 baseline floor) -> $40 in Apr (delta_pct must be None!)
    txs = [
        _tx("d1", "2026-01-10", -400.0, "dining"),
        _tx("d2", "2026-02-10", -400.0, "dining"),
        _tx("d3", "2026-03-10", -400.0, "dining"),
        _tx("d4", "2026-04-10", -560.0, "dining"),
        _tx("g1", "2026-01-12", -600.0, "groceries"),
        _tx("g2", "2026-02-12", -600.0, "groceries"),
        _tx("g3", "2026-03-12", -600.0, "groceries"),
        _tx("g4", "2026-04-12", -480.0, "groceries"),
        _tx("x1", "2026-01-15", -10.0, "misc"),
        _tx("x2", "2026-02-15", -10.0, "misc"),
        _tx("x3", "2026-03-15", -10.0, "misc"),
        _tx("x4", "2026-04-15", -40.0, "misc"),
    ]

    ov = compute_overview(
        all_transactions=txs,
        accounts=accounts,
        categories=cats,
        user_settings={},
        scope="combined",
        timeframe="12m",
    )
    cats_by_slug = {c["slug"]: c for c in ov["categories"]}
    assert cats_by_slug["dining"]["baseline_3m_avg_usd"] == 400.0
    assert cats_by_slug["dining"]["recent_pace_usd"] == 560.0
    assert cats_by_slug["dining"]["delta_pct"] == 40.0

    assert cats_by_slug["groceries"]["baseline_3m_avg_usd"] == 600.0
    assert cats_by_slug["groceries"]["delta_pct"] == -20.0

    assert cats_by_slug["misc"]["baseline_3m_avg_usd"] == 10.0
    assert cats_by_slug["misc"]["delta_pct"] is None

    # Monthly drilldown for April also carries exact 3M drift badges
    apr = next(m for m in ov["monthly_trend"] if m["month"] == "2026-04")
    apr_cats = {c["slug"]: c for c in apr["top_categories"]}
    assert apr_cats["dining"]["delta_pct"] == 40.0
    assert apr_cats["groceries"]["delta_pct"] == -20.0

    # Single-Month view ("2026-04") STILL uses full history (Jan-Mar) as prior 3M baseline!
    ov_single = compute_overview(
        all_transactions=txs,
        accounts=accounts,
        categories=cats,
        user_settings={},
        scope="combined",
        timeframe="month",
        month="2026-04",
    )
    single_cats = {c["slug"]: c for c in ov_single["categories"]}
    assert single_cats["dining"]["baseline_3m_avg_usd"] == 400.0
    assert single_cats["dining"]["delta_pct"] == 40.0
    assert single_cats["groceries"]["delta_pct"] == -20.0
