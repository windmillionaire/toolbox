from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_spending_app
from app.prompts import build_advisor_prompt, extract_categorize_json, extract_proposals_from_response


def _make_settings(tmp_path: Path, allowlist_file: Path | None = None) -> Settings:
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
        allowlist_file=allowlist_file,
    )


def _login(client: TestClient, email: str) -> dict:
    r = client.post("/api/auth/dev-login", json={"email": email})
    assert r.status_code == 200
    return r.json()["user"]


def test_healthz_csrf_isolation_and_live_allowlist_revocation(tmp_path: Path) -> None:
    al_file = tmp_path / "allowlist.json"
    al_file.write_text(json.dumps({"admins": ["alice@example.com"], "members": ["bob@example.com"]}), encoding="utf-8")

    app = create_spending_app(_make_settings(tmp_path, allowlist_file=al_file))
    c_alice = TestClient(app)
    c_bob = TestClient(app)

    assert c_alice.get("/healthz").json() == {"ok": True}
    assert c_alice.get("/api/overview").status_code == 401

    _login(c_alice, "alice@example.com")
    _login(c_bob, "bob@example.com")

    # Cross-origin POST blocked
    r_csrf = c_alice.post("/api/accounts", json={"name": "Bad"}, headers={"Origin": "https://evil.example"})
    assert r_csrf.status_code == 403

    # Alice creates an account; Bob must NEVER see it
    r_acc = c_alice.post("/api/accounts", json={"name": "Alice Chase", "institution": "Chase", "account_type": "checking", "entity_scope": "personal"})
    assert r_acc.status_code == 200
    assert len(c_alice.get("/api/accounts").json()["accounts"]) == 1
    assert len(c_bob.get("/api/accounts").json()["accounts"]) == 0

    # Live allowlist revocation immediately blocks Bob
    al_file.write_text(json.dumps({"admins": ["alice@example.com"], "members": []}), encoding="utf-8")
    assert c_bob.get("/api/overview").status_code == 403


