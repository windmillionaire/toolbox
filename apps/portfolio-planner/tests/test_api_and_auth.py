from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings, derive_suite_app_url, get_suite_apps_for_user
from app.main import create_portfolio_app
from app.prompts import StreamingProposalSanitizer, build_advisor_prompt, extract_proposals_from_response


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


def test_derive_suite_app_url_and_get_suite_apps_for_user(tmp_path: Path) -> None:
    assert derive_suite_app_url("https://wake.example.com", "portfolio") == "https://portfolio.example.com"
    assert derive_suite_app_url("https://wake.example.com:8443/", "focus") == "https://focus.example.com:8443"
    assert derive_suite_app_url("https://hub.example.com", "portfolio") == ""
    assert derive_suite_app_url("", "portfolio") == ""
    assert derive_suite_app_url("https://wake.example.com", "../bad") == ""

    allow_dir = tmp_path / "allowlists"
    allow_dir.mkdir()
    (allow_dir / "portfolio.json").write_text(
        json.dumps({"admins": ["alice@example.com"], "members": ["bob@example.com"]}),
        encoding="utf-8",
    )
    (allow_dir / "focus.json").write_text(
        json.dumps({"admins": ["alice@example.com"], "members": []}),
        encoding="utf-8",
    )
    (allow_dir / "spending.json").write_text(
        json.dumps({"admins": ["alice@example.com"], "members": ["bob@example.com"]}),
        encoding="utf-8",
    )
    (allow_dir / ".hidden.json").write_text(
        json.dumps({"admins": ["alice@example.com"], "members": []}),
        encoding="utf-8",
    )
    (allow_dir / "broken.json").write_text("{not-json", encoding="utf-8")

    # Admin sees all authorized apps in canonical order, with portfolio marked current
    alice_suite = get_suite_apps_for_user(
        email="ALICE@example.com",
        allowlist_file=allow_dir / "portfolio.json",
        wake_origin="https://wake.example.com",
        current_app_key="portfolio",
    )
    assert alice_suite["is_admin"] is True
    assert alice_suite["wake_origin"] == "https://wake.example.com"
    assert [a["key"] for a in alice_suite["suite_apps"]] == ["focus", "portfolio", "spending"]
    port_entry = next(a for a in alice_suite["suite_apps"] if a["key"] == "portfolio")
    assert port_entry["current"] is True
    assert port_entry["url"] == "https://portfolio.example.com"
    assert port_entry["color_light"] == "#1e663b"
    assert port_entry["color_dark"] == "#6ed494"

    # Member sees ONLY apps they are allowlisted in (no Focus) and is_admin is False
    bob_suite = get_suite_apps_for_user(
        email="bob@example.com",
        allowlist_file=allow_dir / "portfolio.json",
        wake_origin="https://wake.example.com",
        current_app_key="portfolio",
    )
    assert bob_suite["is_admin"] is False
    assert [a["key"] for a in bob_suite["suite_apps"]] == ["portfolio", "spending"]

    # /api/me exposes suite_apps + wake_origin + is_admin for authenticated users only
    app = create_portfolio_app(_make_settings(tmp_path, allowlist_file=allow_dir / "portfolio.json"))
    unauth = TestClient(app)
    assert unauth.get("/api/me").status_code == 401

    bob_client = TestClient(app)
    _login(bob_client, "bob@example.com")
    me_resp = bob_client.get("/api/me")
    assert me_resp.status_code == 200
    me_data = me_resp.json()
    assert me_data["is_admin"] is False
    assert me_data["wake_origin"] == "https://wake.example.com"
    assert [a["key"] for a in me_data["suite_apps"]] == ["portfolio", "spending"]
    assert me_data["suite"]["suite_apps"] == me_data["suite_apps"]


