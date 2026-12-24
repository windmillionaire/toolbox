from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_portfolio_app
from app.prompts import build_advisor_prompt, extract_proposals_from_response


def _make_settings(
    tmp_path: Path,
    allowlist_file: Path | None = None,
    internal_context_token: str = "",
) -> Settings:
    return Settings(
        root_dir=tmp_path,
        data_dir=tmp_path / "data",
        portfolio_origin="http://testserver",
        wake_origin="https://wake.example.com",
        google_oauth_client_id="",
        app_secret_key="test-secret-key-1234567890abcdef",
        admin_emails=frozenset({"alice@example.com"}),
        member_emails=frozenset({"bob@example.com"}),
        gemini_api_key="",
        member_default_model="gemini-4-neon-high",
        member_default_effort="high",
        admin_default_model="gemini-4-neon-high",
        admin_default_effort="high",
        member_monthly_token_limit=0,
        admin_gemini_dir=tmp_path / "gemini-admin",
        agent_image="study-agent:latest",
        sandbox_network="study_sandbox_net",
        activity_touch_path=tmp_path / "last-active",
        dev_bypass_email="alice@example.com",
        internal_context_token=internal_context_token,
        allowlist_file=allowlist_file,
    )


def _login(client: TestClient, email: str) -> dict:
    r = client.post("/api/auth/dev-login", json={"email": email})
    assert r.status_code == 200
    return r.json()["user"]


def test_healthz_csrf_and_strict_per_user_isolation(tmp_path: Path) -> None:
    app = create_portfolio_app(_make_settings(tmp_path))
    alice = TestClient(app)
    bob = TestClient(app)

    assert alice.get("/healthz").json() == {"ok": True}
    assert alice.get("/api/me").status_code == 401

    _login(alice, "alice@example.com")
    _login(bob, "bob@example.com")

    # Cross-origin POST blocked by CSRF middleware
    bad = alice.post(
        "/api/accounts",
        json={"name": "Evil"},
        headers={"Origin": "https://evil.example"},
    )
    assert bad.status_code == 403

    # Alice creates an account & seeds demo data
    seed = alice.post("/api/demo/seed")
    assert seed.status_code == 200
    alice_ov = alice.get("/api/portfolio/overview").json()
    assert len(alice_ov["accounts"]) == 3
    alice_acc_id = alice_ov["accounts"][0]["id"]

    # Bob sees zero accounts and cannot touch Alice's account
    bob_ov = bob.get("/api/portfolio/overview").json()
    assert bob_ov["accounts"] == []
    assert bob.patch(f"/api/accounts/{alice_acc_id}", json={"name": "Stolen"}).status_code == 404
    assert bob.delete(f"/api/accounts/{alice_acc_id}").status_code == 404


def test_live_allowlist_revocation(tmp_path: Path) -> None:
    allow_file = tmp_path / "portfolio.json"
    allow_file.write_text(json.dumps({"admins": ["alice@example.com"], "members": ["bob@example.com"]}), encoding="utf-8")
    app = create_portfolio_app(_make_settings(tmp_path, allowlist_file=allow_file))
    bob = TestClient(app)
    _login(bob, "bob@example.com")
    assert bob.get("/api/me").status_code == 200

    # Remove Bob from live allowlist file
    allow_file.write_text(json.dumps({"admins": ["alice@example.com"], "members": []}), encoding="utf-8")
    assert bob.get("/api/me").status_code == 403