def test_csv_import_dedup_rules_categorize_apply_and_triage(tmp_path: Path) -> None:
    app = create_spending_app(_make_settings(tmp_path))
    client = TestClient(app)
    _login(client, "alice@example.com")

    acc = client.post(
        "/api/accounts",
        json={"name": "Hobby LLC Checking", "institution": "Chase", "account_type": "checking", "entity_scope": "llc"},
    ).json()["account"]

    csv_body = "\n".join(
        [
            "Details,Posting Date,Description,Amount,Type,Balance,Check or Slip #",
            "DEBIT,04/01/2026,ORIG CO NAME:NORTHSTAR LABS CONSULTING,-1800.00,ACH_DEBIT,12000.00,",
            "DEBIT,04/15/2026,ORIG CO NAME:NORTHSTAR LABS CONSULTING,-1800.00,ACH_DEBIT,10200.00,",
            "DEBIT,04/20/2026,ORIG CO NAME:GITHUB INC,-44.00,ACH_DEBIT,10156.00,",
        ]
    ).encode("utf-8")

    # First upload inserts 3 rows
    r1 = client.post(
        "/api/imports/csv",
        data={"account_id": acc["id"]},
        files=[("files", ("llc_apr.csv", csv_body, "text/csv"))],
    )
    assert r1.status_code == 200
    s1 = r1.json()["summary"]
    assert s1["rows_inserted"] == 3
    assert s1["rows_duplicate"] == 0
    assert s1["uncategorized_merchant_groups"] == 1  # NORTHSTAR LABS CONSULTING

    # Re-uploading overlapping CSV deduplicates all 3 rows cleanly
    r2 = client.post(
        "/api/imports/csv",
        data={"account_id": acc["id"]},
        files=[("files", ("llc_apr_overlap.csv", csv_body, "text/csv"))],
    )
    assert r2.status_code == 200
    assert r2.json()["summary"]["rows_inserted"] == 0
    assert r2.json()["summary"]["rows_duplicate"] == 3

    # Unknown preview sees NORTHSTAR LABS CONSULTING (2 txs, $3600)
    unk = client.get("/api/categorize/unknowns").json()
    assert unk["total_groups"] == 1
    mkey = unk["merchant_groups"][0]["merchant_key"]
    assert unk["merchant_groups"][0]["total_usd"] == 3600.0

    # Exact merchant_key filter returns ONLY the exact 2 uncategorized rows (not substring matches)
    exact_rows = client.get(
        "/api/transactions",
        params={"merchant_key": mkey, "scope": "llc", "only_uncategorized": "true"},
    ).json()["transactions"]
    assert len(exact_rows) == 2
    assert all(r["merchant_key"] == mkey for r in exact_rows)

    # Applying AI categorizer suggestion updates both rows and saves a reusable rule
    ap = client.post(
        "/api/categorize/apply",
        json={
            "items": [
                {
                    "merchant_key": mkey,
                    "clean_name": "Northstar Labs",
                    "flow_kind": "expense",
                    "category_slug": "llc_contractors",
                    "entity_scope": "llc",
                    "rule_pattern": "NORTHSTAR LABS",
                    "save_rule": True,
                }
            ]
        },
    )
    assert ap.status_code == 200
    assert ap.json()["rules_saved"] == 1
    assert ap.json()["transactions_updated"] == 2
    assert client.get("/api/categorize/unknowns").json()["total_groups"] == 0

    # Unsafe generic rail/check patterns must be rejected from merchant_rules
    r_bad_rule = client.post("/api/rules", json={"pattern": "CHECK PAID", "flow_kind": "expense"})
    assert r_bad_rule.status_code == 400
    r_bad_apply = client.post(
        "/api/categorize/apply",
        json={
            "items": [
                {
                    "merchant_key": "CHECK 1009",
                    "clean_name": "Check #1009",
                    "flow_kind": "expense",
                    "category_slug": "transport",
                    "entity_scope": "personal",
                    "rule_pattern": "CHECK PAID",
                    "save_rule": True,
                }
            ]
        },
    )
    assert r_bad_apply.status_code == 200
    assert r_bad_apply.json()["rules_saved"] == 0

    # Persistent AI suggestions survive reload, prune selectively on apply, and support dismiss
    db = app.state.db
    user_id = client.get("/api/me").json()["user"]["id"]
    saved = db.upsert_ai_suggestions(
        user_id,
        [
            {
                "merchant_key": "STAYING VENDOR",
                "entity_scope": "llc",
                "sample_description": "ORIG CO NAME:STAYING VENDOR",
                "tx_count": 1,
                "total_usd": 450.0,
                "clean_name": "Staying Vendor",
                "flow_kind": "expense",
                "category_slug": "llc_other",
                "category_name": "LLC Other",
                "rule_pattern": "STAYING VENDOR",
                "save_rule": True,
                "confidence": "medium",
                "reason": "Test saved suggestion",
            }
        ],
    )
    assert len(saved) == 1
    ov_with_sug = client.get("/api/overview").json()
    assert len(ov_with_sug["ai_suggestions"]) == 1
    assert ov_with_sug["ai_suggestions"][0]["merchant_key"] == "STAYING VENDOR"
    assert client.delete(f"/api/categorize/suggestions/{saved[0]['id']}").status_code == 200
    assert client.get("/api/overview").json()["ai_suggestions"] == []


