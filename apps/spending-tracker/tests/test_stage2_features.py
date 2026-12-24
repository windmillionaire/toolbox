from __future__ import annotations

import csv
import io
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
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


def test_manual_transaction_creation_and_amount_filters(tmp_path: Path) -> None:
    app = create_spending_app(_make_settings(tmp_path))
    client = TestClient(app)
    _login(client, "alice@example.com")

    acc = client.post(
        "/api/accounts",
        json={"name": "Cash Wallet", "institution": "Cash", "account_type": "checking", "entity_scope": "personal"},
    ).json()["account"]
    cats = client.get("/api/categories").json()["categories"]
    home_cat = next(c for c in cats if c["slug"] == "home")
    dining_cat = next(c for c in cats if c["slug"] == "dining")

    # Create two manual transactions
    r1 = client.post(
        "/api/transactions",
        json={
            "account_id": acc["id"],
            "tx_date": "2026-04-12",
            "merchant_name": "Local Handyman",
            "amount_usd": -240.50,
            "flow_kind": "expense",
            "entity_scope": "personal",
            "category_id": home_cat["id"],
            "is_one_off": True,
            "memo": "Cash yard repair",
        },
    )
    assert r1.status_code == 200
    tx1 = r1.json()["transaction"]
    assert tx1["merchant_name"] == "Local Handyman"
    assert tx1["amount_usd"] == -240.50
    assert tx1["is_one_off"] is True
    assert tx1["category_id"] == home_cat["id"]

    r2 = client.post(
        "/api/transactions",
        json={
            "account_id": acc["id"],
            "tx_date": "2026-04-14",
            "merchant_name": "Corner Bakery",
            "amount_usd": -18.75,
            "flow_kind": "expense",
            "category_id": dining_cat["id"],
        },
    )
    assert r2.status_code == 200

    # Min/Max amount filter uses ABS(amount_usd)
    r_min = client.get("/api/transactions", params={"min_amount": "100"})
    assert r_min.status_code == 200
    assert [t["merchant_name"] for t in r_min.json()["transactions"]] == ["Local Handyman"]

    r_max = client.get("/api/transactions", params={"max_amount": "50"})
    assert r_max.status_code == 200
    assert [t["merchant_name"] for t in r_max.json()["transactions"]] == ["Corner Bakery"]

    # Missing account returns 404
    r_bad = client.post(
        "/api/transactions",
        json={
            "account_id": "acc_nonexistent",
            "tx_date": "2026-04-14",
            "merchant_name": "Ghost",
            "amount_usd": -10.0,
        },
    )
    assert r_bad.status_code == 404


def test_account_category_edit_and_category_delete_reassignment(tmp_path: Path) -> None:
    app = create_spending_app(_make_settings(tmp_path))
    client = TestClient(app)
    _login(client, "alice@example.com")

    acc = client.post(
        "/api/accounts",
        json={"name": "Old Checking", "institution": "Chase", "account_type": "checking", "entity_scope": "personal"},
    ).json()["account"]

    r_acc_edit = client.patch(
        f"/api/accounts/{acc['id']}",
        json={"name": "Primary Checking", "entity_scope": "llc"},
    )
    assert r_acc_edit.status_code == 200
    assert r_acc_edit.json()["account"]["name"] == "Primary Checking"
    assert r_acc_edit.json()["account"]["entity_scope"] == "llc"

    custom_cat = client.post(
        "/api/categories",
        json={"name": "Temp Bucket", "entity_scope": "personal", "color": "#112233"},
    ).json()["category"]
    r_cat_edit = client.patch(
        f"/api/categories/{custom_cat['id']}",
        json={"name": "Renamed Bucket", "color": "#445566"},
    )
    assert r_cat_edit.status_code == 200
    assert r_cat_edit.json()["category"]["name"] == "Renamed Bucket"
    assert r_cat_edit.json()["category"]["color"] == "#445566"

    cats = client.get("/api/categories").json()["categories"]
    groceries = next(c for c in cats if c["slug"] == "groceries")

    tx = client.post(
        "/api/transactions",
        json={
            "account_id": acc["id"],
            "tx_date": "2026-04-15",
            "merchant_name": "Farm Stand",
            "amount_usd": -42.0,
            "flow_kind": "expense",
            "category_id": custom_cat["id"],
        },
    ).json()["transaction"]

    # Delete custom_cat and reassign its transaction to groceries
    r_del = client.delete(f"/api/categories/{custom_cat['id']}", params={"reassign_to_id": groceries["id"]})
    assert r_del.status_code == 200
    rows = client.get("/api/transactions").json()["transactions"]
    reassigned = next(r for r in rows if r["id"] == tx["id"])
    assert reassigned["category_id"] == groceries["id"]