def test_end_to_end_csv_upload_commit_raw_purge_whatif_and_ics(tmp_path: Path) -> None:
    app = create_portfolio_app(_make_settings(tmp_path))
    client = TestClient(app)
    _login(client, "alice@example.com")

    csv_body = (
        "Account Number,Account Name,Symbol,Description,Quantity,Last Price,Current Value,Cost Basis Total\n"
        "Z11112222,Fidelity Taxable,VTI,Vanguard Total Stock ETF,300,$300.00,$90000.00,$60000.00\n"
        "Z11112222,Fidelity Taxable,SPAXX,Fidelity Money Market,10000,$1.00,$10000.00,$10000.00\n"
    )
    up = client.post(
        "/api/imports/upload",
        files={"file": ("fidelity_2025.csv", csv_body.encode("utf-8"), "text/csv")},
        data={"delete_raw_on_commit": "true"},
    )
    assert up.status_code == 200
    imp = up.json()["import"]
    assert imp["status"] == "ready"
    assert imp["pii_redactions"].get("account_numbers", 0) >= 1
    raw_path = Path(imp["raw_file_path"])
    assert raw_path.is_file()

    # Commit staged import -> raw file purged automatically!
    commit = client.post(f"/api/imports/{imp['id']}/commit", json={"delete_raw_on_commit": True})
    assert commit.status_code == 200
    assert commit.json()["raw_file_purged"] is True
    assert not raw_path.exists()

    # Run What-If without live network fetch and promote to Action To-Do List
    wif = client.post(
        "/api/whatif/analyze",
        json={
            "ticker": "MU",
            "funding_source": "new_cash",
            "sizing_mode": "pct_portfolio",
            "sizing_value": 2.0,
            "refresh_market": False,
        },
    )
    assert wif.status_code == 200
    res = wif.json()["result"]
    assert res["overlap"]["indirect_etf_usd"] > 0

    prom = client.post(
        "/api/whatif/promote-to-plan",
        json={"ticker": "MU", "trade_usd": res["trade_usd"], "funding_source": "new_cash"},
    )
    assert prom.status_code == 200
    assert any(a["ticker"] == "MU" for a in prom.json()["plan"]["actions"])

    # Download recurring .ics calendar reminder
    ics = client.get("/api/reminders/calendar.ics")
    assert ics.status_code == 200
    assert "text/calendar" in ics.headers["content-type"]
    assert "BEGIN:VCALENDAR" in ics.text


def test_ai_proposal_extraction_and_apply(tmp_path: Path) -> None:
    app = create_portfolio_app(_make_settings(tmp_path))
    client = TestClient(app)
    user = _login(client, "alice@example.com")

    md_with_proposal = """Here is a tighter policy for your flyers sleeve.

```portfolio-proposal
{"proposal_type": "update_policy", "title": "Cap Flyers at 4%", "summary": "Lower flyer sleeve cap to 4% and single stock cap to 2%.", "payload": {"max_flyer_sleeve_pct": 4.0, "max_single_stock_pct": 2.0}}
```
"""
    clean_md, props = extract_proposals_from_response(md_with_proposal)
    assert "portfolio-proposal" not in clean_md
    assert len(props) == 1

    db = app.state.db
    thread = db.get_or_create_default_thread(user["id"])
    msg = db.add_chat_message(user["id"], thread["id"], role="assistant", content=clean_md)
    saved = db.create_chat_proposal(
        user["id"],
        thread_id=thread["id"],
        message_id=msg["id"],
        **props[0],
    )

    apply_resp = client.post(f"/api/chat/proposals/{saved['id']}/apply")
    assert apply_resp.status_code == 200
    assert apply_resp.json()["proposal"]["status"] == "applied"
    assert db.get_policy(user["id"])["max_flyer_sleeve_pct"] == 4.0
    assert db.get_policy(user["id"])["max_single_stock_pct"] == 2.0


def test_sample_portfolio_detection_and_clear(tmp_path: Path) -> None:
    app = create_portfolio_app(_make_settings(tmp_path))
    client = TestClient(app)
    _login(client, "alice@example.com")

    seeded = client.post("/api/demo/seed")
    assert seeded.status_code == 200
    assert seeded.json()["overview"]["is_sample_portfolio"] is True

    cleared = client.post("/api/portfolio/clear", json={"scope": "sample"})
    assert cleared.status_code == 200
    assert cleared.json()["deleted"]["accounts"] == 3
    assert cleared.json()["overview"]["accounts"] == []
    assert cleared.json()["overview"]["is_sample_portfolio"] is False