def test_streaming_proposal_sanitizer_zero_leak_incremental_and_sse(tmp_path: Path) -> None:
    full_response = (
        "Here is a quick check:\n"
        "```python\n"
        "print(2 + 2)\n"
        "```\n"
        "And here is your 1-click update:\n"
        "```portfolio-proposal\n"
        '{"proposal_type": "update_policy", "title": "Raise Flyer Cap to 5%", "summary": "Sets cap to 5%.", "payload": {"max_flyer_sleeve_pct": 5.0}}\n'
        "```\n"
        "All done! Keep `VTI` steady."
    )

    # 1. Character-by-character incremental streaming must never emit raw proposal JSON or fence
    san = StreamingProposalSanitizer("portfolio-proposal")
    emitted_parts: list[str] = []
    building_events: list[dict] = []
    for ch in full_response:
        delta, prop_ev = san.feed_chunk(ch)
        if delta:
            emitted_parts.append(delta)
        if prop_ev:
            building_events.append(prop_ev)
    tail = san.flush_chunk()
    if tail:
        emitted_parts.append(tail)

    streamed_text = "".join(emitted_parts)
    assert "portfolio-proposal" not in streamed_text
    assert "max_flyer_sleeve_pct" not in streamed_text
    assert "```python\nprint(2 + 2)\n```" in streamed_text
    assert "All done! Keep `VTI` steady." in streamed_text
    assert building_events
    assert any("Raise Flyer Cap to 5%" in ev["titles"] for ev in building_events)

    # 2. Trailing non-proposal backticks are flushed cleanly on stream end
    san2 = StreamingProposalSanitizer("portfolio-proposal")
    d1, ev1 = san2.feed_chunk("Note: ``")
    assert d1 == "Note: "
    assert ev1 is None
    assert san2.flush_chunk() == "``"

    # 3. End-to-end /api/chat/stream SSE route masks proposal JSON over the wire
    app = create_portfolio_app(_make_settings(tmp_path))

    async def _fake_run_turn(**_kwargs):
        yield {"type": "init", "conversation_id": "conv_test", "model": "test-model"}
        # Split right across the opening fence boundary to test zero-leak chunking
        for piece in [
            "Summary before proposal.\n``",
            '`portfolio-proposal\n{"proposal_type": "update_policy", ',
            '"title": "Update IPS", "summary": "Updates IPS.", ',
            '"payload": {"ips_notes": "Stay the course."}}\n```',
            "\nDone!",
        ]:
            yield {"type": "delta", "text": piece}
        yield {
            "type": "result",
            "conversation_id": "conv_test",
            "status": "SUCCESS",
            "response": (
                "Summary before proposal.\n```portfolio-proposal\n"
                '{"proposal_type": "update_policy", "title": "Update IPS", '
                '"summary": "Updates IPS.", "payload": {"ips_notes": "Stay the course."}}\n'
                "```\nDone!"
            ),
            "error": "",
            "usage": {},
            "duration_seconds": 0.4,
        }

    app.state.runner.run_turn = _fake_run_turn
    app.state.market.get_treasury_yield_curve = lambda: {"available": False}

    client = TestClient(app)
    _login(client, "alice@example.com")
    resp = client.post("/api/chat/stream", json={"message": "Update my IPS notes."})
    assert resp.status_code == 200
    raw_sse = resp.text

    events: list[tuple[str, dict]] = []
    for block in raw_sse.strip().split("\n\n"):
        ev_name = ""
        data_line = ""
        for line in block.splitlines():
            if line.startswith("event:"):
                ev_name = line[6:].strip()
            elif line.startswith("data:"):
                data_line += line[5:].strip()
        if ev_name and data_line:
            events.append((ev_name, json.loads(data_line)))

    delta_text = "".join(payload["text"] for name, payload in events if name == "delta")
    assert "Summary before proposal." in delta_text
    assert "Done!" in delta_text
    assert "portfolio-proposal" not in delta_text
    assert "ips_notes" not in delta_text

    prop_events = [payload for name, payload in events if name == "proposal_building"]
    assert prop_events
    assert any("Update IPS" in ev["titles"] for ev in prop_events)

    done_events = [payload for name, payload in events if name == "done"]
    assert len(done_events) == 1
    assert len(done_events[0]["message"]["proposals"]) == 1
    assert done_events[0]["message"]["proposals"][0]["title"] == "Update IPS"
    assert done_events[0]["message"]["context"]["model"] == "test-model"

    # Thread endpoint exposes default_model
    thr = client.get("/api/chat/thread").json()
    assert thr["default_model"]