def test_demo_seed_proposals_and_advisor_prompt_with_portfolio_bridge(tmp_path: Path) -> None:
    app = create_spending_app(_make_settings(tmp_path))
    client = TestClient(app)
    _login(client, "alice@example.com")

    assert client.post("/api/demo/seed").status_code == 200
    ov = client.get("/api/overview", params={"scope": "combined", "timeframe": "12m"}).json()
    assert ov["is_sample_data"] is True
    assert ov["kpis"]["taxes_usd"] == 11500.0
    assert ov["kpis"]["one_off_spend_usd"] == 8400.0
    assert ov["kpis"]["net_schwab_draw_usd"] == 72000.0  # 6 months * $12k, deduped across Chase + Schwab!
    assert ov["kpis"]["net_llc_funding_usd"] == 25200.0  # 6 months * $4.2k, deduped across Personal + LLC!

    # Test advisor prompt renders live Portfolio Planner withdrawal rates & runway
    fake_portfolio = {
        "found": True,
        "as_of_date": "2026-12-01",
        "is_sample_portfolio": False,
        "total_investable_usd": 4000000.0,
        "core_investable_usd": 3500000.0,
        "legacy_value_usd": 500000.0,
        "fixed_income_and_cash_usd": 800000.0,
        "tax_buckets": [{"key": "taxable", "label": "Taxable", "value_usd": 2500000.0, "pct": 62.5}],
        "leaf_allocations": [{"slug": "us_equity", "name": "US Equities", "actual_usd": 2400000.0, "actual_pct": 60.0, "target_pct": 60.0, "drift_pct": 0.0}],
        "life_context": {
            "current_age": 50,
            "annual_spending_usd": 140000.0,
            "other_annual_income_usd": 0.0,
            "outside_assets": [],
            "net_outside_equity_usd": 900000.0,
            "combined_net_worth_usd": 4900000.0,
            "ips_notes": "Hold 5+ years of bonds.",
        },
    }
    prompt = build_advisor_prompt(
        user_message="Can I afford the LLC hobby long-term?",
        overview=ov,
        all_time_overview=ov,
        accounts=ov["accounts"],
        categories=ov["categories_master"],
        user_settings=ov["settings"],
        portfolio_context=fake_portfolio,
        client_context={"active_tab": "overview"},
    )
    assert "Live Portfolio Planner Context" in prompt
    assert "Personal Baseline only" in prompt
    assert "Personal Baseline + LLC" in prompt
    assert "FI+Cash runway" in prompt

    # Proposal extraction + apply (update_life_notes & create_rule)
    raw_reply = """Here are two quick cleanups:
```spending-proposal
{
  "proposal_type": "update_life_notes",
  "title": "Save LLC Sunset Note",
  "summary": "Append note that LLC hobby runs for 5 more years.",
  "payload": {"mode": "append", "notes": "- Plan to evaluate LLC hobby budget after 2030."}
}
```
"""
    clean_md, props = extract_proposals_from_response(raw_reply)
    assert "spending-proposal" not in clean_md
    assert len(props) == 1

    # Verify categorize JSON extraction helper
    cat_arr = extract_categorize_json(
        '```json\n[{"merchant_key": "ACME", "category_slug": "shopping", "confidence": "high"}]\n```'
    )
    assert len(cat_arr) == 1 and cat_arr[0]["merchant_key"] == "ACME"

    # Save proposal in DB and apply via endpoint
    db = app.state.db
    user_id = client.get("/api/me").json()["user"]["id"]
    thr = db.get_or_create_active_thread(user_id)
    msg = db.add_chat_message(user_id, thr["id"], role="assistant", content=clean_md)
    saved = db.create_chat_proposal(user_id, thr["id"], msg["id"], **props[0])
    r_ap = client.post(f"/api/chat/proposals/{saved['id']}/apply")
    assert r_ap.status_code == 200
    assert r_ap.json()["proposal"]["status"] == "applied"
    assert "evaluate LLC hobby budget after 2030" in client.get("/api/settings").json()["settings"]["life_notes"]

    # Verify server-side sorting (largest outflows first, largest inflows first, merchant A-Z) & total_count
    by_outflow = client.get(
        "/api/transactions",
        params={"flow_kind": "expense", "sort_by": "amount", "sort_dir": "desc"},
    ).json()
    assert by_outflow["total_count"] == len(by_outflow["transactions"])
    amts = [t["amount_usd"] for t in by_outflow["transactions"]]
    assert amts == sorted(amts)  # most negative (largest spend) first!

    by_inflow = client.get(
        "/api/transactions",
        params={"sort_by": "amount", "sort_dir": "asc", "limit": 5},
    ).json()
    assert by_inflow["total_count"] >= len(by_inflow["transactions"])
    in_amts = [t["amount_usd"] for t in by_inflow["transactions"]]
    assert in_amts == sorted(in_amts, reverse=True)

    # Verify custom LLC display label persists via settings and flows into advisor prompt
    r_set = client.patch("/api/settings", json={"llc_label": "StudioCo"})
    assert r_set.status_code == 200
    assert r_set.json()["settings"]["llc_label"] == "StudioCo"
    custom_prompt = build_advisor_prompt(
        user_message="How much did StudioCo spend?",
        overview=ov,
        all_time_overview=ov,
        accounts=ov["accounts"],
        categories=ov["categories_master"],
        user_settings=r_set.json()["settings"],
        portfolio_context=fake_portfolio,
        client_context={"active_tab": "overview"},
    )
    assert "Personal Baseline + StudioCo" in custom_prompt
    assert "Net StudioCo Funding" in custom_prompt

    # Verify cross-scope category pick auto-syncs entity_scope, and toggling entity_scope clears mismatched category
    cats_by_slug = {c["slug"]: c["id"] for c in ov["categories_master"]}
    sample_personal_tx = client.get(
        "/api/transactions",
        params={"scope": "personal", "flow_kind": "expense", "limit": 1},
    ).json()["transactions"][0]
    r_cross = client.patch(
        f"/api/transactions/{sample_personal_tx['id']}",
        json={"category_id": cats_by_slug["llc_software"]},
    )
    assert r_cross.status_code == 200
    assert r_cross.json()["transaction"]["entity_scope"] == "llc"
    assert r_cross.json()["transaction"]["category_id"] == cats_by_slug["llc_software"]

    r_flip = client.patch(
        f"/api/transactions/{sample_personal_tx['id']}",
        json={"entity_scope": "personal"},
    )
    assert r_flip.status_code == 200
    assert r_flip.json()["transaction"]["entity_scope"] == "personal"
    assert r_flip.json()["transaction"]["category_id"] is None

    # Verify create_category (with tx move) and rename_category proposals
    cat_props_md = """```spending-proposal
[
  {
    "proposal_type": "create_category",
    "title": "Create Gifts & Support",
    "summary": "Separate personal gifts from charitable giving.",
    "payload": {
      "name": "Gifts & Support",
      "entity_scope": "personal",
      "color": "#65a30d",
      "slug": "gifts_support",
      "tx_ids": ["__TX_ID__"]
    }
  },
  {
    "proposal_type": "rename_category",
    "title": "Rename Gifts & Support",
    "summary": "Polish label.",
    "payload": {
      "category_slug": "gifts_support",
      "new_name": "Gifts & Personal Support"
    }
  }
]
```""".replace("__TX_ID__", sample_personal_tx["id"])
    _, cat_props = extract_proposals_from_response(cat_props_md)
    assert len(cat_props) == 2
    p_create = db.create_chat_proposal(user_id, thr["id"], msg["id"], **cat_props[0])
    p_rename = db.create_chat_proposal(user_id, thr["id"], msg["id"], **cat_props[1])
    # Out-of-order rename before create returns 404 instead of silently succeeding
    assert client.post(f"/api/chat/proposals/{p_rename['id']}/apply").status_code == 404
    r_cc = client.post(f"/api/chat/proposals/{p_create['id']}/apply")
    assert r_cc.status_code == 200
    assert "moved 1 transaction" in r_cc.json()["detail"]
    r_rc = client.post(f"/api/chat/proposals/{p_rename['id']}/apply")
    assert r_rc.status_code == 200
    all_cats_after = {c["slug"]: c["name"] for c in client.get("/api/categories").json()["categories"]}
    assert all_cats_after["gifts_support"] == "Gifts & Personal Support"

    # Clear sample data resets workspace cleanly
    assert client.post("/api/data/clear", json={"scope": "sample"}).status_code == 200
    assert client.get("/api/accounts").json()["accounts"] == []


