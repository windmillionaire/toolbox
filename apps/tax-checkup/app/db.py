from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

VALID_FILING_STATUSES = frozenset({"single", "mfj", "hoh", "mfs"})
VALID_RESIDENCY_MODES = frozenset({"ca_full", "ny_full", "part_year_ca_to_ny"})
VALID_INCOME_CATS = frozenset(
    {
        "w2",
        "interest_bank",
        "interest_treasury",
        "div_ordinary",
        "div_qualified",
        "stcg",
        "ltcg",
        "ira_dist",
        "other",
    }
)
VALID_STATE_SOURCES = frozenset({"auto", "ca", "ny", "split", "trailing_ca"})
VALID_DEDUCTION_CATS = frozenset(
    {
        "state_income_tax",
        "property_tax",
        "mortgage_interest",
        "charity_cash",
        "charity_stock",
        "hsa",
        "other_above_line",
        "other_itemized",
    }
)
VALID_PAYMENT_JURISDICTIONS = frozenset({"federal", "ca", "ny", "nyc"})
VALID_PAYMENT_TYPES = frozenset(
    {"estimated_q1", "estimated_q2", "estimated_q3", "estimated_q4", "extension", "balance_due", "refund"}
)
VALID_DOC_TYPES = frozenset(
    {
        "W-2",
        "1099-INT",
        "1099-DIV",
        "1099-B",
        "1099-R",
        "1098",
        "DAF-Receipt",
        "Charity-Receipt",
        "NYC-DOF-Notice",
        "CA-568",
        "Prior-1040",
        "Other",
    }
)
VALID_DOC_STATUSES = frozenset({"expected", "received", "verified"})

DEFAULT_MOVE_CHECKLIST: tuple[dict[str, Any], ...] = (
    {
        "step_key": "nyc_dof_primary_exemption",
        "category": "nyc_exemption",
        "title": "File NYC DOF Primary Residence Exemption (Pied-à-Terre Surcharge)",
        "detail": "Once NYC becomes your primary residence (and you pay NYC resident PIT), submit primary-residence proof to NYC DOF so the 4%–6.5% Non-Primary Residence Surcharge drops to $0.",
        "sort_order": 1,
    },
    {
        "step_key": "ca_llc_sos_cancel",
        "category": "llc_exit",
        "title": "Cancel/Surrender CA LLC with Secretary of State & File Final Form 568",
        "detail": "File Form LLC-4/7 (or surrender foreign registration) before Dec 31 and check 'Final Return' on CA Form 568 to stop California's non-prorated $800 annual LLC tax.",
        "sort_order": 2,
    },
    {
        "step_key": "ny_driver_voter",
        "category": "domicile",
        "title": "Switch Driver's License & Voter Registration from CA to NY",
        "detail": "Core domicile evidence for both CA FTB and NY DTF residency audits; keep dated confirmation receipts.",
        "sort_order": 3,
    },
    {
        "step_key": "moving_and_housing_proof",
        "category": "domicile",
        "title": "Save Moving Invoices, CA Lease/Sale Closing & NYC Move-In Proof",
        "detail": "Keep bills of lading, utility start/stop dates, and flight/travel receipts documenting exact date of domicile change.",
        "sort_order": 4,
    },
    {
        "step_key": "payroll_brokerage_address",
        "category": "payroll_brokerage",
        "title": "Update Employer Payroll Withholding (CA → NY/NYC) & Brokerage Addresses",
        "detail": "Switch W-4/IT-2104 so NYC local tax withholding begins on move date, and update Schwab/Fidelity/Chase/DAF addresses.",
        "sort_order": 5,
    },
    {
        "step_key": "split_estimated_taxes",
        "category": "payroll_brokerage",
        "title": "Split Transition-Year Quarterly Estimated Taxes (CA FTB vs. NY DTF)",
        "detail": "Route pre-move investment/equity estimated tax to CA FTB and post-move estimated tax to NY DTF to avoid NY underpayment penalties.",
        "sort_order": 6,
    },
    {
        "step_key": "track_183_days",
        "category": "domicile",
        "title": "Log CA vs. NY Physical Days (183-Day Statutory Residency Guard)",
        "detail": "If you maintain a permanent place of abode in either state during the transition year, stay under 183 days in the non-domicile state.",
        "sort_order": 7,
    },
)


def utc_now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def current_month_prefix() -> str:
    return datetime.now(UTC).strftime("%Y-%m")


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