def test_export_json_and_csv_strict_user_isolation(tmp_path: Path) -> None:
    app = create_portfolio_app(_make_settings(tmp_path))
    unauth = TestClient(app)
    assert unauth.get("/api/export").status_code == 401
    assert unauth.get("/api/export?format=csv").status_code == 401

    alice = TestClient(app)
    bob = TestClient(app)
    _login(alice, "alice@example.com")
    _login(bob, "bob@example.com")

    assert alice.post("/api/demo/seed").status_code == 200

    # JSON export envelope & security headers
    r_json = alice.get("/api/export?format=json")
    assert r_json.status_code == 200
    assert r_json.headers.get("cache-control") == "no-store"
    assert r_json.headers.get("x-content-type-options") == "nosniff"
    assert "portfolio-export-" in r_json.headers.get("content-disposition", "")
    assert r_json.headers.get("content-disposition", "").endswith('.json"')
    payload = r_json.json()
    assert payload["schema_version"] == 1
    assert payload["app"] == "portfolio"
    assert payload["user"]["email"] == "alice@example.com"
    assert len(payload["data"]["accounts"]) == 3
    assert len(payload["data"]["snapshots"]) == 6
    assert all("raw_file_path" not in s for s in payload["data"]["snapshots"])

    # CSV export
    r_csv = alice.get("/api/export?format=csv")
    assert r_csv.status_code == 200
    assert r_csv.headers.get("content-type", "").startswith("text/csv")
    assert r_csv.headers.get("cache-control") == "no-store"
    assert r_csv.headers.get("content-disposition", "").endswith('.csv"')
    assert "account_name,institution,account_mask" in r_csv.text
    assert "VTI" in r_csv.text

    # Strict per-user isolation: Bob's exports contain zero of Alice's holdings/accounts
    bob_json = bob.get("/api/export?format=json").json()
    assert bob_json["user"]["email"] == "bob@example.com"
    assert bob_json["data"]["accounts"] == []
    assert bob_json["data"]["snapshots"] == []
    bob_csv = bob.get("/api/export?format=csv").text
    assert "VTI" not in bob_csv


def test_nested_client_temp_id_buckets_and_trade_account_update(tmp_path: Path) -> None:
    app = create_portfolio_app(_make_settings(tmp_path))
    alice = TestClient(app)
    _login(alice, "alice@example.com")
    assert alice.post("/api/demo/seed").status_code == 200

    # Create parent + children in one shot using client temp IDs (no prior save needed)
    res = alice.put(
        "/api/targets",
        json={
            "buckets": [
                {"id": "tmp_bkt_1", "parent_id": None, "name": "Equities", "target_pct": 80, "color": "#1e663b"},
                {"id": "tmp_bkt_2", "parent_id": "tmp_bkt_1", "name": "US Stocks", "target_pct": 55, "color": "#2f7da3"},
                {"id": "tmp_bkt_3", "parent_id": "tmp_bkt_1", "name": "Intl Stocks", "target_pct": 25, "color": "#58a6ff"},
                {"id": "tmp_bkt_4", "parent_id": None, "name": "Bonds", "target_pct": 20, "color": "#9e5210"},
            ]
        },
    )
    assert res.status_code == 200
    buckets = res.json()["target_buckets"]
    eq = next(b for b in buckets if b["name"] == "Equities")
    us = next(b for b in buckets if b["name"] == "US Stocks")
    intl = next(b for b in buckets if b["name"] == "Intl Stocks")
    assert us["parent_id"] == eq["id"]
    assert intl["parent_id"] == eq["id"]

    # Manual trade create + account reassignment via PATCH
    ov = alice.get("/api/portfolio/overview").json()
    acc1, acc2 = ov["accounts"][0], ov["accounts"][1]
    plan = alice.post("/api/rebalance/plans", json={"title": "Manual Test", "empty": True}).json()["plan"]
    act = alice.post(
        f"/api/rebalance/plans/{plan['id']}/actions",
        json={
            "account_id": acc1["id"],
            "account_name": acc1["name"],
            "institution": acc1["institution"],
            "tax_bucket": acc1["tax_bucket"],
            "action": "buy",
            "ticker": "VXUS",
            "amount_usd": 2500.0,
        },
    ).json()["action"]
    updated = alice.patch(
        f"/api/rebalance/actions/{act['id']}",
        json={"account_id": acc2["id"], "amount_usd": 3000.0},
    ).json()["action"]
    assert updated["account_id"] == acc2["id"]
    assert updated["account_name"] == acc2["name"]
    assert updated["amount_usd"] == 3000.0


