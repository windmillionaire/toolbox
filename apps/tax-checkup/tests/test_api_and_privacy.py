from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_tax_app
from app.privacy import parse_tax_text_locally, scrub_pii
from app.prompts import StreamingProposalSanitizer, extract_proposals_from_response


def _make_settings(tmp_path: Path, allowlist_file: Path | None = None) -> Settings:
    return Settings(
        root_dir=tmp_path,
        data_dir=tmp_path / "data",
        tax_origin="http://testserver",
        wake_origin="https://wake.example.com",
        google_oauth_client_id="",
        app_secret_key="test-tax-secret-key-0123456789abcdef",
        admin_emails=frozenset({"alice@example.com"}),
        member_emails=frozenset({"bob@example.com"}),
        gemini_api_key="",
        member_default_model="gemini-helium-high",
        member_default_effort="high",
        admin_default_model="gemini-4-neon-medium",
        admin_default_effort="medium",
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


def test_pii_scrubber_and_local_form_parser() -> None:
    sample_w2 = (
        "Form W-2 Wage and Tax Statement 2026\n"
        "Employer's name: Acme Robotics Inc\n"
        "Employee's SSN: 123-45-6789\n"
        "EIN: 94-1234567\n"
        "DOB: 04/12/1988\n"
        "123 Market St Apt 4B\n"
        "Account Number: 987654321012\n"
        "Box 1 Wages, tips, other comp. $285,000.00\n"
        "Box 2 Federal income tax withheld $64,500.00\n"
        "Box 17 State income tax $24,000.00\n"
    )
    scrubbed, counts = scrub_pii(sample_w2)
    assert "123-45-6789" not in scrubbed
    assert "94-1234567" not in scrubbed
    assert "04/12/1988" not in scrubbed
    assert "987654321012" not in scrubbed
    assert "****1012" in scrubbed
    assert counts["ssn"] >= 1
    assert counts["ein"] >= 1

    parsed = parse_tax_text_locally(scrubbed, "w2_2026.pdf")
    assert parsed["form_type"] == "W-2"
    assert parsed["tax_year"] == 2026
    assert len(parsed["suggested_income"]) == 1
    assert parsed["suggested_income"][0]["amount_usd"] == 285_000.0
    assert parsed["suggested_income"][0]["fed_withheld_usd"] == 64_500.0


def test_streaming_proposal_sanitizer_zero_leak() -> None:
    s = StreamingProposalSanitizer("tax-proposal")
    c1, ev1 = s.feed_snapshot("Hello world\n```tax-pro")
    assert "tax-pro" not in c1
    assert ev1 is not None and ev1["building"] is True

    full = (
        "Here is your plan.\n\n"
        "```tax-proposal\n"
        '{"proposal_type":"update_profile","title":"Switch to 2027 Move","summary":"Set June 1 move date","payload":{"residency_mode":"part_year_ca_to_ny","move_date":"2027-06-01"}}\n'
        "```"
    )
    c2, _ = s.feed_snapshot(full)
    assert "tax-proposal" not in c2
    clean_md, props = extract_proposals_from_response(full)
    assert "tax-proposal" not in clean_md
    assert len(props) == 1
    assert props[0]["proposal_type"] == "update_profile"


def test_auth_isolation_csrf_bridges_demo_export_and_proposals(tmp_path: Path) -> None:
    al_dir = tmp_path / "allowlists"
    al_dir.mkdir()
    al_file = al_dir / "tax.json"
    al_file.write_text(json.dumps({"admins": ["alice@example.com"], "members": ["bob@example.com"]}), encoding="utf-8")

    fake_bridges = {
        "portfolio": {
            "found": True,
            "configured": True,
            "connected": True,
            "total_investable_usd": 2_500_000.0,
            "legacy_value_usd": 450_000.0,
            "accounts": [{"name": "Schwab Individual", "tax_bucket": "taxable"}],
        },
        "giving": {
            "found": True,
            "configured": True,
            "connected": True,
            "daf_stock_contributions_fmv_usd": 30_000.0,
            "daf_cash_contributions_fmv_usd": 0.0,
            "direct_charitable_grants_usd": 2_500.0,
            "total_deductible_giving_usd": 32_500.0,
            "avoided_capital_gains_usd": 22_500.0,
        },
        "spending": {
            "found": True,
            "configured": True,
            "connected": True,
            "tax_paid_usd": 14_000.0,
            "property_tax_usd": 16_000.0,
            "tax_payments": [
                {"tx_date": "2026-06-15", "amount_usd": 10_000.0, "kind": "payment", "jurisdiction": "federal", "merchant_name": "IRS"},
                {"tx_date": "2026-06-15", "amount_usd": 4_000.0, "kind": "payment", "jurisdiction": "ca", "merchant_name": "CA FTB"},
            ],
            "llc": {"gross_inflows_usd": 0.0, "gross_expenses_usd": 1_800.0, "tx_count": 4, "has_inflows": False},
        },
    }

    app = create_tax_app(_make_settings(tmp_path, allowlist_file=al_file), bridge_fetcher=lambda _e, _y: fake_bridges)
    c_alice = TestClient(app)
    c_bob = TestClient(app)

    assert c_alice.get("/healthz").json() == {"ok": True}
    assert c_alice.get("/api/overview").status_code == 401
    assert "suite" not in c_alice.get("/api/public-config").json()

    _login(c_alice, "alice@example.com")
    _login(c_bob, "bob@example.com")

    me_alice = c_alice.get("/api/me").json()
    assert me_alice["suite"]["suite_apps"][0]["key"] == "tax"

    # Cross-origin blocked
    assert c_alice.post("/api/income", json={"label": "Bad"}, headers={"Origin": "https://evil.example"}).status_code == 403

    # Demo seed + per-user isolation
    seed = c_alice.post("/api/demo/seed")
    assert seed.status_code == 200
    assert seed.json()["is_sample_data"] is True
    assert len(c_bob.get("/api/overview?tax_year=2026").json()["income_items"]) == 0

    # Sync all 3 bridges into Alice's 2026 return
    synced = c_alice.post("/api/bridges/sync", json={"tax_year": 2026, "source": "all"})
    assert synced.status_code == 200
    s_sum = synced.json()["summary"]
    assert s_sum["giving_items"] == 2
    assert s_sum["spending_payments"] == 2
    assert s_sum["expected_docs_added"] == 2

    # Export JSON packet & .ics reminders
    exp = c_alice.get("/api/export?format=json&tax_year=2026")
    assert exp.status_code == 200
    assert "tax-checkup-2026-packet.json" in exp.headers["content-disposition"]
    ics = c_alice.get("/api/reminders.ics?tax_year=2026")
    assert ics.status_code == 200
    assert "BEGIN:VCALENDAR" in ics.text
    assert "NYC DOF Primary Residence Exemption" in ics.text

    # Apply chat proposal
    db = app.state.db
    uid = me_alice["user"]["id"]
    thr = db.get_or_create_active_thread(uid)
    msg = db.add_chat_message(uid, thr["id"], role="assistant", content="Saved plan.")
    prop = db.create_chat_proposal(
        uid,
        thr["id"],
        msg["id"],
        proposal_type="update_tax_notes",
        title="Save Note",
        summary="Record CA LLC exit",
        payload={"mode": "append", "tax_notes": "Cancel CA LLC before Dec 31."},
    )
    ap = c_alice.post(f"/api/chat/proposals/{prop['id']}/apply?tax_year=2026")
    assert ap.status_code == 200
    assert ap.json()["proposal"]["status"] == "applied"
    assert "Cancel CA LLC before Dec 31." in c_alice.get("/api/overview?tax_year=2026").json()["profile"]["tax_notes"]

    # Live allowlist revocation immediately blocks Bob
    al_file.write_text(json.dumps({"admins": ["alice@example.com"], "members": []}), encoding="utf-8")
    assert c_bob.get("/api/overview?tax_year=2026").status_code == 403
