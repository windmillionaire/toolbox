from __future__ import annotations

import json
import re
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

DEFAULT_CAUSE_BUCKETS: tuple[dict[str, Any], ...] = (
    {
        "slug": "global_health",
        "name": "Global Health & Poverty",
        "target_pct": 50.0,
        "color": "#4a6318",
        "description": "High-leverage, evidence-backed global health, direct cash, and poverty interventions.",
        "sort_order": 1,
    },
    {
        "slug": "local_community",
        "name": "Local Community & Aid",
        "target_pct": 20.0,
        "color": "#11645c",
        "description": "Regional food banks, housing, clinics, and direct neighborhood support.",
        "sort_order": 2,
    },
    {
        "slug": "climate_env",
        "name": "Climate & Environment",
        "target_pct": 10.0,
        "color": "#1e663b",
        "description": "Clean energy policy, conservation, and decarbonization research.",
        "sort_order": 3,
    },
    {
        "slug": "knowledge_civic",
        "name": "Knowledge, Science & Civic",
        "target_pct": 10.0,
        "color": "#1e4e79",
        "description": "Open digital archives, independent journalism, science, and civic infrastructure.",
        "sort_order": 4,
    },
    {
        "slug": "animal_welfare",
        "name": "Animal Welfare",
        "target_pct": 5.0,
        "color": "#a84624",
        "description": "Evidence-based farm animal welfare and habitat protection.",
        "sort_order": 5,
    },
    {
        "slug": "discretionary",
        "name": "Experimental & Other",
        "target_pct": 5.0,
        "color": "#7d2e5c",
        "description": "Exploratory grants, matching opportunities, and emerging causes.",
        "sort_order": 6,
    },
)

VALID_ORG_STATUSES = frozenset({"active", "candidate", "paused", "sunset"})
VALID_VERDICTS = frozenset({"core", "keep", "watch", "trim", "sunset", "unreviewed"})
VALID_CHANNELS = frozenset({"daf", "direct", "employer_match"})
VALID_GRANT_STATUSES = frozenset({"paid", "approved", "pending", "cancelled"})
VALID_ASSET_KINDS = frozenset({"stock", "etf_fund", "cash", "other"})


def utc_now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def current_month_prefix() -> str:
    return datetime.now(UTC).strftime("%Y-%m")


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def normalize_ein(raw: str | int | None) -> str:
    digits = re.sub(r"\D+", "", str(raw or ""))
    if len(digits) == 9:
        return digits
    if 7 <= len(digits) <= 8:
        return digits.zfill(9)
    return ""


def format_ein(ein: str | None) -> str:
    d = normalize_ein(ein)
    if len(d) == 9:
        return f"{d[:2]}-{d[2:]}"
    return ""


def normalize_org_key(name: str) -> str:
    s = re.sub(r"\b(inc|incorporated|corp|corporation|llc|ltd|co|company|the)\b", " ", str(name or ""), flags=re.IGNORECASE)
    s = re.sub(r"[^A-Z0-9]+", " ", s.upper()).strip()
    return (s or "UNKNOWN")[:80]