def test_market_quote_endpoint_cache_lookup_and_graceful_fallback(tmp_path: Path, monkeypatch) -> None:
    app = create_portfolio_app(_make_settings(tmp_path))
    alice = TestClient(app)

    # Requires auth
    assert alice.get("/api/market/quote?ticker=VTI").status_code == 401
    _login(alice, "alice@example.com")

    # Non-quotable CUSIP returns graceful unavailable response
    cusip_res = alice.get("/api/market/quote?ticker=912828YV6")
    assert cusip_res.status_code == 200
    assert cusip_res.json()["available"] is False

    # Fake market refresh returns quote & metadata
    def fake_refresh(symbols, *, force=False, include_analytics=False):
        assert symbols == ["VTI"]
        return {
            "VTI": {
                "symbol": "VTI",
                "name": "Vanguard Total Stock Market ETF",
                "quote_price": 285.42,
                "currency": "USD",
                "sector": "",
                "quote_type": "ETF",
                "quote_as_of": "2026-12-24T15:00:00Z",
            }
        }

    monkeypatch.setattr(app.state.market, "refresh_symbols", fake_refresh)
    ok_res = alice.get("/api/market/quote?ticker=vti")
    assert ok_res.status_code == 200
    body = ok_res.json()
    assert body["available"] is True
    assert body["ticker"] == "VTI"
    assert body["name"] == "Vanguard Total Stock Market ETF"
    assert body["price_usd"] == 285.42
    assert body["suggested_asset_kind"] == "etf"

    # Provider error degrades gracefully without HTTP 500
    def failing_refresh(symbols, *, force=False, include_analytics=False):
        raise RuntimeError("Upstream market feed timeout")

    monkeypatch.setattr(app.state.market, "refresh_symbols", failing_refresh)
    fail_res = alice.get("/api/market/quote?ticker=MSFT")
    assert fail_res.status_code == 200
    fail_body = fail_res.json()
    assert fail_body["available"] is False
    assert "timeout" in fail_body["error"].lower()