def test_chat_attachments_auto_rebalance_account_and_staged_skip(tmp_path: Path) -> None:
    app = create_portfolio_app(_make_settings(tmp_path))
    client = TestClient(app)
    _login(client, "alice@example.com")

    # 1. Create and patch is_auto_rebalancing on an account
    acc_resp = client.post(
        "/api/accounts",
        json={
            "name": "Schwab Intelligent Portfolios",
            "institution": "Charles Schwab",
            "account_type": "traditional_ira",
            "tax_bucket": "tax_deferred",
            "is_auto_rebalancing": True,
        },
    )
    assert acc_resp.status_code == 200
    acc = acc_resp.json()["account"]
    assert acc["is_auto_rebalancing"] is True

    patch_resp = client.patch(f"/api/accounts/{acc['id']}", json={"is_auto_rebalancing": False})
    assert patch_resp.status_code == 200
    assert patch_resp.json()["account"]["is_auto_rebalancing"] is False

    # 2. Upload multi-account Schwab CSV where DAF is auto-flagged include_in_import=False and verify commit skips it
    schwab_csv = (
        '"Positions for All-Accounts as of 12/31/2025"\n\n'
        '"Individual ...7777"\n'
        '"Symbol","Description","Qty (Quantity)","Price","Mkt Val (Market Value)","Cost Basis"\n'
        '"VTI","VANGUARD TOTAL STOCK ETF","100","$300.00","$30,000.00","$20,000.00"\n'
        '"Account Total","","","","$30,000.00","$20,000.00"\n\n'
        '"Schwab Charitable DAF ...8888"\n'
        '"Symbol","Description","Qty (Quantity)","Price","Mkt Val (Market Value)","Cost Basis"\n'
        '"SWTSX","SCHWAB TOTAL STOCK","100","$90.00","$9,000.00","$4,000.00"\n'
        '"Account Total","","","","$9,000.00","$4,000.00"\n'
    )
    up = client.post(
        "/api/imports/upload",
        files={"file": ("schwab_all.csv", schwab_csv.encode("utf-8"), "text/csv")},
        data={"delete_raw_on_commit": "true"},
    )
    assert up.status_code == 200
    imp = up.json()["import"]
    assert len(imp["parsed_payload"]["accounts"]) == 2
    daf_entry = next(a for a in imp["parsed_payload"]["accounts"] if a["account_mask"] == "****8888")
    assert daf_entry["include_in_import"] is False

    commit = client.post(f"/api/imports/{imp['id']}/commit", json={"delete_raw_on_commit": True})
    assert commit.status_code == 200
    assert len(commit.json()["snapshots"]) == 1
    ov = client.get("/api/portfolio/overview").json()
    assert not any("DAF" in a["name"] for a in ov["accounts"])
    assert any(a["account_mask"] == "****7777" for a in ov["accounts"])

    # 3. Upload a chat attachment (image/note) and reject unsupported executable extensions
    png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
    att = client.post(
        "/api/chat/attachments",
        files={"file": ("my_allocation_plan.png", png_bytes, "image/png")},
    )
    assert att.status_code == 200
    att_info = att.json()["attachment"]
    assert att_info["filename"] == "my_allocation_plan.png"
    assert att_info["relpath"].startswith("attachments/")

    bad_att = client.post(
        "/api/chat/attachments",
        files={"file": ("malware.exe", b"MZ", "application/octet-stream")},
    )
    assert bad_att.status_code == 400