class Database:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_db()

    @contextmanager
    def _conn(self):
        with self._lock:
            conn = sqlite3.connect(self.db_path, timeout=30.0)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA journal_mode = WAL")
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def _init_db(self) -> None:
        with self._conn() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,
                    email TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL DEFAULT '',
                    picture TEXT NOT NULL DEFAULT '',
                    role TEXT NOT NULL DEFAULT 'member',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS tax_profiles (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    tax_year INTEGER NOT NULL,
                    filing_status TEXT NOT NULL DEFAULT 'single',
                    residency_mode TEXT NOT NULL DEFAULT 'ca_full',
                    nyc_resident INTEGER NOT NULL DEFAULT 1,
                    move_date TEXT NOT NULL DEFAULT '',
                    ca_days INTEGER NOT NULL DEFAULT 0,
                    ny_days INTEGER NOT NULL DEFAULT 0,
                    prior_year_fed_agi REAL NOT NULL DEFAULT 0,
                    prior_year_fed_tax REAL NOT NULL DEFAULT 0,
                    prior_year_ca_tax REAL NOT NULL DEFAULT 0,
                    prior_year_ny_tax REAL NOT NULL DEFAULT 0,
                    capital_loss_carryforward_usd REAL NOT NULL DEFAULT 0,
                    charitable_carryforward_usd REAL NOT NULL DEFAULT 0,
                    nyc_pied_a_terre_enabled INTEGER NOT NULL DEFAULT 0,
                    nyc_property_class TEXT NOT NULL DEFAULT 'class2_condo_coop',
                    nyc_dof_market_value_usd REAL NOT NULL DEFAULT 0,
                    nyc_exempt_reason TEXT NOT NULL DEFAULT 'none',
                    tax_notes TEXT NOT NULL DEFAULT '',
                    is_sample INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL,
                    UNIQUE(user_id, tax_year)
                );

                CREATE TABLE IF NOT EXISTS income_items (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    tax_year INTEGER NOT NULL,
                    category TEXT NOT NULL,
                    label TEXT NOT NULL,
                    payer TEXT NOT NULL DEFAULT '',
                    amount_usd REAL NOT NULL DEFAULT 0,
                    fed_withheld_usd REAL NOT NULL DEFAULT 0,
                    ca_withheld_usd REAL NOT NULL DEFAULT 0,
                    ny_withheld_usd REAL NOT NULL DEFAULT 0,
                    nyc_withheld_usd REAL NOT NULL DEFAULT 0,
                    state_source TEXT NOT NULL DEFAULT 'auto',
                    event_date TEXT NOT NULL DEFAULT '',
                    source_doc_id TEXT NOT NULL DEFAULT '',
                    memo TEXT NOT NULL DEFAULT '',
                    is_sample INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_income_user_yr ON income_items(user_id, tax_year);

                CREATE TABLE IF NOT EXISTS deduction_items (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    tax_year INTEGER NOT NULL,
                    category TEXT NOT NULL,
                    label TEXT NOT NULL,
                    recipient TEXT NOT NULL DEFAULT '',
                    amount_usd REAL NOT NULL DEFAULT 0,
                    cost_basis_usd REAL,
                    event_date TEXT NOT NULL DEFAULT '',
                    receipt_verified INTEGER NOT NULL DEFAULT 0,
                    source_origin TEXT NOT NULL DEFAULT 'manual',
                    memo TEXT NOT NULL DEFAULT '',
                    is_sample INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_deduction_user_yr ON deduction_items(user_id, tax_year);

                CREATE TABLE IF NOT EXISTS tax_payments (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    tax_year INTEGER NOT NULL,
                    jurisdiction TEXT NOT NULL,
                    payment_type TEXT NOT NULL DEFAULT 'estimated_q1',
                    pay_date TEXT NOT NULL DEFAULT '',
                    amount_usd REAL NOT NULL DEFAULT 0,
                    memo TEXT NOT NULL DEFAULT '',
                    source_origin TEXT NOT NULL DEFAULT 'manual',
                    is_sample INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_payments_user_yr ON tax_payments(user_id, tax_year);

                CREATE TABLE IF NOT EXISTS tax_documents (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    tax_year INTEGER NOT NULL,
                    form_type TEXT NOT NULL,
                    issuer TEXT NOT NULL,
                    account_mask TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'expected',
                    received_date TEXT NOT NULL DEFAULT '',
                    extracted_json TEXT NOT NULL DEFAULT '{}',
                    pii_redactions_json TEXT NOT NULL DEFAULT '{}',
                    notes TEXT NOT NULL DEFAULT '',
                    is_sample INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_docs_user_yr ON tax_documents(user_id, tax_year);

                CREATE TABLE IF NOT EXISTS side_entities (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    name TEXT NOT NULL,
                    entity_type TEXT NOT NULL DEFAULT 'single_member_llc',
                    formation_state TEXT NOT NULL DEFAULT 'CA',
                    ca_nexus INTEGER NOT NULL DEFAULT 1,
                    ny_nexus INTEGER NOT NULL DEFAULT 0,
                    tax_treatment TEXT NOT NULL DEFAULT 'hobby_unreported',
                    gross_revenue_usd REAL NOT NULL DEFAULT 0,
                    expenses_usd REAL NOT NULL DEFAULT 0,
                    ca_568_status TEXT NOT NULL DEFAULT 'pending',
                    ca_sos_cancelled_date TEXT NOT NULL DEFAULT '',
                    renewal_due_date TEXT NOT NULL DEFAULT '',
                    notes TEXT NOT NULL DEFAULT '',
                    is_sample INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_entities_user ON side_entities(user_id);

                CREATE TABLE IF NOT EXISTS move_checklist (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    step_key TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'domicile',
                    title TEXT NOT NULL,
                    detail TEXT NOT NULL DEFAULT '',
                    completed INTEGER NOT NULL DEFAULT 0,
                    completed_date TEXT NOT NULL DEFAULT '',
                    notes TEXT NOT NULL DEFAULT '',
                    sort_order INTEGER NOT NULL DEFAULT 10,
                    is_sample INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL,
                    UNIQUE(user_id, step_key)
                );

                CREATE TABLE IF NOT EXISTS scenarios (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    tax_year INTEGER NOT NULL,
                    name TEXT NOT NULL,
                    params_json TEXT NOT NULL DEFAULT '{}',
                    notes TEXT NOT NULL DEFAULT '',
                    is_sample INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_scenarios_user_yr ON scenarios(user_id, tax_year);

                CREATE TABLE IF NOT EXISTS chat_threads (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    title TEXT NOT NULL DEFAULT 'Tax Advisor',
                    agy_conversation_id TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS chat_messages (
                    id TEXT PRIMARY KEY,
                    thread_id TEXT NOT NULL REFERENCES chat_threads(id) ON DELETE CASCADE,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    steps_json TEXT NOT NULL DEFAULT '[]',
                    model TEXT NOT NULL DEFAULT '',
                    duration_seconds REAL NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS chat_proposals (
                    id TEXT PRIMARY KEY,
                    thread_id TEXT NOT NULL REFERENCES chat_threads(id) ON DELETE CASCADE,
                    message_id TEXT NOT NULL REFERENCES chat_messages(id) ON DELETE CASCADE,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    proposal_type TEXT NOT NULL,
                    title TEXT NOT NULL,
                    summary TEXT NOT NULL DEFAULT '',
                    payload_json TEXT NOT NULL DEFAULT '{}',
                    status TEXT NOT NULL DEFAULT 'pending',
                    applied_at TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS usage_logs (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    email TEXT NOT NULL DEFAULT '',
                    user_role TEXT NOT NULL DEFAULT 'member',
                    auth_mode TEXT NOT NULL DEFAULT 'api_key',
                    workflow TEXT NOT NULL DEFAULT 'advisor',
                    model TEXT NOT NULL DEFAULT '',
                    input_tokens INTEGER NOT NULL DEFAULT 0,
                    output_tokens INTEGER NOT NULL DEFAULT 0,
                    cached_tokens INTEGER NOT NULL DEFAULT 0,
                    duration_seconds REAL NOT NULL DEFAULT 0,
                    month_key TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    # ── Users ─────────────────────────────────────────────────────────────────

    def upsert_user(self, *, email: str, name: str, picture: str, role: str) -> dict[str, Any]:
        norm = email.strip().lower()
        now = utc_now_iso()
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM users WHERE email = ?", (norm,)).fetchone()
            if row:
                uid = row["id"]
                conn.execute(
                    "UPDATE users SET name = ?, picture = ?, role = ?, updated_at = ? WHERE id = ?",
                    (name, picture, role, now, uid),
                )
            else:
                uid = new_id("usr")
                conn.execute(
                    "INSERT INTO users (id, email, name, picture, role, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (uid, norm, name, picture, role, now, now),
                )
            self._ensure_move_checklist_in_tx(conn, uid, now)
            out = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
            return dict(out)

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return dict(row) if row else None

    def get_user_by_email(self, email: str) -> dict[str, Any] | None:
        norm = email.strip().lower()
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM users WHERE email = ?", (norm,)).fetchone()
            return dict(row) if row else None

    def update_user_role(self, user_id: str, role: str) -> None:
        with self._conn() as conn:
            conn.execute("UPDATE users SET role = ?, updated_at = ? WHERE id = ?", (role, utc_now_iso(), user_id))

    def _ensure_move_checklist_in_tx(self, conn: sqlite3.Connection, user_id: str, now: str) -> None:
        cnt = conn.execute("SELECT COUNT(*) AS c FROM move_checklist WHERE user_id = ?", (user_id,)).fetchone()["c"]
        if cnt > 0:
            return
        for item in DEFAULT_MOVE_CHECKLIST:
            conn.execute(
                """
                INSERT INTO move_checklist (
                    id, user_id, step_key, category, title, detail, completed, completed_date, notes, sort_order, is_sample, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 0, '', '', ?, 0, ?)
                """,
                (new_id("chk"), user_id, item["step_key"], item["category"], item["title"], item["detail"], item["sort_order"], now),
            )

    # ── Tax Profiles ──────────────────────────────────────────────────────────

    def get_or_create_profile(self, user_id: str, tax_year: int) -> dict[str, Any]:
        yr = max(2024, min(2030, int(tax_year)))
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM tax_profiles WHERE user_id = ? AND tax_year = ?",
                (user_id, yr),
            ).fetchone()
            if row:
                return self._normalize_profile(dict(row))
            now = utc_now_iso()
            # Default profile tailored to Single + CA (2025/2026) transitioning to NYC (2027)
            default_res = "part_year_ca_to_ny" if yr >= 2027 else "ca_full"
            default_move = f"{yr}-06-01" if yr >= 2027 else ""
            pid = new_id("prof")
            conn.execute(
                """
                INSERT INTO tax_profiles (
                    id, user_id, tax_year, filing_status, residency_mode, nyc_resident,
                    move_date, ca_days, ny_days, prior_year_fed_agi, prior_year_fed_tax,
                    prior_year_ca_tax, prior_year_ny_tax, capital_loss_carryforward_usd,
                    charitable_carryforward_usd, nyc_pied_a_terre_enabled, nyc_property_class,
                    nyc_dof_market_value_usd, nyc_exempt_reason, tax_notes, is_sample, updated_at
                ) VALUES (?, ?, ?, 'single', ?, 1, ?, 0, 0, 0, 0, 0, 0, 0, 0, 0, 'class2_condo_coop', 0, 'none', '', 0, ?)
                """,
                (pid, user_id, yr, default_res, default_move, now),
            )
            created = conn.execute("SELECT * FROM tax_profiles WHERE id = ?", (pid,)).fetchone()
            return self._normalize_profile(dict(created))

    @staticmethod
    def _normalize_profile(row: dict[str, Any]) -> dict[str, Any]:
        row["nyc_resident"] = bool(row.get("nyc_resident"))
        row["nyc_pied_a_terre_enabled"] = bool(row.get("nyc_pied_a_terre_enabled"))
        row["is_sample"] = bool(row.get("is_sample"))
        return row

    def update_profile(self, user_id: str, tax_year: int, updates: dict[str, Any]) -> dict[str, Any]:
        prof = self.get_or_create_profile(user_id, tax_year)
        allowed = {
            "filing_status",
            "residency_mode",
            "nyc_resident",
            "move_date",
            "ca_days",
            "ny_days",
            "prior_year_fed_agi",
            "prior_year_fed_tax",
            "prior_year_ca_tax",
            "prior_year_ny_tax",
            "capital_loss_carryforward_usd",
            "charitable_carryforward_usd",
            "nyc_pied_a_terre_enabled",
            "nyc_property_class",
            "nyc_dof_market_value_usd",
            "nyc_exempt_reason",
            "tax_notes",
        }
        sets: list[str] = []
        vals: list[Any] = []
        for k, v in updates.items():
            if k not in allowed or v is None:
                continue
            if k == "filing_status" and v not in VALID_FILING_STATUSES:
                continue
            if k == "residency_mode" and v not in VALID_RESIDENCY_MODES:
                continue
            if k in {"nyc_resident", "nyc_pied_a_terre_enabled"}:
                v = 1 if bool(v) else 0
            sets.append(f"{k} = ?")
            vals.append(v)
        if sets:
            sets.append("is_sample = 0")
            sets.append("updated_at = ?")
            vals.extend([utc_now_iso(), prof["id"]])
            with self._conn() as conn:
                conn.execute(f"UPDATE tax_profiles SET {', '.join(sets)} WHERE id = ?", vals)
        return self.get_or_create_profile(user_id, tax_year)

    def list_available_years(self, user_id: str) -> list[int]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT DISTINCT tax_year FROM tax_profiles WHERE user_id = ? UNION SELECT DISTINCT tax_year FROM income_items WHERE user_id = ?",
                (user_id, user_id),
            ).fetchall()
        years = {2025, 2026, 2027}
        for r in rows:
            years.add(int(r["tax_year"]))
        return sorted(years, reverse=True)

    # ── Income Items ──────────────────────────────────────────────────────────

    def list_income(self, user_id: str, tax_year: int) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM income_items WHERE user_id = ? AND tax_year = ? ORDER BY amount_usd DESC, created_at ASC",
                (user_id, int(tax_year)),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["is_sample"] = bool(d.get("is_sample"))
            out.append(d)
        return out

    def create_income(self, user_id: str, tax_year: int, data: dict[str, Any]) -> dict[str, Any]:
        cat = str(data.get("category") or "other")
        if cat not in VALID_INCOME_CATS:
            cat = "other"
        src = str(data.get("state_source") or "auto")
        if src not in VALID_STATE_SOURCES:
            src = "auto"
        now = utc_now_iso()
        iid = new_id("inc")
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO income_items (
                    id, user_id, tax_year, category, label, payer, amount_usd,
                    fed_withheld_usd, ca_withheld_usd, ny_withheld_usd, nyc_withheld_usd,
                    state_source, event_date, source_doc_id, memo, is_sample, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    iid,
                    user_id,
                    int(tax_year),
                    cat,
                    str(data.get("label") or "Income")[:140],
                    str(data.get("payer") or "")[:100],
                    round(float(data.get("amount_usd") or 0.0), 2),
                    round(max(0.0, float(data.get("fed_withheld_usd") or 0.0)), 2),
                    round(max(0.0, float(data.get("ca_withheld_usd") or 0.0)), 2),
                    round(max(0.0, float(data.get("ny_withheld_usd") or 0.0)), 2),
                    round(max(0.0, float(data.get("nyc_withheld_usd") or 0.0)), 2),
                    src,
                    str(data.get("event_date") or "")[:10],
                    str(data.get("source_doc_id") or ""),
                    str(data.get("memo") or "")[:400],
                    1 if data.get("is_sample") else 0,
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM income_items WHERE id = ?", (iid,)).fetchone()
        d = dict(row)
        d["is_sample"] = bool(d.get("is_sample"))
        return d

    def update_income(self, user_id: str, item_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {
            "category",
            "label",
            "payer",
            "amount_usd",
            "fed_withheld_usd",
            "ca_withheld_usd",
            "ny_withheld_usd",
            "nyc_withheld_usd",
            "state_source",
            "event_date",
            "memo",
        }
        sets: list[str] = []
        vals: list[Any] = []
        for k, v in updates.items():
            if k not in allowed or v is None:
                continue
            if k == "category" and v not in VALID_INCOME_CATS:
                continue
            if k == "state_source" and v not in VALID_STATE_SOURCES:
                continue
            sets.append(f"{k} = ?")
            vals.append(v)
        if not sets:
            return None
        sets.append("is_sample = 0")
        sets.append("updated_at = ?")
        vals.extend([utc_now_iso(), item_id, user_id])
        with self._conn() as conn:
            cur = conn.execute(f"UPDATE income_items SET {', '.join(sets)} WHERE id = ? AND user_id = ?", vals)
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM income_items WHERE id = ?", (item_id,)).fetchone()
        d = dict(row)
        d["is_sample"] = bool(d.get("is_sample"))
        return d

    def delete_income(self, user_id: str, item_id: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute("DELETE FROM income_items WHERE id = ? AND user_id = ?", (item_id, user_id))
            return cur.rowcount > 0

    # ── Deductions ────────────────────────────────────────────────────────────

    def list_deductions(self, user_id: str, tax_year: int) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM deduction_items WHERE user_id = ? AND tax_year = ? ORDER BY amount_usd DESC, created_at ASC",
                (user_id, int(tax_year)),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["receipt_verified"] = bool(d.get("receipt_verified"))
            d["is_sample"] = bool(d.get("is_sample"))
            out.append(d)
        return out

    def create_deduction(self, user_id: str, tax_year: int, data: dict[str, Any]) -> dict[str, Any]:
        cat = str(data.get("category") or "other_itemized")
        if cat not in VALID_DEDUCTION_CATS:
            cat = "other_itemized"
        now = utc_now_iso()
        did = new_id("ded")
        cb = data.get("cost_basis_usd")
        cb_val = round(max(0.0, float(cb)), 2) if cb not in (None, "") else None
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO deduction_items (
                    id, user_id, tax_year, category, label, recipient, amount_usd,
                    cost_basis_usd, event_date, receipt_verified, source_origin, memo,
                    is_sample, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    did,
                    user_id,
                    int(tax_year),
                    cat,
                    str(data.get("label") or "Deduction")[:140],
                    str(data.get("recipient") or "")[:100],
                    round(max(0.0, float(data.get("amount_usd") or 0.0)), 2),
                    cb_val,
                    str(data.get("event_date") or "")[:10],
                    1 if data.get("receipt_verified") else 0,
                    str(data.get("source_origin") or "manual")[:32],
                    str(data.get("memo") or "")[:400],
                    1 if data.get("is_sample") else 0,
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM deduction_items WHERE id = ?", (did,)).fetchone()
        d = dict(row)
        d["receipt_verified"] = bool(d.get("receipt_verified"))
        d["is_sample"] = bool(d.get("is_sample"))
        return d

    def update_deduction(self, user_id: str, item_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {
            "category",
            "label",
            "recipient",
            "amount_usd",
            "cost_basis_usd",
            "event_date",
            "receipt_verified",
            "memo",
        }
        sets: list[str] = []
        vals: list[Any] = []
        for k, v in updates.items():
            if k not in allowed:
                continue
            if k != "cost_basis_usd" and v is None:
                continue
            if k == "category" and v not in VALID_DEDUCTION_CATS:
                continue
            if k == "receipt_verified":
                v = 1 if bool(v) else 0
            sets.append(f"{k} = ?")
            vals.append(v)
        if not sets:
            return None
        sets.append("is_sample = 0")
        sets.append("updated_at = ?")
        vals.extend([utc_now_iso(), item_id, user_id])
        with self._conn() as conn:
            cur = conn.execute(f"UPDATE deduction_items SET {', '.join(sets)} WHERE id = ? AND user_id = ?", vals)
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM deduction_items WHERE id = ?", (item_id,)).fetchone()
        d = dict(row)
        d["receipt_verified"] = bool(d.get("receipt_verified"))
        d["is_sample"] = bool(d.get("is_sample"))
        return d

    def delete_deduction(self, user_id: str, item_id: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute("DELETE FROM deduction_items WHERE id = ? AND user_id = ?", (item_id, user_id))
            return cur.rowcount > 0

    def replace_bridge_deductions(self, user_id: str, tax_year: int, origin: str, items: list[dict[str, Any]]) -> int:
        with self._conn() as conn:
            conn.execute(
                "DELETE FROM deduction_items WHERE user_id = ? AND tax_year = ? AND source_origin = ?",
                (user_id, int(tax_year), origin),
            )
        count = 0
        for item in items:
            self.create_deduction(user_id, tax_year, {**item, "source_origin": origin, "is_sample": False})
            count += 1
        return count

    # ── Tax Payments ──────────────────────────────────────────────────────────

    def list_payments(self, user_id: str, tax_year: int) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM tax_payments WHERE user_id = ? AND tax_year = ? ORDER BY pay_date ASC, created_at ASC",
                (user_id, int(tax_year)),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["is_sample"] = bool(d.get("is_sample"))
            out.append(d)
        return out

    def create_payment(self, user_id: str, tax_year: int, data: dict[str, Any]) -> dict[str, Any]:
        jur = str(data.get("jurisdiction") or "federal").lower()
        if jur not in VALID_PAYMENT_JURISDICTIONS:
            jur = "federal"
        ptype = str(data.get("payment_type") or "estimated_q1").lower()
        if ptype not in VALID_PAYMENT_TYPES:
            ptype = "estimated_q1"
        now = utc_now_iso()
        pid = new_id("pay")
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO tax_payments (
                    id, user_id, tax_year, jurisdiction, payment_type, pay_date,
                    amount_usd, memo, source_origin, is_sample, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pid,
                    user_id,
                    int(tax_year),
                    jur,
                    ptype,
                    str(data.get("pay_date") or "")[:10],
                    round(max(0.0, float(data.get("amount_usd") or 0.0)), 2),
                    str(data.get("memo") or "")[:300],
                    str(data.get("source_origin") or "manual")[:32],
                    1 if data.get("is_sample") else 0,
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM tax_payments WHERE id = ?", (pid,)).fetchone()
        d = dict(row)
        d["is_sample"] = bool(d.get("is_sample"))
        return d

    def delete_payment(self, user_id: str, payment_id: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute("DELETE FROM tax_payments WHERE id = ? AND user_id = ?", (payment_id, user_id))
            return cur.rowcount > 0

    def replace_bridge_payments(self, user_id: str, tax_year: int, origin: str, items: list[dict[str, Any]]) -> int:
        with self._conn() as conn:
            conn.execute(
                "DELETE FROM tax_payments WHERE user_id = ? AND tax_year = ? AND source_origin = ?",
                (user_id, int(tax_year), origin),
            )
        count = 0
        for item in items:
            self.create_payment(user_id, tax_year, {**item, "source_origin": origin, "is_sample": False})
            count += 1
        return count

    # ── Documents & Checklist ─────────────────────────────────────────────────

    def list_documents(self, user_id: str, tax_year: int) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM tax_documents WHERE user_id = ? AND tax_year = ? ORDER BY CASE status WHEN 'expected' THEN 0 WHEN 'received' THEN 1 ELSE 2 END, form_type ASC",
                (user_id, int(tax_year)),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["is_sample"] = bool(d.get("is_sample"))
            try:
                d["extracted"] = json.loads(d.pop("extracted_json", "{}") or "{}")
            except json.JSONDecodeError:
                d["extracted"] = {}
            try:
                d["pii_redactions"] = json.loads(d.pop("pii_redactions_json", "{}") or "{}")
            except json.JSONDecodeError:
                d["pii_redactions"] = {}
            out.append(d)
        return out

    def create_document(self, user_id: str, tax_year: int, data: dict[str, Any]) -> dict[str, Any]:
        ftype = str(data.get("form_type") or "Other")
        if ftype not in VALID_DOC_TYPES:
            ftype = "Other"
        st = str(data.get("status") or "expected")
        if st not in VALID_DOC_STATUSES:
            st = "expected"
        now = utc_now_iso()
        did = new_id("doc")
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO tax_documents (
                    id, user_id, tax_year, form_type, issuer, account_mask, status,
                    received_date, extracted_json, pii_redactions_json, notes, is_sample, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    did,
                    user_id,
                    int(tax_year),
                    ftype,
                    str(data.get("issuer") or "Institution")[:120],
                    str(data.get("account_mask") or "")[:24],
                    st,
                    str(data.get("received_date") or "")[:10],
                    json.dumps(data.get("extracted") or {}),
                    json.dumps(data.get("pii_redactions") or {}),
                    str(data.get("notes") or "")[:400],
                    1 if data.get("is_sample") else 0,
                    now,
                    now,
                ),
            )
        return next(d for d in self.list_documents(user_id, tax_year) if d["id"] == did)

    def update_document(self, user_id: str, doc_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {"form_type", "issuer", "account_mask", "status", "received_date", "notes"}
        sets: list[str] = []
        vals: list[Any] = []
        for k, v in updates.items():
            if k not in allowed or v is None:
                continue
            if k == "form_type" and v not in VALID_DOC_TYPES:
                continue
            if k == "status" and v not in VALID_DOC_STATUSES:
                continue
            sets.append(f"{k} = ?")
            vals.append(v)
        if not sets:
            return None
        sets.append("is_sample = 0")
        sets.append("updated_at = ?")
        vals.extend([utc_now_iso(), doc_id, user_id])
        with self._conn() as conn:
            cur = conn.execute(f"UPDATE tax_documents SET {', '.join(sets)} WHERE id = ? AND user_id = ?", vals)
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT tax_year FROM tax_documents WHERE id = ?", (doc_id,)).fetchone()
        return next((d for d in self.list_documents(user_id, int(row["tax_year"])) if d["id"] == doc_id), None)

    def delete_document(self, user_id: str, doc_id: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute("DELETE FROM tax_documents WHERE id = ? AND user_id = ?", (doc_id, user_id))
            return cur.rowcount > 0

    # ── Side Entities (Hobby LLC Shield) ──────────────────────────────────────

    def list_side_entities(self, user_id: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM side_entities WHERE user_id = ? ORDER BY created_at ASC",
                (user_id,),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["ca_nexus"] = bool(d.get("ca_nexus"))
            d["ny_nexus"] = bool(d.get("ny_nexus"))
            d["is_sample"] = bool(d.get("is_sample"))
            out.append(d)
        return out

    def create_side_entity(self, user_id: str, data: dict[str, Any]) -> dict[str, Any]:
        now = utc_now_iso()
        eid = new_id("ent")
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO side_entities (
                    id, user_id, name, entity_type, formation_state, ca_nexus, ny_nexus,
                    tax_treatment, gross_revenue_usd, expenses_usd, ca_568_status,
                    ca_sos_cancelled_date, renewal_due_date, notes, is_sample, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    eid,
                    user_id,
                    str(data.get("name") or "Hobby LLC")[:120],
                    str(data.get("entity_type") or "single_member_llc"),
                    str(data.get("formation_state") or "CA")[:20],
                    1 if data.get("ca_nexus", True) else 0,
                    1 if data.get("ny_nexus", False) else 0,
                    str(data.get("tax_treatment") or "hobby_unreported"),
                    round(max(0.0, float(data.get("gross_revenue_usd") or 0.0)), 2),
                    round(max(0.0, float(data.get("expenses_usd") or 0.0)), 2),
                    str(data.get("ca_568_status") or "pending"),
                    str(data.get("ca_sos_cancelled_date") or "")[:10],
                    str(data.get("renewal_due_date") or "")[:10],
                    str(data.get("notes") or "")[:600],
                    1 if data.get("is_sample") else 0,
                    now,
                    now,
                ),
            )
        return next(e for e in self.list_side_entities(user_id) if e["id"] == eid)

    def update_side_entity(self, user_id: str, entity_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {
            "name",
            "entity_type",
            "formation_state",
            "ca_nexus",
            "ny_nexus",
            "tax_treatment",
            "gross_revenue_usd",
            "expenses_usd",
            "ca_568_status",
            "ca_sos_cancelled_date",
            "renewal_due_date",
            "notes",
        }
        sets: list[str] = []
        vals: list[Any] = []
        for k, v in updates.items():
            if k not in allowed or v is None:
                continue
            if k in {"ca_nexus", "ny_nexus"}:
                v = 1 if bool(v) else 0
            sets.append(f"{k} = ?")
            vals.append(v)
        if not sets:
            return None
        sets.append("is_sample = 0")
        sets.append("updated_at = ?")
        vals.extend([utc_now_iso(), entity_id, user_id])
        with self._conn() as conn:
            cur = conn.execute(f"UPDATE side_entities SET {', '.join(sets)} WHERE id = ? AND user_id = ?", vals)
            if cur.rowcount == 0:
                return None
        return next((e for e in self.list_side_entities(user_id) if e["id"] == entity_id), None)

    def delete_side_entity(self, user_id: str, entity_id: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute("DELETE FROM side_entities WHERE id = ? AND user_id = ?", (entity_id, user_id))
            return cur.rowcount > 0

    # ── Move Checklist ────────────────────────────────────────────────────────

    def list_move_checklist(self, user_id: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            self._ensure_move_checklist_in_tx(conn, user_id, utc_now_iso())
            rows = conn.execute(
                "SELECT * FROM move_checklist WHERE user_id = ? ORDER BY sort_order ASC, title ASC",
                (user_id,),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["completed"] = bool(d.get("completed"))
            d["is_sample"] = bool(d.get("is_sample"))
            out.append(d)
        return out

    def update_move_step(self, user_id: str, step_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        sets: list[str] = []
        vals: list[Any] = []
        if "completed" in updates and updates["completed"] is not None:
            sets.append("completed = ?")
            vals.append(1 if bool(updates["completed"]) else 0)
        if "completed_date" in updates and updates["completed_date"] is not None:
            sets.append("completed_date = ?")
            vals.append(str(updates["completed_date"])[:10])
        if "notes" in updates and updates["notes"] is not None:
            sets.append("notes = ?")
            vals.append(str(updates["notes"])[:400])
        if not sets:
            return None
        sets.append("updated_at = ?")
        vals.extend([utc_now_iso(), step_id, user_id])
        with self._conn() as conn:
            cur = conn.execute(f"UPDATE move_checklist SET {', '.join(sets)} WHERE id = ? AND user_id = ?", vals)
            if cur.rowcount == 0:
                return None
        return next((s for s in self.list_move_checklist(user_id) if s["id"] == step_id), None)

    # ── Scenarios ─────────────────────────────────────────────────────────────

    def list_scenarios(self, user_id: str, tax_year: int) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM scenarios WHERE user_id = ? AND tax_year = ? ORDER BY created_at DESC",
                (user_id, int(tax_year)),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["is_sample"] = bool(d.get("is_sample"))
            try:
                d["params"] = json.loads(d.pop("params_json", "{}") or "{}")
            except json.JSONDecodeError:
                d["params"] = {}
            out.append(d)
        return out

    def create_scenario(self, user_id: str, tax_year: int, name: str, params: dict[str, Any], notes: str = "", *, is_sample: bool = False) -> dict[str, Any]:
        now = utc_now_iso()
        sid = new_id("scn")
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO scenarios (id, user_id, tax_year, name, params_json, notes, is_sample, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (sid, user_id, int(tax_year), name[:120], json.dumps(params or {}), notes[:400], 1 if is_sample else 0, now, now),
            )
        return next(s for s in self.list_scenarios(user_id, tax_year) if s["id"] == sid)

    def delete_scenario(self, user_id: str, scenario_id: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute("DELETE FROM scenarios WHERE id = ? AND user_id = ?", (scenario_id, user_id))
            return cur.rowcount > 0

    # ── Chat Threads, Messages, Proposals & Usage ─────────────────────────────

    def list_threads(self, user_id: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM chat_threads WHERE user_id = ? ORDER BY updated_at DESC",
                (user_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_or_create_active_thread(self, user_id: str) -> dict[str, Any]:
        threads = self.list_threads(user_id)
        if threads:
            return threads[0]
        return self.create_thread(user_id, "Tax Advisor")

    def create_thread(self, user_id: str, title: str = "Tax Advisor") -> dict[str, Any]:
        now = utc_now_iso()
        tid = new_id("thr")
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO chat_threads (id, user_id, title, agy_conversation_id, created_at, updated_at) VALUES (?, ?, ?, '', ?, ?)",
                (tid, user_id, title[:100], now, now),
            )
            row = conn.execute("SELECT * FROM chat_threads WHERE id = ?", (tid,)).fetchone()
        return dict(row)

    def get_thread(self, user_id: str, thread_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM chat_threads WHERE id = ? AND user_id = ?",
                (thread_id, user_id),
            ).fetchone()
        return dict(row) if row else None

    def update_thread(self, user_id: str, thread_id: str, *, title: str | None = None, agy_conversation_id: str | None = None) -> None:
        sets = ["updated_at = ?"]
        vals: list[Any] = [utc_now_iso()]
        if title is not None:
            sets.append("title = ?")
            vals.append(title[:100])
        if agy_conversation_id is not None:
            sets.append("agy_conversation_id = ?")
            vals.append(agy_conversation_id)
        vals.extend([thread_id, user_id])
        with self._conn() as conn:
            conn.execute(f"UPDATE chat_threads SET {', '.join(sets)} WHERE id = ? AND user_id = ?", vals)

    def delete_thread(self, user_id: str, thread_id: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute("DELETE FROM chat_threads WHERE id = ? AND user_id = ?", (thread_id, user_id))
            return cur.rowcount > 0

    def add_chat_message(
        self,
        user_id: str,
        thread_id: str,
        *,
        role: str,
        content: str,
        steps: list[dict[str, Any]] | None = None,
        model: str = "",
        duration_seconds: float = 0.0,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        mid = new_id("msg")
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO chat_messages (id, thread_id, user_id, role, content, steps_json, model, duration_seconds, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (mid, thread_id, user_id, role, content, json.dumps(steps or []), model, duration_seconds, now),
            )
            conn.execute("UPDATE chat_threads SET updated_at = ? WHERE id = ?", (now, thread_id))
        return {
            "id": mid,
            "thread_id": thread_id,
            "role": role,
            "content": content,
            "steps": steps or [],
            "model": model,
            "duration_seconds": duration_seconds,
            "created_at": now,
            "proposals": [],
        }

    def create_chat_proposal(
        self,
        user_id: str,
        thread_id: str,
        message_id: str,
        *,
        proposal_type: str,
        title: str,
        summary: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        now = utc_now_iso()
        pid = new_id("prp")
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO chat_proposals (id, thread_id, message_id, user_id, proposal_type, title, summary, payload_json, status, applied_at, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', '', ?)
                """,
                (pid, thread_id, message_id, user_id, proposal_type, title[:140], summary[:400], json.dumps(payload), now),
            )
        return {
            "id": pid,
            "thread_id": thread_id,
            "message_id": message_id,
            "proposal_type": proposal_type,
            "title": title[:140],
            "summary": summary[:400],
            "payload": payload,
            "status": "pending",
            "applied_at": "",
            "created_at": now,
        }

    def list_thread_messages(self, user_id: str, thread_id: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            msgs = conn.execute(
                "SELECT * FROM chat_messages WHERE thread_id = ? AND user_id = ? ORDER BY created_at ASC",
                (thread_id, user_id),
            ).fetchall()
            props = conn.execute(
                "SELECT * FROM chat_proposals WHERE thread_id = ? AND user_id = ? ORDER BY created_at ASC",
                (thread_id, user_id),
            ).fetchall()
        props_by_msg: dict[str, list[dict[str, Any]]] = {}
        for p in props:
            pd = dict(p)
            try:
                pd["payload"] = json.loads(pd.pop("payload_json", "{}") or "{}")
            except json.JSONDecodeError:
                pd["payload"] = {}
            props_by_msg.setdefault(pd["message_id"], []).append(pd)
        out = []
        for m in msgs:
            md = dict(m)
            try:
                md["steps"] = json.loads(md.pop("steps_json", "[]") or "[]")
            except json.JSONDecodeError:
                md["steps"] = []
            md["proposals"] = props_by_msg.get(md["id"], [])
            out.append(md)
        return out

    def get_proposal(self, user_id: str, proposal_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM chat_proposals WHERE id = ? AND user_id = ?",
                (proposal_id, user_id),
            ).fetchone()
        if not row:
            return None
        d = dict(row)
        try:
            d["payload"] = json.loads(d.pop("payload_json", "{}") or "{}")
        except json.JSONDecodeError:
            d["payload"] = {}
        return d

    def mark_proposal_status(self, user_id: str, proposal_id: str, status: str) -> dict[str, Any] | None:
        now = utc_now_iso() if status == "applied" else ""
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE chat_proposals SET status = ?, applied_at = ? WHERE id = ? AND user_id = ?",
                (status, now, proposal_id, user_id),
            )
            if cur.rowcount == 0:
                return None
        return self.get_proposal(user_id, proposal_id)

    def record_usage(
        self,
        *,
        user_id: str,
        email: str,
        user_role: str,
        auth_mode: str,
        workflow: str,
        model: str,
        input_tokens: int,
        output_tokens: int,
        cached_tokens: int,
        duration_seconds: float,
    ) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO usage_logs (
                    id, user_id, email, user_role, auth_mode, workflow, model,
                    input_tokens, output_tokens, cached_tokens, duration_seconds, month_key, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_id("usg"),
                    user_id,
                    email,
                    user_role,
                    auth_mode,
                    workflow,
                    model,
                    input_tokens,
                    output_tokens,
                    cached_tokens,
                    duration_seconds,
                    current_month_prefix(),
                    utc_now_iso(),
                ),
            )

    def monthly_token_usage(self, user_id: str | None = None) -> int:
        mk = current_month_prefix()
        with self._conn() as conn:
            if user_id:
                row = conn.execute(
                    "SELECT COALESCE(SUM(input_tokens + output_tokens), 0) AS t FROM usage_logs WHERE user_id = ? AND month_key = ?",
                    (user_id, mk),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT COALESCE(SUM(input_tokens + output_tokens), 0) AS t FROM usage_logs WHERE month_key = ?",
                    (mk,),
                ).fetchone()
        return int(row["t"] or 0)

    # ── Sample Data Seed & Clear ──────────────────────────────────────────────

    def has_any_real_data(self, user_id: str) -> bool:
        with self._conn() as conn:
            for tbl in ("income_items", "deduction_items", "tax_payments", "tax_documents", "side_entities"):
                c = conn.execute(f"SELECT COUNT(*) AS c FROM {tbl} WHERE user_id = ? AND is_sample = 0", (user_id,)).fetchone()["c"]
                if c > 0:
                    return True
        return False

    def is_sample_active(self, user_id: str, tax_year: int) -> bool:
        with self._conn() as conn:
            s = conn.execute(
                "SELECT COUNT(*) AS c FROM income_items WHERE user_id = ? AND tax_year = ? AND is_sample = 1",
                (user_id, int(tax_year)),
            ).fetchone()["c"]
            r = conn.execute(
                "SELECT COUNT(*) AS c FROM income_items WHERE user_id = ? AND tax_year = ? AND is_sample = 0",
                (user_id, int(tax_year)),
            ).fetchone()["c"]
        return s > 0 and r == 0

    def seed_sample_data(self, user_id: str) -> None:
        """Seed synthetic Single CA (2026) -> NYC (2027) dataset demonstrating every feature."""
        self.clear_data(user_id, scope="sample")
        now = utc_now_iso()

        # 2026 Profile: Full-year CA resident, Single, itemizing, NYC condo subject to new Pied-a-Terre surcharge
        with self._conn() as conn:
            conn.execute("DELETE FROM tax_profiles WHERE user_id = ? AND tax_year IN (2026, 2027) AND is_sample = 1", (user_id,))
            conn.execute(
                """
                INSERT OR REPLACE INTO tax_profiles (
                    id, user_id, tax_year, filing_status, residency_mode, nyc_resident,
                    move_date, ca_days, ny_days, prior_year_fed_agi, prior_year_fed_tax,
                    prior_year_ca_tax, prior_year_ny_tax, capital_loss_carryforward_usd,
                    charitable_carryforward_usd, nyc_pied_a_terre_enabled, nyc_property_class,
                    nyc_dof_market_value_usd, nyc_exempt_reason, tax_notes, is_sample, updated_at
                ) VALUES (?, ?, 2026, 'single', 'ca_full', 0, '', 365, 0, 420000, 96000, 34000, 0, 0, 0, 1, 'class2_condo_coop', 1250000, 'none',
                    'Synthetic 2026 CA baseline: Single itemizer, DAF stock gift + NYC condo subject to July 1, 2026 Pied-a-Terre surcharge until 2027 move.', 1, ?)
                """,
                (new_id("prof"), user_id, now),
            )
            conn.execute(
                """
                INSERT OR REPLACE INTO tax_profiles (
                    id, user_id, tax_year, filing_status, residency_mode, nyc_resident,
                    move_date, ca_days, ny_days, prior_year_fed_agi, prior_year_fed_tax,
                    prior_year_ca_tax, prior_year_ny_tax, capital_loss_carryforward_usd,
                    charitable_carryforward_usd, nyc_pied_a_terre_enabled, nyc_property_class,
                    nyc_dof_market_value_usd, nyc_exempt_reason, tax_notes, is_sample, updated_at
                ) VALUES (?, ?, 2027, 'single', 'part_year_ca_to_ny', 1, '2027-06-01', 151, 214, 485000, 108000, 39000, 0, 0, 0, 1, 'class2_condo_coop', 1250000, 'nyc_primary_resident',
                    'Synthetic 2027 CA -> NYC move year: June 1 domicile shift to NYC; primary-residence exemption eliminates the NYC Pied-a-Terre surcharge.', 1, ?)
                """,
                (new_id("prof"), user_id, now),
            )

        # 2026 Synthetic Income
        for row in (
            {"category": "w2", "label": "W-2 Base + Bonus (Tech Corp)", "payer": "Tech Corp", "amount_usd": 360000, "fed_withheld_usd": 82000, "ca_withheld_usd": 31000, "state_source": "ca", "is_sample": True},
            {"category": "div_qualified", "label": "Schwab Taxable Qualified Dividends", "payer": "Charles Schwab", "amount_usd": 28500, "state_source": "ca", "is_sample": True},
            {"category": "div_ordinary", "label": "Schwab Non-Qualified Dividends", "payer": "Charles Schwab", "amount_usd": 4200, "state_source": "ca", "is_sample": True},
            {"category": "interest_treasury", "label": "U.S. Treasury Bills / SGOV (CA/NY Exempt)", "payer": "Charles Schwab", "amount_usd": 19500, "state_source": "ca", "memo": "Exempt from CA and NY income tax", "is_sample": True},
            {"category": "interest_bank", "label": "HYSA & Checking Interest", "payer": "Marcus / Chase", "amount_usd": 3800, "state_source": "ca", "is_sample": True},
            {"category": "ltcg", "label": "Taxable Rebalance Realized LTCG", "payer": "Charles Schwab", "amount_usd": 72000, "state_source": "ca", "is_sample": True},
        ):
            self.create_income(user_id, 2026, row)

        # 2026 Synthetic Deductions
        for row in (
            {"category": "property_tax", "label": "Property Taxes (NYC Condo + CA)", "recipient": "NYC DOF / County", "amount_usd": 19500, "receipt_verified": True, "is_sample": True},
            {"category": "mortgage_interest", "label": "Form 1098 Mortgage Interest", "recipient": "First Republic / Chase", "amount_usd": 24800, "receipt_verified": True, "is_sample": True},
            {"category": "charity_stock", "label": "DAF Appreciated Stock Contribution", "recipient": "Schwab Charitable (DAF)", "amount_usd": 28000, "cost_basis_usd": 7000, "event_date": "2026-11-18", "receipt_verified": True, "is_sample": True},
            {"category": "charity_cash", "label": "Direct Local Nonprofit Grants", "recipient": "Regional Food Bank", "amount_usd": 3500, "event_date": "2026-09-12", "receipt_verified": False, "memo": "Needs written acknowledgment check (>=$250)", "is_sample": True},
            {"category": "hsa", "label": "HSA Contribution (Self-Only)", "recipient": "Fidelity HSA", "amount_usd": 4400, "receipt_verified": True, "is_sample": True},
        ):
            self.create_deduction(user_id, 2026, row)

        # 2026 Synthetic Estimated Payments
        for row in (
            {"jurisdiction": "federal", "payment_type": "estimated_q2", "pay_date": "2026-06-15", "amount_usd": 12000, "memo": "IRS Direct Pay Q2", "is_sample": True},
            {"jurisdiction": "federal", "payment_type": "estimated_q3", "pay_date": "2026-09-15", "amount_usd": 12000, "memo": "IRS Direct Pay Q3", "is_sample": True},
            {"jurisdiction": "ca", "payment_type": "estimated_q2", "pay_date": "2026-06-15", "amount_usd": 8500, "memo": "CA FTB Web Pay Q2", "is_sample": True},
        ):
            self.create_payment(user_id, 2026, row)

        # 2026 Expected/Received Forms
        for row in (
            {"form_type": "W-2", "issuer": "Tech Corp", "status": "expected", "notes": "Expect late Jan 2027", "is_sample": True},
            {"form_type": "1099-DIV", "issuer": "Charles Schwab Taxable", "account_mask": "****4812", "status": "expected", "notes": "Verify U.S. Treasury % supplement for CA Schedule CA", "is_sample": True},
            {"form_type": "1099-B", "issuer": "Charles Schwab Taxable", "account_mask": "****4812", "status": "expected", "is_sample": True},
            {"form_type": "1098", "issuer": "Chase Mortgage", "status": "received", "received_date": "2026-12-20", "is_sample": True},
            {"form_type": "DAF-Receipt", "issuer": "Schwab Charitable", "status": "verified", "received_date": "2026-11-19", "notes": "Contemporaneous written acknowledgment confirmed", "is_sample": True},
            {"form_type": "NYC-DOF-Notice", "issuer": "NYC Dept. of Finance", "status": "received", "received_date": "2026-08-15", "notes": "Class 2 DOF Market Value $1,250,000 (4% surcharge effective July 1, 2026)", "is_sample": True},
            {"form_type": "CA-568", "issuer": "CA Franchise Tax Board", "status": "expected", "notes": "Single-member hobby LLC ($0 gross revenue) — $800 annual tax", "is_sample": True},
        ):
            self.create_document(user_id, 2026, row)

        # 2027 Synthetic Part-Year CA -> NYC Income & Deductions
        for row in (
            {"category": "w2", "label": "W-2 Wages (Jan–May CA)", "payer": "Tech Corp", "amount_usd": 150000, "fed_withheld_usd": 36000, "ca_withheld_usd": 14000, "state_source": "ca", "event_date": "2027-05-31", "is_sample": True},
            {"category": "w2", "label": "W-2 Wages (Jun–Dec NYC)", "payer": "Tech Corp", "amount_usd": 210000, "fed_withheld_usd": 50000, "ny_withheld_usd": 13500, "nyc_withheld_usd": 7800, "state_source": "ny", "event_date": "2027-12-15", "is_sample": True},
            {"category": "div_qualified", "label": "Schwab Taxable Dividends (Full Year)", "payer": "Charles Schwab", "amount_usd": 30000, "state_source": "split", "is_sample": True},
            {"category": "interest_treasury", "label": "U.S. Treasury Bills / SGOV (CA/NY Exempt)", "payer": "Charles Schwab", "amount_usd": 20000, "state_source": "split", "is_sample": True},
            {"category": "ltcg", "label": "Planned Post-Move Rebalance LTCG", "payer": "Charles Schwab", "amount_usd": 55000, "state_source": "ny", "event_date": "2027-09-15", "is_sample": True},
        ):
            self.create_income(user_id, 2027, row)

        for row in (
            {"category": "property_tax", "label": "NYC Condo Property Tax", "recipient": "NYC DOF", "amount_usd": 18500, "receipt_verified": True, "is_sample": True},
            {"category": "mortgage_interest", "label": "Form 1098 Mortgage Interest", "recipient": "Chase Mortgage", "amount_usd": 24000, "receipt_verified": True, "is_sample": True},
            {"category": "charity_stock", "label": "DAF Appreciated Stock Gift", "recipient": "Schwab Charitable (DAF)", "amount_usd": 25000, "cost_basis_usd": 6250, "event_date": "2027-11-15", "receipt_verified": True, "is_sample": True},
            {"category": "hsa", "label": "HSA Contribution (Self-Only)", "recipient": "Fidelity HSA", "amount_usd": 4500, "receipt_verified": True, "is_sample": True},
        ):
            self.create_deduction(user_id, 2027, row)

        # Hobby LLC (Single-Member, $0 Gross Revenue)
        self.create_side_entity(
            user_id,
            {
                "name": "Creative Studio Hobby LLC",
                "entity_type": "single_member_llc",
                "formation_state": "CA",
                "ca_nexus": True,
                "ny_nexus": False,
                "tax_treatment": "hobby_unreported",
                "gross_revenue_usd": 0.0,
                "expenses_usd": 4850.0,
                "ca_568_status": "pending",
                "renewal_due_date": "2026-12-31",
                "notes": "Single-member hobby LLC with $0 gross revenue (excluded from Form 1040). Cancel with CA SOS before moving to NYC to stop the $800/yr CA Form 568 minimum tax.",
                "is_sample": True,
            },
        )

        self.create_scenario(
            user_id,
            2026,
            "Bunch 3x DAF Stock ($84k) Before Leaving CA",
            {"extra_daf_stock_usd": 56000, "residency_mode": "ca_full"},
            notes="Front-load 2027-2028 giving into 2026 while avoiding NY IT-196 high-income itemized clawback and repeating the 0.5% AGI floor.",
            is_sample=True,
        )

    def clear_data(self, user_id: str, scope: str = "sample") -> None:
        only_sample = scope != "all"
        where_extra = " AND is_sample = 1" if only_sample else ""
        with self._conn() as conn:
            for tbl in ("income_items", "deduction_items", "tax_payments", "tax_documents", "side_entities", "scenarios", "tax_profiles"):
                conn.execute(f"DELETE FROM {tbl} WHERE user_id = ?{where_extra}", (user_id,))
            if not only_sample:
                conn.execute("UPDATE move_checklist SET completed = 0, completed_date = '', notes = '' WHERE user_id = ?", (user_id,))