def test_screenshot_extract_endpoint_single_staged_and_missing_key(tmp_path: Path, monkeypatch) -> None:
    app = create_portfolio_app(_make_settings(tmp_path))
    alice = TestClient(app)
    bob = TestClient(app)

    fake_png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
    assert (
        alice.post(
            "/api/holdings/extract-screenshot",
            files={"file": ("shot.png", fake_png, "image/png")},
        ).status_code
        == 401
    )

    _login(alice, "alice@example.com")
    _login(bob, "bob@example.com")

    # Missing GEMINI_API_KEY returns graceful 503
    no_key = alice.post(
        "/api/holdings/extract-screenshot",
        files={"file": ("shot.png", fake_png, "image/png")},
    )
    assert no_key.status_code == 503
    assert "GEMINI_API_KEY" in no_key.json()["detail"]

    # Unsupported file extension returns 400
    bad_ext = alice.post(
        "/api/holdings/extract-screenshot",
        files={"file": ("notes.txt", b"hello", "text/plain")},
    )
    assert bad_ext.status_code == 400

    # Mock extractor for single prefill (stage=false) and staged table import (stage=true)
    def fake_extract(*, raw_bytes, mime_type, mode="table"):
        assert raw_bytes == fake_png
        assert mime_type == "image/png"
        return {
            "extracted": {
                "account_name": "Schwab Brokerage",
                "institution": "Schwab",
                "account_mask": "****4321",
                "as_of_date": "2026-12-24",
                "notes": "Extracted cleanly.",
                "holdings": [
                    {
                        "ticker": "VTI",
                        "name": "Vanguard Total Stock Market ETF",
                        "shares": 120.0,
                        "price_usd": 285.0,
                        "market_value_usd": 34200.0,
                        "cost_basis_usd": 24000.0,
                        "is_cash": False,
                        "has_short_term_lots": False,
                    },
                    {
                        "ticker": "SPAXX",
                        "name": "Fidelity Money Market",
                        "shares": 5000.0,
                        "price_usd": 1.0,
                        "market_value_usd": 5000.0,
                        "cost_basis_usd": 5000.0,
                        "is_cash": True,
                        "has_short_term_lots": False,
                    },
                ],
            },
            "model": "gemini-helium",
            "usage": {"input_tokens": 120, "output_tokens": 45, "total_tokens": 165},
        }

    monkeypatch.setattr(app.state.extractor, "extract", fake_extract)

    # Single holding modal prefill (stage=false)
    single_res = alice.post(
        "/api/holdings/extract-screenshot",
        files={"file": ("holding.png", fake_png, "image/png")},
        data={"stage": "false", "mode": "single"},
    )
    assert single_res.status_code == 200
    single_body = single_res.json()
    assert single_body["model"] == "gemini-helium"
    assert len(single_body["extracted"]["holdings"]) == 2
    assert single_body["extracted"]["holdings"][0]["ticker"] == "VTI"
    assert "import" not in single_body

    # Staged import (stage=true) targeting Alice's account
    alice_acc = alice.post("/api/accounts", json={"name": "Alice Brokerage", "institution": "Schwab"}).json()["account"]
    staged_res = alice.post(
        "/api/holdings/extract-screenshot",
        files={"file": ("positions.png", fake_png, "image/png")},
        data={"stage": "true", "mode": "table", "existing_account_id": alice_acc["id"]},
    )
    assert staged_res.status_code == 200
    staged_imp = staged_res.json()["import"]
    assert staged_imp["status"] == "ready"
    assert staged_imp["source_type"] == "screenshot"
    assert staged_imp["parsed_payload"]["accounts"][0]["existing_account_id"] == alice_acc["id"]
    assert len(staged_imp["parsed_payload"]["accounts"][0]["holdings"]) == 2

    # Bob cannot stage into Alice's account
    bob_forbid = bob.post(
        "/api/holdings/extract-screenshot",
        files={"file": ("positions.png", fake_png, "image/png")},
        data={"stage": "true", "mode": "table", "existing_account_id": alice_acc["id"]},
    )
    assert bob_forbid.status_code == 404


def test_stage_quick_paste_rows_and_extractor_normalization(tmp_path: Path) -> None:
    from app.extractor import _normalize_extracted_payload

    norm = _normalize_extracted_payload(
        {
            "account_name": "Fidelity Brokerage",
            "account_mask": "Z99887766",
            "holdings": [
                {"ticker": "vti", "name": "", "shares": 100, "price_usd": 285.5},
                {"ticker": "SPAXX", "name": "Core Sweep", "market_value_usd": "12,500.00"},
                {"ticker": "", "name": ""},
            ],
        }
    )
    assert norm["account_mask"] == "****7766"
    assert len(norm["holdings"]) == 2
    assert norm["holdings"][0]["ticker"] == "VTI"
    assert norm["holdings"][0]["market_value_usd"] == 28550.0
    assert norm["holdings"][1]["is_cash"] is True

    app = create_portfolio_app(_make_settings(tmp_path))
    alice = TestClient(app)
    bob = TestClient(app)
    assert alice.post("/api/imports/stage-rows", json={"holdings": [{"name": "VTI", "market_value_usd": 100}]}).status_code == 401

    _login(alice, "alice@example.com")
    _login(bob, "bob@example.com")
    acc = alice.post("/api/accounts", json={"name": "Taxable", "institution": "Fidelity"}).json()["account"]

    res = alice.post(
        "/api/imports/stage-rows",
        json={
            "existing_account_id": acc["id"],
            "holdings": [
                {"ticker": "VTI", "name": "Vanguard Total Stock", "shares": 120, "market_value_usd": 34200, "cost_basis_usd": 25000},
                {"ticker": "MSFT", "name": "Microsoft", "shares": 50, "market_value_usd": 21000, "cost_basis_usd": 15000},
            ],
        },
    )
    assert res.status_code == 200
    imp = res.json()["import"]
    assert imp["status"] == "ready"
    assert imp["source_type"] == "quick_paste"
    assert len(imp["parsed_payload"]["accounts"][0]["holdings"]) == 2

    # Commit staged quick-paste rows cleanly into Alice's account
    commit = alice.post(f"/api/imports/{imp['id']}/commit", json={})
    assert commit.status_code == 200
    ov = alice.get("/api/portfolio/overview").json()
    assert ov["total_value_usd"] == 55200.0

    # Strict user isolation
    assert (
        bob.post(
            "/api/imports/stage-rows",
            json={
                "existing_account_id": acc["id"],
                "holdings": [{"ticker": "VTI", "name": "VTI", "market_value_usd": 1000}],
            },
        ).status_code
        == 404
    )


