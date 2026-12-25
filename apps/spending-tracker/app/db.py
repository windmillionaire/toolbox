from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DEFAULT_CATEGORIES: list[dict[str, Any]] = [
    # Personal (~12 broad buckets)
    {"slug": "housing", "name": "Housing & Utilities", "entity_scope": "personal", "color": "#2563eb"},
    {"slug": "groceries", "name": "Groceries", "entity_scope": "personal", "color": "#16a34a"},
    {"slug": "dining", "name": "Dining & Drinks", "entity_scope": "personal", "color": "#ea580c"},
    {"slug": "travel", "name": "Travel", "entity_scope": "personal", "color": "#0891b2"},
    {"slug": "shopping", "name": "Shopping", "entity_scope": "personal", "color": "#9333ea"},
    {"slug": "health", "name": "Health & Wellness", "entity_scope": "personal", "color": "#dc2626"},
    {"slug": "transport", "name": "Auto & Transport", "entity_scope": "personal", "color": "#4f46e5"},
    {"slug": "entertainment", "name": "Subscriptions & Entertainment", "entity_scope": "personal", "color": "#db2777"},
    {"slug": "home", "name": "Home & Maintenance", "entity_scope": "personal", "color": "#d97706"},
    {"slug": "insurance", "name": "Insurance", "entity_scope": "personal", "color": "#0d9488"},
    {"slug": "giving", "name": "Giving & Charity", "entity_scope": "personal", "color": "#65a30d"},
    {"slug": "misc", "name": "Misc & Cash", "entity_scope": "personal", "color": "#64748b"},
    # LLC (~6 simple buckets)
    {"slug": "llc_software", "name": "Software & Services", "entity_scope": "llc", "color": "#0284c7"},
    {"slug": "llc_equipment", "name": "Equipment & Supplies", "entity_scope": "llc", "color": "#7c3aed"},
    {"slug": "llc_contractors", "name": "Contractors & Freelancers", "entity_scope": "llc", "color": "#c2410c"},
    {"slug": "llc_fees", "name": "Fees & Admin", "entity_scope": "llc", "color": "#475569"},
    {"slug": "llc_travel", "name": "LLC Travel & Meals", "entity_scope": "llc", "color": "#0f766e"},
    {"slug": "llc_other", "name": "LLC Other", "entity_scope": "llc", "color": "#9a3412"},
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

CREATE TABLE IF NOT EXISTS user_settings (
    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    opaque_threshold_usd REAL NOT NULL DEFAULT 250.0,
    llc_label TEXT NOT NULL DEFAULT 'LLC',
    life_notes TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS accounts (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    institution TEXT NOT NULL DEFAULT 'Chase',
    account_mask TEXT NOT NULL DEFAULT '',
    account_type TEXT NOT NULL DEFAULT 'checking',
    entity_scope TEXT NOT NULL DEFAULT 'personal',
    notes TEXT NOT NULL DEFAULT '',
    archived INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_accounts_user ON accounts(user_id, archived);

CREATE TABLE IF NOT EXISTS categories (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    slug TEXT NOT NULL,
    name TEXT NOT NULL,
    entity_scope TEXT NOT NULL DEFAULT 'personal',
    color TEXT NOT NULL DEFAULT '#64748b',
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(user_id, slug)
);
CREATE INDEX IF NOT EXISTS idx_categories_user ON categories(user_id, entity_scope, sort_order);

CREATE TABLE IF NOT EXISTS merchant_rules (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    pattern TEXT NOT NULL,
    match_type TEXT NOT NULL DEFAULT 'contains',
    account_scope TEXT NOT NULL DEFAULT 'any',
    clean_merchant TEXT NOT NULL DEFAULT '',
    category_id TEXT REFERENCES categories(id) ON DELETE SET NULL,
    flow_kind TEXT NOT NULL DEFAULT '',
    entity_scope TEXT NOT NULL DEFAULT '',
    is_one_off INTEGER,
    priority INTEGER NOT NULL DEFAULT 100,
    source TEXT NOT NULL DEFAULT 'user',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_rules_user ON merchant_rules(user_id, priority DESC);

CREATE TABLE IF NOT EXISTS imports (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    filename TEXT NOT NULL,
    detected_format TEXT NOT NULL DEFAULT '',
    rows_total INTEGER NOT NULL DEFAULT 0,
    rows_inserted INTEGER NOT NULL DEFAULT 0,
    rows_duplicate INTEGER NOT NULL DEFAULT 0,
    rows_skipped INTEGER NOT NULL DEFAULT 0,
    date_min TEXT NOT NULL DEFAULT '',
    date_max TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_imports_user ON imports(user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS transactions (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    import_id TEXT REFERENCES imports(id) ON DELETE SET NULL,
    tx_fingerprint TEXT NOT NULL,
    tx_date TEXT NOT NULL,
    posted_date TEXT NOT NULL DEFAULT '',
    raw_description TEXT NOT NULL,
    merchant_name TEXT NOT NULL DEFAULT '',
    merchant_key TEXT NOT NULL DEFAULT '',
    amount_usd REAL NOT NULL,
    flow_kind TEXT NOT NULL DEFAULT 'expense',
    transfer_subtype TEXT NOT NULL DEFAULT '',
    entity_scope TEXT NOT NULL DEFAULT 'personal',
    category_id TEXT REFERENCES categories(id) ON DELETE SET NULL,
    source_category TEXT NOT NULL DEFAULT '',
    source_type TEXT NOT NULL DEFAULT '',
    check_number TEXT NOT NULL DEFAULT '',
    is_one_off INTEGER NOT NULL DEFAULT 0,
    is_opaque INTEGER NOT NULL DEFAULT 0,
    triage_reviewed INTEGER NOT NULL DEFAULT 0,
    manual_lock INTEGER NOT NULL DEFAULT 0,
    categorized_by TEXT NOT NULL DEFAULT 'uncategorized',
    memo TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(user_id, tx_fingerprint)
);
CREATE INDEX IF NOT EXISTS idx_tx_user_date ON transactions(user_id, tx_date DESC);
CREATE INDEX IF NOT EXISTS idx_tx_user_account ON transactions(user_id, account_id, tx_date DESC);
CREATE INDEX IF NOT EXISTS idx_tx_user_merchant ON transactions(user_id, merchant_key);

CREATE TABLE IF NOT EXISTS chat_threads (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL DEFAULT 'Finance Advisor',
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

CREATE TABLE IF NOT EXISTS ai_suggestions (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    merchant_key TEXT NOT NULL,
    entity_scope TEXT NOT NULL DEFAULT 'personal',
    sample_description TEXT NOT NULL DEFAULT '',
    tx_count INTEGER NOT NULL DEFAULT 0,
    total_usd REAL NOT NULL DEFAULT 0.0,
    clean_name TEXT NOT NULL DEFAULT '',
    flow_kind TEXT NOT NULL DEFAULT 'expense',
    category_slug TEXT NOT NULL DEFAULT '',
    category_name TEXT NOT NULL DEFAULT '',
    rule_pattern TEXT NOT NULL DEFAULT '',
    save_rule INTEGER NOT NULL DEFAULT 1,
    confidence TEXT NOT NULL DEFAULT 'medium',
    reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(user_id, merchant_key, entity_scope)
);
CREATE INDEX IF NOT EXISTS idx_ai_suggestions_user ON ai_suggestions(user_id, total_usd DESC);

CREATE TABLE IF NOT EXISTS duplicate_reviews (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    pair_key TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'double_charge',
    tx_a_id TEXT NOT NULL,
    tx_b_id TEXT NOT NULL,
    content_hash TEXT NOT NULL DEFAULT '',
    verdict TEXT NOT NULL DEFAULT 'not_duplicate',
    confidence TEXT NOT NULL DEFAULT 'low',
    reason TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    reviewed_at TEXT NOT NULL,
    PRIMARY KEY (user_id, pair_key)
);
CREATE INDEX IF NOT EXISTS idx_duplicate_reviews_tx ON duplicate_reviews(user_id, tx_a_id, tx_b_id);
"""


def utc_now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def new_id(prefix: str = "") -> str:
    raw = uuid.uuid4().hex[:14]
    return f"{prefix}_{raw}" if prefix else raw


def slugify(text: str) -> str:
    clean = "".join(ch if ch.isalnum() else "_" for ch in (text or "").strip().lower())
    while "__" in clean:
        clean = clean.replace("__", "_")
    return clean.strip("_")[:48] or "category"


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
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(user_settings)").fetchall()}
            if "llc_label" not in cols:
                conn.execute("ALTER TABLE user_settings ADD COLUMN llc_label TEXT NOT NULL DEFAULT 'LLC'")

    # ── Users & Defaults ──────────────────────────────────────────────────────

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
        st = conn.execute("SELECT user_id FROM user_settings WHERE user_id = ?", (user_id,)).fetchone()
        if not st:
            conn.execute(
                "INSERT INTO user_settings (user_id, opaque_threshold_usd, llc_label, life_notes, updated_at) VALUES (?, 250.0, 'LLC', '', ?)",
                (user_id, now),
            )
        c_count = conn.execute(
            "SELECT COUNT(*) AS c FROM categories WHERE user_id = ?", (user_id,)
        ).fetchone()["c"]
        if c_count == 0:
            for idx, item in enumerate(DEFAULT_CATEGORIES):
                conn.execute(
                    """
                    INSERT INTO categories (id, user_id, slug, name, entity_scope, color, sort_order, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        new_id("cat"),
                        user_id,
                        item["slug"],
                        item["name"],
                        item["entity_scope"],
                        item["color"],
                        idx,
                        now,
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
                VALUES (?, ?, 'Finance Advisor', '', ?, ?)
                """,
                (new_id("thr"), user_id, now, now),
            )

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
            conn.execute("UPDATE users SET role = ? WHERE id = ?", (role, user_id))

    # ── User Settings ─────────────────────────────────────────────────────────

    def get_settings(self, user_id: str) -> dict[str, Any]:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM user_settings WHERE user_id = ?", (user_id,)).fetchone()
            if not row:
                now = utc_now()
                self._ensure_user_defaults_in_tx(conn, user_id, now)
                row = conn.execute("SELECT * FROM user_settings WHERE user_id = ?", (user_id,)).fetchone()
            return dict(row)

    def update_settings(self, user_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        filtered: dict[str, Any] = {}
        if "opaque_threshold_usd" in patch and patch["opaque_threshold_usd"] is not None:
            filtered["opaque_threshold_usd"] = round(max(0.0, float(patch["opaque_threshold_usd"])), 2)
        if "llc_label" in patch and patch["llc_label"] is not None:
            cleaned_lbl = " ".join(str(patch["llc_label"]).strip().split())[:40]
            filtered["llc_label"] = cleaned_lbl or "LLC"
        if "life_notes" in patch and patch["life_notes"] is not None:
            filtered["life_notes"] = str(patch["life_notes"])[:16000]
        filtered["updated_at"] = utc_now()
        with self._conn() as conn:
            self._ensure_user_defaults_in_tx(conn, user_id, filtered["updated_at"])
            cols = ", ".join(f"{k} = ?" for k in filtered)
            conn.execute(
                f"UPDATE user_settings SET {cols} WHERE user_id = ?",
                [*filtered.values(), user_id],
            )
            return dict(conn.execute("SELECT * FROM user_settings WHERE user_id = ?", (user_id,)).fetchone())

    # ── Accounts ──────────────────────────────────────────────────────────────

    @staticmethod
    def _hydrate_account(d: dict[str, Any]) -> dict[str, Any]:
        d["archived"] = bool(d.get("archived"))
        return d

    def list_accounts(self, user_id: str, include_archived: bool = False) -> list[dict[str, Any]]:
        with self._conn() as conn:
            sql = """
                SELECT a.*,
                       COUNT(t.id) AS tx_count,
                       MIN(t.tx_date) AS first_tx_date,
                       MAX(t.tx_date) AS last_tx_date
                FROM accounts a
                LEFT JOIN transactions t ON t.account_id = a.id AND t.user_id = a.user_id
                WHERE a.user_id = ?
            """
            params: list[Any] = [user_id]
            if not include_archived:
                sql += " AND a.archived = 0"
            sql += " GROUP BY a.id ORDER BY a.entity_scope ASC, a.institution ASC, a.name ASC"
            return [self._hydrate_account(dict(r)) for r in conn.execute(sql, params).fetchall()]

    def get_account(self, user_id: str, account_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM accounts WHERE id = ? AND user_id = ?", (account_id, user_id)
            ).fetchone()
            return self._hydrate_account(dict(row)) if row else None

    def create_account(
        self,
        user_id: str,
        *,
        name: str,
        institution: str = "Chase",
        account_mask: str = "",
        account_type: str = "checking",
        entity_scope: str = "personal",
        notes: str = "",
    ) -> dict[str, Any]:
        now = utc_now()
        acc_id = new_id("acc")
        scope = "llc" if entity_scope == "llc" else "personal"
        atype = account_type if account_type in {"checking", "credit_card", "brokerage_cash", "savings"} else "checking"
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO accounts (
                    id, user_id, name, institution, account_mask, account_type,
                    entity_scope, notes, archived, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                """,
                (acc_id, user_id, name.strip(), institution.strip(), account_mask.strip(), atype, scope, notes.strip(), now, now),
            )
            row = conn.execute("SELECT * FROM accounts WHERE id = ?", (acc_id,)).fetchone()
            return self._hydrate_account(dict(row))

    def update_account(self, user_id: str, account_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {"name", "institution", "account_mask", "account_type", "entity_scope", "notes", "archived"}
        filtered = {k: v for k, v in patch.items() if k in allowed and v is not None}
        if not filtered:
            return self.get_account(user_id, account_id)
        if "archived" in filtered:
            filtered["archived"] = 1 if filtered["archived"] else 0
        if "entity_scope" in filtered:
            filtered["entity_scope"] = "llc" if filtered["entity_scope"] == "llc" else "personal"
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
            tx_ids = [
                r["id"]
                for r in conn.execute(
                    "SELECT id FROM transactions WHERE user_id = ? AND account_id = ?",
                    (user_id, account_id),
                ).fetchall()
            ]
            cur = conn.execute("DELETE FROM accounts WHERE id = ? AND user_id = ?", (account_id, user_id))
            if tx_ids:
                self._prune_duplicate_reviews_in_tx(conn, user_id, tx_ids)
            return cur.rowcount > 0

    # ── Categories ────────────────────────────────────────────────────────────

    def list_categories(self, user_id: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM categories WHERE user_id = ? ORDER BY entity_scope ASC, sort_order ASC, name ASC",
                (user_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_category(self, user_id: str, category_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM categories WHERE id = ? AND user_id = ?", (category_id, user_id)
            ).fetchone()
            return dict(row) if row else None

    def create_category(
        self,
        user_id: str,
        *,
        name: str,
        entity_scope: str = "personal",
        color: str = "#64748b",
        slug: str = "",
    ) -> dict[str, Any]:
        now = utc_now()
        scope = "llc" if entity_scope == "llc" else "personal"
        base_slug = slugify(slug or (f"llc_{name}" if scope == "llc" and not name.lower().startswith("llc") else name))
        with self._conn() as conn:
            final_slug = base_slug
            suffix = 2
            while conn.execute(
                "SELECT 1 FROM categories WHERE user_id = ? AND slug = ?", (user_id, final_slug)
            ).fetchone():
                final_slug = f"{base_slug}_{suffix}"
                suffix += 1
            max_ord = conn.execute(
                "SELECT COALESCE(MAX(sort_order), -1) AS m FROM categories WHERE user_id = ?", (user_id,)
            ).fetchone()["m"]
            cat_id = new_id("cat")
            conn.execute(
                """
                INSERT INTO categories (id, user_id, slug, name, entity_scope, color, sort_order, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (cat_id, user_id, final_slug, name.strip()[:80], scope, color.strip() or "#64748b", max_ord + 1, now, now),
            )
            return dict(conn.execute("SELECT * FROM categories WHERE id = ?", (cat_id,)).fetchone())

    def update_category(self, user_id: str, category_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {"name", "entity_scope", "color", "sort_order"}
        filtered = {k: v for k, v in patch.items() if k in allowed and v is not None}
        if not filtered:
            return self.get_category(user_id, category_id)
        if "entity_scope" in filtered:
            filtered["entity_scope"] = "llc" if filtered["entity_scope"] == "llc" else "personal"
        filtered["updated_at"] = utc_now()
        with self._conn() as conn:
            cols = ", ".join(f"{k} = ?" for k in filtered)
            conn.execute(
                f"UPDATE categories SET {cols} WHERE id = ? AND user_id = ?",
                [*filtered.values(), category_id, user_id],
            )
            row = conn.execute(
                "SELECT * FROM categories WHERE id = ? AND user_id = ?", (category_id, user_id)
            ).fetchone()
            return dict(row) if row else None

    def delete_category(self, user_id: str, category_id: str, reassign_to_id: str | None = None) -> bool:
        with self._conn() as conn:
            if reassign_to_id:
                target = conn.execute(
                    "SELECT id FROM categories WHERE id = ? AND user_id = ?", (reassign_to_id, user_id)
                ).fetchone()
                if target:
                    conn.execute(
                        "UPDATE transactions SET category_id = ? WHERE user_id = ? AND category_id = ?",
                        (reassign_to_id, user_id, category_id),
                    )
                    conn.execute(
                        "UPDATE merchant_rules SET category_id = ? WHERE user_id = ? AND category_id = ?",
                        (reassign_to_id, user_id, category_id),
                    )
            cur = conn.execute("DELETE FROM categories WHERE id = ? AND user_id = ?", (category_id, user_id))
            return cur.rowcount > 0

    # ── Merchant Rules ────────────────────────────────────────────────────────

    @staticmethod
    def _hydrate_rule(d: dict[str, Any]) -> dict[str, Any]:
        if d.get("is_one_off") is not None:
            d["is_one_off"] = bool(d["is_one_off"])
        return d

    def list_rules(self, user_id: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT r.*, c.name AS category_name, c.slug AS category_slug, c.color AS category_color
                FROM merchant_rules r
                LEFT JOIN categories c ON c.id = r.category_id
                WHERE r.user_id = ?
                ORDER BY r.priority DESC, LENGTH(r.pattern) DESC, r.created_at DESC
                """,
                (user_id,),
            ).fetchall()
            return [self._hydrate_rule(dict(r)) for r in rows]

    def upsert_rule(
        self,
        user_id: str,
        *,
        pattern: str,
        match_type: str = "contains",
        account_scope: str = "any",
        clean_merchant: str = "",
        category_id: str | None = None,
        flow_kind: str = "",
        entity_scope: str = "",
        is_one_off: bool | None = None,
        priority: int = 100,
        source: str = "user",
    ) -> dict[str, Any]:
        now = utc_now()
        clean_pat = pattern.strip()
        mtype = match_type if match_type in {"contains", "exact", "regex"} else "contains"
        ascope = account_scope if account_scope in {"any", "personal", "llc"} else "any"
        fkind = flow_kind if flow_kind in {"", "expense", "tax", "transfer", "income", "refund"} else ""
        escope = entity_scope if entity_scope in {"", "personal", "llc"} else ""
        one_off_val = None if is_one_off is None else (1 if is_one_off else 0)
        with self._conn() as conn:
            existing = conn.execute(
                """
                SELECT id FROM merchant_rules
                WHERE user_id = ? AND LOWER(pattern) = LOWER(?) AND match_type = ? AND account_scope = ?
                """,
                (user_id, clean_pat, mtype, ascope),
            ).fetchone()
            if existing:
                rule_id = existing["id"]
                conn.execute(
                    """
                    UPDATE merchant_rules
                    SET pattern = ?, clean_merchant = ?, category_id = ?, flow_kind = ?,
                        entity_scope = ?, is_one_off = ?, priority = ?, source = ?, updated_at = ?
                    WHERE id = ? AND user_id = ?
                    """,
                    (
                        clean_pat,
                        clean_merchant.strip()[:120],
                        category_id,
                        fkind,
                        escope,
                        one_off_val,
                        int(priority),
                        source,
                        now,
                        rule_id,
                        user_id,
                    ),
                )
            else:
                rule_id = new_id("rul")
                conn.execute(
                    """
                    INSERT INTO merchant_rules (
                        id, user_id, pattern, match_type, account_scope, clean_merchant,
                        category_id, flow_kind, entity_scope, is_one_off, priority, source,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        rule_id,
                        user_id,
                        clean_pat,
                        mtype,
                        ascope,
                        clean_merchant.strip()[:120],
                        category_id,
                        fkind,
                        escope,
                        one_off_val,
                        int(priority),
                        source,
                        now,
                        now,
                    ),
                )
            row = conn.execute(
                """
                SELECT r.*, c.name AS category_name, c.slug AS category_slug, c.color AS category_color
                FROM merchant_rules r
                LEFT JOIN categories c ON c.id = r.category_id
                WHERE r.id = ?
                """,
                (rule_id,),
            ).fetchone()
            return self._hydrate_rule(dict(row))

    def update_rule(
        self,
        user_id: str,
        rule_id: str,
        *,
        pattern: str,
        match_type: str = "contains",
        account_scope: str = "any",
        clean_merchant: str = "",
        category_id: str | None = None,
        flow_kind: str = "",
        entity_scope: str = "",
        is_one_off: bool | None = None,
        priority: int = 100,
        source: str = "user",
    ) -> dict[str, Any] | None:
        now = utc_now()
        clean_pat = pattern.strip()
        mtype = match_type if match_type in {"contains", "exact", "regex"} else "contains"
        ascope = account_scope if account_scope in {"any", "personal", "llc"} else "any"
        fkind = flow_kind if flow_kind in {"", "expense", "tax", "transfer", "income", "refund"} else ""
        escope = entity_scope if entity_scope in {"", "personal", "llc"} else ""
        one_off_val = None if is_one_off is None else (1 if is_one_off else 0)
        with self._conn() as conn:
            existing = conn.execute(
                "SELECT id FROM merchant_rules WHERE id = ? AND user_id = ?",
                (rule_id, user_id),
            ).fetchone()
            if not existing:
                return None
            conflict = conn.execute(
                """
                SELECT id FROM merchant_rules
                WHERE user_id = ? AND id != ?
                  AND LOWER(pattern) = LOWER(?) AND match_type = ? AND account_scope = ?
                """,
                (user_id, rule_id, clean_pat, mtype, ascope),
            ).fetchone()
            if conflict:
                raise ValueError(
                    f"Another rule already exists for pattern '{clean_pat}' in scope '{ascope}'."
                )
            conn.execute(
                """
                UPDATE merchant_rules
                SET pattern = ?, match_type = ?, account_scope = ?, clean_merchant = ?,
                    category_id = ?, flow_kind = ?, entity_scope = ?, is_one_off = ?,
                    priority = ?, source = ?, updated_at = ?
                WHERE id = ? AND user_id = ?
                """,
                (
                    clean_pat,
                    mtype,
                    ascope,
                    clean_merchant.strip()[:120],
                    category_id,
                    fkind,
                    escope,
                    one_off_val,
                    int(priority),
                    source,
                    now,
                    rule_id,
                    user_id,
                ),
            )
            row = conn.execute(
                """
                SELECT r.*, c.name AS category_name, c.slug AS category_slug, c.color AS category_color
                FROM merchant_rules r
                LEFT JOIN categories c ON c.id = r.category_id
                WHERE r.id = ?
                """,
                (rule_id,),
            ).fetchone()
            return self._hydrate_rule(dict(row)) if row else None

    def delete_rule(self, user_id: str, rule_id: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute("DELETE FROM merchant_rules WHERE id = ? AND user_id = ?", (rule_id, user_id))
            return cur.rowcount > 0

    # ── Imports & Transactions ────────────────────────────────────────────────

    @staticmethod
    def _hydrate_tx(d: dict[str, Any]) -> dict[str, Any]:
        d["is_one_off"] = bool(d.get("is_one_off"))
        d["is_opaque"] = bool(d.get("is_opaque"))
        raw_tr = d.get("triage_reviewed")
        d["triage_dismissed"] = isinstance(raw_tr, int) and not isinstance(raw_tr, bool) and raw_tr >= 2
        d["triage_reviewed"] = bool(raw_tr)
        d["manual_lock"] = bool(d.get("manual_lock"))
        return d

    def create_import_and_insert_transactions(
        self,
        user_id: str,
        *,
        account_id: str,
        filename: str,
        detected_format: str,
        rows_total: int,
        rows_skipped: int,
        parsed_rows: list[dict[str, Any]],
    ) -> dict[str, Any]:
        now = utc_now()
        imp_id = new_id("imp")
        dates = sorted(str(r["tx_date"]) for r in parsed_rows if r.get("tx_date"))
        date_min = dates[0] if dates else ""
        date_max = dates[-1] if dates else ""
        inserted = 0
        duplicates = 0
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO imports (
                    id, user_id, account_id, filename, detected_format,
                    rows_total, rows_inserted, rows_duplicate, rows_skipped,
                    date_min, date_max, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, 0, 0, ?, ?, ?, ?)
                """,
                (imp_id, user_id, account_id, filename[:160], detected_format, rows_total, rows_skipped, date_min, date_max, now),
            )
            for row in parsed_rows:
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO transactions (
                        id, user_id, account_id, import_id, tx_fingerprint,
                        tx_date, posted_date, raw_description, merchant_name, merchant_key,
                        amount_usd, flow_kind, transfer_subtype, entity_scope,
                        category_id, source_category, source_type, check_number,
                        is_one_off, is_opaque, triage_reviewed, manual_lock,
                        categorized_by, memo, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?)
                    """,
                    (
                        new_id("tx"),
                        user_id,
                        account_id,
                        imp_id,
                        row["tx_fingerprint"],
                        row["tx_date"],
                        row.get("posted_date", row["tx_date"]),
                        row["raw_description"],
                        row.get("merchant_name", row["raw_description"]),
                        row.get("merchant_key", ""),
                        round(float(row["amount_usd"]), 2),
                        row.get("flow_kind", "expense"),
                        row.get("transfer_subtype", ""),
                        row.get("entity_scope", "personal"),
                        row.get("category_id"),
                        row.get("source_category", ""),
                        row.get("source_type", ""),
                        row.get("check_number", ""),
                        1 if row.get("is_one_off") else 0,
                        1 if row.get("is_opaque") else 0,
                        1 if row.get("triage_reviewed") else 0,
                        row.get("categorized_by", "uncategorized"),
                        row.get("memo", ""),
                        now,
                        now,
                    ),
                )
                if cur.rowcount > 0:
                    inserted += 1
                else:
                    duplicates += 1
            conn.execute(
                "UPDATE imports SET rows_inserted = ?, rows_duplicate = ? WHERE id = ?",
                (inserted, duplicates, imp_id),
            )
            imp_row = conn.execute(
                """
                SELECT i.*, a.name AS account_name, a.entity_scope AS account_scope
                FROM imports i
                JOIN accounts a ON a.id = i.account_id
                WHERE i.id = ?
                """,
                (imp_id,),
            ).fetchone()
            return dict(imp_row)

    def list_imports(self, user_id: str, limit: int = 40) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT i.*, a.name AS account_name, a.entity_scope AS account_scope
                FROM imports i
                JOIN accounts a ON a.id = i.account_id
                WHERE i.user_id = ?
                ORDER BY i.created_at DESC
                LIMIT ?
                """,
                (user_id, limit),
            ).fetchall()
            return [dict(r) for r in rows]

    def delete_import(self, user_id: str, import_id: str) -> dict[str, int]:
        with self._conn() as conn:
            tx_ids = [
                r["id"]
                for r in conn.execute(
                    "SELECT id FROM transactions WHERE user_id = ? AND import_id = ?",
                    (user_id, import_id),
                ).fetchall()
            ]
            tx_cur = conn.execute(
                "DELETE FROM transactions WHERE user_id = ? AND import_id = ?", (user_id, import_id)
            )
            imp_cur = conn.execute(
                "DELETE FROM imports WHERE user_id = ? AND id = ?", (user_id, import_id)
            )
            if tx_ids:
                self._prune_duplicate_reviews_in_tx(conn, user_id, tx_ids)
            return {"deleted_imports": imp_cur.rowcount, "deleted_transactions": tx_cur.rowcount}

    @staticmethod
    def _build_tx_filters(
        user_id: str,
        *,
        scope: str = "combined",
        account_id: str = "",
        category_id: str = "",
        flow_kind: str = "",
        date_from: str = "",
        date_to: str = "",
        search: str = "",
        merchant_key: str = "",
        only_uncategorized: bool = False,
        only_one_off: bool = False,
        min_amount: float | None = None,
        max_amount: float | None = None,
    ) -> tuple[str, list[Any]]:
        where = " WHERE t.user_id = ?"
        params: list[Any] = [user_id]
        if scope in {"personal", "llc"}:
            where += " AND t.entity_scope = ?"
            params.append(scope)
        if account_id:
            where += " AND t.account_id = ?"
            params.append(account_id)
        if category_id == "__uncategorized__":
            where += " AND t.category_id IS NULL AND t.flow_kind IN ('expense', 'refund')"
        elif category_id:
            where += " AND t.category_id = ?"
            params.append(category_id)
        if flow_kind:
            where += " AND t.flow_kind = ?"
            params.append(flow_kind)
        if date_from:
            where += " AND t.tx_date >= ?"
            params.append(date_from)
        if date_to:
            where += " AND t.tx_date <= ?"
            params.append(date_to)
        if only_uncategorized:
            where += " AND t.category_id IS NULL AND t.flow_kind IN ('expense', 'refund')"
        if merchant_key:
            where += " AND t.merchant_key = ?"
            params.append(merchant_key)
        if only_one_off:
            where += " AND t.is_one_off = 1"
        if min_amount is not None:
            where += " AND ABS(t.amount_usd) >= ?"
            params.append(float(min_amount))
        if max_amount is not None:
            where += " AND ABS(t.amount_usd) <= ?"
            params.append(float(max_amount))
        if search.strip():
            like = f"%{search.strip()}%"
            where += " AND (t.merchant_name LIKE ? OR t.raw_description LIKE ? OR t.memo LIKE ? OR COALESCE(c.name, '') LIKE ?)"
            params.extend([like, like, like, like])
        return where, params

    @staticmethod
    def _resolve_tx_order_by(sort_by: str, sort_dir: str) -> str:
        d = "ASC" if sort_dir == "asc" else "DESC"
        if sort_by == "amount":
            # In a spending ledger, expenses are negative: "desc" = largest outflows/spend first (most negative first);
            # "asc" = largest inflows / smallest outflows first.
            return "t.amount_usd ASC, t.tx_date DESC" if d == "DESC" else "t.amount_usd DESC, t.tx_date DESC"
        if sort_by == "merchant":
            return f"LOWER(COALESCE(NULLIF(t.merchant_name, ''), t.raw_description)) {d}, t.tx_date DESC"
        if sort_by == "account":
            return f"LOWER(a.name) {d}, t.tx_date DESC"
        if sort_by == "category":
            return f"CASE WHEN c.name IS NULL THEN 1 ELSE 0 END, LOWER(COALESCE(c.name, '')) {d}, t.tx_date DESC"
        if sort_by == "flow":
            return f"t.flow_kind {d}, t.entity_scope ASC, t.tx_date DESC"
        return f"t.tx_date {d}, t.created_at {d}"

    def summarize_transactions(
        self,
        user_id: str,
        *,
        scope: str = "combined",
        account_id: str = "",
        category_id: str = "",
        flow_kind: str = "",
        date_from: str = "",
        date_to: str = "",
        search: str = "",
        merchant_key: str = "",
        only_uncategorized: bool = False,
        only_one_off: bool = False,
        min_amount: float | None = None,
        max_amount: float | None = None,
    ) -> dict[str, Any]:
        where, params = self._build_tx_filters(
            user_id,
            scope=scope,
            account_id=account_id,
            category_id=category_id,
            flow_kind=flow_kind,
            date_from=date_from,
            date_to=date_to,
            search=search,
            merchant_key=merchant_key,
            only_uncategorized=only_uncategorized,
            only_one_off=only_one_off,
            min_amount=min_amount,
            max_amount=max_amount,
        )
        with self._conn() as conn:
            row = conn.execute(
                f"""
                SELECT COUNT(*) AS cnt,
                       COALESCE(SUM(CASE WHEN t.flow_kind IN ('expense', 'refund') THEN -t.amount_usd ELSE 0.0 END), 0.0) AS net_spend_usd,
                       COALESCE(SUM(CASE WHEN t.amount_usd < 0 THEN -t.amount_usd ELSE 0.0 END), 0.0) AS outflows_usd,
                       COALESCE(SUM(CASE WHEN t.amount_usd > 0 THEN t.amount_usd ELSE 0.0 END), 0.0) AS inflows_usd,
                       COALESCE(AVG(CASE WHEN t.flow_kind = 'expense' AND t.amount_usd < 0 THEN -t.amount_usd END), 0.0) AS avg_expense_usd,
                       COALESCE(SUM(CASE WHEN t.flow_kind = 'expense' AND t.amount_usd < 0 THEN 1 ELSE 0 END), 0) AS expense_count,
                       COALESCE(SUM(t.amount_usd), 0.0) AS net_cashflow_usd
                FROM transactions t
                JOIN accounts a ON a.id = t.account_id
                LEFT JOIN categories c ON c.id = t.category_id
                {where}
                """,
                params,
            ).fetchone()
            if not row:
                return {
                    "total_count": 0,
                    "net_spend_usd": 0.0,
                    "outflows_usd": 0.0,
                    "inflows_usd": 0.0,
                    "avg_expense_usd": 0.0,
                    "expense_count": 0,
                    "net_cashflow_usd": 0.0,
                }
            return {
                "total_count": int(row["cnt"] or 0),
                "net_spend_usd": round(float(row["net_spend_usd"] or 0.0), 2),
                "outflows_usd": round(float(row["outflows_usd"] or 0.0), 2),
                "inflows_usd": round(float(row["inflows_usd"] or 0.0), 2),
                "avg_expense_usd": round(float(row["avg_expense_usd"] or 0.0), 2),
                "expense_count": int(row["expense_count"] or 0),
                "net_cashflow_usd": round(float(row["net_cashflow_usd"] or 0.0), 2),
            }

    def count_transactions(
        self,
        user_id: str,
        *,
        scope: str = "combined",
        account_id: str = "",
        category_id: str = "",
        flow_kind: str = "",
        date_from: str = "",
        date_to: str = "",
        search: str = "",
        merchant_key: str = "",
        only_uncategorized: bool = False,
        only_one_off: bool = False,
        min_amount: float | None = None,
        max_amount: float | None = None,
    ) -> int:
        summary = self.summarize_transactions(
            user_id,
            scope=scope,
            account_id=account_id,
            category_id=category_id,
            flow_kind=flow_kind,
            date_from=date_from,
            date_to=date_to,
            search=search,
            merchant_key=merchant_key,
            only_uncategorized=only_uncategorized,
            only_one_off=only_one_off,
            min_amount=min_amount,
            max_amount=max_amount,
        )
        return int(summary["total_count"])

    def list_transactions(
        self,
        user_id: str,
        *,
        scope: str = "combined",
        account_id: str = "",
        category_id: str = "",
        flow_kind: str = "",
        date_from: str = "",
        date_to: str = "",
        search: str = "",
        merchant_key: str = "",
        only_uncategorized: bool = False,
        only_one_off: bool = False,
        min_amount: float | None = None,
        max_amount: float | None = None,
        sort_by: str = "date",
        sort_dir: str = "desc",
        limit: int = 5000,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        where, params = self._build_tx_filters(
            user_id,
            scope=scope,
            account_id=account_id,
            category_id=category_id,
            flow_kind=flow_kind,
            date_from=date_from,
            date_to=date_to,
            search=search,
            merchant_key=merchant_key,
            only_uncategorized=only_uncategorized,
            only_one_off=only_one_off,
            min_amount=min_amount,
            max_amount=max_amount,
        )
        order_by = self._resolve_tx_order_by(sort_by, sort_dir)
        with self._conn() as conn:
            sql = f"""
                SELECT t.*,
                       a.name AS account_name,
                       a.institution AS account_institution,
                       a.account_type AS account_type,
                       c.name AS category_name,
                       c.slug AS category_slug,
                       c.color AS category_color
                FROM transactions t
                JOIN accounts a ON a.id = t.account_id
                LEFT JOIN categories c ON c.id = t.category_id
                {where}
                ORDER BY {order_by}
                LIMIT ? OFFSET ?
            """
            params.extend([limit, offset])
            return [self._hydrate_tx(dict(r)) for r in conn.execute(sql, params).fetchall()]

    def create_manual_transaction(
        self,
        user_id: str,
        *,
        account_id: str,
        tx_date: str,
        merchant_name: str,
        merchant_key: str,
        amount_usd: float,
        flow_kind: str = "expense",
        entity_scope: str = "personal",
        category_id: str | None = None,
        is_one_off: bool = False,
        memo: str = "",
        raw_description: str = "",
    ) -> dict[str, Any]:
        now = utc_now()
        tx_id = new_id("tx")
        fkind = flow_kind if flow_kind in {"expense", "tax", "transfer", "income", "refund"} else "expense"
        escope = entity_scope if entity_scope in {"personal", "llc"} else "personal"
        cat_id = None if (fkind in {"transfer", "tax", "income"} or not category_id) else str(category_id)
        clean_name = merchant_name.strip()[:140]
        raw_desc = (raw_description or clean_name).strip()[:300]
        mkey = (merchant_key or clean_name).strip().upper()[:120]
        with self._conn() as conn:
            if cat_id:
                cat_row = conn.execute(
                    "SELECT entity_scope FROM categories WHERE id = ? AND user_id = ?",
                    (cat_id, user_id),
                ).fetchone()
                if not cat_row:
                    cat_id = None
                elif cat_row["entity_scope"] in {"personal", "llc"}:
                    escope = cat_row["entity_scope"]
            conn.execute(
                """
                INSERT INTO transactions (
                    id, user_id, account_id, import_id, tx_fingerprint, tx_date, posted_date,
                    raw_description, merchant_name, merchant_key, amount_usd, flow_kind,
                    transfer_subtype, entity_scope, category_id, source_category, source_type,
                    check_number, is_one_off, is_opaque, triage_reviewed, manual_lock,
                    categorized_by, memo, created_at, updated_at
                ) VALUES (?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?, '', 'MANUAL', '', ?, 0, 1, 1, 'manual', ?, ?, ?)
                """,
                (
                    tx_id,
                    user_id,
                    account_id,
                    f"manual:{tx_id}",
                    tx_date,
                    tx_date,
                    raw_desc,
                    clean_name,
                    mkey,
                    round(float(amount_usd), 2),
                    fkind,
                    escope,
                    cat_id,
                    1 if is_one_off else 0,
                    memo.strip()[:400],
                    now,
                    now,
                ),
            )
        created = self.get_transaction(user_id, tx_id)
        assert created is not None
        return created

    def get_transaction(self, user_id: str, tx_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                """
                SELECT t.*,
                       a.name AS account_name,
                       a.institution AS account_institution,
                       a.account_type AS account_type,
                       c.name AS category_name,
                       c.slug AS category_slug,
                       c.color AS category_color
                FROM transactions t
                JOIN accounts a ON a.id = t.account_id
                LEFT JOIN categories c ON c.id = t.category_id
                WHERE t.id = ? AND t.user_id = ?
                """,
                (tx_id, user_id),
            ).fetchone()
            return self._hydrate_tx(dict(row)) if row else None

    def update_transaction(
        self,
        user_id: str,
        tx_id: str,
        patch: dict[str, Any],
        *,
        mark_manual: bool = True,
    ) -> dict[str, Any] | None:
        filtered: dict[str, Any] = {}
        if "category_id" in patch:
            val = patch["category_id"]
            filtered["category_id"] = None if val in (None, "") else str(val)
            if mark_manual:
                filtered["categorized_by"] = "manual"
                filtered["triage_reviewed"] = 1
        if "merchant_name" in patch and patch["merchant_name"] is not None:
            filtered["merchant_name"] = str(patch["merchant_name"]).strip()[:140]
        if "flow_kind" in patch and patch["flow_kind"] in {"expense", "tax", "transfer", "income", "refund"}:
            filtered["flow_kind"] = patch["flow_kind"]
            if patch["flow_kind"] in {"transfer", "tax", "income"}:
                filtered["category_id"] = None
            if mark_manual:
                filtered["triage_reviewed"] = 1
        if "transfer_subtype" in patch and patch["transfer_subtype"] is not None:
            filtered["transfer_subtype"] = str(patch["transfer_subtype"]).strip()[:40]
        if "entity_scope" in patch and patch["entity_scope"] in {"personal", "llc"}:
            filtered["entity_scope"] = patch["entity_scope"]
        if "is_one_off" in patch and patch["is_one_off"] is not None:
            filtered["is_one_off"] = 1 if patch["is_one_off"] else 0
        if "triage_reviewed" in patch and patch["triage_reviewed"] is not None:
            filtered["triage_reviewed"] = 1 if patch["triage_reviewed"] else 0
        if "memo" in patch and patch["memo"] is not None:
            filtered["memo"] = str(patch["memo"]).strip()[:400]
            if filtered["memo"] and mark_manual:
                filtered["triage_reviewed"] = 1
        if not filtered:
            return self.get_transaction(user_id, tx_id)
        if mark_manual:
            filtered["manual_lock"] = 1
        filtered["updated_at"] = utc_now()
        with self._conn() as conn:
            # Keep transaction entity_scope and category scope consistent:
            # 1) Picking a category from the other scope (e.g. an LLC category on a personal CC charge)
            #    automatically syncs entity_scope unless entity_scope was explicitly overridden too.
            if filtered.get("category_id") and "entity_scope" not in filtered:
                cat_row = conn.execute(
                    "SELECT entity_scope FROM categories WHERE id = ? AND user_id = ?",
                    (filtered["category_id"], user_id),
                ).fetchone()
                if cat_row and cat_row["entity_scope"] in {"personal", "llc"}:
                    filtered["entity_scope"] = cat_row["entity_scope"]
            # 2) Toggling entity_scope alone clears an existing category if it belongs to the old scope.
            elif "entity_scope" in filtered and "category_id" not in filtered:
                cur_row = conn.execute(
                    """
                    SELECT t.category_id, c.entity_scope AS cat_scope
                    FROM transactions t
                    LEFT JOIN categories c ON c.id = t.category_id
                    WHERE t.id = ? AND t.user_id = ?
                    """,
                    (tx_id, user_id),
                ).fetchone()
                if cur_row and cur_row["category_id"] and cur_row["cat_scope"] and cur_row["cat_scope"] != filtered["entity_scope"]:
                    filtered["category_id"] = None

            cols = ", ".join(f"{k} = ?" for k in filtered)
            conn.execute(
                f"UPDATE transactions SET {cols} WHERE id = ? AND user_id = ?",
                [*filtered.values(), tx_id, user_id],
            )
        return self.get_transaction(user_id, tx_id)

    def bulk_update_transactions(
        self,
        user_id: str,
        tx_ids: list[str],
        patch: dict[str, Any],
        *,
        mark_manual: bool = True,
        categorized_by: str | None = None,
    ) -> int:
        if not tx_ids:
            return 0
        filtered: dict[str, Any] = {}
        if "category_id" in patch:
            val = patch["category_id"]
            filtered["category_id"] = None if val in (None, "") else str(val)
        if "merchant_name" in patch and patch["merchant_name"] is not None:
            filtered["merchant_name"] = str(patch["merchant_name"]).strip()[:140]
        if "flow_kind" in patch and patch["flow_kind"] in {"expense", "tax", "transfer", "income", "refund"}:
            filtered["flow_kind"] = patch["flow_kind"]
            if patch["flow_kind"] in {"transfer", "tax", "income"}:
                filtered["category_id"] = None
        if "transfer_subtype" in patch and patch["transfer_subtype"] is not None:
            filtered["transfer_subtype"] = str(patch["transfer_subtype"]).strip()[:40]
        if "entity_scope" in patch and patch["entity_scope"] in {"personal", "llc"}:
            filtered["entity_scope"] = patch["entity_scope"]
        if "is_one_off" in patch and patch["is_one_off"] is not None:
            filtered["is_one_off"] = 1 if patch["is_one_off"] else 0
        if "triage_reviewed" in patch and patch["triage_reviewed"] is not None:
            filtered["triage_reviewed"] = 1 if patch["triage_reviewed"] else 0
        if "memo" in patch and patch["memo"] is not None:
            filtered["memo"] = str(patch["memo"]).strip()[:400]
        if categorized_by:
            filtered["categorized_by"] = categorized_by
        elif mark_manual and ("category_id" in filtered or "flow_kind" in filtered):
            filtered["categorized_by"] = "manual"
        if mark_manual:
            filtered["manual_lock"] = 1
        if not filtered:
            return 0
        filtered["updated_at"] = utc_now()
        with self._conn() as conn:
            if filtered.get("category_id") and "entity_scope" not in filtered:
                cat_row = conn.execute(
                    "SELECT entity_scope FROM categories WHERE id = ? AND user_id = ?",
                    (filtered["category_id"], user_id),
                ).fetchone()
                if cat_row and cat_row["entity_scope"] in {"personal", "llc"}:
                    filtered["entity_scope"] = cat_row["entity_scope"]
            cols = ", ".join(f"{k} = ?" for k in filtered)
            placeholders = ",".join("?" for _ in tx_ids)
            cur = conn.execute(
                f"UPDATE transactions SET {cols} WHERE user_id = ? AND id IN ({placeholders})",
                [*filtered.values(), user_id, *tx_ids],
            )
            return cur.rowcount

    def delete_transaction(self, user_id: str, tx_id: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute("DELETE FROM transactions WHERE id = ? AND user_id = ?", (tx_id, user_id))
            if cur.rowcount > 0:
                self._prune_duplicate_reviews_in_tx(conn, user_id, [tx_id])
            return cur.rowcount > 0

    def dismiss_triage_items(
        self,
        user_id: str,
        tx_ids: list[str] | None = None,
        *,
        pair_key: str = "",
        kind: str = "",
    ) -> int:
        now = utc_now()
        clean_pair = (pair_key or "").strip()
        clean_kind = (kind or "").strip()
        clean_ids = [str(x).strip() for x in (tx_ids or []) if str(x).strip()]
        with self._conn() as conn:
            updated = 0
            if clean_ids:
                placeholders = ",".join("?" for _ in clean_ids)
                cur = conn.execute(
                    f"UPDATE transactions SET triage_reviewed = 2, updated_at = ? WHERE user_id = ? AND id IN ({placeholders})",
                    [now, user_id, *clean_ids],
                )
                updated = cur.rowcount
            elif not clean_pair:
                cur = conn.execute(
                    "UPDATE transactions SET triage_reviewed = 2, updated_at = ? WHERE user_id = ? AND is_opaque = 1 AND triage_reviewed = 0",
                    (now, user_id),
                )
                updated = cur.rowcount

            if clean_pair:
                tx_a_id = clean_ids[0] if len(clean_ids) >= 1 else ""
                tx_b_id = clean_ids[1] if len(clean_ids) >= 2 else ""
                parts = clean_pair.split(":")
                if len(parts) == 3:
                    if not clean_kind:
                        clean_kind = parts[0]
                    if not tx_a_id:
                        tx_a_id = parts[1]
                    if not tx_b_id:
                        tx_b_id = parts[2]
                if not clean_kind:
                    clean_kind = "double_charge"
                conn.execute(
                    """
                    INSERT INTO duplicate_reviews (
                        user_id, pair_key, kind, tx_a_id, tx_b_id, content_hash,
                        verdict, confidence, reason, model, reviewed_at
                    ) VALUES (?, ?, ?, ?, ?, '', 'dismissed', 'high', 'Dismissed by user', 'user', ?)
                    ON CONFLICT(user_id, pair_key) DO UPDATE SET
                        kind = excluded.kind,
                        tx_a_id = COALESCE(NULLIF(excluded.tx_a_id, ''), duplicate_reviews.tx_a_id),
                        tx_b_id = COALESCE(NULLIF(excluded.tx_b_id, ''), duplicate_reviews.tx_b_id),
                        verdict = 'dismissed',
                        confidence = 'high',
                        reason = 'Dismissed by user',
                        model = 'user',
                        reviewed_at = excluded.reviewed_at
                    """,
                    (user_id, clean_pair, clean_kind, tx_a_id, tx_b_id, now),
                )
                if updated == 0:
                    updated = 1
            return updated

    # ── Cached Duplicate Screening Reviews ────────────────────────────────────

    @staticmethod
    def _prune_duplicate_reviews_in_tx(
        conn: sqlite3.Connection,
        user_id: str,
        tx_ids: list[str],
    ) -> int:
        clean = [str(x).strip() for x in tx_ids if str(x).strip()]
        if not clean:
            return 0
        removed = 0
        # Chunk to stay comfortably below SQLite's bind parameter limit
        for idx in range(0, len(clean), 400):
            chunk = clean[idx : idx + 400]
            placeholders = ",".join("?" for _ in chunk)
            cur = conn.execute(
                f"DELETE FROM duplicate_reviews WHERE user_id = ? AND (tx_a_id IN ({placeholders}) OR tx_b_id IN ({placeholders}))",
                [user_id, *chunk, *chunk],
            )
            removed += cur.rowcount
        return removed

    def list_duplicate_reviews(self, user_id: str) -> dict[str, dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM duplicate_reviews WHERE user_id = ?",
                (user_id,),
            ).fetchall()
            return {str(r["pair_key"]): dict(r) for r in rows}

    def upsert_duplicate_reviews(self, user_id: str, reviews: list[dict[str, Any]]) -> int:
        if not reviews:
            return 0
        now = utc_now()
        saved = 0
        with self._conn() as conn:
            for item in reviews:
                pair_key = str(item.get("pair_key") or "").strip()
                if not pair_key:
                    continue
                verdict = str(item.get("verdict") or "not_duplicate").strip().lower()
                if verdict not in {"likely_duplicate", "not_duplicate", "dismissed"}:
                    verdict = "not_duplicate"
                confidence = str(item.get("confidence") or "low").strip().lower()
                if confidence not in {"high", "medium", "low"}:
                    confidence = "low"
                kind = str(item.get("kind") or "double_charge").strip() or "double_charge"
                tx_a_id = str(item.get("tx_a_id") or "").strip()
                tx_b_id = str(item.get("tx_b_id") or "").strip()
                content_hash = str(item.get("content_hash") or "").strip()[:64]
                reason = str(item.get("reason") or "").strip()[:240]
                model = str(item.get("model") or "").strip()[:80]
                cur = conn.execute(
                    """
                    INSERT INTO duplicate_reviews (
                        user_id, pair_key, kind, tx_a_id, tx_b_id, content_hash,
                        verdict, confidence, reason, model, reviewed_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(user_id, pair_key) DO UPDATE SET
                        kind = excluded.kind,
                        tx_a_id = excluded.tx_a_id,
                        tx_b_id = excluded.tx_b_id,
                        content_hash = excluded.content_hash,
                        verdict = excluded.verdict,
                        confidence = excluded.confidence,
                        reason = excluded.reason,
                        model = excluded.model,
                        reviewed_at = excluded.reviewed_at
                    WHERE duplicate_reviews.verdict != 'dismissed' OR excluded.verdict = 'dismissed'
                    """,
                    (user_id, pair_key, kind, tx_a_id, tx_b_id, content_hash, verdict, confidence, reason, model, now),
                )
                if cur.rowcount > 0:
                    saved += 1
        return saved

    def dismiss_duplicate_pair(
        self,
        user_id: str,
        pair_key: str,
        kind: str,
        tx_a_id: str,
        tx_b_id: str,
    ) -> None:
        now = utc_now()
        clean_pair = (pair_key or "").strip()
        if not clean_pair:
            return
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO duplicate_reviews (
                    user_id, pair_key, kind, tx_a_id, tx_b_id, content_hash,
                    verdict, confidence, reason, model, reviewed_at
                ) VALUES (?, ?, ?, ?, ?, '', 'dismissed', 'high', 'Dismissed by user', 'user', ?)
                ON CONFLICT(user_id, pair_key) DO UPDATE SET
                    kind = excluded.kind,
                    tx_a_id = excluded.tx_a_id,
                    tx_b_id = excluded.tx_b_id,
                    verdict = 'dismissed',
                    confidence = 'high',
                    reason = 'Dismissed by user',
                    model = 'user',
                    reviewed_at = excluded.reviewed_at
                """,
                (user_id, clean_pair, (kind or "double_charge").strip(), str(tx_a_id or ""), str(tx_b_id or ""), now),
            )

    def prune_duplicate_reviews_for_tx(self, user_id: str, tx_ids: list[str] | set[str]) -> int:
        with self._conn() as conn:
            return self._prune_duplicate_reviews_in_tx(conn, user_id, list(tx_ids))

    def clear_user_spending_data(self, user_id: str, *, only_sample: bool = False) -> dict[str, int]:
        with self._conn() as conn:
            if only_sample:
                sample_accs = [
                    r["id"]
                    for r in conn.execute(
                        "SELECT id FROM accounts WHERE user_id = ? AND notes = '[sample]'",
                        (user_id,),
                    ).fetchall()
                ]
                if not sample_accs:
                    return {"accounts": 0, "transactions": 0}
                placeholders = ",".join("?" for _ in sample_accs)
                sample_tx_ids = [
                    r["id"]
                    for r in conn.execute(
                        f"SELECT id FROM transactions WHERE user_id = ? AND account_id IN ({placeholders})",
                        [user_id, *sample_accs],
                    ).fetchall()
                ]
                tx_cur = conn.execute(
                    f"DELETE FROM transactions WHERE user_id = ? AND account_id IN ({placeholders})",
                    [user_id, *sample_accs],
                )
                acc_cur = conn.execute(
                    f"DELETE FROM accounts WHERE user_id = ? AND id IN ({placeholders})",
                    [user_id, *sample_accs],
                )
                conn.execute("DELETE FROM merchant_rules WHERE user_id = ? AND source = 'seed'", (user_id,))
                conn.execute("DELETE FROM ai_suggestions WHERE user_id = ?", (user_id,))
                if sample_tx_ids:
                    self._prune_duplicate_reviews_in_tx(conn, user_id, sample_tx_ids)
                conn.execute(
                    "UPDATE user_settings SET life_notes = '' WHERE user_id = ? AND life_notes LIKE '%Sample demo workspace:%'",
                    (user_id,),
                )
                return {"accounts": acc_cur.rowcount, "transactions": tx_cur.rowcount}
            tx_cur = conn.execute("DELETE FROM transactions WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM imports WHERE user_id = ?", (user_id,))
            acc_cur = conn.execute("DELETE FROM accounts WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM merchant_rules WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM ai_suggestions WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM duplicate_reviews WHERE user_id = ?", (user_id,))
            return {"accounts": acc_cur.rowcount, "transactions": tx_cur.rowcount}

    # ── Persistent AI Categorization Suggestions ──────────────────────────────

    @staticmethod
    def _hydrate_suggestion(d: dict[str, Any]) -> dict[str, Any]:
        d["save_rule"] = bool(d.get("save_rule"))
        return d

    def list_ai_suggestions(self, user_id: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM ai_suggestions WHERE user_id = ? ORDER BY total_usd DESC, tx_count DESC",
                (user_id,),
            ).fetchall()
            return [self._hydrate_suggestion(dict(r)) for r in rows]

    def upsert_ai_suggestions(self, user_id: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        now = utc_now()
        with self._conn() as conn:
            for item in items:
                mkey = str(item.get("merchant_key") or "").strip()
                if not mkey:
                    continue
                scope = "llc" if item.get("entity_scope") == "llc" else "personal"
                existing = conn.execute(
                    "SELECT id FROM ai_suggestions WHERE user_id = ? AND merchant_key = ? AND entity_scope = ?",
                    (user_id, mkey, scope),
                ).fetchone()
                if existing:
                    conn.execute(
                        """
                        UPDATE ai_suggestions
                        SET sample_description = ?, tx_count = ?, total_usd = ?, clean_name = ?,
                            flow_kind = ?, category_slug = ?, category_name = ?, rule_pattern = ?,
                            save_rule = ?, confidence = ?, reason = ?, updated_at = ?
                        WHERE id = ? AND user_id = ?
                        """,
                        (
                            str(item.get("sample_description") or "")[:200],
                            int(item.get("tx_count") or 0),
                            round(float(item.get("total_usd") or 0.0), 2),
                            str(item.get("clean_name") or "")[:120],
                            str(item.get("flow_kind") or "expense"),
                            str(item.get("category_slug") or ""),
                            str(item.get("category_name") or ""),
                            str(item.get("rule_pattern") or mkey)[:120],
                            1 if item.get("save_rule") else 0,
                            str(item.get("confidence") or "medium"),
                            str(item.get("reason") or "")[:240],
                            now,
                            existing["id"],
                            user_id,
                        ),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO ai_suggestions (
                            id, user_id, merchant_key, entity_scope, sample_description,
                            tx_count, total_usd, clean_name, flow_kind, category_slug,
                            category_name, rule_pattern, save_rule, confidence, reason,
                            created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            new_id("sug"),
                            user_id,
                            mkey,
                            scope,
                            str(item.get("sample_description") or "")[:200],
                            int(item.get("tx_count") or 0),
                            round(float(item.get("total_usd") or 0.0), 2),
                            str(item.get("clean_name") or "")[:120],
                            str(item.get("flow_kind") or "expense"),
                            str(item.get("category_slug") or ""),
                            str(item.get("category_name") or ""),
                            str(item.get("rule_pattern") or mkey)[:120],
                            1 if item.get("save_rule") else 0,
                            str(item.get("confidence") or "medium"),
                            str(item.get("reason") or "")[:240],
                            now,
                            now,
                        ),
                    )
        return self.list_ai_suggestions(user_id)

    def delete_ai_suggestion(self, user_id: str, suggestion_id: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute(
                "DELETE FROM ai_suggestions WHERE user_id = ? AND id = ?", (user_id, suggestion_id)
            )
            return cur.rowcount > 0

    def delete_ai_suggestions_by_keys(self, user_id: str, pairs: list[tuple[str, str]]) -> int:
        if not pairs:
            return 0
        removed = 0
        with self._conn() as conn:
            for mkey, scope in pairs:
                cur = conn.execute(
                    "DELETE FROM ai_suggestions WHERE user_id = ? AND merchant_key = ? AND entity_scope = ?",
                    (user_id, mkey, "llc" if scope == "llc" else "personal"),
                )
                removed += cur.rowcount
        return removed

    def clear_ai_suggestions(self, user_id: str) -> int:
        with self._conn() as conn:
            cur = conn.execute("DELETE FROM ai_suggestions WHERE user_id = ?", (user_id,))
            return cur.rowcount

    def prune_resolved_ai_suggestions(self, user_id: str) -> int:
        """Remove saved suggestions whose (merchant_key, entity_scope) no longer has any uncategorized rows."""
        with self._conn() as conn:
            cur = conn.execute(
                """
                DELETE FROM ai_suggestions
                WHERE user_id = ?
                  AND NOT EXISTS (
                      SELECT 1 FROM transactions t
                      WHERE t.user_id = ai_suggestions.user_id
                        AND t.merchant_key = ai_suggestions.merchant_key
                        AND t.entity_scope = ai_suggestions.entity_scope
                        AND t.flow_kind IN ('expense', 'refund')
                        AND t.category_id IS NULL
                  )
                """,
                (user_id,),
            )
            return cur.rowcount

    def renormalize_user_merchant_keys(self, user_id: str, normalize_fn: Any) -> int:
        """
        Recompute merchant_key (and unlocked merchant_name) from raw_description after parser
        improvements, and consolidate duplicate pending ai_suggestions that now share a key.
        """
        now = utc_now()
        updated = 0
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT id, raw_description, merchant_name, merchant_key, manual_lock FROM transactions WHERE user_id = ?",
                (user_id,),
            ).fetchall()
            for r in rows:
                new_name, new_key = normalize_fn(r["raw_description"])
                if new_key != r["merchant_key"] or (not r["manual_lock"] and new_name != r["merchant_name"]):
                    if r["manual_lock"]:
                        conn.execute(
                            "UPDATE transactions SET merchant_key = ?, updated_at = ? WHERE id = ?",
                            (new_key, now, r["id"]),
                        )
                    else:
                        conn.execute(
                            "UPDATE transactions SET merchant_key = ?, merchant_name = ?, updated_at = ? WHERE id = ?",
                            (new_key, new_name, now, r["id"]),
                        )
                    updated += 1

            # Consolidate any pending ai_suggestions whose keys merged (e.g. Zelle JPM99... IDs)
            sugs = conn.execute(
                "SELECT * FROM ai_suggestions WHERE user_id = ? ORDER BY updated_at DESC",
                (user_id,),
            ).fetchall()
            if sugs:
                # Live uncategorized stats by (merchant_key, entity_scope)
                stats: dict[tuple[str, str], tuple[int, float, str]] = {}
                uncat = conn.execute(
                    """
                    SELECT merchant_key, entity_scope, COUNT(*) AS c,
                           ROUND(SUM(ABS(amount_usd)), 2) AS tot,
                           MIN(raw_description) AS sample
                    FROM transactions
                    WHERE user_id = ? AND flow_kind IN ('expense', 'refund') AND category_id IS NULL
                    GROUP BY merchant_key, entity_scope
                    """,
                    (user_id,),
                ).fetchall()
                for u in uncat:
                    stats[(u["merchant_key"], u["entity_scope"])] = (int(u["c"]), float(u["tot"] or 0.0), str(u["sample"] or ""))

                seen_merged: set[tuple[str, str]] = set()
                for s in sugs:
                    _, norm_key = normalize_fn(s["sample_description"] or s["merchant_key"])
                    pair = (norm_key, s["entity_scope"])
                    if pair in seen_merged or pair not in stats:
                        conn.execute("DELETE FROM ai_suggestions WHERE id = ?", (s["id"],))
                        continue
                    seen_merged.add(pair)
                    cnt, tot, sample = stats[pair]
                    old_pat = str(s["rule_pattern"] or "").strip()
                    _, norm_pat_key = normalize_fn(old_pat) if old_pat else ("", "")
                    clean_pat = norm_key if (norm_key != s["merchant_key"] or norm_pat_key == norm_key and old_pat != norm_key) else old_pat
                    if norm_key != s["merchant_key"] or cnt != s["tx_count"] or round(tot, 2) != round(float(s["total_usd"]), 2) or clean_pat != old_pat:
                        # Avoid unique conflict with an older row before updating
                        conn.execute(
                            "DELETE FROM ai_suggestions WHERE user_id = ? AND merchant_key = ? AND entity_scope = ? AND id != ?",
                            (user_id, norm_key, s["entity_scope"], s["id"]),
                        )
                        conn.execute(
                            """
                            UPDATE ai_suggestions
                            SET merchant_key = ?, tx_count = ?, total_usd = ?, sample_description = ?, rule_pattern = ?, updated_at = ?
                            WHERE id = ?
                            """,
                            (norm_key, cnt, tot, sample[:200], clean_pat[:120], now, s["id"]),
                        )
        return updated

    def renormalize_all_users_merchant_keys(self, normalize_fn: Any) -> int:
        with self._conn() as conn:
            uids = [r["id"] for r in conn.execute("SELECT id FROM users").fetchall()]
        return sum(self.renormalize_user_merchant_keys(uid, normalize_fn) for uid in uids)

    # ── Chat Threads, Messages, Proposals & Usage ─────────────────────────────

    def list_chat_threads(self, user_id: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT t.*,
                       (SELECT COUNT(*) FROM chat_messages m WHERE m.thread_id = t.id) AS message_count
                FROM chat_threads t
                WHERE t.user_id = ?
                ORDER BY t.updated_at DESC
                """,
                (user_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_or_create_active_thread(self, user_id: str, thread_id: str = "") -> dict[str, Any]:
        with self._conn() as conn:
            if thread_id:
                row = conn.execute(
                    "SELECT * FROM chat_threads WHERE id = ? AND user_id = ?", (thread_id, user_id)
                ).fetchone()
                if row:
                    return dict(row)
            row = conn.execute(
                "SELECT * FROM chat_threads WHERE user_id = ? ORDER BY updated_at DESC LIMIT 1",
                (user_id,),
            ).fetchone()
            if row:
                return dict(row)
            now = utc_now()
            tid = new_id("thr")
            conn.execute(
                "INSERT INTO chat_threads (id, user_id, title, agy_conversation_id, created_at, updated_at) VALUES (?, ?, 'Finance Advisor', '', ?, ?)",
                (tid, user_id, now, now),
            )
            return dict(conn.execute("SELECT * FROM chat_threads WHERE id = ?", (tid,)).fetchone())

    def create_chat_thread(self, user_id: str, title: str = "Finance Advisor") -> dict[str, Any]:
        now = utc_now()
        tid = new_id("thr")
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO chat_threads (id, user_id, title, agy_conversation_id, created_at, updated_at) VALUES (?, ?, ?, '', ?, ?)",
                (tid, user_id, title.strip()[:120] or "Finance Advisor", now, now),
            )
            return dict(conn.execute("SELECT * FROM chat_threads WHERE id = ?", (tid,)).fetchone())

    def update_chat_thread(self, user_id: str, thread_id: str, *, title: str | None = None, agy_conversation_id: str | None = None) -> None:
        fields: dict[str, Any] = {"updated_at": utc_now()}
        if title is not None:
            fields["title"] = title.strip()[:120] or "Finance Advisor"
        if agy_conversation_id is not None:
            fields["agy_conversation_id"] = agy_conversation_id
        with self._conn() as conn:
            cols = ", ".join(f"{k} = ?" for k in fields)
            conn.execute(
                f"UPDATE chat_threads SET {cols} WHERE id = ? AND user_id = ?",
                [*fields.values(), thread_id, user_id],
            )

    def delete_chat_thread(self, user_id: str, thread_id: str) -> bool:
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
            conn.execute("UPDATE chat_threads SET updated_at = ? WHERE id = ?", (now, thread_id))
            row = conn.execute("SELECT * FROM chat_messages WHERE id = ?", (mid,)).fetchone()
            return self._hydrate_message(dict(row))

    @staticmethod
    def _hydrate_message(d: dict[str, Any]) -> dict[str, Any]:
        try:
            d["steps"] = json.loads(d.pop("steps_json") or "[]")
        except json.JSONDecodeError:
            d["steps"] = []
        try:
            d["context"] = json.loads(d.pop("context_json") or "{}")
        except json.JSONDecodeError:
            d["context"] = {}
        return d

    def list_chat_messages(self, user_id: str, thread_id: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM chat_messages WHERE user_id = ? AND thread_id = ? ORDER BY created_at ASC",
                (user_id, thread_id),
            ).fetchall()
            msgs = [self._hydrate_message(dict(r)) for r in rows]
            props = conn.execute(
                "SELECT * FROM chat_proposals WHERE user_id = ? AND thread_id = ? ORDER BY created_at ASC",
                (user_id, thread_id),
            ).fetchall()
            by_msg: dict[str, list[dict[str, Any]]] = {}
            for p in props:
                pd = dict(p)
                try:
                    pd["payload"] = json.loads(pd.pop("payload_json") or "{}")
                except json.JSONDecodeError:
                    pd["payload"] = {}
                by_msg.setdefault(pd["message_id"], []).append(pd)
            for m in msgs:
                m["proposals"] = by_msg.get(m["id"], [])
            return msgs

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
        now = utc_now()
        pid = new_id("prp")
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO chat_proposals (
                    id, thread_id, message_id, user_id, proposal_type, title, summary, payload_json, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
                """,
                (pid, thread_id, message_id, user_id, proposal_type, title[:140], summary[:400], json.dumps(payload), now),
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

    def update_proposal_status(self, user_id: str, proposal_id: str, status: str) -> dict[str, Any] | None:
        now = utc_now()
        applied_at = now if status == "applied" else ""
        with self._conn() as conn:
            conn.execute(
                "UPDATE chat_proposals SET status = ?, applied_at = ? WHERE id = ? AND user_id = ?",
                (status, applied_at, proposal_id, user_id),
            )
        return self.get_chat_proposal(user_id, proposal_id)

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
        now = utc_now()
        total = max(0, int(input_tokens)) + max(0, int(output_tokens))
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO usage_logs (
                    id, user_id, email, user_role, auth_mode, workflow, model,
                    input_tokens, output_tokens, cached_tokens, total_tokens, duration_seconds, created_at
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
                    int(input_tokens),
                    int(output_tokens),
                    int(cached_tokens),
                    total,
                    round(float(duration_seconds), 2),
                    now,
                ),
            )

    def monthly_token_usage(self, user_id: str) -> int:
        prefix = datetime.now(UTC).strftime("%Y-%m")
        with self._conn() as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(total_tokens), 0) AS s FROM usage_logs WHERE user_id = ? AND created_at LIKE ?",
                (user_id, f"{prefix}%"),
            ).fetchone()
            return int(row["s"] or 0)