def test_export_endpoints_json_csv_tax_csv_and_user_isolation(tmp_path: Path) -> None:
    app = create_spending_app(_make_settings(tmp_path))
    c_alice = TestClient(app)
    c_bob = TestClient(app)

    # Unauthenticated export blocked
    assert c_alice.get("/api/export").status_code == 401

    _login(c_alice, "alice@example.com")
    _login(c_bob, "bob@example.com")

    acc_a = c_alice.post(
        "/api/accounts",
        json={"name": "Alice Checking", "institution": "Chase", "account_type": "checking", "entity_scope": "personal"},
    ).json()["account"]
    acc_b = c_bob.post(
        "/api/accounts",
        json={"name": "Bob Checking", "institution": "Chase", "account_type": "checking", "entity_scope": "personal"},
    ).json()["account"]

    cats_a = c_alice.get("/api/categories").json()["categories"]
    llc_sw = next(c for c in cats_a if c["slug"] == "llc_software")

    c_alice.post(
        "/api/transactions",
        json={
            "account_id": acc_a["id"],
            "tx_date": "2026-04-10",
            "merchant_name": "IRS Estimated Tax",
            "amount_usd": -5000.0,
            "flow_kind": "tax",
            "entity_scope": "personal",
            "memo": "Q1 estimated",
        },
    )
    c_alice.post(
        "/api/transactions",
        json={
            "account_id": acc_a["id"],
            "tx_date": "2026-04-11",
            "merchant_name": "Cloud Host",
            "amount_usd": -199.0,
            "flow_kind": "expense",
            "entity_scope": "llc",
            "category_id": llc_sw["id"],
        },
    )
    c_bob.post(
        "/api/transactions",
        json={
            "account_id": acc_b["id"],
            "tx_date": "2026-04-11",
            "merchant_name": "Bob Secret Merchant",
            "amount_usd": -999.0,
            "flow_kind": "expense",
        },
    )

    # 1. JSON export envelope (§5.10) + user isolation
    r_json = c_alice.get("/api/export", params={"format": "json"})
    assert r_json.status_code == 200
    assert r_json.headers["cache-control"] == "no-store"
    assert r_json.headers["x-content-type-options"] == "nosniff"
    assert 'attachment; filename="spending-export-' in r_json.headers["content-disposition"]
    env = r_json.json()
    assert env["schema_version"] == 1
    assert env["app"] == "spending"
    assert env["user"]["email"] == "alice@example.com"
    tx_names = [t["merchant_name"] for t in env["data"]["transactions"]]
    assert "IRS Estimated Tax" in tx_names
    assert "Cloud Host" in tx_names
    assert "Bob Secret Merchant" not in tx_names

    # 2. Filtered CSV export
    r_csv = c_alice.get("/api/export", params={"format": "csv", "scope": "llc"})
    assert r_csv.status_code == 200
    assert 'attachment; filename="spending-transactions-' in r_csv.headers["content-disposition"]
    csv_rows = list(csv.DictReader(io.StringIO(r_csv.text)))
    assert len(csv_rows) == 1
    assert csv_rows[0]["Merchant"] == "Cloud Host"
    assert csv_rows[0]["Scope"] == "llc"

    # 3. Tax Summary CSV export
    r_tax = c_alice.get("/api/export", params={"format": "tax_csv", "timeframe": "all"})
    assert r_tax.status_code == 200
    assert 'attachment; filename="spending-tax-summary-' in r_tax.headers["content-disposition"]
    tax_rows = list(csv.DictReader(io.StringIO(r_tax.text)))
    assert any(row["Section"] == "SUMMARY" and row["Category / Item"] == "Taxes Paid (Net)" and row["Amount USD"] == "5000.00" for row in tax_rows)
    assert any(row["Section"] == "TAX_TX" and row["Category / Item"] == "IRS Estimated Tax" for row in tax_rows)
    assert any(row["Section"] == "LLC_CATEGORY" and row["Category / Item"] == "Software & Services" for row in tax_rows)