def test_treasury_curve_endpoint_snapshot_diff_and_whatif_comparison_payloads(tmp_path: Path, monkeypatch) -> None:
    app = create_portfolio_app(_make_settings(tmp_path))
    alice = TestClient(app)
    bob = TestClient(app)

    # 1. /api/market/treasury-curve requires authentication
    assert alice.get("/api/market/treasury-curve").status_code == 401

    _login(alice, "alice@example.com")
    _login(bob, "bob@example.com")

    curve_calls: list[bool] = []

    def fake_curve(*, force: bool = False):
        curve_calls.append(force)
        return {
            "available": True,
            "as_of_date": "2026-12-24",
            "nominal_par_yields_pct": {"1M": 4.3, "2Y": 4.75, "5Y": 4.82, "10Y": 5.01, "30Y": 5.18},
            "tips_real_yields_pct": {"5Y": 2.61, "10Y": 2.84, "30Y": 2.95},
            "breakeven_inflation_pct": {"5Y": 2.21, "10Y": 2.17, "30Y": 2.23},
            "source": "U.S. Department of the Treasury (home.treasury.gov)",
        }

    monkeypatch.setattr(app.state.market, "get_treasury_yield_curve", fake_curve)

    r_curve = alice.get("/api/market/treasury-curve")
    assert r_curve.status_code == 200
    body = r_curve.json()["curve"]
    assert body["available"] is True
    assert body["nominal_par_yields_pct"]["10Y"] == 5.01
    assert body["tips_real_yields_pct"]["10Y"] == 2.84
    assert body["breakeven_inflation_pct"]["10Y"] == 2.17
    assert curve_calls == [False]

    r_force = alice.get("/api/market/treasury-curve?force=true")
    assert r_force.status_code == 200
    assert curve_calls == [False, True]

    # 2. Multi-snapshot account with bond CUSIP -> verify overview maturity fields + GET /api/snapshots/{id} diff payload & isolation
    acc = alice.post(
        "/api/accounts",
        json={"name": "Schwab Brokerage", "institution": "Charles Schwab", "tax_bucket": "taxable"},
    ).json()["account"]

    snap1 = alice.post(
        f"/api/accounts/{acc['id']}/snapshots",
        json={
            "as_of_date": "2026-09-30",
            "holdings": [
                {"ticker": "VTI", "name": "Vanguard Total Stock ETF", "shares": 100, "price_usd": 290.0, "market_value_usd": 29000.0, "cost_basis_usd": 20000.0},
                {"ticker": "QQQ", "name": "Invesco QQQ Trust", "shares": 20, "price_usd": 500.0, "market_value_usd": 10000.0, "cost_basis_usd": 12000.0},
            ],
        },
    ).json()["snapshot"]

    snap2 = alice.post(
        f"/api/accounts/{acc['id']}/snapshots",
        json={
            "as_of_date": "2026-12-24",
            "holdings": [
                {"ticker": "VTI", "name": "Vanguard Total Stock ETF", "shares": 110, "price_usd": 300.0, "market_value_usd": 33000.0, "cost_basis_usd": 23000.0},
                {"ticker": "91282C001", "name": "US TREASU NT 4.125%10/31/27", "shares": 10000, "price_usd": 100.0, "market_value_usd": 10000.0, "cost_basis_usd": 9950.0},
            ],
        },
    ).json()["snapshot"]

    ov = alice.get("/api/portfolio/overview").json()
    bond_h = next(h for h in ov["holdings"] if h["ticker"] == "91282C001")
    assert bond_h["is_cusip"] is True
    assert bond_h["maturity_date"] == "2027-10-31"
    assert bond_h["coupon_pct"] == 4.125
    assert bond_h["maturity_years"] is not None

    # Snapshot detail route returns full holdings for Alice and 404 for Bob
    d1 = alice.get(f"/api/snapshots/{snap1['id']}")
    d2 = alice.get(f"/api/snapshots/{snap2['id']}")
    assert d1.status_code == 200 and d2.status_code == 200
    assert {h["ticker"] for h in d1.json()["snapshot"]["holdings"]} == {"VTI", "QQQ"}
    assert {h["ticker"] for h in d2.json()["snapshot"]["holdings"]} == {"VTI", "91282C001"}
    assert bob.get(f"/api/snapshots/{snap2['id']}").status_code == 404

    # 3. What-If analysis returns allocation_impact and saved scenario preserves full last_result metrics
    wif = alice.post(
        "/api/whatif/analyze",
        json={
            "ticker": "MU",
            "funding_source": "new_cash",
            "target_account_id": acc["id"],
            "sizing_mode": "pct_portfolio",
            "sizing_value": 2.0,
            "refresh_market": False,
        },
    )
    assert wif.status_code == 200
    res = wif.json()["result"]
    assert res["allocation_impact"]
    assert all("before_pct" in row and "after_pct" in row and "delta_pct" in row for row in res["allocation_impact"])

    saved = alice.post(
        "/api/whatif/scenarios",
        json={
            "name": "MU (2% of Portfolio)",
            "ticker": "MU",
            "funding_source": "new_cash",
            "target_account_id": acc["id"],
            "sizing_mode": "pct_portfolio",
            "sizing_value": 2.0,
            "last_result": res,
        },
    )
    assert saved.status_code == 200
    listed = alice.get("/api/whatif/scenarios").json()["scenarios"]
    assert len(listed) == 1
    assert listed[0]["last_result"]["trade_usd"] == res["trade_usd"]
    assert listed[0]["last_result"]["overlap"]["total_effective_pct"] == res["overlap"]["total_effective_pct"]
    assert listed[0]["last_result"]["allocation_impact"] == res["allocation_impact"]