def test_cross_account_electronic_withdrawal_auto_matches_chase_and_cc(tmp_path: Path) -> None:
    app = create_spending_app(_make_settings(tmp_path))
    client = TestClient(app)
    _login(client, "alice@example.com")

    sw = client.post(
        "/api/accounts",
        json={"name": "Schwab Checking", "institution": "Schwab", "account_type": "checking", "entity_scope": "personal"},
    ).json()["account"]
    chase = client.post(
        "/api/accounts",
        json={"name": "Chase Personal Checking", "institution": "Chase", "account_type": "checking", "entity_scope": "personal"},
    ).json()["account"]
    cc = client.post(
        "/api/accounts",
        json={"name": "Chase Sapphire", "institution": "Chase", "account_type": "credit_card", "entity_scope": "personal"},
    ).json()["account"]

    # 1. Import Schwab CSV FIRST — "Funds Transfer from Brokerage ...465" must be transfer/schwab_draw (NOT income!),
    #    while opaque "Electronic Withdrawal" lands as uncategorized expense initially.
    #    Also verify uploading a Chase CSV into a Schwab account is blocked with 409!
    wrong_chase_csv = b"Details,Posting Date,Description,Amount,Type,Balance,Check or Slip #\nDEBIT,06/05/2026,TEST,-10.00,ACH_DEBIT,100.00,\n"
    r_mismatch = client.post(
        "/api/imports/csv",
        data={"account_id": sw["id"]},
        files=[("files", ("wrong.csv", wrong_chase_csv, "text/csv"))],
    )
    assert r_mismatch.status_code == 409

    sw_csv = "\n".join(
        [
            "Date,Status,Type,CheckNumber,Description,Withdrawal,Deposit,RunningBalance",
            "06/04/2026,Posted,TRANSFER,,Funds Transfer from Brokerage ...465,,$12000.00,$32000.00",
            "06/05/2026,Posted,ACH,,Electronic Withdrawal,$12000.00,,$20000.00",
            "06/10/2026,Posted,ACH,,Electronic Withdrawal,$3412.55,,$16587.45",
        ]
    ).encode("utf-8")
    r_sw = client.post("/api/imports/csv", data={"account_id": sw["id"]}, files=[("files", ("sw.csv", sw_csv, "text/csv"))])
    assert r_sw.status_code == 200
    assert r_sw.json()["summary"]["uncategorized_merchant_groups"] == 1
    ov_sw = client.get("/api/overview", params={"scope": "combined", "timeframe": "12m"}).json()
    assert ov_sw["kpis"]["income_usd"] == 0.0
    assert ov_sw["kpis"]["net_schwab_draw_usd"] == 12000.0

    # 2. Import Chase Personal Checking CSV — $12,000 deposit 1 day later auto-matches Schwab Electronic Withdrawal
    #    as internal_transfer so the $12,000 Brokerage -> Schwab Checking -> Chase Checking flow is NOT double-counted!
    chase_csv = "\n".join(
        [
            "Details,Posting Date,Description,Amount,Type,Balance,Check or Slip #",
            "CREDIT,06/06/2026,ACH CREDIT RECEIVED,12000.00,ACH_CREDIT,18000.00,",
            "CREDIT,06/12/2026,RANDOM REFUND,50.00,ACH_CREDIT,18050.00,",
        ]
    ).encode("utf-8")
    r_ch = client.post("/api/imports/csv", data={"account_id": chase["id"]}, files=[("files", ("ch.csv", chase_csv, "text/csv"))])
    assert r_ch.status_code == 200
    assert r_ch.json()["summary"]["matched_transfer_pairs"] == 1

    # 3. Import Chase Credit Card CSV — $3,412.55 Payment auto-matches the second Electronic Withdrawal,
    #    while an unrelated $50.00 CC purchase MUST NOT match the $50 checking credit!
    cc_csv = "\n".join(
        [
            "Transaction Date,Post Date,Description,Category,Type,Amount,Memo",
            "06/11/2026,06/11/2026,AUTOMATIC PAYMENT - THANK,,Payment,3412.55,",
            "06/12/2026,06/12/2026,CHIPOTLE 1234,Food & Drink,Sale,-50.00,",
        ]
    ).encode("utf-8")
    r_cc = client.post("/api/imports/csv", data={"account_id": cc["id"]}, files=[("files", ("cc.csv", cc_csv, "text/csv"))])
    assert r_cc.status_code == 200
    assert r_cc.json()["summary"]["matched_transfer_pairs"] == 1

    # Zero uncategorized spending, $12k Brokerage Draw counted ONCE (never $24k!), and $50 diner remains expense
    ov = client.get("/api/overview", params={"scope": "combined", "timeframe": "12m"}).json()
    assert ov["kpis"]["uncategorized_count"] == 0
    assert ov["kpis"]["total_spend_usd"] == 50.0
    assert ov["kpis"]["net_schwab_draw_usd"] == 12000.0

    # Verify matched transfer memos explain where the Electronic Withdrawals went
    sw_txs = client.get("/api/transactions", params={"account_id": sw["id"]}).json()["transactions"]
    assert all(t["flow_kind"] == "transfer" for t in sw_txs)
    subtypes = {t["transfer_subtype"] for t in sw_txs}
    assert subtypes == {"schwab_draw", "internal_transfer", "cc_payment"}
    assert any("Chase Personal Checking" in t["memo"] for t in sw_txs)
    assert any("Chase Sapphire" in t["memo"] for t in sw_txs)


