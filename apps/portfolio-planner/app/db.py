from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DEFAULT_TARGET_BUCKETS: list[dict[str, Any]] = [
    {
        "slug": "us_equity",
        "name": "US Equities",
        "target_pct": 55.0,
        "is_flyer_sleeve": 0,
        "preferred_tax_bucket": "taxable",
        "proxy_tickers": ["VTI", "FSKAX", "SWTSX", "ITOT", "VOO", "FXAIX"],
        "color": "#1c6b5e",
    },
    {
        "slug": "intl_equity",
        "name": "International Equities",
        "target_pct": 20.0,
        "is_flyer_sleeve": 0,
        "preferred_tax_bucket": "taxable",
        "proxy_tickers": ["VXUS", "FTIHX", "IXUS", "SWISX", "VEA"],
        "color": "#2f7da3",
    },
    {
        "slug": "bonds",
        "name": "Bonds & Fixed Income",
        "target_pct": 15.0,
        "is_flyer_sleeve": 0,
        "preferred_tax_bucket": "tax_deferred",
        "proxy_tickers": ["BND", "FXNAX", "AGG", "VBTLX", "SWAGX"],
        "color": "#7c65a9",
    },
    {
        "slug": "cash",
        "name": "Cash & Short-Term",
        "target_pct": 5.0,
        "is_flyer_sleeve": 0,
        "preferred_tax_bucket": "any",
        "proxy_tickers": ["SGOV", "SPAXX", "VMFXX", "SWVXX", "CASH"],
        "color": "#6d7d82",
    },
    {
        "slug": "flyers",
        "name": "Flyers / Individual Stocks",
        "target_pct": 5.0,
        "is_flyer_sleeve": 1,
        "preferred_tax_bucket": "tax_free",
        "proxy_tickers": [],
        "color": "#c96a2b",
    },
]

SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    picture TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT 'member',
    created_at TEXT NOT NULL,
    last_login_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS policy_settings (
    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    review_cadence TEXT NOT NULL DEFAULT 'quarterly',
    last_reviewed_at TEXT NOT NULL DEFAULT '',
    drift_abs_threshold_pct REAL NOT NULL DEFAULT 3.0,
    drift_rel_threshold_pct REAL NOT NULL DEFAULT 25.0,
    max_flyer_sleeve_pct REAL NOT NULL DEFAULT 5.0,
    max_single_stock_pct REAL NOT NULL DEFAULT 2.5,
    max_sector_pct REAL NOT NULL DEFAULT 30.0,
    default_ltcg_rate_pct REAL NOT NULL DEFAULT 15.0,
    default_stcg_rate_pct REAL NOT NULL DEFAULT 32.0,
    min_trade_usd REAL NOT NULL DEFAULT 250.0,
    legacy_handling_mode TEXT NOT NULL DEFAULT 'carve_out',
    whatif_basis TEXT NOT NULL DEFAULT 'core',
    current_age INTEGER,
    annual_spending_usd REAL,
    other_annual_income_usd REAL NOT NULL DEFAULT 0.0,
    outside_assets_json TEXT NOT NULL DEFAULT '[]',
    ips_notes TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS target_buckets (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    parent_id TEXT REFERENCES target_buckets(id) ON DELETE CASCADE,
    slug TEXT NOT NULL,
    name TEXT NOT NULL,
    target_pct REAL NOT NULL DEFAULT 0.0,
    is_flyer_sleeve INTEGER NOT NULL DEFAULT 0,
    preferred_tax_bucket TEXT NOT NULL DEFAULT 'any',
    proxy_tickers_json TEXT NOT NULL DEFAULT '[]',
    color TEXT NOT NULL DEFAULT '#1c6b5e',
    sort_order INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_target_buckets_user ON target_buckets(user_id, sort_order);

CREATE TABLE IF NOT EXISTS accounts (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    institution TEXT NOT NULL DEFAULT '',
    account_mask TEXT NOT NULL DEFAULT '',
    account_type TEXT NOT NULL DEFAULT 'taxable_brokerage',
    tax_bucket TEXT NOT NULL DEFAULT 'taxable',
    is_auto_rebalancing INTEGER NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT '',
    archived INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_accounts_user ON accounts(user_id, archived);

CREATE TABLE IF NOT EXISTS account_snapshots (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    as_of_date TEXT NOT NULL,
    source_type TEXT NOT NULL DEFAULT 'manual',
    source_filename TEXT NOT NULL DEFAULT '',
    raw_file_path TEXT NOT NULL DEFAULT '',
    reported_total_usd REAL,
    computed_total_usd REAL NOT NULL DEFAULT 0.0,
    reconciled INTEGER NOT NULL DEFAULT 1,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_snapshots_account ON account_snapshots(user_id, account_id, as_of_date DESC, created_at DESC);

CREATE TABLE IF NOT EXISTS holdings (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    snapshot_id TEXT NOT NULL REFERENCES account_snapshots(id) ON DELETE CASCADE,
    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    ticker TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL,
    shares REAL,
    price_usd REAL,
    market_value_usd REAL NOT NULL,
    cost_basis_usd REAL,
    has_short_term_lots INTEGER NOT NULL DEFAULT 0,
    is_cash INTEGER NOT NULL DEFAULT 0,
    rebalance_policy TEXT NOT NULL DEFAULT 'normal',
    daf_priority INTEGER NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_holdings_snapshot ON holdings(user_id, snapshot_id);

CREATE TABLE IF NOT EXISTS security_classifications (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    symbol_key TEXT NOT NULL,
    display_name TEXT NOT NULL DEFAULT '',
    asset_kind TEXT NOT NULL DEFAULT 'etf',
    splits_json TEXT NOT NULL DEFAULT '[]',
    expense_ratio_pct REAL,
    sector TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'auto',
    updated_at TEXT NOT NULL,
    UNIQUE(user_id, symbol_key)
);

CREATE TABLE IF NOT EXISTS staged_imports (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    filename TEXT NOT NULL,
    source_type TEXT NOT NULL,
    raw_file_path TEXT NOT NULL DEFAULT '',
    scrubbed_preview TEXT NOT NULL DEFAULT '',
    pii_redactions_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'ready',
    error_message TEXT NOT NULL DEFAULT '',
    parsed_payload_json TEXT NOT NULL DEFAULT '{}',
    delete_raw_on_commit INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_staged_imports_user ON staged_imports(user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS rebalance_plans (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT 'full_tax_aware',
    new_cash_usd REAL NOT NULL DEFAULT 0.0,
    daf_gift_usd REAL NOT NULL DEFAULT 0.0,
    cash_withdraw_usd REAL NOT NULL DEFAULT 0.0,
    min_trade_usd REAL NOT NULL DEFAULT 250.0,
    pricing_mode TEXT NOT NULL DEFAULT 'statement',
    status TEXT NOT NULL DEFAULT 'active',
    interim_applied_at TEXT NOT NULL DEFAULT '',
    summary_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_rebalance_plans_user ON rebalance_plans(user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS rebalance_actions (
    id TEXT PRIMARY KEY,
    plan_id TEXT NOT NULL REFERENCES rebalance_plans(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    account_id TEXT REFERENCES accounts(id) ON DELETE SET NULL,
    account_name TEXT NOT NULL DEFAULT '',
    institution TEXT NOT NULL DEFAULT '',
    tax_bucket TEXT NOT NULL DEFAULT 'taxable',
    action TEXT NOT NULL,
    ticker TEXT NOT NULL DEFAULT '',
    target_ticker TEXT NOT NULL DEFAULT '',
    bucket_id TEXT NOT NULL DEFAULT '',
    bucket_name TEXT NOT NULL DEFAULT '',
    amount_usd REAL NOT NULL DEFAULT 0.0,
    est_shares REAL,
    est_price_usd REAL,
    rationale TEXT NOT NULL DEFAULT '',
    tax_note TEXT NOT NULL DEFAULT '',
    est_tax_usd REAL NOT NULL DEFAULT 0.0,
    wash_sale_warning INTEGER NOT NULL DEFAULT 0,
    is_completed INTEGER NOT NULL DEFAULT 0,
    executed_amount_usd REAL,
    notes TEXT NOT NULL DEFAULT '',
    sort_order INTEGER NOT NULL DEFAULT 0,
    completed_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_rebalance_actions_plan ON rebalance_actions(plan_id, sort_order);

CREATE TABLE IF NOT EXISTS whatif_scenarios (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    ticker TEXT NOT NULL,
    funding_source TEXT NOT NULL DEFAULT 'new_cash',
    target_account_id TEXT NOT NULL DEFAULT '',
    trim_holding_id TEXT NOT NULL DEFAULT '',
    sizing_mode TEXT NOT NULL DEFAULT 'pct_portfolio',
    sizing_value REAL NOT NULL DEFAULT 1.5,
    notes TEXT NOT NULL DEFAULT '',
    last_result_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_whatif_user ON whatif_scenarios(user_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS market_cache (
    symbol TEXT PRIMARY KEY,
    quote_price REAL,
    currency TEXT NOT NULL DEFAULT 'USD',
    quote_as_of TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL DEFAULT '',
    sector TEXT NOT NULL DEFAULT '',
    industry TEXT NOT NULL DEFAULT '',
    quote_type TEXT NOT NULL DEFAULT '',
    beta REAL,
    expense_ratio_pct REAL,
    annual_vol_pct REAL,
    max_drawdown_pct REAL,
    returns_json TEXT NOT NULL DEFAULT '[]',
    top_holdings_json TEXT NOT NULL DEFAULT '[]',
    sector_weights_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chat_threads (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL DEFAULT 'Portfolio Advisor',
    agy_conversation_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chat_threads_user ON chat_threads(user_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS chat_messages (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL REFERENCES chat_threads(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    steps_json TEXT NOT NULL DEFAULT '[]',
    context_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chat_messages_thread ON chat_messages(thread_id, created_at ASC);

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
    created_at TEXT NOT NULL,
    applied_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_chat_proposals_user ON chat_proposals(user_id, status, created_at DESC);

CREATE TABLE IF NOT EXISTS usage_logs (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    email TEXT NOT NULL,
    user_role TEXT NOT NULL,
    auth_mode TEXT NOT NULL DEFAULT 'subscription',
    workflow TEXT NOT NULL DEFAULT 'chat',
    model TEXT NOT NULL DEFAULT '',
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cached_tokens INTEGER NOT NULL DEFAULT 0,
    total_tokens INTEGER NOT NULL DEFAULT 0,
    duration_seconds REAL NOT NULL DEFAULT 0.0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_usage_logs_month ON usage_logs(user_id, created_at DESC);
"""


def utc_now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def new_id(prefix: str = "") -> str:
    raw = uuid.uuid4().hex[:14]
    return f"{prefix}_{raw}" if prefix else raw


def normalize_symbol_key(ticker: str | None, name: str = "") -> str:
    clean_ticker = (ticker or "").strip().upper()
    if clean_ticker:
        return clean_ticker
    norm_name = " ".join((name or "UNKNOWN").strip().upper().split())[:64]
    return f"NAME:{norm_name}"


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
            conn.execute("PRAGMA foreign_keys=ON")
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
            conn.executescript(SCHEMA_SQL)
            self._migrate_schema(conn)

    @staticmethod
    def _migrate_schema(conn: sqlite3.Connection) -> None:
        migrations = [
            ("policy_settings", "legacy_handling_mode", "TEXT NOT NULL DEFAULT 'carve_out'"),
            ("policy_settings", "whatif_basis", "TEXT NOT NULL DEFAULT 'core'"),
            ("policy_settings", "current_age", "INTEGER"),
            ("policy_settings", "annual_spending_usd", "REAL"),
            ("policy_settings", "other_annual_income_usd", "REAL NOT NULL DEFAULT 0.0"),
            ("policy_settings", "outside_assets_json", "TEXT NOT NULL DEFAULT '[]'"),
            ("accounts", "is_auto_rebalancing", "INTEGER NOT NULL DEFAULT 0"),
            ("holdings", "rebalance_policy", "TEXT NOT NULL DEFAULT 'normal'"),
            ("holdings", "daf_priority", "INTEGER NOT NULL DEFAULT 0"),
            ("rebalance_plans", "daf_gift_usd", "REAL NOT NULL DEFAULT 0.0"),
            ("rebalance_plans", "cash_withdraw_usd", "REAL NOT NULL DEFAULT 0.0"),
        ]
        for table, col, col_def in migrations:
            cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
            if col not in cols:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {col_def}")

    # ── Users & Onboarding Defaults ───────────────────────────────────────────

    def upsert_user(self, *, email: str, name: str, picture: str, role: str) -> dict[str, Any]:
        now = utc_now()
        norm_email = email.strip().lower()
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM users WHERE email = ?", (norm_email,)).fetchone()
            if row:
                user_id = row["id"]
                conn.execute(
                    "UPDATE users SET name = ?, picture = ?, role = ?, last_login_at = ? WHERE id = ?",
                    (name, picture, role, now, user_id),
                )
            else:
                user_id = new_id("usr")
                conn.execute(
                    """
                    INSERT INTO users (id, email, name, picture, role, created_at, last_login_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (user_id, norm_email, name, picture, role, now, now),
                )
            self._ensure_user_defaults_in_tx(conn, user_id, now)
            updated = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return dict(updated)

    def _ensure_user_defaults_in_tx(self, conn: sqlite3.Connection, user_id: str, now: str) -> None:
        pol = conn.execute("SELECT user_id FROM policy_settings WHERE user_id = ?", (user_id,)).fetchone()
        if not pol:
            conn.execute(
                "INSERT INTO policy_settings (user_id, updated_at) VALUES (?, ?)",
                (user_id, now),
            )
        b_count = conn.execute(
            "SELECT COUNT(*) AS c FROM target_buckets WHERE user_id = ?", (user_id,)
        ).fetchone()["c"]
        if b_count == 0:
            for idx, item in enumerate(DEFAULT_TARGET_BUCKETS):
                conn.execute(
                    """
                    INSERT INTO target_buckets (
                        id, user_id, parent_id, slug, name, target_pct,
                        is_flyer_sleeve, preferred_tax_bucket, proxy_tickers_json,
                        color, sort_order, updated_at
                    ) VALUES (?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        new_id("bkt"),
                        user_id,
                        item["slug"],
                        item["name"],
                        item["target_pct"],
                        item["is_flyer_sleeve"],
                        item["preferred_tax_bucket"],
                        json.dumps(item["proxy_tickers"]),
                        item["color"],
                        idx,
                        now,
                    ),
                )
        t_count = conn.execute(
            "SELECT COUNT(*) AS c FROM chat_threads WHERE user_id = ?", (user_id,)
        ).fetchone()["c"]
        if t_count == 0:
            conn.execute(
                """
                INSERT INTO chat_threads (id, user_id, title, agy_conversation_id, created_at, updated_at)
                VALUES (?, ?, 'Portfolio Advisor', '', ?, ?)
                """,
                (new_id("thr"), user_id, now, now),
            )

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return dict(row) if row else None

    def get_user_by_email(self, email: str) -> dict[str, Any] | None:
        norm = email.strip().lower()
        if not norm:
            return None
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM users WHERE email = ?", (norm,)).fetchone()
            return dict(row) if row else None

    def update_user_role(self, user_id: str, role: str) -> None:
        with self._conn() as conn:
            conn.execute("UPDATE users SET role = ? WHERE id = ?", (role, user_id))

    # ── Policy Settings ───────────────────────────────────────────────────────

    @staticmethod
    def _hydrate_policy(d: dict[str, Any]) -> dict[str, Any]:
        raw_assets = d.pop("outside_assets_json", "[]")
        try:
            assets = json.loads(raw_assets or "[]")
            d["outside_assets"] = assets if isinstance(assets, list) else []
        except json.JSONDecodeError:
            d["outside_assets"] = []
        d["other_annual_income_usd"] = float(d.get("other_annual_income_usd") or 0.0)
        return d

    @staticmethod
    def _normalize_outside_assets(items: Any) -> list[dict[str, Any]]:
        if not isinstance(items, list):
            return []
        cleaned: list[dict[str, Any]] = []
        for raw in items:
            if not isinstance(raw, dict):
                continue
            name = str(raw.get("name") or "").strip()[:100]
            if not name:
                continue
            cat = str(raw.get("category") or "primary_residence").strip()[:40]
            est_val = round(max(0.0, float(raw.get("estimated_value_usd") or 0.0)), 2)
            debt = round(max(0.0, float(raw.get("debt_usd") or 0.0)), 2)
            cf_raw = raw.get("annual_cashflow_usd")
            cf = None if cf_raw in (None, "") else round(float(cf_raw), 2)
            cleaned.append(
                {
                    "id": str(raw.get("id") or new_id("ast")),
                    "name": name,
                    "category": cat,
                    "estimated_value_usd": est_val,
                    "debt_usd": debt,
                    "annual_cashflow_usd": cf,
                    "notes": str(raw.get("notes") or "").strip()[:300],
                }
            )
        return cleaned

    def get_policy(self, user_id: str) -> dict[str, Any]:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM policy_settings WHERE user_id = ?", (user_id,)).fetchone()
            if not row:
                now = utc_now()
                self._ensure_user_defaults_in_tx(conn, user_id, now)
                row = conn.execute("SELECT * FROM policy_settings WHERE user_id = ?", (user_id,)).fetchone()
            return self._hydrate_policy(dict(row))

    def update_policy(self, user_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        allowed = {
            "review_cadence",
            "last_reviewed_at",
            "drift_abs_threshold_pct",
            "drift_rel_threshold_pct",
            "max_flyer_sleeve_pct",
            "max_single_stock_pct",
            "max_sector_pct",
            "default_ltcg_rate_pct",
            "default_stcg_rate_pct",
            "min_trade_usd",
            "legacy_handling_mode",
            "whatif_basis",
            "current_age",
            "annual_spending_usd",
            "other_annual_income_usd",
            "ips_notes",
        }
        filtered: dict[str, Any] = {}
        for k, v in patch.items():
            if k in allowed:
                if k == "current_age":
                    filtered[k] = None if v in (None, "") else int(v)
                elif k == "annual_spending_usd":
                    filtered[k] = None if v in (None, "") else round(max(0.0, float(v)), 2)
                elif k == "other_annual_income_usd":
                    filtered[k] = 0.0 if v in (None, "") else round(max(0.0, float(v)), 2)
                else:
                    filtered[k] = v
        if "outside_assets" in patch:
            filtered["outside_assets_json"] = json.dumps(self._normalize_outside_assets(patch["outside_assets"]))
        filtered["updated_at"] = utc_now()
        with self._conn() as conn:
            self._ensure_user_defaults_in_tx(conn, user_id, filtered["updated_at"])
            cols = ", ".join(f"{k} = ?" for k in filtered)
            vals = list(filtered.values()) + [user_id]
            conn.execute(f"UPDATE policy_settings SET {cols} WHERE user_id = ?", vals)
            row = conn.execute("SELECT * FROM policy_settings WHERE user_id = ?", (user_id,)).fetchone()
            return self._hydrate_policy(dict(row))

    # ── Target Buckets ────────────────────────────────────────────────────────

    def list_target_buckets(self, user_id: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM target_buckets WHERE user_id = ? ORDER BY sort_order ASC, name ASC",
                (user_id,),
            ).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                try:
                    d["proxy_tickers"] = json.loads(d.pop("proxy_tickers_json") or "[]")
                except json.JSONDecodeError:
                    d["proxy_tickers"] = []
                d["is_flyer_sleeve"] = bool(d["is_flyer_sleeve"])
                out.append(d)
            return out

    def replace_target_buckets(self, user_id: str, buckets: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Replace or upsert user's full target bucket tree (preserving existing IDs when supplied)."""
        now = utc_now()
        with self._conn() as conn:
            existing = {
                r["id"]: dict(r)
                for r in conn.execute(
                    "SELECT * FROM target_buckets WHERE user_id = ?", (user_id,)
                ).fetchall()
            }
            existing_by_slug = {r["slug"]: r["id"] for r in existing.values()}

            # First pass: assign stable IDs and map temp client/slug IDs -> final IDs
            resolved: list[dict[str, Any]] = []
            id_map: dict[str, str] = {}
            for idx, item in enumerate(buckets):
                raw_id = str(item.get("id") or "").strip()
                slug = str(item.get("slug") or "").strip().lower()
                if not slug:
                    slug = (
                        "".join(ch if ch.isalnum() else "_" for ch in str(item.get("name") or "bucket").lower())
                        .strip("_")
                        or f"bucket_{idx}"
                    )
                if raw_id and raw_id in existing:
                    final_id = raw_id
                elif slug in existing_by_slug:
                    final_id = existing_by_slug[slug]
                else:
                    final_id = new_id("bkt")
                if raw_id:
                    id_map[raw_id] = final_id
                id_map[slug] = final_id
                resolved.append(
                    {
                        "id": final_id,
                        "raw_parent": str(item.get("parent_id") or item.get("parent_slug") or "").strip(),
                        "slug": slug,
                        "name": str(item.get("name") or slug).strip(),
                        "target_pct": round(float(item.get("target_pct") or 0.0), 4),
                        "is_flyer_sleeve": 1 if item.get("is_flyer_sleeve") else 0,
                        "preferred_tax_bucket": str(item.get("preferred_tax_bucket") or "any").strip(),
                        "proxy_tickers": [
                            str(t).strip().upper()
                            for t in (item.get("proxy_tickers") or [])
                            if str(t).strip()
                        ],
                        "color": str(item.get("color") or "#1c6b5e").strip(),
                        "sort_order": idx,
                    }
                )

            keep_ids = {r["id"] for r in resolved}
            # Remove deleted buckets
            for old_id in list(existing.keys()):
                if old_id not in keep_ids:
                    conn.execute(
                        "DELETE FROM target_buckets WHERE id = ? AND user_id = ?",
                        (old_id, user_id),
                    )

            # Upsert top-level first, then children so parent FKs exist
            ordered = sorted(resolved, key=lambda r: 0 if not r["raw_parent"] else 1)
            for r in ordered:
                parent_id = id_map.get(r["raw_parent"]) if r["raw_parent"] else None
                if parent_id == r["id"]:
                    parent_id = None
                if r["id"] in existing:
                    conn.execute(
                        """
                        UPDATE target_buckets
                        SET parent_id = ?, slug = ?, name = ?, target_pct = ?,
                            is_flyer_sleeve = ?, preferred_tax_bucket = ?,
                            proxy_tickers_json = ?, color = ?, sort_order = ?, updated_at = ?
                        WHERE id = ? AND user_id = ?
                        """,
                        (
                            parent_id,
                            r["slug"],
                            r["name"],
                            r["target_pct"],
                            r["is_flyer_sleeve"],
                            r["preferred_tax_bucket"],
                            json.dumps(r["proxy_tickers"]),
                            r["color"],
                            r["sort_order"],
                            now,
                            r["id"],
                            user_id,
                        ),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO target_buckets (
                            id, user_id, parent_id, slug, name, target_pct,
                            is_flyer_sleeve, preferred_tax_bucket, proxy_tickers_json,
                            color, sort_order, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            r["id"],
                            user_id,
                            parent_id,
                            r["slug"],
                            r["name"],
                            r["target_pct"],
                            r["is_flyer_sleeve"],
                            r["preferred_tax_bucket"],
                            json.dumps(r["proxy_tickers"]),
                            r["color"],
                            r["sort_order"],
                            now,
                        ),
                    )
            # Clear heuristic auto-classifications so holdings re-map cleanly onto any newly added granular sleeves
            conn.execute(
                "DELETE FROM security_classifications WHERE user_id = ? AND source = 'auto'",
                (user_id,),
            )
        return self.list_target_buckets(user_id)

    # ── Accounts, Snapshots & Holdings ────────────────────────────────────────

    def list_accounts(self, user_id: str, include_archived: bool = False) -> list[dict[str, Any]]:
        with self._conn() as conn:
            sql = "SELECT * FROM accounts WHERE user_id = ?"
            params: list[Any] = [user_id]
            if not include_archived:
                sql += " AND archived = 0"
            sql += " ORDER BY institution ASC, name ASC"
            return [self._hydrate_account(dict(r)) for r in conn.execute(sql, params).fetchall()]

    def get_account(self, user_id: str, account_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM accounts WHERE id = ? AND user_id = ?", (account_id, user_id)
            ).fetchone()
            return self._hydrate_account(dict(row)) if row else None

    @staticmethod
    def _hydrate_account(d: dict[str, Any]) -> dict[str, Any]:
        d["archived"] = bool(d.get("archived"))
        d["is_auto_rebalancing"] = bool(d.get("is_auto_rebalancing"))
        return d

    def create_account(
        self,
        user_id: str,
        *,
        name: str,
        institution: str = "",
        account_mask: str = "",
        account_type: str = "taxable_brokerage",
        tax_bucket: str = "taxable",
        is_auto_rebalancing: bool = False,
        notes: str = "",
    ) -> dict[str, Any]:
        now = utc_now()
        acc_id = new_id("acc")
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO accounts (
                    id, user_id, name, institution, account_mask, account_type,
                    tax_bucket, is_auto_rebalancing, notes, archived, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                """,
                (
                    acc_id,
                    user_id,
                    name.strip(),
                    institution.strip(),
                    account_mask.strip(),
                    account_type,
                    tax_bucket,
                    1 if is_auto_rebalancing else 0,
                    notes.strip(),
                    now,
                    now,
                ),
            )
            return self._hydrate_account(dict(conn.execute("SELECT * FROM accounts WHERE id = ?", (acc_id,)).fetchone()))

    def update_account(self, user_id: str, account_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {"name", "institution", "account_mask", "account_type", "tax_bucket", "is_auto_rebalancing", "notes", "archived"}
        filtered = {k: v for k, v in patch.items() if k in allowed}
        if not filtered:
            return self.get_account(user_id, account_id)
        if "is_auto_rebalancing" in filtered:
            filtered["is_auto_rebalancing"] = 1 if filtered["is_auto_rebalancing"] else 0
        if "archived" in filtered:
            filtered["archived"] = 1 if filtered["archived"] else 0
        filtered["updated_at"] = utc_now()
        with self._conn() as conn:
            cols = ", ".join(f"{k} = ?" for k in filtered)
            conn.execute(
                f"UPDATE accounts SET {cols} WHERE id = ? AND user_id = ?",
                [*filtered.values(), account_id, user_id],
            )
            row = conn.execute(
                "SELECT * FROM accounts WHERE id = ? AND user_id = ?", (account_id, user_id)
            ).fetchone()
            return self._hydrate_account(dict(row)) if row else None

    def delete_account(self, user_id: str, account_id: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute("DELETE FROM accounts WHERE id = ? AND user_id = ?", (account_id, user_id))
            return cur.rowcount > 0

    def clear_user_portfolio_data(self, user_id: str, *, account_ids: list[str] | None = None) -> dict[str, int]:
        """Delete user's accounts (cascading snapshots/holdings), plans, what-ifs, and staged imports."""
        with self._conn() as conn:
            if account_ids is not None:
                deleted_accounts = 0
                for aid in account_ids:
                    cur = conn.execute("DELETE FROM accounts WHERE id = ? AND user_id = ?", (aid, user_id))
                    deleted_accounts += cur.rowcount
            else:
                deleted_accounts = conn.execute(
                    "DELETE FROM accounts WHERE user_id = ?", (user_id,)
                ).rowcount
            deleted_plans = conn.execute(
                "DELETE FROM rebalance_plans WHERE user_id = ?", (user_id,)
            ).rowcount
            deleted_whatifs = conn.execute(
                "DELETE FROM whatif_scenarios WHERE user_id = ?", (user_id,)
            ).rowcount
            deleted_imports = conn.execute(
                "DELETE FROM staged_imports WHERE user_id = ?", (user_id,)
            ).rowcount
            return {
                "accounts": deleted_accounts,
                "plans": deleted_plans,
                "whatifs": deleted_whatifs,
                "imports": deleted_imports,
            }

    def create_snapshot(
        self,
        user_id: str,
        *,
        account_id: str,
        as_of_date: str,
        holdings: list[dict[str, Any]],
        source_type: str = "manual",
        source_filename: str = "",
        raw_file_path: str = "",
        reported_total_usd: float | None = None,
        notes: str = "",
    ) -> dict[str, Any]:
        now = utc_now()
        snap_id = new_id("snp")
        computed_total = round(sum(float(h.get("market_value_usd") or 0.0) for h in holdings), 2)
        reconciled = 1
        if reported_total_usd is not None:
            reconciled = 1 if abs(computed_total - float(reported_total_usd)) <= max(1.0, abs(float(reported_total_usd)) * 0.002) else 0

        with self._conn() as conn:
            acc = conn.execute(
                "SELECT id FROM accounts WHERE id = ? AND user_id = ?", (account_id, user_id)
            ).fetchone()
            if not acc:
                raise ValueError("Account not found")

            # Carry forward user's rebalance_policy / daf_priority from the account's previous latest snapshot
            prev_snap = conn.execute(
                """
                SELECT id FROM account_snapshots
                WHERE user_id = ? AND account_id = ?
                ORDER BY as_of_date DESC, created_at DESC LIMIT 1
                """,
                (user_id, account_id),
            ).fetchone()
            prev_flags: dict[str, tuple[str, int]] = {}
            if prev_snap:
                for ph in conn.execute(
                    "SELECT ticker, name, rebalance_policy, daf_priority FROM holdings WHERE snapshot_id = ?",
                    (prev_snap["id"],),
                ).fetchall():
                    pkey = normalize_symbol_key(ph["ticker"], ph["name"])
                    prev_flags[pkey] = (str(ph["rebalance_policy"] or "normal"), int(ph["daf_priority"] or 0))

            conn.execute(
                """
                INSERT INTO account_snapshots (
                    id, user_id, account_id, as_of_date, source_type, source_filename,
                    raw_file_path, reported_total_usd, computed_total_usd, reconciled, notes, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    snap_id,
                    user_id,
                    account_id,
                    as_of_date,
                    source_type,
                    source_filename,
                    raw_file_path,
                    reported_total_usd,
                    computed_total,
                    reconciled,
                    notes,
                    now,
                ),
            )
            for h in holdings:
                sym = str(h.get("ticker") or "").strip().upper()
                h_name = str(h.get("name") or sym or "Holding").strip()
                h_key = normalize_symbol_key(sym, h_name)
                carried_pol, carried_daf = prev_flags.get(h_key, ("normal", 0))
                raw_pol = h.get("rebalance_policy")
                rebal_pol = str(raw_pol).strip() if raw_pol in {"normal", "attrition_only"} else carried_pol
                daf_prio = (
                    (1 if h["daf_priority"] else 0)
                    if "daf_priority" in h and h["daf_priority"] is not None
                    else carried_daf
                )
                conn.execute(
                    """
                    INSERT INTO holdings (
                        id, user_id, snapshot_id, account_id, ticker, name,
                        shares, price_usd, market_value_usd, cost_basis_usd,
                        has_short_term_lots, is_cash, rebalance_policy, daf_priority, notes
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        new_id("hld"),
                        user_id,
                        snap_id,
                        account_id,
                        sym,
                        h_name,
                        None if h.get("shares") in (None, "") else float(h["shares"]),
                        None if h.get("price_usd") in (None, "") else float(h["price_usd"]),
                        round(float(h.get("market_value_usd") or 0.0), 2),
                        None if h.get("cost_basis_usd") in (None, "") else round(float(h["cost_basis_usd"]), 2),
                        1 if h.get("has_short_term_lots") else 0,
                        1 if h.get("is_cash") else 0,
                        rebal_pol,
                        daf_prio,
                        str(h.get("notes") or "").strip(),
                    ),
                )
        return self.get_snapshot(user_id, snap_id)  # type: ignore[return-value]

    def get_snapshot(self, user_id: str, snapshot_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM account_snapshots WHERE id = ? AND user_id = ?",
                (snapshot_id, user_id),
            ).fetchone()
            if not row:
                return None
            snap = dict(row)
            snap["reconciled"] = bool(snap["reconciled"])
            h_rows = conn.execute(
                "SELECT * FROM holdings WHERE snapshot_id = ? AND user_id = ? ORDER BY market_value_usd DESC",
                (snapshot_id, user_id),
            ).fetchall()
            snap["holdings"] = [self._hydrate_holding(dict(r)) for r in h_rows]
            return snap

    def list_snapshots(self, user_id: str, account_id: str | None = None) -> list[dict[str, Any]]:
        with self._conn() as conn:
            sql = """
                SELECT s.*, a.name AS account_name, a.institution, a.tax_bucket,
                       COALESCE((
                           SELECT SUM(h.market_value_usd)
                           FROM holdings h
                           WHERE h.snapshot_id = s.id AND h.rebalance_policy = 'attrition_only'
                       ), 0.0) AS legacy_total_usd
                FROM account_snapshots s
                JOIN accounts a ON a.id = s.account_id
                WHERE s.user_id = ?
            """
            params: list[Any] = [user_id]
            if account_id:
                sql += " AND s.account_id = ?"
                params.append(account_id)
            sql += " ORDER BY s.as_of_date DESC, s.created_at DESC"
            out = []
            for r in conn.execute(sql, params).fetchall():
                d = dict(r)
                d["reconciled"] = bool(d["reconciled"])
                d["has_raw_file"] = bool(d.get("raw_file_path"))
                d["legacy_total_usd"] = round(float(d.get("legacy_total_usd") or 0.0), 2)
                out.append(d)
            return out

    def get_latest_snapshots_per_account(self, user_id: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            accounts = conn.execute(
                "SELECT * FROM accounts WHERE user_id = ? AND archived = 0 ORDER BY institution ASC, name ASC",
                (user_id,),
            ).fetchall()
            result: list[dict[str, Any]] = []
            for acc in accounts:
                snap = conn.execute(
                    """
                    SELECT * FROM account_snapshots
                    WHERE user_id = ? AND account_id = ?
                    ORDER BY as_of_date DESC, created_at DESC
                    LIMIT 1
                    """,
                    (user_id, acc["id"]),
                ).fetchone()
                if not snap:
                    result.append({"account": self._hydrate_account(dict(acc)), "snapshot": None, "holdings": []})
                    continue
                h_rows = conn.execute(
                    "SELECT * FROM holdings WHERE snapshot_id = ? AND user_id = ? ORDER BY market_value_usd DESC",
                    (snap["id"], user_id),
                ).fetchall()
                snap_d = dict(snap)
                snap_d["reconciled"] = bool(snap_d["reconciled"])
                snap_d["has_raw_file"] = bool(snap_d.get("raw_file_path"))
                result.append(
                    {
                        "account": self._hydrate_account(dict(acc)),
                        "snapshot": snap_d,
                        "holdings": [self._hydrate_holding(dict(h)) for h in h_rows],
                    }
                )
            return result

    def delete_snapshot(self, user_id: str, snapshot_id: str) -> str | None:
        """Delete a snapshot and return its raw_file_path (if any) for disk cleanup."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT raw_file_path FROM account_snapshots WHERE id = ? AND user_id = ?",
                (snapshot_id, user_id),
            ).fetchone()
            if not row:
                return None
            raw_path = row["raw_file_path"] or ""
            conn.execute("DELETE FROM account_snapshots WHERE id = ? AND user_id = ?", (snapshot_id, user_id))
            return raw_path

    def clear_snapshot_raw_file(self, user_id: str, snapshot_id: str) -> str | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT raw_file_path FROM account_snapshots WHERE id = ? AND user_id = ?",
                (snapshot_id, user_id),
            ).fetchone()
            if not row:
                return None
            raw_path = row["raw_file_path"] or ""
            conn.execute(
                "UPDATE account_snapshots SET raw_file_path = '' WHERE id = ? AND user_id = ?",
                (snapshot_id, user_id),
            )
            return raw_path

    def update_holding(self, user_id: str, holding_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {
            "ticker",
            "name",
            "shares",
            "price_usd",
            "market_value_usd",
            "cost_basis_usd",
            "has_short_term_lots",
            "is_cash",
            "rebalance_policy",
            "daf_priority",
            "notes",
        }
        filtered = {k: v for k, v in patch.items() if k in allowed}
        if not filtered:
            return None
        if "ticker" in filtered:
            filtered["ticker"] = str(filtered["ticker"] or "").strip().upper()
        if "has_short_term_lots" in filtered:
            filtered["has_short_term_lots"] = 1 if filtered["has_short_term_lots"] else 0
        if "is_cash" in filtered:
            filtered["is_cash"] = 1 if filtered["is_cash"] else 0
        if "daf_priority" in filtered:
            filtered["daf_priority"] = 1 if filtered["daf_priority"] else 0
        if "rebalance_policy" in filtered:
            pol = str(filtered["rebalance_policy"] or "normal").strip()
            filtered["rebalance_policy"] = pol if pol in {"normal", "attrition_only"} else "normal"
        with self._conn() as conn:
            existing = conn.execute(
                "SELECT * FROM holdings WHERE id = ? AND user_id = ?", (holding_id, user_id)
            ).fetchone()
            if not existing:
                return None
            cols = ", ".join(f"{k} = ?" for k in filtered)
            conn.execute(
                f"UPDATE holdings SET {cols} WHERE id = ? AND user_id = ?",
                [*filtered.values(), holding_id, user_id],
            )
            # Recompute snapshot total
            snap_id = existing["snapshot_id"]
            total = conn.execute(
                "SELECT COALESCE(SUM(market_value_usd), 0.0) AS tot FROM holdings WHERE snapshot_id = ?",
                (snap_id,),
            ).fetchone()["tot"]
            conn.execute(
                "UPDATE account_snapshots SET computed_total_usd = ? WHERE id = ?",
                (round(float(total), 2), snap_id),
            )
            updated = conn.execute("SELECT * FROM holdings WHERE id = ?", (holding_id,)).fetchone()
            return self._hydrate_holding(dict(updated))

    def delete_holding(self, user_id: str, holding_id: str) -> bool:
        with self._conn() as conn:
            existing = conn.execute(
                "SELECT snapshot_id FROM holdings WHERE id = ? AND user_id = ?", (holding_id, user_id)
            ).fetchone()
            if not existing:
                return False
            conn.execute("DELETE FROM holdings WHERE id = ? AND user_id = ?", (holding_id, user_id))
            total = conn.execute(
                "SELECT COALESCE(SUM(market_value_usd), 0.0) AS tot FROM holdings WHERE snapshot_id = ?",
                (existing["snapshot_id"],),
            ).fetchone()["tot"]
            conn.execute(
                "UPDATE account_snapshots SET computed_total_usd = ? WHERE id = ?",
                (round(float(total), 2), existing["snapshot_id"]),
            )
            return True

    def add_holding_to_snapshot(
        self, user_id: str, snapshot_id: str, holding: dict[str, Any]
    ) -> dict[str, Any]:
        with self._conn() as conn:
            snap = conn.execute(
                "SELECT * FROM account_snapshots WHERE id = ? AND user_id = ?", (snapshot_id, user_id)
            ).fetchone()
            if not snap:
                raise ValueError("Snapshot not found")
            hid = new_id("hld")
            conn.execute(
                """
                INSERT INTO holdings (
                    id, user_id, snapshot_id, account_id, ticker, name,
                    shares, price_usd, market_value_usd, cost_basis_usd,
                    has_short_term_lots, is_cash, rebalance_policy, daf_priority, notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    hid,
                    user_id,
                    snapshot_id,
                    snap["account_id"],
                    str(holding.get("ticker") or "").strip().upper(),
                    str(holding.get("name") or holding.get("ticker") or "Holding").strip(),
                    None if holding.get("shares") in (None, "") else float(holding["shares"]),
                    None if holding.get("price_usd") in (None, "") else float(holding["price_usd"]),
                    round(float(holding.get("market_value_usd") or 0.0), 2),
                    None if holding.get("cost_basis_usd") in (None, "") else round(float(holding["cost_basis_usd"]), 2),
                    1 if holding.get("has_short_term_lots") else 0,
                    1 if holding.get("is_cash") else 0,
                    "attrition_only" if holding.get("rebalance_policy") == "attrition_only" else "normal",
                    1 if holding.get("daf_priority") else 0,
                    str(holding.get("notes") or "").strip(),
                ),
            )
            total = conn.execute(
                "SELECT COALESCE(SUM(market_value_usd), 0.0) AS tot FROM holdings WHERE snapshot_id = ?",
                (snapshot_id,),
            ).fetchone()["tot"]
            conn.execute(
                "UPDATE account_snapshots SET computed_total_usd = ? WHERE id = ?",
                (round(float(total), 2), snapshot_id),
            )
            return self._hydrate_holding(dict(conn.execute("SELECT * FROM holdings WHERE id = ?", (hid,)).fetchone()))

    @staticmethod
    def _hydrate_holding(d: dict[str, Any]) -> dict[str, Any]:
        d["has_short_term_lots"] = bool(d.get("has_short_term_lots"))
        d["is_cash"] = bool(d.get("is_cash"))
        d["rebalance_policy"] = str(d.get("rebalance_policy") or "normal")
        d["daf_priority"] = bool(d.get("daf_priority"))
        d["symbol_key"] = normalize_symbol_key(d.get("ticker"), d.get("name", ""))
        return d

    # ── Security Classifications (Look-Through Splits) ────────────────────────

    def list_classifications(self, user_id: str) -> dict[str, dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM security_classifications WHERE user_id = ? ORDER BY symbol_key ASC",
                (user_id,),
            ).fetchall()
            out: dict[str, dict[str, Any]] = {}
            for r in rows:
                d = dict(r)
                try:
                    d["splits"] = json.loads(d.pop("splits_json") or "[]")
                except json.JSONDecodeError:
                    d["splits"] = []
                out[d["symbol_key"]] = d
            return out

    def upsert_classification(
        self,
        user_id: str,
        *,
        symbol_key: str,
        display_name: str = "",
        asset_kind: str = "etf",
        splits: list[dict[str, Any]],
        expense_ratio_pct: float | None = None,
        sector: str = "",
        source: str = "user",
    ) -> dict[str, Any]:
        now = utc_now()
        key = symbol_key.strip().upper()
        norm_splits = [
            {"bucket_id": str(s["bucket_id"]), "weight_pct": round(float(s["weight_pct"]), 2)}
            for s in splits
            if s.get("bucket_id") and float(s.get("weight_pct") or 0.0) > 0
        ]
        with self._conn() as conn:
            existing = conn.execute(
                "SELECT id FROM security_classifications WHERE user_id = ? AND symbol_key = ?",
                (user_id, key),
            ).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE security_classifications
                    SET display_name = ?, asset_kind = ?, splits_json = ?,
                        expense_ratio_pct = ?, sector = ?, source = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        display_name or key,
                        asset_kind,
                        json.dumps(norm_splits),
                        expense_ratio_pct,
                        sector,
                        source,
                        now,
                        existing["id"],
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO security_classifications (
                        id, user_id, symbol_key, display_name, asset_kind,
                        splits_json, expense_ratio_pct, sector, source, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        new_id("cls"),
                        user_id,
                        key,
                        display_name or key,
                        asset_kind,
                        json.dumps(norm_splits),
                        expense_ratio_pct,
                        sector,
                        source,
                        now,
                    ),
                )
            row = conn.execute(
                "SELECT * FROM security_classifications WHERE user_id = ? AND symbol_key = ?",
                (user_id, key),
            ).fetchone()
            d = dict(row)
            d["splits"] = json.loads(d.pop("splits_json") or "[]")
            return d

    # ── Staged Imports ────────────────────────────────────────────────────────

    def create_staged_import(
        self,
        user_id: str,
        *,
        filename: str,
        source_type: str,
        raw_file_path: str,
        scrubbed_preview: str = "",
        pii_redactions: dict[str, int] | None = None,
        status: str = "ready",
        error_message: str = "",
        parsed_payload: dict[str, Any] | None = None,
        delete_raw_on_commit: bool = True,
    ) -> dict[str, Any]:
        now = utc_now()
        imp_id = new_id("imp")
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO staged_imports (
                    id, user_id, filename, source_type, raw_file_path, scrubbed_preview,
                    pii_redactions_json, status, error_message, parsed_payload_json,
                    delete_raw_on_commit, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    imp_id,
                    user_id,
                    filename,
                    source_type,
                    raw_file_path,
                    scrubbed_preview,
                    json.dumps(pii_redactions or {}),
                    status,
                    error_message,
                    json.dumps(parsed_payload or {}),
                    1 if delete_raw_on_commit else 0,
                    now,
                    now,
                ),
            )
        return self.get_staged_import(user_id, imp_id)  # type: ignore[return-value]

    def update_staged_import(self, user_id: str, import_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        now = utc_now()
        updates: dict[str, Any] = {"updated_at": now}
        if "status" in patch:
            updates["status"] = patch["status"]
        if "error_message" in patch:
            updates["error_message"] = patch["error_message"]
        if "scrubbed_preview" in patch:
            updates["scrubbed_preview"] = patch["scrubbed_preview"]
        if "pii_redactions" in patch:
            updates["pii_redactions_json"] = json.dumps(patch["pii_redactions"])
        if "parsed_payload" in patch:
            updates["parsed_payload_json"] = json.dumps(patch["parsed_payload"])
        if "delete_raw_on_commit" in patch:
            updates["delete_raw_on_commit"] = 1 if patch["delete_raw_on_commit"] else 0
        if "raw_file_path" in patch:
            updates["raw_file_path"] = patch["raw_file_path"]
        with self._conn() as conn:
            cols = ", ".join(f"{k} = ?" for k in updates)
            conn.execute(
                f"UPDATE staged_imports SET {cols} WHERE id = ? AND user_id = ?",
                [*updates.values(), import_id, user_id],
            )
        return self.get_staged_import(user_id, import_id)

    def get_staged_import(self, user_id: str, import_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM staged_imports WHERE id = ? AND user_id = ?", (import_id, user_id)
            ).fetchone()
            return self._hydrate_staged_import(dict(row)) if row else None

    def list_staged_imports(self, user_id: str, limit: int = 20) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM staged_imports WHERE user_id = ? ORDER BY created_at DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
            return [self._hydrate_staged_import(dict(r)) for r in rows]

    @staticmethod
    def _hydrate_staged_import(d: dict[str, Any]) -> dict[str, Any]:
        d["pii_redactions"] = json.loads(d.pop("pii_redactions_json") or "{}")
        d["parsed_payload"] = json.loads(d.pop("parsed_payload_json") or "{}")
        d["delete_raw_on_commit"] = bool(d["delete_raw_on_commit"])
        d["has_raw_file"] = bool(d.get("raw_file_path"))
        return d

    # ── Rebalance Plans & Execution Checklists ────────────────────────────────

    def create_rebalance_plan(
        self,
        user_id: str,
        *,
        title: str,
        mode: str,
        new_cash_usd: float,
        daf_gift_usd: float = 0.0,
        cash_withdraw_usd: float = 0.0,
        min_trade_usd: float,
        pricing_mode: str,
        summary: dict[str, Any],
        actions: list[dict[str, Any]],
    ) -> dict[str, Any]:
        now = utc_now()
        plan_id = new_id("rbl")
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO rebalance_plans (
                    id, user_id, title, mode, new_cash_usd, daf_gift_usd, cash_withdraw_usd,
                    min_trade_usd, pricing_mode, status, summary_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?)
                """,
                (
                    plan_id,
                    user_id,
                    title,
                    mode,
                    round(float(new_cash_usd), 2),
                    round(float(daf_gift_usd), 2),
                    round(float(cash_withdraw_usd), 2),
                    round(float(min_trade_usd), 2),
                    pricing_mode,
                    json.dumps(summary),
                    now,
                    now,
                ),
            )
            for idx, act in enumerate(actions):
                conn.execute(
                    """
                    INSERT INTO rebalance_actions (
                        id, plan_id, user_id, account_id, account_name, institution,
                        tax_bucket, action, ticker, target_ticker, bucket_id, bucket_name,
                        amount_usd, est_shares, est_price_usd, rationale, tax_note,
                        est_tax_usd, wash_sale_warning, is_completed, executed_amount_usd,
                        notes, sort_order, completed_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, NULL, ?, ?, '')
                    """,
                    (
                        new_id("act"),
                        plan_id,
                        user_id,
                        act.get("account_id") or None,
                        str(act.get("account_name") or ""),
                        str(act.get("institution") or ""),
                        str(act.get("tax_bucket") or "taxable"),
                        str(act.get("action") or "buy"),
                        str(act.get("ticker") or "").upper(),
                        str(act.get("target_ticker") or "").upper(),
                        str(act.get("bucket_id") or ""),
                        str(act.get("bucket_name") or ""),
                        round(float(act.get("amount_usd") or 0.0), 2),
                        None if act.get("est_shares") is None else round(float(act["est_shares"]), 4),
                        None if act.get("est_price_usd") is None else round(float(act["est_price_usd"]), 4),
                        str(act.get("rationale") or ""),
                        str(act.get("tax_note") or ""),
                        round(float(act.get("est_tax_usd") or 0.0), 2),
                        1 if act.get("wash_sale_warning") else 0,
                        str(act.get("notes") or ""),
                        idx,
                    ),
                )
        return self.get_rebalance_plan(user_id, plan_id)  # type: ignore[return-value]

    def get_rebalance_plan(self, user_id: str, plan_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM rebalance_plans WHERE id = ? AND user_id = ?", (plan_id, user_id)
            ).fetchone()
            if not row:
                return None
            plan = dict(row)
            plan["summary"] = json.loads(plan.pop("summary_json") or "{}")
            a_rows = conn.execute(
                "SELECT * FROM rebalance_actions WHERE plan_id = ? AND user_id = ? ORDER BY institution ASC, account_name ASC, sort_order ASC",
                (plan_id, user_id),
            ).fetchall()
            actions = []
            for a in a_rows:
                ad = dict(a)
                ad["wash_sale_warning"] = bool(ad["wash_sale_warning"])
                ad["is_completed"] = bool(ad["is_completed"])
                actions.append(ad)
            plan["actions"] = actions
            return plan

    def list_rebalance_plans(self, user_id: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT id FROM rebalance_plans WHERE user_id = ? ORDER BY created_at DESC LIMIT 20",
                (user_id,),
            ).fetchall()
        plans: list[dict[str, Any]] = []
        for r in rows:
            p = self.get_rebalance_plan(user_id, r["id"])
            if p:
                plans.append(p)
        return plans

    def add_action_to_plan(self, user_id: str, plan_id: str, act: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        with self._conn() as conn:
            plan = conn.execute(
                "SELECT id FROM rebalance_plans WHERE id = ? AND user_id = ?", (plan_id, user_id)
            ).fetchone()
            if not plan:
                raise ValueError("Rebalance plan not found")
            max_ord = conn.execute(
                "SELECT COALESCE(MAX(sort_order), -1) AS m FROM rebalance_actions WHERE plan_id = ?",
                (plan_id,),
            ).fetchone()["m"]
            aid = new_id("act")
            conn.execute(
                """
                INSERT INTO rebalance_actions (
                    id, plan_id, user_id, account_id, account_name, institution,
                    tax_bucket, action, ticker, target_ticker, bucket_id, bucket_name,
                    amount_usd, est_shares, est_price_usd, rationale, tax_note,
                    est_tax_usd, wash_sale_warning, is_completed, executed_amount_usd,
                    notes, sort_order, completed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, NULL, ?, ?, '')
                """,
                (
                    aid,
                    plan_id,
                    user_id,
                    act.get("account_id") or None,
                    str(act.get("account_name") or ""),
                    str(act.get("institution") or ""),
                    str(act.get("tax_bucket") or "taxable"),
                    str(act.get("action") or "buy"),
                    str(act.get("ticker") or "").upper(),
                    str(act.get("target_ticker") or "").upper(),
                    str(act.get("bucket_id") or ""),
                    str(act.get("bucket_name") or ""),
                    round(float(act.get("amount_usd") or 0.0), 2),
                    None if act.get("est_shares") is None else round(float(act["est_shares"]), 4),
                    None if act.get("est_price_usd") is None else round(float(act["est_price_usd"]), 4),
                    str(act.get("rationale") or ""),
                    str(act.get("tax_note") or ""),
                    round(float(act.get("est_tax_usd") or 0.0), 2),
                    1 if act.get("wash_sale_warning") else 0,
                    str(act.get("notes") or ""),
                    max_ord + 1,
                ),
            )
            conn.execute("UPDATE rebalance_plans SET updated_at = ? WHERE id = ?", (now, plan_id))
            row = dict(conn.execute("SELECT * FROM rebalance_actions WHERE id = ?", (aid,)).fetchone())
            row["wash_sale_warning"] = bool(row["wash_sale_warning"])
            row["is_completed"] = bool(row["is_completed"])
            return row

    def update_rebalance_action(
        self, user_id: str, action_id: str, patch: dict[str, Any]
    ) -> dict[str, Any] | None:
        now = utc_now()
        updates: dict[str, Any] = {}
        if "is_completed" in patch:
            done = bool(patch["is_completed"])
            updates["is_completed"] = 1 if done else 0
            updates["completed_at"] = now if done else ""
        if "executed_amount_usd" in patch:
            val = patch["executed_amount_usd"]
            updates["executed_amount_usd"] = None if val in (None, "") else round(float(val), 2)
        if "amount_usd" in patch and patch["amount_usd"] is not None:
            updates["amount_usd"] = round(float(patch["amount_usd"]), 2)
        if "est_shares" in patch:
            val = patch["est_shares"]
            updates["est_shares"] = None if val in (None, "") else round(float(val), 4)
        if "est_price_usd" in patch:
            val = patch["est_price_usd"]
            updates["est_price_usd"] = None if val in (None, "") else round(float(val), 4)
        if "action" in patch and patch["action"]:
            updates["action"] = str(patch["action"]).strip().lower()
        if "notes" in patch:
            updates["notes"] = str(patch["notes"] or "")
        if "rationale" in patch:
            updates["rationale"] = str(patch["rationale"] or "")
        if "tax_note" in patch:
            updates["tax_note"] = str(patch["tax_note"] or "")
        if "bucket_name" in patch:
            updates["bucket_name"] = str(patch["bucket_name"] or "")
        if "ticker" in patch and patch["ticker"]:
            updates["ticker"] = str(patch["ticker"] or "").strip().upper()
        if "account_id" in patch:
            updates["account_id"] = patch["account_id"] or None
        if "account_name" in patch:
            updates["account_name"] = str(patch["account_name"] or "")
        if "institution" in patch:
            updates["institution"] = str(patch["institution"] or "")
        if "tax_bucket" in patch and patch["tax_bucket"]:
            updates["tax_bucket"] = str(patch["tax_bucket"])
        if not updates:
            return None
        with self._conn() as conn:
            existing = conn.execute(
                "SELECT * FROM rebalance_actions WHERE id = ? AND user_id = ?", (action_id, user_id)
            ).fetchone()
            if not existing:
                return None
            cols = ", ".join(f"{k} = ?" for k in updates)
            conn.execute(
                f"UPDATE rebalance_actions SET {cols} WHERE id = ? AND user_id = ?",
                [*updates.values(), action_id, user_id],
            )
            # Update parent plan status if all items complete
            plan_id = existing["plan_id"]
            counts = conn.execute(
                "SELECT COUNT(*) AS total, COALESCE(SUM(is_completed), 0) AS done FROM rebalance_actions WHERE plan_id = ?",
                (plan_id,),
            ).fetchone()
            new_status = "completed" if counts["total"] > 0 and counts["done"] == counts["total"] else "active"
            conn.execute(
                "UPDATE rebalance_plans SET status = ?, updated_at = ? WHERE id = ?",
                (new_status, now, plan_id),
            )
            row = dict(conn.execute("SELECT * FROM rebalance_actions WHERE id = ?", (action_id,)).fetchone())
            row["wash_sale_warning"] = bool(row["wash_sale_warning"])
            row["is_completed"] = bool(row["is_completed"])
            return row

    def delete_rebalance_action(self, user_id: str, action_id: str) -> bool:
        now = utc_now()
        with self._conn() as conn:
            existing = conn.execute(
                "SELECT plan_id FROM rebalance_actions WHERE id = ? AND user_id = ?",
                (action_id, user_id),
            ).fetchone()
            if not existing:
                return False
            plan_id = existing["plan_id"]
            cur = conn.execute(
                "DELETE FROM rebalance_actions WHERE id = ? AND user_id = ?",
                (action_id, user_id),
            )
            if cur.rowcount <= 0:
                return False
            counts = conn.execute(
                "SELECT COUNT(*) AS total, COALESCE(SUM(is_completed), 0) AS done FROM rebalance_actions WHERE plan_id = ?",
                (plan_id,),
            ).fetchone()
            new_status = "completed" if counts["total"] > 0 and counts["done"] == counts["total"] else "active"
            conn.execute(
                "UPDATE rebalance_plans SET status = ?, updated_at = ? WHERE id = ?",
                (new_status, now, plan_id),
            )
            return True

    def mark_plan_interim_applied(self, user_id: str, plan_id: str) -> None:
        now = utc_now()
        with self._conn() as conn:
            conn.execute(
                "UPDATE rebalance_plans SET interim_applied_at = ?, updated_at = ? WHERE id = ? AND user_id = ?",
                (now, now, plan_id, user_id),
            )

    def delete_rebalance_plan(self, user_id: str, plan_id: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute("DELETE FROM rebalance_plans WHERE id = ? AND user_id = ?", (plan_id, user_id))
            return cur.rowcount > 0

    # ── What-If Scenarios ─────────────────────────────────────────────────────

    def list_whatif_scenarios(self, user_id: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM whatif_scenarios WHERE user_id = ? ORDER BY updated_at DESC LIMIT 25",
                (user_id,),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["last_result"] = json.loads(d.pop("last_result_json") or "{}")
                out.append(d)
            return out

    def save_whatif_scenario(self, user_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        sid = str(payload.get("id") or "").strip()
        with self._conn() as conn:
            if sid:
                existing = conn.execute(
                    "SELECT id FROM whatif_scenarios WHERE id = ? AND user_id = ?", (sid, user_id)
                ).fetchone()
                if existing:
                    conn.execute(
                        """
                        UPDATE whatif_scenarios
                        SET name = ?, ticker = ?, funding_source = ?, target_account_id = ?,
                            trim_holding_id = ?, sizing_mode = ?, sizing_value = ?,
                            notes = ?, last_result_json = ?, updated_at = ?
                        WHERE id = ? AND user_id = ?
                        """,
                        (
                            str(payload.get("name") or f"{payload.get('ticker', '')} Flyer").strip(),
                            str(payload.get("ticker") or "").strip().upper(),
                            str(payload.get("funding_source") or "new_cash"),
                            str(payload.get("target_account_id") or ""),
                            str(payload.get("trim_holding_id") or ""),
                            str(payload.get("sizing_mode") or "pct_portfolio"),
                            float(payload.get("sizing_value") or 1.5),
                            str(payload.get("notes") or ""),
                            json.dumps(payload.get("last_result") or {}),
                            now,
                            sid,
                            user_id,
                        ),
                    )
                    row = dict(conn.execute("SELECT * FROM whatif_scenarios WHERE id = ?", (sid,)).fetchone())
                    row["last_result"] = json.loads(row.pop("last_result_json") or "{}")
                    return row
            sid = new_id("wif")
            conn.execute(
                """
                INSERT INTO whatif_scenarios (
                    id, user_id, name, ticker, funding_source, target_account_id,
                    trim_holding_id, sizing_mode, sizing_value, notes, last_result_json,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sid,
                    user_id,
                    str(payload.get("name") or f"{payload.get('ticker', '')} Flyer").strip(),
                    str(payload.get("ticker") or "").strip().upper(),
                    str(payload.get("funding_source") or "new_cash"),
                    str(payload.get("target_account_id") or ""),
                    str(payload.get("trim_holding_id") or ""),
                    str(payload.get("sizing_mode") or "pct_portfolio"),
                    float(payload.get("sizing_value") or 1.5),
                    str(payload.get("notes") or ""),
                    json.dumps(payload.get("last_result") or {}),
                    now,
                    now,
                ),
            )
            row = dict(conn.execute("SELECT * FROM whatif_scenarios WHERE id = ?", (sid,)).fetchone())
            row["last_result"] = json.loads(row.pop("last_result_json") or "{}")
            return row

    def delete_whatif_scenario(self, user_id: str, scenario_id: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute(
                "DELETE FROM whatif_scenarios WHERE id = ? AND user_id = ?", (scenario_id, user_id)
            )
            return cur.rowcount > 0

    # ── Market Data Cache ─────────────────────────────────────────────────────

    def get_market_cache(self, symbols: list[str]) -> dict[str, dict[str, Any]]:
        clean = sorted({s.strip().upper() for s in symbols if s and s.strip()})
        if not clean:
            return {}
        placeholders = ",".join("?" for _ in clean)
        with self._conn() as conn:
            rows = conn.execute(
                f"SELECT * FROM market_cache WHERE symbol IN ({placeholders})", clean
            ).fetchall()
            out: dict[str, dict[str, Any]] = {}
            for r in rows:
                d = dict(r)
                d["returns"] = json.loads(d.pop("returns_json") or "[]")
                d["top_holdings"] = json.loads(d.pop("top_holdings_json") or "[]")
                d["sector_weights"] = json.loads(d.pop("sector_weights_json") or "{}")
                out[d["symbol"]] = d
            return out

    def upsert_market_cache(self, record: dict[str, Any]) -> None:
        sym = str(record["symbol"]).strip().upper()
        now = utc_now()
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO market_cache (
                    symbol, quote_price, currency, quote_as_of, name, sector, industry,
                    quote_type, beta, expense_ratio_pct, annual_vol_pct, max_drawdown_pct,
                    returns_json, top_holdings_json, sector_weights_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(symbol) DO UPDATE SET
                    quote_price = excluded.quote_price,
                    currency = excluded.currency,
                    quote_as_of = excluded.quote_as_of,
                    name = excluded.name,
                    sector = excluded.sector,
                    industry = excluded.industry,
                    quote_type = excluded.quote_type,
                    beta = excluded.beta,
                    expense_ratio_pct = excluded.expense_ratio_pct,
                    annual_vol_pct = excluded.annual_vol_pct,
                    max_drawdown_pct = excluded.max_drawdown_pct,
                    returns_json = excluded.returns_json,
                    top_holdings_json = excluded.top_holdings_json,
                    sector_weights_json = excluded.sector_weights_json,
                    updated_at = excluded.updated_at
                """,
                (
                    sym,
                    record.get("quote_price"),
                    str(record.get("currency") or "USD"),
                    str(record.get("quote_as_of") or now),
                    str(record.get("name") or ""),
                    str(record.get("sector") or ""),
                    str(record.get("industry") or ""),
                    str(record.get("quote_type") or ""),
                    record.get("beta"),
                    record.get("expense_ratio_pct"),
                    record.get("annual_vol_pct"),
                    record.get("max_drawdown_pct"),
                    json.dumps(record.get("returns") or []),
                    json.dumps(record.get("top_holdings") or []),
                    json.dumps(record.get("sector_weights") or {}),
                    now,
                ),
            )

    # ── Chat Threads, Messages, Proposals & Usage ─────────────────────────────

    def list_chat_threads(self, user_id: str, limit: int = 30) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT
                    t.*,
                    (SELECT COUNT(*) FROM chat_messages m WHERE m.thread_id = t.id AND m.user_id = t.user_id) AS message_count,
                    (SELECT m.content FROM chat_messages m WHERE m.thread_id = t.id AND m.user_id = t.user_id AND m.role = 'user' ORDER BY m.created_at ASC LIMIT 1) AS first_user_msg
                FROM chat_threads t
                WHERE t.user_id = ?
                ORDER BY t.updated_at DESC
                LIMIT ?
                """,
                (user_id, limit),
            ).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                first_msg = str(d.pop("first_user_msg") or "").strip().splitlines()[0] if d.get("first_user_msg") else ""
                if d.get("title") in {"", "Portfolio Advisor"} and first_msg:
                    d["display_title"] = (first_msg[:50] + "…") if len(first_msg) > 50 else first_msg
                else:
                    d["display_title"] = d.get("title") or "New Thread"
                d["message_count"] = int(d.get("message_count") or 0)
                out.append(d)
            return out

    def get_chat_thread(self, user_id: str, thread_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM chat_threads WHERE id = ? AND user_id = ?",
                (thread_id, user_id),
            ).fetchone()
            return dict(row) if row else None

    def delete_chat_thread(self, user_id: str, thread_id: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute(
                "DELETE FROM chat_threads WHERE id = ? AND user_id = ?",
                (thread_id, user_id),
            )
            return cur.rowcount > 0

    def get_or_create_default_thread(self, user_id: str) -> dict[str, Any]:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM chat_threads WHERE user_id = ? ORDER BY updated_at DESC LIMIT 1",
                (user_id,),
            ).fetchone()
            if row:
                return dict(row)
            now = utc_now()
            tid = new_id("thr")
            conn.execute(
                """
                INSERT INTO chat_threads (id, user_id, title, agy_conversation_id, created_at, updated_at)
                VALUES (?, ?, 'Portfolio Advisor', '', ?, ?)
                """,
                (tid, user_id, now, now),
            )
            return dict(conn.execute("SELECT * FROM chat_threads WHERE id = ?", (tid,)).fetchone())

    def reset_chat_thread(self, user_id: str) -> dict[str, Any]:
        now = utc_now()
        tid = new_id("thr")
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO chat_threads (id, user_id, title, agy_conversation_id, created_at, updated_at)
                VALUES (?, ?, 'New Thread', '', ?, ?)
                """,
                (tid, user_id, now, now),
            )
            return dict(conn.execute("SELECT * FROM chat_threads WHERE id = ?", (tid,)).fetchone())

    def update_thread_conversation_id(self, user_id: str, thread_id: str, conversation_id: str) -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE chat_threads SET agy_conversation_id = ?, updated_at = ? WHERE id = ? AND user_id = ?",
                (conversation_id, utc_now(), thread_id, user_id),
            )

    def add_chat_message(
        self,
        user_id: str,
        thread_id: str,
        *,
        role: str,
        content: str,
        steps: list[dict[str, Any]] | None = None,
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        now = utc_now()
        mid = new_id("msg")
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO chat_messages (id, thread_id, user_id, role, content, steps_json, context_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (mid, thread_id, user_id, role, content, json.dumps(steps or []), json.dumps(context or {}), now),
            )
            # Auto-title new threads from the first user message
            if role == "user" and content.strip():
                trow = conn.execute(
                    "SELECT title FROM chat_threads WHERE id = ? AND user_id = ?", (thread_id, user_id)
                ).fetchone()
                if trow and trow["title"] in {"", "Portfolio Advisor", "New Thread"}:
                    first_line = content.strip().splitlines()[0].strip()
                    auto_title = (first_line[:52] + "…") if len(first_line) > 52 else first_line
                    conn.execute(
                        "UPDATE chat_threads SET title = ?, updated_at = ? WHERE id = ?",
                        (auto_title or "Portfolio Advisor", now, thread_id),
                    )
                else:
                    conn.execute("UPDATE chat_threads SET updated_at = ? WHERE id = ?", (now, thread_id))
            else:
                conn.execute("UPDATE chat_threads SET updated_at = ? WHERE id = ?", (now, thread_id))
            row = dict(conn.execute("SELECT * FROM chat_messages WHERE id = ?", (mid,)).fetchone())
            row["steps"] = json.loads(row.pop("steps_json") or "[]")
            row["context"] = json.loads(row.pop("context_json") or "{}")
            return row

    def list_chat_messages(self, user_id: str, thread_id: str, limit: int = 80) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT * FROM chat_messages
                WHERE thread_id = ? AND user_id = ?
                ORDER BY created_at ASC LIMIT ?
                """,
                (thread_id, user_id, limit),
            ).fetchall()
            proposals = conn.execute(
                "SELECT * FROM chat_proposals WHERE thread_id = ? AND user_id = ? ORDER BY created_at ASC",
                (thread_id, user_id),
            ).fetchall()
            props_by_msg: dict[str, list[dict[str, Any]]] = {}
            for p in proposals:
                pd = dict(p)
                pd["payload"] = json.loads(pd.pop("payload_json") or "{}")
                props_by_msg.setdefault(pd["message_id"], []).append(pd)
            out = []
            for r in rows:
                d = dict(r)
                d["steps"] = json.loads(d.pop("steps_json") or "[]")
                d["context"] = json.loads(d.pop("context_json") or "{}")
                d["proposals"] = props_by_msg.get(d["id"], [])
                out.append(d)
            return out

    def create_chat_proposal(
        self,
        user_id: str,
        *,
        thread_id: str,
        message_id: str,
        proposal_type: str,
        title: str,
        summary: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        now = utc_now()
        pid = new_id("prp")
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO chat_proposals (
                    id, thread_id, message_id, user_id, proposal_type, title, summary,
                    payload_json, status, created_at, applied_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, '')
                """,
                (pid, thread_id, message_id, user_id, proposal_type, title, summary, json.dumps(payload), now),
            )
            row = dict(conn.execute("SELECT * FROM chat_proposals WHERE id = ?", (pid,)).fetchone())
            row["payload"] = json.loads(row.pop("payload_json") or "{}")
            return row

    def get_chat_proposal(self, user_id: str, proposal_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM chat_proposals WHERE id = ? AND user_id = ?", (proposal_id, user_id)
            ).fetchone()
            if not row:
                return None
            d = dict(row)
            d["payload"] = json.loads(d.pop("payload_json") or "{}")
            return d

    def mark_chat_proposal(self, user_id: str, proposal_id: str, status: str) -> dict[str, Any] | None:
        now = utc_now() if status == "applied" else ""
        with self._conn() as conn:
            conn.execute(
                "UPDATE chat_proposals SET status = ?, applied_at = ? WHERE id = ? AND user_id = ?",
                (status, now, proposal_id, user_id),
            )
        return self.get_chat_proposal(user_id, proposal_id)

    def log_usage(
        self,
        *,
        user_id: str,
        email: str,
        user_role: str,
        auth_mode: str,
        workflow: str,
        model: str,
        usage: dict[str, Any],
        duration_seconds: float,
    ) -> None:
        inp = int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
        out = int(usage.get("output_tokens") or usage.get("completion_tokens") or 0)
        cached = int(usage.get("cached_tokens") or 0)
        tot = int(usage.get("total_tokens") or (inp + out))
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO usage_logs (
                    id, user_id, email, user_role, auth_mode, workflow, model,
                    input_tokens, output_tokens, cached_tokens, total_tokens,
                    duration_seconds, created_at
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
                    inp,
                    out,
                    cached,
                    tot,
                    round(float(duration_seconds), 2),
                    utc_now(),
                ),
            )

    def monthly_token_usage(self, user_id: str) -> int:
        prefix = datetime.now(UTC).strftime("%Y-%m")
        with self._conn() as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(total_tokens), 0) AS t FROM usage_logs WHERE user_id = ? AND created_at LIKE ?",
                (user_id, f"{prefix}%"),
            ).fetchone()
            return int(row["t"] or 0)