def test_timezone_awareness_on_review_checklists_exports_and_ics(tmp_path: Path, monkeypatch) -> None:
    """At 01:30 UTC Dec 25, America/Los_Angeles clients get Dec 24 dates for reviews, checklists, exports, and TZID ICS."""
    from datetime import UTC, datetime
    from zoneinfo import ZoneInfo

    import app.tz as tz_mod

    fixed_utc = datetime(2026, 12, 25, 1, 30, 0, tzinfo=UTC)
    monkeypatch.setattr(
        tz_mod,
        "now_in_tz",
        lambda tz_name: fixed_utc.astimezone(ZoneInfo(tz_mod.validate_tz(tz_name) or "UTC")),
    )

    cfg = _make_settings(tmp_path)
    app = create_portfolio_app(cfg)
    client = TestClient(app)
    _login(client, "alice@example.com")

    rev = client.post("/api/portfolio/mark-reviewed", headers={"X-Timezone": "America/Los_Angeles"})
    assert rev.status_code == 200
    assert rev.json()["policy"]["last_reviewed_at"] == "2026-12-24"

    plan = client.post(
        "/api/rebalance/plans",
        headers={"X-Timezone": "America/Los_Angeles"},
        json={"empty": True},
    )
    assert plan.status_code == 200
    assert plan.json()["plan"]["title"].startswith("2026-12-24")

    # Cookie fallback works for direct downloads (.ics and /api/export)
    client.cookies.set("toolbox_tz", "America/Los_Angeles")
    ics = client.get("/api/reminders/calendar.ics")
    assert ics.status_code == 200
    assert "DTSTART;TZID=America/Los_Angeles:" in ics.text

    exp = client.get("/api/export?format=json")
    assert exp.status_code == 200
    assert "portfolio-export-2026-12-24.json" in exp.headers.get("Content-Disposition", "")