def test_rebalance_action_delete_edit_and_advisor_checklist_proposals(tmp_path: Path) -> None:
    app = create_portfolio_app(_make_settings(tmp_path))
    alice = TestClient(app)
    bob = TestClient(app)
    user = _login(alice, "alice@example.com")
    _login(bob, "bob@example.com")

    db = app.state.db
    plan = db.create_rebalance_plan(
        user["id"],
        title="Advisor Action Checklist",
        mode="full_tax_aware",
        new_cash_usd=0.0,
        min_trade_usd=250.0,
        pricing_mode="statement",
        summary={},
        actions=[
            {"action": "sell", "ticker": "ACME", "amount_usd": 15000.0, "account_name": "Brokerage", "institution": "Schwab", "tax_bucket": "taxable", "rationale": "Harvest loss"},
            {"action": "buy", "ticker": "AVUV", "amount_usd": 15000.0, "account_name": "Brokerage", "institution": "Schwab", "tax_bucket": "taxable", "rationale": "Redeploy proceeds"},
            {"action": "buy", "ticker": "VGIT", "amount_usd": 25000.0, "account_name": "Brokerage", "institution": "Schwab", "tax_bucket": "taxable", "rationale": "Close bond gap"},
        ],
    )
    act_sell, act_avuv, act_vgit = plan["actions"]

    # 1. Advisor prompt must expose every individual checklist item with its exact action_id AND all holdings across accounts (not capped at 18!)
    many_holdings = [
        {"id": f"h_tax_{i}", "account_id": "acc_tax", "account_name": "Brokerage", "tax_bucket": "taxable", "ticker": f"ETF{i}", "name": f"ETF {i}", "effective_value_usd": 20000.0 - i * 250, "splits": []}
        for i in range(20)
    ] + [
        {"id": "h_ira_1", "account_id": "acc_ira", "account_name": "Retirement", "tax_bucket": "tax_deferred", "ticker": "DFAS", "name": "Dimensional US Small Cap", "effective_value_usd": 6000.0, "splits": []},
        {"id": "h_ira_2", "account_id": "acc_ira", "account_name": "Retirement", "tax_bucket": "tax_deferred", "ticker": "DFEM", "name": "Dimensional EM", "effective_value_usd": 5500.0, "splits": []},
    ]
    prompt = build_advisor_prompt(
        user_message="Drop VGIT and cut AVUV to $10k",
        overview={
            "total_value_usd": 400000.0,
            "leaf_allocations": [],
            "tax_buckets": [],
            "accounts": [
                {"id": "acc_tax", "name": "Brokerage", "institution": "Schwab", "tax_bucket": "taxable", "total_value_usd": 388500.0, "as_of_date": "2026-12-23", "holdings_count": 20},
                {"id": "acc_ira", "name": "Retirement", "institution": "Schwab", "tax_bucket": "tax_deferred", "total_value_usd": 11500.0, "as_of_date": "2026-12-23", "holdings_count": 2},
            ],
            "holdings": many_holdings,
            "guardrails": [],
        },
        policy={"drift_abs_threshold_pct": 3.0, "drift_rel_threshold_pct": 25.0},
        target_buckets=[],
        active_plan=plan,
        client_context={},
    )
    assert act_sell["id"] in prompt
    assert act_vgit["id"] in prompt
    assert "VGIT" in prompt
    assert "DFAS" in prompt and "DFEM" in prompt

    # 2. Bob cannot delete Alice's action; Alice can delete an individual item via DELETE endpoint
    assert bob.delete(f"/api/rebalance/actions/{act_sell['id']}").status_code == 404
    del_resp = alice.delete(f"/api/rebalance/actions/{act_sell['id']}")
    assert del_resp.status_code == 200
    assert len(db.get_rebalance_plan(user["id"], plan["id"])["actions"]) == 2

    # 3. Advisor 1-click proposals can update & remove specific checklist items
    md = f"""Updated your checklist as requested.

```portfolio-proposal
{{"proposal_type": "update_rebalance_action", "title": "Resize AVUV Buy to $10,000", "summary": "Adjust AVUV purchase amount to $10,000.", "payload": {{"action_id": "{act_avuv['id']}", "amount_usd": 10000.0, "rationale": "Scaled down AVUV buy"}}}}
```

```portfolio-proposal
{{"proposal_type": "remove_rebalance_action", "title": "Remove VGIT from Checklist", "summary": "Remove BUY VGIT from the active checklist.", "payload": {{"action_id": "{act_vgit['id']}"}}}}
```
"""
    _, props = extract_proposals_from_response(md)
    assert len(props) == 2

    thread = db.get_or_create_default_thread(user["id"])
    msg = db.add_chat_message(user["id"], thread["id"], role="assistant", content="Updated.")
    for p in props:
        saved = db.create_chat_proposal(user["id"], thread_id=thread["id"], message_id=msg["id"], **p)
        res = alice.post(f"/api/chat/proposals/{saved['id']}/apply")
        assert res.status_code == 200

    final_actions = db.get_rebalance_plan(user["id"], plan["id"])["actions"]
    assert len(final_actions) == 1
    assert final_actions[0]["ticker"] == "AVUV"
    assert final_actions[0]["amount_usd"] == 10000.0
    assert final_actions[0]["rationale"] == "Scaled down AVUV buy"


def test_chat_thread_history_switch_and_delete(tmp_path: Path) -> None:
    app = create_portfolio_app(_make_settings(tmp_path))
    alice = TestClient(app)
    bob = TestClient(app)
    user = _login(alice, "alice@example.com")
    _login(bob, "bob@example.com")

    db = app.state.db
    t1 = db.get_or_create_default_thread(user["id"])
    db.add_chat_message(user["id"], t1["id"], role="user", content="Original rebalancing plan walkthrough")

    # Starting a new thread keeps t1 saved in history!
    reset = alice.post("/api/chat/reset")
    assert reset.status_code == 200
    t2_id = reset.json()["thread"]["id"]
    assert t2_id != t1["id"]
    assert len(reset.json()["threads"]) == 2

    # Switch back to t1 via ?thread_id=
    back = alice.get(f"/api/chat/thread?thread_id={t1['id']}")
    assert back.status_code == 200
    assert back.json()["thread"]["id"] == t1["id"]
    assert len(back.json()["messages"]) == 1
    assert "Original rebalancing plan" in back.json()["messages"][0]["content"]

    # Bob cannot delete Alice's thread; Alice can delete t2
    assert bob.delete(f"/api/chat/threads/{t2_id}").status_code == 404
    deleted = alice.delete(f"/api/chat/threads/{t2_id}")
    assert deleted.status_code == 200
    assert len(deleted.json()["threads"]) == 1
    assert deleted.json()["thread"]["id"] == t1["id"]