def test_timezone_awareness_on_overview_receipt_and_export(tmp_path: Path, monkeypatch) -> None:
    """At 01:30 UTC Dec 25, America/Los_Angeles clients get Dec 24 for overview anchor, receipt prompt, and export."""
    from datetime import UTC, datetime
    from zoneinfo import ZoneInfo

    import app.tz as tz_mod
    from app.extractor import _build_receipt_prompt

    fixed_utc = datetime(2026, 12, 25, 1, 30, 0, tzinfo=UTC)
    monkeypatch.setattr(
        tz_mod,
        "now_in_tz",
        lambda tz_name: fixed_utc.astimezone(ZoneInfo(tz_mod.validate_tz(tz_name) or "UTC")),
    )

    cfg = _make_settings(tmp_path)
    app = create_spending_app(cfg)
    client = TestClient(app)
    _login(client, "alice@example.com")

    ov = client.get("/api/overview", headers={"X-Timezone": "America/Los_Angeles"}).json()
    assert ov["date_to"] == "2026-12-24"

    client.cookies.set("toolbox_tz", "America/Los_Angeles")
    exp = client.get("/api/export?format=json")
    assert exp.status_code == 200
    assert "spending-export-2026-12-24.json" in exp.headers.get("Content-Disposition", "")

    prompt = _build_receipt_prompt([], today_iso="2026-12-24")
    assert "Today's date: 2026-12-24" in prompt