def slugify_cause(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", str(name or "").strip().lower()).strip("_")
    return (s or "cause")[:40]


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
            conn.execute("PRAGMA foreign_keys = ON;")
            conn.execute("PRAGMA journal_mode = WAL;")
            conn.execute("PRAGMA busy_timeout = 10000;")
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
                    last_seen_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS user_settings (
                    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
                    daf_provider TEXT NOT NULL DEFAULT 'Schwab Charitable / DAFgiving360',
                    annual_giving_target_usd REAL NOT NULL DEFAULT 0,
                    target_pct_of_portfolio REAL NOT NULL DEFAULT 0,
                    review_cadence_months INTEGER NOT NULL DEFAULT 12,
                    marginal_fed_state_rate_pct REAL NOT NULL DEFAULT 37.0,
                    ltcg_rate_pct REAL NOT NULL DEFAULT 23.8,
                    thesis_notes TEXT NOT NULL DEFAULT '',
                    is_sample_data INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS cause_buckets (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    slug TEXT NOT NULL,
                    name TEXT NOT NULL,
                    target_pct REAL NOT NULL DEFAULT 0,
                    color TEXT NOT NULL DEFAULT '#4a6318',
                    description TEXT NOT NULL DEFAULT '',
                    sort_order INTEGER NOT NULL DEFAULT 100,
                    created_at TEXT NOT NULL,
                    UNIQUE(user_id, slug)
                );

                CREATE TABLE IF NOT EXISTS organizations (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    name TEXT NOT NULL,
                    canonical_key TEXT NOT NULL,
                    ein TEXT NOT NULL DEFAULT '',
                    cause_bucket_id TEXT REFERENCES cause_buckets(id) ON DELETE SET NULL,
                    status TEXT NOT NULL DEFAULT 'active',
                    verdict TEXT NOT NULL DEFAULT 'unreviewed',
                    city TEXT NOT NULL DEFAULT '',
                    state TEXT NOT NULL DEFAULT '',
                    ntee_code TEXT NOT NULL DEFAULT '',
                    website TEXT NOT NULL DEFAULT '',
                    summary_notes TEXT NOT NULL DEFAULT '',
                    last_reviewed_at TEXT NOT NULL DEFAULT '',
                    propublica_synced_at TEXT NOT NULL DEFAULT '',
                    propublica_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(user_id, canonical_key)
                );
                CREATE INDEX IF NOT EXISTS idx_orgs_user_ein ON organizations(user_id, ein);

                CREATE TABLE IF NOT EXISTS org_990_filings (
                    id TEXT PRIMARY KEY,
                    org_id TEXT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
                    tax_year INTEGER NOT NULL,
                    tax_prd TEXT NOT NULL DEFAULT '',
                    form_type TEXT NOT NULL DEFAULT '990',
                    total_revenue_usd REAL,
                    total_expenses_usd REAL,
                    program_expenses_usd REAL,
                    admin_expenses_usd REAL,
                    fundraising_expenses_usd REAL,
                    officer_comp_usd REAL,
                    total_assets_end_usd REAL,
                    total_liabilities_end_usd REAL,
                    net_assets_end_usd REAL,
                    months_reserves REAL,
                    pdf_url TEXT NOT NULL DEFAULT '',
                    raw_json TEXT NOT NULL DEFAULT '{}',
                    synced_at TEXT NOT NULL,
                    UNIQUE(org_id, tax_year, tax_prd)
                );
                CREATE INDEX IF NOT EXISTS idx_990_org_year ON org_990_filings(org_id, tax_year DESC);

                CREATE TABLE IF NOT EXISTS org_audits (
                    id TEXT PRIMARY KEY,
                    org_id TEXT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    reviewed_at TEXT NOT NULL,
                    verdict TEXT NOT NULL DEFAULT 'keep',
                    score_evidence INTEGER,
                    score_cost_effectiveness INTEGER,
                    score_room_for_funding INTEGER,
                    score_transparency INTEGER,
                    score_alignment INTEGER,
                    external_ratings_json TEXT NOT NULL DEFAULT '{}',
                    rationale_md TEXT NOT NULL DEFAULT '',
                    created_by TEXT NOT NULL DEFAULT 'user',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_audits_org ON org_audits(org_id, reviewed_at DESC);

                CREATE TABLE IF NOT EXISTS org_documents (
                    id TEXT PRIMARY KEY,
                    org_id TEXT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    filename TEXT NOT NULL,
                    stored_path TEXT NOT NULL,
                    mime_type TEXT NOT NULL DEFAULT 'application/pdf',
                    extracted_text TEXT NOT NULL DEFAULT '',
                    doc_kind TEXT NOT NULL DEFAULT 'impact_report',
                    uploaded_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS import_batches (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    filename TEXT NOT NULL,
                    detected_format TEXT NOT NULL,
                    rows_total INTEGER NOT NULL DEFAULT 0,
                    rows_inserted INTEGER NOT NULL DEFAULT 0,
                    rows_duplicate INTEGER NOT NULL DEFAULT 0,
                    rows_skipped INTEGER NOT NULL DEFAULT 0,
                    summary_json TEXT NOT NULL DEFAULT '{}',
                    imported_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS grants (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    org_id TEXT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
                    import_batch_id TEXT REFERENCES import_batches(id) ON DELETE SET NULL,
                    grant_date TEXT NOT NULL,
                    paid_date TEXT NOT NULL DEFAULT '',
                    amount_usd REAL NOT NULL,
                    channel TEXT NOT NULL DEFAULT 'daf',
                    status TEXT NOT NULL DEFAULT 'approved',
                    designation TEXT NOT NULL DEFAULT '',
                    is_recurring INTEGER NOT NULL DEFAULT 0,
                    external_ref TEXT NOT NULL DEFAULT '',
                    fingerprint TEXT NOT NULL DEFAULT '',
                    memo TEXT NOT NULL DEFAULT '',
                    raw_org_name TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_grants_user_date ON grants(user_id, grant_date DESC);
                CREATE UNIQUE INDEX IF NOT EXISTS idx_grants_user_fp
                    ON grants(user_id, fingerprint) WHERE fingerprint != '';

                CREATE TABLE IF NOT EXISTS contributions (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    import_batch_id TEXT REFERENCES import_batches(id) ON DELETE SET NULL,
                    contrib_date TEXT NOT NULL,
                    raw_date TEXT NOT NULL DEFAULT '',
                    date_estimated INTEGER NOT NULL DEFAULT 0,
                    asset_kind TEXT NOT NULL DEFAULT 'stock',
                    asset_source TEXT NOT NULL DEFAULT '',
                    symbol TEXT NOT NULL DEFAULT '',
                    asset_description TEXT NOT NULL DEFAULT '',
                    shares REAL,
                    fmv_usd REAL NOT NULL,
                    cost_basis_usd REAL,
                    status TEXT NOT NULL DEFAULT 'complete',
                    external_ref TEXT NOT NULL DEFAULT '',
                    fingerprint TEXT NOT NULL DEFAULT '',
                    memo TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_contrib_user_date ON contributions(user_id, contrib_date DESC);
                CREATE UNIQUE INDEX IF NOT EXISTS idx_contrib_user_fp
                    ON contributions(user_id, fingerprint) WHERE fingerprint != '';

                CREATE TABLE IF NOT EXISTS daf_checkpoints (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    as_of_date TEXT NOT NULL,
                    balance_usd REAL NOT NULL,
                    source TEXT NOT NULL DEFAULT 'manual',
                    holdings_json TEXT NOT NULL DEFAULT '[]',
                    notes TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_ckpt_user_date ON daf_checkpoints(user_id, as_of_date DESC);

                CREATE TABLE IF NOT EXISTS grant_slates (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    title TEXT NOT NULL,
                    target_budget_usd REAL NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'draft',
                    notes TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS grant_slate_items (
                    id TEXT PRIMARY KEY,
                    slate_id TEXT NOT NULL REFERENCES grant_slates(id) ON DELETE CASCADE,
                    org_id TEXT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
                    amount_usd REAL NOT NULL,
                    designation TEXT NOT NULL DEFAULT '',
                    rationale TEXT NOT NULL DEFAULT '',
                    submitted_grant_id TEXT NOT NULL DEFAULT '',
                    sort_order INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS advisor_threads (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    title TEXT NOT NULL,
                    conversation_id TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS advisor_messages (
                    id TEXT PRIMARY KEY,
                    thread_id TEXT NOT NULL REFERENCES advisor_threads(id) ON DELETE CASCADE,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    model TEXT NOT NULL DEFAULT '',
                    effort TEXT NOT NULL DEFAULT '',
                    tool_steps_json TEXT NOT NULL DEFAULT '[]',
                    proposals_json TEXT NOT NULL DEFAULT '[]',
                    input_tokens INTEGER NOT NULL DEFAULT 0,
                    output_tokens INTEGER NOT NULL DEFAULT 0,
                    cached_tokens INTEGER NOT NULL DEFAULT 0,
                    cost_usd REAL NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS usage_ledger (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    month_key TEXT NOT NULL,
                    model TEXT NOT NULL DEFAULT '',
                    auth_mode TEXT NOT NULL DEFAULT 'api_key',
                    input_tokens INTEGER NOT NULL DEFAULT 0,
                    output_tokens INTEGER NOT NULL DEFAULT 0,
                    cached_tokens INTEGER NOT NULL DEFAULT 0,
                    cost_usd REAL NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_usage_user_month ON usage_ledger(user_id, month_key);
                """
            )

    # ── Users & Defaults ─────────────────────────────────────────────────────

    def upsert_user(self, *, email: str, name: str, picture: str, role: str) -> dict[str, Any]:
        norm = email.strip().lower()
        now = utc_now_iso()
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM users WHERE email = ?", (norm,)).fetchone()
            if row:
                user_id = row["id"]
                conn.execute(
                    "UPDATE users SET name = ?, picture = ?, role = ?, last_seen_at = ? WHERE id = ?",
                    (name or row["name"], picture or row["picture"], role, now, user_id),
                )
            else:
                user_id = new_id("usr")
                conn.execute(
                    "INSERT INTO users (id, email, name, picture, role, created_at, last_seen_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (user_id, norm, name or norm.split("@")[0], picture or "", role, now, now),
                )
            self._ensure_user_defaults_conn(conn, user_id)
            user = dict(conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone())
        return user

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return dict(row) if row else None

    def get_user_by_email(self, email: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM users WHERE email = ?", (email.strip().lower(),)).fetchone()
            return dict(row) if row else None

    def _ensure_user_defaults_conn(self, conn: sqlite3.Connection, user_id: str) -> None:
        now = utc_now_iso()
        conn.execute(
            """
            INSERT OR IGNORE INTO user_settings (user_id, updated_at)
            VALUES (?, ?)
            """,
            (user_id, now),
        )
        cnt = conn.execute("SELECT COUNT(*) FROM cause_buckets WHERE user_id = ?", (user_id,)).fetchone()[0]
        if cnt == 0:
            for item in DEFAULT_CAUSE_BUCKETS:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO cause_buckets
                    (id, user_id, slug, name, target_pct, color, description, sort_order, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        new_id("cause"),
                        user_id,
                        item["slug"],
                        item["name"],
                        item["target_pct"],
                        item["color"],
                        item["description"],
                        item["sort_order"],
                        now,
                    ),
                )

    def get_user_settings(self, user_id: str) -> dict[str, Any]:
        with self._conn() as conn:
            self._ensure_user_defaults_conn(conn, user_id)
            row = conn.execute("SELECT * FROM user_settings WHERE user_id = ?", (user_id,)).fetchone()
            out = dict(row)
            out["is_sample_data"] = bool(out.get("is_sample_data"))
            return out

    def update_user_settings(self, user_id: str, updates: dict[str, Any]) -> dict[str, Any]:
        allowed = {
            "daf_provider",
            "annual_giving_target_usd",
            "target_pct_of_portfolio",
            "review_cadence_months",
            "marginal_fed_state_rate_pct",
            "ltcg_rate_pct",
            "thesis_notes",
            "is_sample_data",
        }
        clean = {k: v for k, v in updates.items() if k in allowed and v is not None}
        if not clean:
            return self.get_user_settings(user_id)
        if "is_sample_data" in clean:
            clean["is_sample_data"] = 1 if clean["is_sample_data"] else 0
        if "review_cadence_months" in clean:
            clean["review_cadence_months"] = max(1, min(60, int(clean["review_cadence_months"])))
        clean["updated_at"] = utc_now_iso()
        cols = ", ".join(f"{k} = ?" for k in clean)
        vals = list(clean.values()) + [user_id]
        with self._conn() as conn:
            self._ensure_user_defaults_conn(conn, user_id)
            conn.execute(f"UPDATE user_settings SET {cols} WHERE user_id = ?", vals)
        return self.get_user_settings(user_id)

    # ── Cause Buckets ────────────────────────────────────────────────────────

    def list_causes(self, user_id: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            self._ensure_user_defaults_conn(conn, user_id)
            rows = conn.execute(
                "SELECT * FROM cause_buckets WHERE user_id = ? ORDER BY sort_order ASC, name ASC",
                (user_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def create_cause(
        self,
        user_id: str,
        *,
        name: str,
        target_pct: float = 0.0,
        color: str = "#4a6318",
        description: str = "",
        slug: str = "",
    ) -> dict[str, Any]:
        clean_name = name.strip()[:80]
        if not clean_name:
            raise ValueError("Cause name is required.")
        base_slug = slugify_cause(slug or clean_name)
        now = utc_now_iso()
        with self._conn() as conn:
            existing_slugs = {
                r["slug"]
                for r in conn.execute("SELECT slug FROM cause_buckets WHERE user_id = ?", (user_id,)).fetchall()
            }
            final_slug = base_slug
            idx = 2
            while final_slug in existing_slugs:
                final_slug = f"{base_slug}_{idx}"
                idx += 1
            max_order = conn.execute(
                "SELECT COALESCE(MAX(sort_order), 0) FROM cause_buckets WHERE user_id = ?", (user_id,)
            ).fetchone()[0]
            cid = new_id("cause")
            conn.execute(
                """
                INSERT INTO cause_buckets (id, user_id, slug, name, target_pct, color, description, sort_order, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cid,
                    user_id,
                    final_slug,
                    clean_name,
                    max(0.0, min(100.0, float(target_pct))),
                    color.strip() or "#4a6318",
                    description.strip()[:400],
                    int(max_order) + 1,
                    now,
                ),
            )
            return dict(conn.execute("SELECT * FROM cause_buckets WHERE id = ?", (cid,)).fetchone())

    def update_cause(self, user_id: str, cause_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {"name", "target_pct", "color", "description", "sort_order"}
        clean = {k: v for k, v in updates.items() if k in allowed and v is not None}
        if "target_pct" in clean:
            clean["target_pct"] = max(0.0, min(100.0, float(clean["target_pct"])))
        if "name" in clean:
            clean["name"] = str(clean["name"]).strip()[:80]
        if "description" in clean:
            clean["description"] = str(clean["description"]).strip()[:400]
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM cause_buckets WHERE id = ? AND user_id = ?", (cause_id, user_id)
            ).fetchone()
            if not row:
                return None
            if clean:
                cols = ", ".join(f"{k} = ?" for k in clean)
                conn.execute(
                    f"UPDATE cause_buckets SET {cols} WHERE id = ? AND user_id = ?",
                    list(clean.values()) + [cause_id, user_id],
                )
            return dict(conn.execute("SELECT * FROM cause_buckets WHERE id = ?", (cause_id,)).fetchone())

    def delete_cause(self, user_id: str, cause_id: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute(
                "DELETE FROM cause_buckets WHERE id = ? AND user_id = ?", (cause_id, user_id)
            )
            return cur.rowcount > 0

    # ── Organizations, 990 Filings & Audits ──────────────────────────────────

    def _hydrate_org(self, conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
        org = dict(row)
        try:
            org["propublica_meta"] = json.loads(org.get("propublica_json") or "{}")
        except json.JSONDecodeError:
            org["propublica_meta"] = {}
        org["ein_formatted"] = format_ein(org.get("ein"))
        filings = [
            dict(f)
            for f in conn.execute(
                "SELECT * FROM org_990_filings WHERE org_id = ? ORDER BY tax_year DESC, tax_prd DESC LIMIT 6",
                (org["id"],),
            ).fetchall()
        ]
        for f in filings:
            f.pop("raw_json", None)
        org["filings_990"] = filings
        org["latest_990"] = filings[0] if filings else None

        audits = [
            dict(a)
            for a in conn.execute(
                "SELECT * FROM org_audits WHERE org_id = ? ORDER BY reviewed_at DESC, created_at DESC LIMIT 10",
                (org["id"],),
            ).fetchall()
        ]
        for a in audits:
            try:
                a["external_ratings"] = json.loads(a.get("external_ratings_json") or "{}")
            except json.JSONDecodeError:
                a["external_ratings"] = {}
        org["audits"] = audits
        org["latest_audit"] = audits[0] if audits else None

        docs = [
            {
                "id": d["id"],
                "filename": d["filename"],
                "mime_type": d["mime_type"],
                "doc_kind": d["doc_kind"],
                "uploaded_at": d["uploaded_at"],
                "text_length": len(d["extracted_text"] or ""),
            }
            for d in conn.execute(
                "SELECT id, filename, mime_type, doc_kind, uploaded_at, extracted_text FROM org_documents WHERE org_id = ? ORDER BY uploaded_at DESC",
                (org["id"],),
            ).fetchall()
        ]
        org["documents"] = docs
        return org

    def list_orgs(self, user_id: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT o.*, cb.name AS cause_name, cb.slug AS cause_slug, cb.color AS cause_color
                FROM organizations o
                LEFT JOIN cause_buckets cb ON cb.id = o.cause_bucket_id
                WHERE o.user_id = ?
                ORDER BY o.name COLLATE NOCASE ASC
                """,
                (user_id,),
            ).fetchall()
            return [self._hydrate_org(conn, r) for r in rows]

    def get_org(self, user_id: str, org_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                """
                SELECT o.*, cb.name AS cause_name, cb.slug AS cause_slug, cb.color AS cause_color
                FROM organizations o
                LEFT JOIN cause_buckets cb ON cb.id = o.cause_bucket_id
                WHERE o.id = ? AND o.user_id = ?
                """,
                (org_id, user_id),
            ).fetchone()
            return self._hydrate_org(conn, row) if row else None

    def find_or_create_org(
        self,
        user_id: str,
        *,
        name: str,
        ein: str = "",
        cause_bucket_id: str | None = None,
        status: str = "active",
        verdict: str = "unreviewed",
        city: str = "",
        state: str = "",
        website: str = "",
        summary_notes: str = "",
    ) -> tuple[dict[str, Any], bool]:
        clean_name = " ".join(str(name or "").split())[:160]
        if not clean_name:
            raise ValueError("Organization name is required.")
        norm_ein = normalize_ein(ein)
        ckey = normalize_org_key(clean_name)
        st = status if status in VALID_ORG_STATUSES else "active"
        vd = verdict if verdict in VALID_VERDICTS else "unreviewed"
        now = utc_now_iso()

        with self._conn() as conn:
            row = None
            if norm_ein:
                row = conn.execute(
                    "SELECT * FROM organizations WHERE user_id = ? AND ein = ?",
                    (user_id, norm_ein),
                ).fetchone()
            if row is None:
                row = conn.execute(
                    "SELECT * FROM organizations WHERE user_id = ? AND canonical_key = ?",
                    (user_id, ckey),
                ).fetchone()
            if row is not None:
                # Optionally backfill missing EIN or cause if provided
                updates: dict[str, Any] = {}
                if norm_ein and not row["ein"]:
                    updates["ein"] = norm_ein
                if cause_bucket_id and not row["cause_bucket_id"]:
                    updates["cause_bucket_id"] = cause_bucket_id
                if updates:
                    updates["updated_at"] = now
                    cols = ", ".join(f"{k} = ?" for k in updates)
                    conn.execute(
                        f"UPDATE organizations SET {cols} WHERE id = ?",
                        list(updates.values()) + [row["id"]],
                    )
                full = conn.execute(
                    """
                    SELECT o.*, cb.name AS cause_name, cb.slug AS cause_slug, cb.color AS cause_color
                    FROM organizations o
                    LEFT JOIN cause_buckets cb ON cb.id = o.cause_bucket_id
                    WHERE o.id = ?
                    """,
                    (row["id"],),
                ).fetchone()
                return self._hydrate_org(conn, full), False

            oid = new_id("org")
            conn.execute(
                """
                INSERT INTO organizations
                (id, user_id, name, canonical_key, ein, cause_bucket_id, status, verdict,
                 city, state, website, summary_notes, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    oid,
                    user_id,
                    clean_name,
                    ckey,
                    norm_ein,
                    cause_bucket_id,
                    st,
                    vd,
                    city.strip()[:80],
                    state.strip()[:16],
                    website.strip()[:240],
                    summary_notes.strip()[:2000],
                    now,
                    now,
                ),
            )
            full = conn.execute(
                """
                SELECT o.*, cb.name AS cause_name, cb.slug AS cause_slug, cb.color AS cause_color
                FROM organizations o
                LEFT JOIN cause_buckets cb ON cb.id = o.cause_bucket_id
                WHERE o.id = ?
                """,
                (oid,),
            ).fetchone()
            return self._hydrate_org(conn, full), True

    def update_org(self, user_id: str, org_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {
            "name",
            "ein",
            "cause_bucket_id",
            "status",
            "verdict",
            "city",
            "state",
            "ntee_code",
            "website",
            "summary_notes",
            "last_reviewed_at",
        }
        clean: dict[str, Any] = {}
        for k, v in updates.items():
            if k not in allowed:
                continue
            if k == "ein":
                clean[k] = normalize_ein(v)
            elif k == "status":
                if str(v) in VALID_ORG_STATUSES:
                    clean[k] = str(v)
            elif k == "verdict":
                if str(v) in VALID_VERDICTS:
                    clean[k] = str(v)
            elif k == "cause_bucket_id":
                clean[k] = v or None
            elif k == "name" and v is not None:
                nm = " ".join(str(v).split())[:160]
                if nm:
                    clean["name"] = nm
            elif v is not None:
                clean[k] = str(v).strip()

        with self._conn() as conn:
            existing = conn.execute(
                "SELECT * FROM organizations WHERE id = ? AND user_id = ?", (org_id, user_id)
            ).fetchone()
            if not existing:
                return None
            if clean:
                clean["updated_at"] = utc_now_iso()
                cols = ", ".join(f"{k} = ?" for k in clean)
                conn.execute(
                    f"UPDATE organizations SET {cols} WHERE id = ? AND user_id = ?",
                    list(clean.values()) + [org_id, user_id],
                )
        return self.get_org(user_id, org_id)

    def delete_org(self, user_id: str, org_id: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute("DELETE FROM organizations WHERE id = ? AND user_id = ?", (org_id, user_id))
            return cur.rowcount > 0

    def save_org_propublica(
        self,
        user_id: str,
        org_id: str,
        *,
        ein: str,
        org_meta: dict[str, Any],
        filings: list[dict[str, Any]],
    ) -> dict[str, Any] | None:
        now = utc_now_iso()
        norm_ein = normalize_ein(ein)
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM organizations WHERE id = ? AND user_id = ?", (org_id, user_id)
            ).fetchone()
            if not row:
                return None
            conn.execute(
                """
                UPDATE organizations
                SET ein = COALESCE(NULLIF(?, ''), ein),
                    city = COALESCE(NULLIF(?, ''), city),
                    state = COALESCE(NULLIF(?, ''), state),
                    ntee_code = COALESCE(NULLIF(?, ''), ntee_code),
                    propublica_synced_at = ?,
                    propublica_json = ?,
                    updated_at = ?
                WHERE id = ? AND user_id = ?
                """,
                (
                    norm_ein,
                    str(org_meta.get("city") or "").strip()[:80],
                    str(org_meta.get("state") or "").strip()[:16],
                    str(org_meta.get("ntee_code") or "").strip()[:20],
                    now,
                    json.dumps(org_meta),
                    now,
                    org_id,
                    user_id,
                ),
            )
            for f in filings:
                conn.execute(
                    """
                    INSERT INTO org_990_filings
                    (id, org_id, tax_year, tax_prd, form_type, total_revenue_usd, total_expenses_usd,
                     program_expenses_usd, admin_expenses_usd, fundraising_expenses_usd,
                     officer_comp_usd, total_assets_end_usd, total_liabilities_end_usd,
                     net_assets_end_usd, months_reserves, pdf_url, raw_json, synced_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(org_id, tax_year, tax_prd) DO UPDATE SET
                        form_type = excluded.form_type,
                        total_revenue_usd = excluded.total_revenue_usd,
                        total_expenses_usd = excluded.total_expenses_usd,
                        program_expenses_usd = excluded.program_expenses_usd,
                        admin_expenses_usd = excluded.admin_expenses_usd,
                        fundraising_expenses_usd = excluded.fundraising_expenses_usd,
                        officer_comp_usd = excluded.officer_comp_usd,
                        total_assets_end_usd = excluded.total_assets_end_usd,
                        total_liabilities_end_usd = excluded.total_liabilities_end_usd,
                        net_assets_end_usd = excluded.net_assets_end_usd,
                        months_reserves = excluded.months_reserves,
                        pdf_url = excluded.pdf_url,
                        raw_json = excluded.raw_json,
                        synced_at = excluded.synced_at
                    """,
                    (
                        new_id("f990"),
                        org_id,
                        int(f["tax_year"]),
                        str(f.get("tax_prd") or ""),
                        str(f.get("form_type") or "990"),
                        f.get("total_revenue_usd"),
                        f.get("total_expenses_usd"),
                        f.get("program_expenses_usd"),
                        f.get("admin_expenses_usd"),
                        f.get("fundraising_expenses_usd"),
                        f.get("officer_comp_usd"),
                        f.get("total_assets_end_usd"),
                        f.get("total_liabilities_end_usd"),
                        f.get("net_assets_end_usd"),
                        f.get("months_reserves"),
                        str(f.get("pdf_url") or ""),
                        json.dumps(f.get("raw") or {}),
                        now,
                    ),
                )
        return self.get_org(user_id, org_id)

    def add_org_audit(
        self,
        user_id: str,
        org_id: str,
        *,
        verdict: str,
        reviewed_at: str = "",
        score_evidence: int | None = None,
        score_cost_effectiveness: int | None = None,
        score_room_for_funding: int | None = None,
        score_transparency: int | None = None,
        score_alignment: int | None = None,
        external_ratings: dict[str, Any] | None = None,
        rationale_md: str = "",
        created_by: str = "user",
    ) -> dict[str, Any] | None:
        vd = verdict if verdict in VALID_VERDICTS else "keep"
        rev_date = (reviewed_at or date.today().isoformat())[:10]
        now = utc_now_iso()

        def _clamp(v: int | None) -> int | None:
            if v is None or v == "":
                return None
            return max(1, min(5, int(v)))

        with self._conn() as conn:
            exists = conn.execute(
                "SELECT id FROM organizations WHERE id = ? AND user_id = ?", (org_id, user_id)
            ).fetchone()
            if not exists:
                return None
            aid = new_id("aud")
            conn.execute(
                """
                INSERT INTO org_audits
                (id, org_id, user_id, reviewed_at, verdict,
                 score_evidence, score_cost_effectiveness, score_room_for_funding,
                 score_transparency, score_alignment, external_ratings_json,
                 rationale_md, created_by, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    aid,
                    org_id,
                    user_id,
                    rev_date,
                    vd,
                    _clamp(score_evidence),
                    _clamp(score_cost_effectiveness),
                    _clamp(score_room_for_funding),
                    _clamp(score_transparency),
                    _clamp(score_alignment),
                    json.dumps(external_ratings or {}),
                    rationale_md.strip()[:8000],
                    created_by if created_by in {"user", "advisor"} else "user",
                    now,
                ),
            )
            conn.execute(
                """
                UPDATE organizations
                SET verdict = ?, last_reviewed_at = ?, updated_at = ?
                WHERE id = ? AND user_id = ?
                """,
                (vd, rev_date, now, org_id, user_id),
            )
        return self.get_org(user_id, org_id)

    def add_org_document(
        self,
        user_id: str,
        org_id: str,
        *,
        filename: str,
        stored_path: str,
        mime_type: str,
        extracted_text: str,
        doc_kind: str = "impact_report",
    ) -> dict[str, Any]:
        did = new_id("doc")
        now = utc_now_iso()
        kind = doc_kind if doc_kind in {"impact_report", "form_990", "other"} else "impact_report"
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO org_documents
                (id, org_id, user_id, filename, stored_path, mime_type, extracted_text, doc_kind, uploaded_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (did, org_id, user_id, filename[:180], stored_path, mime_type[:80], extracted_text[:120000], kind, now),
            )
            row = conn.execute("SELECT * FROM org_documents WHERE id = ?", (did,)).fetchone()
            return dict(row)

    def list_org_documents_for_user(self, user_id: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT d.*, o.name AS org_name
                FROM org_documents d
                JOIN organizations o ON o.id = d.org_id
                WHERE d.user_id = ?
                ORDER BY d.uploaded_at DESC
                """,
                (user_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def delete_org_document(self, user_id: str, doc_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM org_documents WHERE id = ? AND user_id = ?", (doc_id, user_id)
            ).fetchone()
            if not row:
                return None
            conn.execute("DELETE FROM org_documents WHERE id = ? AND user_id = ?", (doc_id, user_id))
            return dict(row)

    # ── Grants ───────────────────────────────────────────────────────────────

    def list_grants(
        self,
        user_id: str,
        *,
        date_from: str = "",
        date_to: str = "",
        channel: str = "all",
        org_id: str = "",
        cause_id: str = "",
        search: str = "",
    ) -> list[dict[str, Any]]:
        clauses = ["g.user_id = ?"]
        params: list[Any] = [user_id]
        if date_from:
            clauses.append("g.grant_date >= ?")
            params.append(date_from)
        if date_to:
            clauses.append("g.grant_date <= ?")
            params.append(date_to)
        if channel and channel != "all" and channel in VALID_CHANNELS:
            clauses.append("g.channel = ?")
            params.append(channel)
        if org_id:
            clauses.append("g.org_id = ?")
            params.append(org_id)
        if cause_id == "unassigned":
            clauses.append("o.cause_bucket_id IS NULL")
        elif cause_id:
            clauses.append("o.cause_bucket_id = ?")
            params.append(cause_id)
        if search.strip():
            q = f"%{search.strip()}%"
            clauses.append("(o.name LIKE ? OR g.designation LIKE ? OR g.memo LIKE ? OR o.ein LIKE ?)")
            params.extend([q, q, q, q])

        where = " AND ".join(clauses)
        with self._conn() as conn:
            rows = conn.execute(
                f"""
                SELECT g.*, o.name AS org_name, o.ein AS org_ein, o.verdict AS org_verdict,
                       o.cause_bucket_id, cb.name AS cause_name, cb.slug AS cause_slug, cb.color AS cause_color
                FROM grants g
                JOIN organizations o ON o.id = g.org_id
                LEFT JOIN cause_buckets cb ON cb.id = o.cause_bucket_id
                WHERE {where}
                ORDER BY g.grant_date DESC, g.created_at DESC
                """,
                params,
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["is_recurring"] = bool(d.get("is_recurring"))
                d["org_ein_formatted"] = format_ein(d.get("org_ein"))
                out.append(d)
            return out

    def create_grant(
        self,
        user_id: str,
        *,
        org_id: str,
        grant_date: str,
        amount_usd: float,
        channel: str = "daf",
        status: str = "approved",
        paid_date: str = "",
        designation: str = "",
        is_recurring: bool = False,
        external_ref: str = "",
        fingerprint: str = "",
        memo: str = "",
        raw_org_name: str = "",
        import_batch_id: str | None = None,
    ) -> dict[str, Any]:
        gid = new_id("grt")
        now = utc_now_iso()
        ch = channel if channel in VALID_CHANNELS else "daf"
        st = status if status in VALID_GRANT_STATUSES else "approved"
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO grants
                (id, user_id, org_id, import_batch_id, grant_date, paid_date, amount_usd,
                 channel, status, designation, is_recurring, external_ref, fingerprint,
                 memo, raw_org_name, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    gid,
                    user_id,
                    org_id,
                    import_batch_id,
                    grant_date[:10],
                    (paid_date or "")[:10],
                    round(abs(float(amount_usd)), 2),
                    ch,
                    st,
                    designation.strip()[:300],
                    1 if is_recurring else 0,
                    external_ref.strip()[:80],
                    fingerprint.strip()[:64],
                    memo.strip()[:500],
                    raw_org_name.strip()[:200],
                    now,
                ),
            )
            row = conn.execute(
                """
                SELECT g.*, o.name AS org_name, o.ein AS org_ein, o.verdict AS org_verdict,
                       o.cause_bucket_id, cb.name AS cause_name, cb.slug AS cause_slug, cb.color AS cause_color
                FROM grants g
                JOIN organizations o ON o.id = g.org_id
                LEFT JOIN cause_buckets cb ON cb.id = o.cause_bucket_id
                WHERE g.id = ?
                """,
                (gid,),
            ).fetchone()
            out = dict(row)
            out["is_recurring"] = bool(out["is_recurring"])
            return out

    def update_grant(self, user_id: str, grant_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {"org_id", "grant_date", "paid_date", "amount_usd", "channel", "status", "designation", "is_recurring", "memo"}
        clean: dict[str, Any] = {}
        for k, v in updates.items():
            if k not in allowed or v is None:
                continue
            if k == "amount_usd":
                clean[k] = round(abs(float(v)), 2)
            elif k == "channel" and str(v) in VALID_CHANNELS:
                clean[k] = str(v)
            elif k == "status" and str(v) in VALID_GRANT_STATUSES:
                clean[k] = str(v)
            elif k == "is_recurring":
                clean[k] = 1 if v else 0
            elif k in {"grant_date", "paid_date"}:
                clean[k] = str(v)[:10]
            else:
                clean[k] = str(v).strip()
        with self._conn() as conn:
            exists = conn.execute("SELECT id FROM grants WHERE id = ? AND user_id = ?", (grant_id, user_id)).fetchone()
            if not exists:
                return None
            if clean:
                cols = ", ".join(f"{k} = ?" for k in clean)
                conn.execute(
                    f"UPDATE grants SET {cols} WHERE id = ? AND user_id = ?",
                    list(clean.values()) + [grant_id, user_id],
                )
            row = conn.execute(
                """
                SELECT g.*, o.name AS org_name, o.ein AS org_ein, o.verdict AS org_verdict,
                       o.cause_bucket_id, cb.name AS cause_name, cb.slug AS cause_slug, cb.color AS cause_color
                FROM grants g
                JOIN organizations o ON o.id = g.org_id
                LEFT JOIN cause_buckets cb ON cb.id = o.cause_bucket_id
                WHERE g.id = ?
                """,
                (grant_id,),
            ).fetchone()
            out = dict(row)
            out["is_recurring"] = bool(out["is_recurring"])
            return out

    def delete_grant(self, user_id: str, grant_id: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute("DELETE FROM grants WHERE id = ? AND user_id = ?", (grant_id, user_id))
            return cur.rowcount > 0

    def existing_grant_fingerprints(self, user_id: str) -> set[str]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT fingerprint FROM grants WHERE user_id = ? AND fingerprint != ''", (user_id,)
            ).fetchall()
            return {r["fingerprint"] for r in rows}

    # ── Contributions ────────────────────────────────────────────────────────

    def list_contributions(
        self,
        user_id: str,
        *,
        date_from: str = "",
        date_to: str = "",
    ) -> list[dict[str, Any]]:
        clauses = ["user_id = ?"]
        params: list[Any] = [user_id]
        if date_from:
            clauses.append("contrib_date >= ?")
            params.append(date_from)
        if date_to:
            clauses.append("contrib_date <= ?")
            params.append(date_to)
        where = " AND ".join(clauses)
        with self._conn() as conn:
            rows = conn.execute(
                f"SELECT * FROM contributions WHERE {where} ORDER BY contrib_date DESC, created_at DESC",
                params,
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["date_estimated"] = bool(d.get("date_estimated"))
                basis = d.get("cost_basis_usd")
                fmv = float(d.get("fmv_usd") or 0.0)
                d["avoided_gain_usd"] = round(max(0.0, fmv - float(basis)), 2) if basis is not None else None
                out.append(d)
            return out

    def create_contribution(
        self,
        user_id: str,
        *,
        contrib_date: str,
        fmv_usd: float,
        asset_kind: str = "stock",
        asset_source: str = "",
        symbol: str = "",
        asset_description: str = "",
        shares: float | None = None,
        cost_basis_usd: float | None = None,
        status: str = "complete",
        external_ref: str = "",
        fingerprint: str = "",
        memo: str = "",
        raw_date: str = "",
        date_estimated: bool = False,
        import_batch_id: str | None = None,
    ) -> dict[str, Any]:
        cid = new_id("cnt")
        now = utc_now_iso()
        ak = asset_kind if asset_kind in VALID_ASSET_KINDS else "stock"
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO contributions
                (id, user_id, import_batch_id, contrib_date, raw_date, date_estimated,
                 asset_kind, asset_source, symbol, asset_description, shares, fmv_usd,
                 cost_basis_usd, status, external_ref, fingerprint, memo, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cid,
                    user_id,
                    import_batch_id,
                    contrib_date[:10],
                    (raw_date or contrib_date)[:10],
                    1 if date_estimated else 0,
                    ak,
                    asset_source.strip()[:60],
                    symbol.strip().upper()[:20],
                    asset_description.strip()[:160],
                    round(float(shares), 6) if shares is not None else None,
                    round(abs(float(fmv_usd)), 2),
                    round(max(0.0, float(cost_basis_usd)), 2) if cost_basis_usd is not None else None,
                    status.strip().lower()[:40] or "complete",
                    external_ref.strip()[:80],
                    fingerprint.strip()[:64],
                    memo.strip()[:500],
                    now,
                ),
            )
            row = dict(conn.execute("SELECT * FROM contributions WHERE id = ?", (cid,)).fetchone())
            row["date_estimated"] = bool(row["date_estimated"])
            basis = row.get("cost_basis_usd")
            row["avoided_gain_usd"] = (
                round(max(0.0, float(row["fmv_usd"]) - float(basis)), 2) if basis is not None else None
            )
            return row

    def update_contribution(
        self, user_id: str, contrib_id: str, updates: dict[str, Any]
    ) -> dict[str, Any] | None:
        allowed = {
            "contrib_date",
            "date_estimated",
            "asset_kind",
            "symbol",
            "asset_description",
            "shares",
            "fmv_usd",
            "cost_basis_usd",
            "status",
            "memo",
        }
        clean: dict[str, Any] = {}
        for k, v in updates.items():
            if k not in allowed:
                continue
            if k == "cost_basis_usd":
                clean[k] = None if v in (None, "") else round(max(0.0, float(v)), 2)
            elif k == "shares":
                clean[k] = None if v in (None, "") else round(float(v), 6)
            elif k == "fmv_usd" and v is not None:
                clean[k] = round(abs(float(v)), 2)
            elif k == "contrib_date" and v:
                clean[k] = str(v)[:10]
                clean.setdefault("date_estimated", 0)
            elif k == "date_estimated" and v is not None:
                clean[k] = 1 if v else 0
            elif k == "symbol" and v is not None:
                clean[k] = str(v).strip().upper()[:20]
            elif k == "asset_kind" and str(v) in VALID_ASSET_KINDS:
                clean[k] = str(v)
            elif v is not None:
                clean[k] = str(v).strip()

        with self._conn() as conn:
            exists = conn.execute(
                "SELECT id FROM contributions WHERE id = ? AND user_id = ?", (contrib_id, user_id)
            ).fetchone()
            if not exists:
                return None
            if clean:
                cols = ", ".join(f"{k} = ?" for k in clean)
                conn.execute(
                    f"UPDATE contributions SET {cols} WHERE id = ? AND user_id = ?",
                    list(clean.values()) + [contrib_id, user_id],
                )
            row = dict(conn.execute("SELECT * FROM contributions WHERE id = ?", (contrib_id,)).fetchone())
            row["date_estimated"] = bool(row["date_estimated"])
            basis = row.get("cost_basis_usd")
            row["avoided_gain_usd"] = (
                round(max(0.0, float(row["fmv_usd"]) - float(basis)), 2) if basis is not None else None
            )
            return row

    def delete_contribution(self, user_id: str, contrib_id: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute(
                "DELETE FROM contributions WHERE id = ? AND user_id = ?", (contrib_id, user_id)
            )
            return cur.rowcount > 0

    def existing_contribution_fingerprints(self, user_id: str) -> set[str]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT fingerprint FROM contributions WHERE user_id = ? AND fingerprint != ''", (user_id,)
            ).fetchall()
            return {r["fingerprint"] for r in rows}

    def backfill_estimated_contribution_date(
        self,
        user_id: str,
        *,
        symbol: str,
        shares: float,
        real_date: str,
        fmv_hint: float | None = None,
    ) -> str | None:
        """If an estimated-date contribution matches (symbol, shares), backfill its real transfer date (closest FMV first)."""
        sym = symbol.strip().upper()
        if not sym or not shares or not real_date:
            return None
        with self._conn() as conn:
            if fmv_hint is not None and fmv_hint > 0:
                row = conn.execute(
                    """
                    SELECT id FROM contributions
                    WHERE user_id = ? AND date_estimated = 1 AND UPPER(symbol) = ?
                      AND shares IS NOT NULL AND ABS(shares - ?) < 0.001
                    ORDER BY ABS(fmv_usd - ?) ASC, created_at ASC LIMIT 1
                    """,
                    (user_id, sym, float(shares), float(fmv_hint)),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT id FROM contributions
                    WHERE user_id = ? AND date_estimated = 1 AND UPPER(symbol) = ?
                      AND shares IS NOT NULL AND ABS(shares - ?) < 0.001
                    ORDER BY created_at ASC LIMIT 1
                    """,
                    (user_id, sym, float(shares)),
                ).fetchone()
            if not row:
                return None
            conn.execute(
                "UPDATE contributions SET contrib_date = ?, date_estimated = 0 WHERE id = ?",
                (real_date[:10], row["id"]),
            )
            return row["id"]

    def has_dated_contribution(
        self, user_id: str, *, contrib_date: str, symbol: str, shares: float
    ) -> bool:
        """Return True if a non-estimated contribution already matches (date, symbol, shares)."""
        sym = symbol.strip().upper()
        if not contrib_date or not sym or not shares:
            return False
        with self._conn() as conn:
            row = conn.execute(
                """
                SELECT 1 FROM contributions
                WHERE user_id = ? AND date_estimated = 0 AND contrib_date = ?
                  AND UPPER(symbol) = ? AND shares IS NOT NULL AND ABS(shares - ?) < 0.001
                LIMIT 1
                """,
                (user_id, contrib_date[:10], sym, float(shares)),
            ).fetchone()
            return row is not None

    # ── DAF Checkpoints ──────────────────────────────────────────────────────

    def list_daf_checkpoints(self, user_id: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM daf_checkpoints WHERE user_id = ? ORDER BY as_of_date DESC, created_at DESC",
                (user_id,),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                try:
                    d["holdings"] = json.loads(d.get("holdings_json") or "[]")
                except json.JSONDecodeError:
                    d["holdings"] = []
                out.append(d)
            return out

    def upsert_daf_checkpoint(
        self,
        user_id: str,
        *,
        as_of_date: str,
        balance_usd: float,
        source: str = "manual",
        holdings: list[dict[str, Any]] | None = None,
        notes: str = "",
    ) -> dict[str, Any]:
        now = utc_now_iso()
        as_of = as_of_date[:10]
        src = source if source in {"manual", "csv"} else "manual"
        h_json = json.dumps(holdings or [])
        with self._conn() as conn:
            existing = conn.execute(
                "SELECT id FROM daf_checkpoints WHERE user_id = ? AND as_of_date = ? AND source = ?",
                (user_id, as_of, src),
            ).fetchone()
            if existing:
                cid = existing["id"]
                conn.execute(
                    "UPDATE daf_checkpoints SET balance_usd = ?, holdings_json = ?, notes = ? WHERE id = ?",
                    (round(max(0.0, float(balance_usd)), 2), h_json, notes.strip()[:500], cid),
                )
            else:
                cid = new_id("chk")
                conn.execute(
                    """
                    INSERT INTO daf_checkpoints (id, user_id, as_of_date, balance_usd, source, holdings_json, notes, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (cid, user_id, as_of, round(max(0.0, float(balance_usd)), 2), src, h_json, notes.strip()[:500], now),
                )
            row = dict(conn.execute("SELECT * FROM daf_checkpoints WHERE id = ?", (cid,)).fetchone())
            row["holdings"] = json.loads(row.get("holdings_json") or "[]")
            return row

    def delete_daf_checkpoint(self, user_id: str, checkpoint_id: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute(
                "DELETE FROM daf_checkpoints WHERE id = ? AND user_id = ?", (checkpoint_id, user_id)
            )
            return cur.rowcount > 0

    # ── Import Batches ───────────────────────────────────────────────────────

    def record_import_batch(
        self,
        user_id: str,
        *,
        filename: str,
        detected_format: str,
        rows_total: int,
        rows_inserted: int,
        rows_duplicate: int,
        rows_skipped: int,
        summary: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        bid = new_id("imp")
        now = utc_now_iso()
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO import_batches
                (id, user_id, filename, detected_format, rows_total, rows_inserted, rows_duplicate, rows_skipped, summary_json, imported_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    bid,
                    user_id,
                    filename[:180],
                    detected_format[:60],
                    int(rows_total),
                    int(rows_inserted),
                    int(rows_duplicate),
                    int(rows_skipped),
                    json.dumps(summary or {}),
                    now,
                ),
            )
            row = dict(conn.execute("SELECT * FROM import_batches WHERE id = ?", (bid,)).fetchone())
            row["summary"] = json.loads(row.get("summary_json") or "{}")
            return row

    def list_import_batches(self, user_id: str, limit: int = 20) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM import_batches WHERE user_id = ? ORDER BY imported_at DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                try:
                    d["summary"] = json.loads(d.get("summary_json") or "{}")
                except json.JSONDecodeError:
                    d["summary"] = {}
                out.append(d)
            return out

    # ── Grant Slates ─────────────────────────────────────────────────────────

    def list_slates(self, user_id: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            slates = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM grant_slates WHERE user_id = ? ORDER BY updated_at DESC",
                    (user_id,),
                ).fetchall()
            ]
            for s in slates:
                items = [
                    dict(i)
                    for i in conn.execute(
                        """
                        SELECT si.*, o.name AS org_name, o.ein AS org_ein, o.verdict AS org_verdict,
                               o.cause_bucket_id, cb.name AS cause_name, cb.color AS cause_color
                        FROM grant_slate_items si
                        JOIN organizations o ON o.id = si.org_id
                        LEFT JOIN cause_buckets cb ON cb.id = o.cause_bucket_id
                        WHERE si.slate_id = ?
                        ORDER BY si.sort_order ASC, si.amount_usd DESC
                        """,
                        (s["id"],),
                    ).fetchall()
                ]
                s["items"] = items
                s["total_planned_usd"] = round(sum(float(i["amount_usd"] or 0.0) for i in items), 2)
            return slates

    def create_or_replace_slate(
        self,
        user_id: str,
        *,
        title: str,
        target_budget_usd: float = 0.0,
        notes: str = "",
        items: list[dict[str, Any]] | None = None,
        slate_id: str | None = None,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with self._conn() as conn:
            if slate_id:
                row = conn.execute(
                    "SELECT id FROM grant_slates WHERE id = ? AND user_id = ?", (slate_id, user_id)
                ).fetchone()
                if not row:
                    raise ValueError("Grant slate not found.")
                sid = slate_id
                conn.execute(
                    "UPDATE grant_slates SET title = ?, target_budget_usd = ?, notes = ?, updated_at = ? WHERE id = ?",
                    (title.strip()[:140], max(0.0, float(target_budget_usd)), notes.strip()[:1000], now, sid),
                )
                if items is not None:
                    conn.execute("DELETE FROM grant_slate_items WHERE slate_id = ?", (sid,))
            else:
                sid = new_id("slt")
                conn.execute(
                    """
                    INSERT INTO grant_slates (id, user_id, title, target_budget_usd, status, notes, created_at, updated_at)
                    VALUES (?, ?, ?, ?, 'draft', ?, ?, ?)
                    """,
                    (sid, user_id, title.strip()[:140], max(0.0, float(target_budget_usd)), notes.strip()[:1000], now, now),
                )
            for idx, it in enumerate(items or []):
                oid = str(it.get("org_id") or "").strip()
                amt = float(it.get("amount_usd") or 0.0)
                if not oid or amt <= 0:
                    continue
                conn.execute(
                    """
                    INSERT INTO grant_slate_items (id, slate_id, org_id, amount_usd, designation, rationale, submitted_grant_id, sort_order)
                    VALUES (?, ?, ?, ?, ?, ?, '', ?)
                    """,
                    (
                        new_id("sli"),
                        sid,
                        oid,
                        round(amt, 2),
                        str(it.get("designation") or "").strip()[:240],
                        str(it.get("rationale") or "").strip()[:600],
                        idx,
                    ),
                )
        return next(s for s in self.list_slates(user_id) if s["id"] == sid)

    def delete_slate(self, user_id: str, slate_id: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute("DELETE FROM grant_slates WHERE id = ? AND user_id = ?", (slate_id, user_id))
            return cur.rowcount > 0

    def execute_slate(
        self,
        user_id: str,
        slate_id: str,
        *,
        grant_date: str = "",
        channel: str = "daf",
        item_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        gdate = (grant_date or date.today().isoformat())[:10]
        now = utc_now_iso()
        created_grants: list[dict[str, Any]] = []
        with self._conn() as conn:
            slate = conn.execute(
                "SELECT * FROM grant_slates WHERE id = ? AND user_id = ?", (slate_id, user_id)
            ).fetchone()
            if not slate:
                raise ValueError("Grant slate not found.")
            rows = conn.execute(
                "SELECT * FROM grant_slate_items WHERE slate_id = ? ORDER BY sort_order ASC",
                (slate_id,),
            ).fetchall()
            selected = set(item_ids) if item_ids else None
            for it in rows:
                if it["submitted_grant_id"]:
                    continue
                if selected is not None and it["id"] not in selected:
                    continue
                gid = new_id("grt")
                conn.execute(
                    """
                    INSERT INTO grants
                    (id, user_id, org_id, grant_date, amount_usd, channel, status, designation, memo, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, 'approved', ?, ?, ?)
                    """,
                    (
                        gid,
                        user_id,
                        it["org_id"],
                        gdate,
                        round(float(it["amount_usd"]), 2),
                        channel if channel in VALID_CHANNELS else "daf",
                        it["designation"] or "",
                        f"Executed from grant slate: {slate['title']}"[:500],
                        now,
                    ),
                )
                conn.execute(
                    "UPDATE grant_slate_items SET submitted_grant_id = ? WHERE id = ?",
                    (gid, it["id"]),
                )
                created_grants.append({"id": gid, "org_id": it["org_id"], "amount_usd": float(it["amount_usd"])})
            remaining = conn.execute(
                "SELECT COUNT(*) FROM grant_slate_items WHERE slate_id = ? AND submitted_grant_id = ''",
                (slate_id,),
            ).fetchone()[0]
            if remaining == 0:
                conn.execute(
                    "UPDATE grant_slates SET status = 'executed', updated_at = ? WHERE id = ?",
                    (now, slate_id),
                )
        return {"created_grants": created_grants, "slate_id": slate_id}

    # ── Advisor Threads, Messages & Usage ────────────────────────────────────

    def list_advisor_threads(self, user_id: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT t.*, (SELECT COUNT(*) FROM advisor_messages m WHERE m.thread_id = t.id) AS message_count
                FROM advisor_threads t
                WHERE t.user_id = ?
                ORDER BY t.updated_at DESC
                """,
                (user_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def create_advisor_thread(self, user_id: str, title: str = "New Giving Audit") -> dict[str, Any]:
        tid = new_id("thr")
        now = utc_now_iso()
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO advisor_threads (id, user_id, title, conversation_id, created_at, updated_at) VALUES (?, ?, ?, '', ?, ?)",
                (tid, user_id, title.strip()[:120] or "New Giving Audit", now, now),
            )
            row = dict(conn.execute("SELECT * FROM advisor_threads WHERE id = ?", (tid,)).fetchone())
            row["message_count"] = 0
            return row

    def get_advisor_thread(self, user_id: str, thread_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM advisor_threads WHERE id = ? AND user_id = ?", (thread_id, user_id)
            ).fetchone()
            if not row:
                return None
            thread = dict(row)
            msgs = []
            for m in conn.execute(
                "SELECT * FROM advisor_messages WHERE thread_id = ? ORDER BY created_at ASC",
                (thread_id,),
            ).fetchall():
                d = dict(m)
                try:
                    d["tool_steps"] = json.loads(d.get("tool_steps_json") or "[]")
                except json.JSONDecodeError:
                    d["tool_steps"] = []
                try:
                    d["proposals"] = json.loads(d.get("proposals_json") or "[]")
                except json.JSONDecodeError:
                    d["proposals"] = []
                msgs.append(d)
            thread["messages"] = msgs
            return thread

    def update_advisor_thread(
        self, user_id: str, thread_id: str, *, title: str | None = None, conversation_id: str | None = None
    ) -> None:
        now = utc_now_iso()
        with self._conn() as conn:
            if title is not None:
                conn.execute(
                    "UPDATE advisor_threads SET title = ?, updated_at = ? WHERE id = ? AND user_id = ?",
                    (title.strip()[:120], now, thread_id, user_id),
                )
            if conversation_id is not None:
                conn.execute(
                    "UPDATE advisor_threads SET conversation_id = ?, updated_at = ? WHERE id = ? AND user_id = ?",
                    (conversation_id.strip(), now, thread_id, user_id),
                )

    def delete_advisor_thread(self, user_id: str, thread_id: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute(
                "DELETE FROM advisor_threads WHERE id = ? AND user_id = ?", (thread_id, user_id)
            )
            return cur.rowcount > 0

    def add_advisor_message(
        self,
        thread_id: str,
        *,
        role: str,
        content: str,
        model: str = "",
        effort: str = "",
        tool_steps: list[dict[str, Any]] | None = None,
        proposals: list[dict[str, Any]] | None = None,
        input_tokens: int = 0,
        output_tokens: int = 0,
        cached_tokens: int = 0,
        cost_usd: float = 0.0,
    ) -> dict[str, Any]:
        mid = new_id("msg")
        now = utc_now_iso()
        stamped_props = []
        for idx, p in enumerate(proposals or []):
            stamped = dict(p)
            stamped.setdefault("id", f"{mid}_p{idx}")
            stamped.setdefault("status", "pending")
            stamped_props.append(stamped)
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO advisor_messages
                (id, thread_id, role, content, model, effort, tool_steps_json, proposals_json,
                 input_tokens, output_tokens, cached_tokens, cost_usd, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    mid,
                    thread_id,
                    role,
                    content,
                    model,
                    effort,
                    json.dumps(tool_steps or []),
                    json.dumps(stamped_props),
                    int(input_tokens),
                    int(output_tokens),
                    int(cached_tokens),
                    float(cost_usd),
                    now,
                ),
            )
            conn.execute("UPDATE advisor_threads SET updated_at = ? WHERE id = ?", (now, thread_id))
            row = dict(conn.execute("SELECT * FROM advisor_messages WHERE id = ?", (mid,)).fetchone())
            row["tool_steps"] = tool_steps or []
            row["proposals"] = stamped_props
            return row

    def find_proposal(self, user_id: str, proposal_id: str) -> tuple[dict[str, Any], dict[str, Any]] | None:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT m.* FROM advisor_messages m
                JOIN advisor_threads t ON t.id = m.thread_id
                WHERE t.user_id = ? AND m.proposals_json LIKE ?
                """,
                (user_id, f"%{proposal_id}%"),
            ).fetchall()
            for r in rows:
                try:
                    props = json.loads(r["proposals_json"] or "[]")
                except json.JSONDecodeError:
                    continue
                for p in props:
                    if p.get("id") == proposal_id:
                        return dict(r), p
        return None

    def set_proposal_status(self, user_id: str, proposal_id: str, status: str, result_note: str = "") -> bool:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT m.id, m.proposals_json FROM advisor_messages m
                JOIN advisor_threads t ON t.id = m.thread_id
                WHERE t.user_id = ? AND m.proposals_json LIKE ?
                """,
                (user_id, f"%{proposal_id}%"),
            ).fetchall()
            for r in rows:
                try:
                    props = json.loads(r["proposals_json"] or "[]")
                except json.JSONDecodeError:
                    continue
                changed = False
                for p in props:
                    if p.get("id") == proposal_id:
                        p["status"] = status
                        if result_note:
                            p["result_note"] = result_note
                        changed = True
                if changed:
                    conn.execute(
                        "UPDATE advisor_messages SET proposals_json = ? WHERE id = ?",
                        (json.dumps(props), r["id"]),
                    )
                    return True
        return False

    def record_usage(
        self,
        user_id: str,
        *,
        model: str,
        auth_mode: str,
        input_tokens: int,
        output_tokens: int,
        cached_tokens: int = 0,
        cost_usd: float = 0.0,
    ) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO usage_ledger
                (id, user_id, month_key, model, auth_mode, input_tokens, output_tokens, cached_tokens, cost_usd, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_id("usg"),
                    user_id,
                    current_month_prefix(),
                    model,
                    auth_mode,
                    int(input_tokens),
                    int(output_tokens),
                    int(cached_tokens),
                    float(cost_usd),
                    utc_now_iso(),
                ),
            )

    def get_monthly_usage(self, user_id: str | None = None, month_key: str | None = None) -> dict[str, Any]:
        mk = month_key or current_month_prefix()
        with self._conn() as conn:
            if user_id:
                row = conn.execute(
                    """
                    SELECT COALESCE(SUM(input_tokens + output_tokens), 0) AS total_tokens,
                           COALESCE(SUM(cost_usd), 0.0) AS total_cost_usd
                    FROM usage_ledger WHERE user_id = ? AND month_key = ?
                    """,
                    (user_id, mk),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT COALESCE(SUM(input_tokens + output_tokens), 0) AS total_tokens,
                           COALESCE(SUM(cost_usd), 0.0) AS total_cost_usd
                    FROM usage_ledger WHERE month_key = ?
                    """,
                    (mk,),
                ).fetchone()
            return {
                "month_key": mk,
                "total_tokens": int(row["total_tokens"] or 0),
                "total_cost_usd": round(float(row["total_cost_usd"] or 0.0), 4),
            }

    # ── Sample Data & Full Reset ─────────────────────────────────────────────

    def clear_all_user_data(self, user_id: str) -> None:
        with self._conn() as conn:
            for tbl in (
                "grant_slates",
                "grants",
                "contributions",
                "daf_checkpoints",
                "import_batches",
                "org_documents",
                "org_audits",
                "organizations",
            ):
                conn.execute(f"DELETE FROM {tbl} WHERE user_id = ?", (user_id,))
            conn.execute(
                "UPDATE user_settings SET is_sample_data = 0, thesis_notes = '', updated_at = ? WHERE user_id = ?",
                (utc_now_iso(), user_id),
            )

    def seed_sample_data(self, user_id: str) -> dict[str, Any]:
        """Seed 100% synthetic demo DAF & charitable giving history so the app is immediately explorable."""
        self.clear_all_user_data(user_id)
        causes = {c["slug"]: c["id"] for c in self.list_causes(user_id)}
        today = date.today()

        self.update_user_settings(
            user_id,
            {
                "daf_provider": "Schwab Charitable / DAFgiving360",
                "annual_giving_target_usd": 36000.0,
                "target_pct_of_portfolio": 1.5,
                "review_cadence_months": 12,
                "marginal_fed_state_rate_pct": 37.0,
                "ltcg_rate_pct": 23.8,
                "thesis_notes": (
                    "- Target 50% evidence-backed global health/poverty, 20% local direct aid, "
                    "10% climate policy, 10% open knowledge/civic, 10% experimental/animal welfare.\n"
                    "- Fund DAF monthly via low-basis appreciated shares (held >1 yr) to avoid LTCG.\n"
                    "- Re-audit every active recipient at least once every 12 months; challenge orgs "
                    "holding >36 months of unspent reserves or lacking outcome evidence."
                ),
                "is_sample_data": True,
            },
        )

        # Synthetic organizations (100% placeholder names & EINs)
        sample_orgs = [
            {
                "name": "Meridian Global Health Fund",
                "ein": "910000101",
                "cause": "global_health",
                "verdict": "core",
                "reviewed_days_ago": 75,
                "city": "Oakland",
                "state": "CA",
                "ntee": "Q33",
                "scores": (5, 5, 4, 5, 5),
                "rationale": "Strong randomized-trial evidence base, transparent cost-per-DALY reporting, and clear funding gap.",
                "filings": [
                    (today.year - 1, 84_000_000, 78_500_000, 71_000_000, 4_200_000, 3_300_000, 520_000, 51_000_000, 5_000_000, 46_000_000),
                    (today.year - 2, 72_000_000, 68_000_000, 61_500_000, 3_700_000, 2_800_000, 490_000, 44_000_000, 4_500_000, 39_500_000),
                ],
                "monthly_grant": 1250.0,
            },
            {
                "name": "Direct Horizon Cash Relief",
                "ein": "910000102",
                "cause": "global_health",
                "verdict": "keep",
                "reviewed_days_ago": 110,
                "city": "New York",
                "state": "NY",
                "ntee": "Q30",
                "scores": (5, 4, 5, 5, 4),
                "rationale": "Unconditional mobile cash transfers with benchmarked delivery efficiency and strong third-party evaluations.",
                "filings": [
                    (today.year - 1, 128_000_000, 121_000_000, 111_000_000, 5_800_000, 4_200_000, 610_000, 74_000_000, 8_000_000, 66_000_000),
                ],
                "monthly_grant": 500.0,
            },
            {
                "name": "Metro Community Food Pantry",
                "ein": "910000103",
                "cause": "local_community",
                "verdict": "keep",
                "reviewed_days_ago": 410,  # Overdue (>12 mo)!
                "city": "Austin",
                "state": "TX",
                "ntee": "K31",
                "scores": (4, 4, 4, 4, 5),
                "rationale": "High local meal volume per dollar; due for annual check-in on 2026 warehouse expansion.",
                "filings": [
                    (today.year - 1, 14_200_000, 13_600_000, 11_900_000, 900_000, 800_000, 240_000, 11_000_000, 1_400_000, 9_600_000),
                ],
                "monthly_grant": 400.0,
            },
            {
                "name": "Legacy Wildlife Preservation Society",
                "ein": "910000104",
                "cause": "climate_env",
                "verdict": "watch",
                "reviewed_days_ago": 520,  # Overdue & high reserves (>45 months)!
                "city": "Denver",
                "state": "CO",
                "ntee": "C30",
                "scores": (2, 2, 1, 3, 3),
                "rationale": "Legacy recurring grant not revisited recently; latest 990 shows >48 months of net reserves and rising fundraising share.",
                "filings": [
                    (today.year - 1, 41_000_000, 29_000_000, 19_800_000, 4_600_000, 4_600_000, 1_150_000, 132_000_000, 10_000_000, 122_000_000),
                    (today.year - 2, 39_500_000, 28_500_000, 20_100_000, 4_200_000, 4_200_000, 1_090_000, 118_000_000, 9_500_000, 108_500_000),
                ],
                "monthly_grant": 300.0,
            },
            {
                "name": "Open Digital Commons Library",
                "ein": "910000105",
                "cause": "knowledge_civic",
                "verdict": "keep",
                "reviewed_days_ago": 190,
                "city": "San Francisco",
                "state": "CA",
                "ntee": "B70",
                "scores": (4, 4, 4, 4, 5),
                "rationale": "Core public digital infrastructure with lean staffing and clear funding need.",
                "filings": [
                    (today.year - 1, 22_000_000, 21_400_000, 18_200_000, 2_100_000, 1_100_000, 380_000, 16_500_000, 2_500_000, 14_000_000),
                ],
                "monthly_grant": 150.0,
            },
            {
                "name": "Clean Grid Policy Lab",
                "ein": "910000106",
                "cause": "climate_env",
                "verdict": "unreviewed",
                "reviewed_days_ago": None,
                "city": "Boston",
                "state": "MA",
                "ntee": "C27",
                "scores": None,
                "rationale": "",
                "filings": [
                    (today.year - 1, 9_800_000, 9_100_000, 7_900_000, 750_000, 450_000, 260_000, 6_400_000, 600_000, 5_800_000),
                ],
                "monthly_grant": 0.0,
                "status": "candidate",
            },
        ]

        org_ids: dict[str, str] = {}
        for spec in sample_orgs:
            org, _ = self.find_or_create_org(
                user_id,
                name=spec["name"],
                ein=spec["ein"],
                cause_bucket_id=causes.get(spec["cause"]),
                status=spec.get("status", "active"),
                verdict=spec["verdict"],
                city=spec["city"],
                state=spec["state"],
                summary_notes=spec["rationale"],
            )
            org_ids[spec["name"]] = org["id"]
            filing_dicts = []
            for fy, rev, exp, prog, adm, fund, off, assets, liab, net in spec["filings"]:
                mo_res = round(net / (exp / 12.0), 1) if exp > 0 else None
                filing_dicts.append(
                    {
                        "tax_year": fy,
                        "tax_prd": f"{fy}12",
                        "form_type": "990",
                        "total_revenue_usd": rev,
                        "total_expenses_usd": exp,
                        "program_expenses_usd": prog,
                        "admin_expenses_usd": adm,
                        "fundraising_expenses_usd": fund,
                        "officer_comp_usd": off,
                        "total_assets_end_usd": assets,
                        "total_liabilities_end_usd": liab,
                        "net_assets_end_usd": net,
                        "months_reserves": mo_res,
                        "pdf_url": "",
                        "raw": {},
                    }
                )
            self.save_org_propublica(
                user_id,
                org["id"],
                ein=spec["ein"],
                org_meta={"name": spec["name"], "city": spec["city"], "state": spec["state"], "ntee_code": spec["ntee"]},
                filings=filing_dicts,
            )
            if spec["scores"] and spec["reviewed_days_ago"] is not None:
                rev_dt = (today - timedelta(days=int(spec["reviewed_days_ago"]))).isoformat()
                se, sc, sr, st, sa = spec["scores"]
                self.add_org_audit(
                    user_id,
                    org["id"],
                    verdict=spec["verdict"],
                    reviewed_at=rev_dt,
                    score_evidence=se,
                    score_cost_effectiveness=sc,
                    score_room_for_funding=sr,
                    score_transparency=st,
                    score_alignment=sa,
                    rationale_md=spec["rationale"],
                    created_by="user",
                )

        # 12 months of synthetic grants & appreciated stock DAF transfers (generic ticker ACME)
        for months_back in range(11, -1, -1):
            anchor = (today.replace(day=1) - timedelta(days=months_back * 30)).replace(day=1)
            # Monthly stock contribution
            shares = 14 + (months_back % 4)
            price = 235.0 + (11 - months_back) * 4.2
            fmv = round(shares * price, 2)
            basis = round(shares * 98.0, 2)
            self.create_contribution(
                user_id,
                contrib_date=(anchor + timedelta(days=14)).isoformat(),
                fmv_usd=fmv,
                asset_kind="stock",
                asset_source="Journal",
                symbol="ACME",
                asset_description="ACME TECHNOLOGIES CORP",
                shares=float(shares),
                cost_basis_usd=basis,
                status="complete",
                memo="Synthetic monthly appreciated-stock DAF transfer",
            )
            for spec in sample_orgs:
                amt = float(spec.get("monthly_grant") or 0.0)
                if amt <= 0:
                    continue
                self.create_grant(
                    user_id,
                    org_id=org_ids[spec["name"]],
                    grant_date=(anchor + timedelta(days=2)).isoformat(),
                    amount_usd=amt,
                    channel="daf",
                    status="approved",
                    is_recurring=True,
                    designation="Where needed most",
                    raw_org_name=spec["name"],
                )

        # Sample DAF positions checkpoint
        self.upsert_daf_checkpoint(
            user_id,
            as_of_date=today.isoformat(),
            balance_usd=24850.00,
            source="csv",
            holdings=[
                {
                    "symbol": "SCBP1",
                    "description": "TOTAL MARKET EQUITY INDEX POOL",
                    "market_value_usd": 23600.00,
                    "price_usd": 71.50,
                    "quantity": 330.07,
                    "asset_type": "Mutual Fund",
                },
                {
                    "symbol": "CASH",
                    "description": "Cash & Cash Investments",
                    "market_value_usd": 1250.00,
                    "price_usd": 1.00,
                    "quantity": 1250.00,
                    "asset_type": "Cash and Money Market",
                },
            ],
            notes="Sample Schwab DAF Positions snapshot",
        )

        # Sample draft grant slate
        self.create_or_replace_slate(
            user_id,
            title="Year-End Rebalance & Audit Slate",
            target_budget_usd=6000.0,
            notes="Deploy accumulated DAF balance toward underweight high-impact climate & local aid.",
            items=[
                {
                    "org_id": org_ids["Meridian Global Health Fund"],
                    "amount_usd": 3000.0,
                    "designation": "Top-priority malaria & vaccine gap",
                    "rationale": "Highest evidence & cost-effectiveness score (5/5).",
                },
                {
                    "org_id": org_ids["Clean Grid Policy Lab"],
                    "amount_usd": 2000.0,
                    "designation": "General operating support",
                    "rationale": "Candidate replacement for high-reserve Legacy Wildlife org.",
                },
                {
                    "org_id": org_ids["Metro Community Food Pantry"],
                    "amount_usd": 1000.0,
                    "designation": "Winter pantry replenishment",
                    "rationale": "Brings Local Community closer to 20% target.",
                },
            ],
        )
        return {"seeded": True, "org_count": len(sample_orgs)}

    def export_all_user_data(self, user_id: str) -> dict[str, Any]:
        return {
            "exported_at": utc_now_iso(),
            "settings": self.get_user_settings(user_id),
            "causes": self.list_causes(user_id),
            "organizations": self.list_orgs(user_id),
            "grants": self.list_grants(user_id),
            "contributions": self.list_contributions(user_id),
            "daf_checkpoints": self.list_daf_checkpoints(user_id),
            "grant_slates": self.list_slates(user_id),
            "import_batches": self.list_import_batches(user_id, limit=100),
        }