def test_life_context_outside_assets_policy_and_advisor_runway(tmp_path: Path) -> None:
    app = create_portfolio_app(_make_settings(tmp_path))
    client = TestClient(app)
    _login(client, "alice@example.com")

    # Seed sample brokerage portfolio (~$230k investable)
    client.post("/api/demo/seed")
    ov_before = client.get("/api/portfolio/overview").json()
    investable_before = ov_before["total_value_usd"]

    patch = client.patch(
        "/api/policy",
        json={
            "current_age": 50,
            "annual_spending_usd": 120000.0,
            "other_annual_income_usd": 20000.0,
            "outside_assets": [
                {
                    "name": "Primary Home",
                    "category": "primary_residence",
                    "estimated_value_usd": 900000.0,
                    "debt_usd": 0.0,
                    "annual_cashflow_usd": -14000.0,
                    "notes": "Paid off",
                },
                {
                    "name": "City Condo",
                    "category": "secondary_residence",
                    "estimated_value_usd": 600000.0,
                    "debt_usd": 0.0,
                    "annual_cashflow_usd": -12000.0,
                    "notes": "Paid off",
                },
            ],
        },
    )
    assert patch.status_code == 200
    pol = patch.json()["policy"]
    assert pol["current_age"] == 50
    assert pol["annual_spending_usd"] == 120000.0
    assert len(pol["outside_assets"]) == 2

    # Outside assets MUST NOT alter investable brokerage totals or allocation percentages
    ov_after = client.get("/api/portfolio/overview").json()
    assert ov_after["total_value_usd"] == investable_before

    # Advisor prompt includes outside equity, combined net worth, withdrawal rate, and fixed-income runway
    prompt = build_advisor_prompt(
        user_message="How much can I spend per year without worrying?",
        overview=ov_after,
        policy=pol,
        target_buckets=ov_after["target_buckets"],
        active_plan=None,
        client_context={},
    )
    assert "Life Context & Outside Balance Sheet" in prompt
    assert "Current Age: 50" in prompt
    assert "Target Annual Spending: $120,000/yr" in prompt
    assert "Fixed-Income + Cash Runway" in prompt
    assert "$1,500,000 net equity" in prompt
    assert "Primary Home" in prompt and "City Condo" in prompt


def test_internal_context_bridge_security_and_payload(tmp_path: Path) -> None:
    # Disabled by default when no token is configured
    app_disabled = create_portfolio_app(_make_settings(tmp_path / "disabled"))
    c_disabled = TestClient(app_disabled)
    assert c_disabled.get("/internal/context", params={"email": "alice@example.com"}).status_code == 404

    # Enabled with shared secret
    secret = "local-bridge-secret-1234567890"
    app = create_portfolio_app(_make_settings(tmp_path / "enabled", internal_context_token=secret))
    client = TestClient(app)
    _login(client, "alice@example.com")
    assert client.post("/api/demo/seed").status_code == 200
    assert (
        client.patch(
            "/api/policy",
            json={
                "current_age": 48,
                "annual_spending_usd": 140000,
                "other_annual_income_usd": 20000,
                "outside_assets": [
                    {"name": "Primary Home", "category": "primary_residence", "estimated_value_usd": 900000, "debt_usd": 100000}
                ],
                "ips_notes": "Keep 5 years of fixed income runway.",
            },
        ).status_code
        == 200
    )

    # Missing/wrong token rejected; Cloudflare proxied header rejected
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
            headers={"Authorization": f"Bearer {secret}", "CF-Connecting-IP": "1.2.3.4"},
        ).status_code
        == 403
    )

    # Unknown user returns found=False without leaking another user's data
    r_missing = client.get(
        "/internal/context",
        params={"email": "nobody@example.com"},
        headers={"Authorization": f"Bearer {secret}"},
    )
    assert r_missing.status_code == 200
    assert r_missing.json() == {"found": False, "email": "nobody@example.com"}

    # Matching user gets structured life-planning context
    r_ok = client.get(
        "/internal/context",
        params={"email": "ALICE@example.com"},
        headers={"Authorization": f"Bearer {secret}"},
    )
    assert r_ok.status_code == 200
    body = r_ok.json()
    assert body["found"] is True
    assert body["total_investable_usd"] > 0
    assert body["fixed_income_and_cash_usd"] > 0
    assert len(body["tax_buckets"]) == 3
    assert body["life_context"]["current_age"] == 48
    assert body["life_context"]["net_outside_equity_usd"] == 800000.0
    assert body["life_context"]["combined_net_worth_usd"] == round(body["total_investable_usd"] + 800000.0, 2)
    assert "5 years" in body["life_context"]["ips_notes"]