def test_internal_context_bridge_for_tax_checkup(tmp_path: Path) -> None:
    from dataclasses import replace

    cfg = replace(_make_settings(tmp_path), internal_context_token="bridge-secret-xyz")
    app = create_spending_app(cfg)
    client = TestClient(app)
    _login(client, "alice@example.com")

    # Rejects missing/invalid token and proxied Cloudflare requests
    assert client.get("/internal/context", params={"email": "alice@example.com"}).status_code == 403
    assert (
        client.get(
            "/internal/context",
            params={"email": "alice@example.com"},
            headers={"Authorization": "Bearer wrong"},
        ).status_code
        == 403
    )
    assert (
        client.get(
            "/internal/context",
            params={"email": "alice@example.com"},
            headers={"Authorization": "Bearer bridge-secret-xyz", "cf-ray": "abc"},
        ).status_code
        == 403
    )

    p_acc = client.post(
        "/api/accounts",
        json={"name": "Personal Checking", "institution": "Chase", "account_type": "checking", "entity_scope": "personal"},
    ).json()["account"]
    llc_acc = client.post(
        "/api/accounts",
        json={"name": "Hobby LLC Checking", "institution": "Chase", "account_type": "checking", "entity_scope": "llc"},
    ).json()["account"]

    # Record tax payments + LLC expense (0 gross LLC inflows)
    assert client.post(
        "/api/transactions",
        json={
            "account_id": p_acc["id"],
            "tx_date": "2026-04-15",
            "merchant_name": "IRS USATAXPYMT Q1 EST",
            "amount_usd": -6000.0,
            "flow_kind": "tax",
            "entity_scope": "personal",
        },
    ).status_code == 200
    assert client.post(
        "/api/transactions",
        json={
            "account_id": p_acc["id"],
            "tx_date": "2026-06-15",
            "merchant_name": "CA FTB WEB PAY",
            "amount_usd": -2500.0,
            "flow_kind": "tax",
            "entity_scope": "personal",
        },
    ).status_code == 200
    assert client.post(
        "/api/transactions",
        json={
            "account_id": llc_acc["id"],
            "tx_date": "2026-03-10",
            "merchant_name": "CA FTB FORM 3522 LLC TAX",
            "amount_usd": -800.0,
            "flow_kind": "expense",
            "entity_scope": "llc",
        },
    ).status_code == 200

    res = client.get(
        "/internal/context",
        params={"email": "alice@example.com", "tax_year": 2026},
        headers={"Authorization": "Bearer bridge-secret-xyz"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["found"] is True
    assert body["tax_year"] == 2026
    assert body["tax_paid_usd"] == 8500.0
    assert body["llc"]["gross_inflows_usd"] == 0.0
    assert body["llc"]["gross_expenses_usd"] == 800.0
    assert body["llc"]["has_inflows"] is False
    jurisdictions = {p["jurisdiction"] for p in body["tax_payments"]}
    assert {"federal", "ca"}.issubset(jurisdictions)



