from __future__ import annotations

import json
import re
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any


def utc_now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def new_id(prefix: str = "") -> str:
    raw = uuid.uuid4().hex[:14]
    return f"{prefix}_{raw}" if prefix else raw


def _json_loads(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        val = json.loads(raw)
        return val if isinstance(val, type(default)) else default
    except (ValueError, TypeError):
        return default


def _json_dumps(val: Any) -> str:
    return json.dumps(val, ensure_ascii=False, separators=(",", ":"))


SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    email TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    picture TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT 'member',
    created_at TEXT NOT NULL,
    last_login_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_profile (
    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    age INTEGER,
    sex TEXT NOT NULL DEFAULT '',
    height_in REAL,
    units TEXT NOT NULL DEFAULT 'us',
    timezone TEXT NOT NULL DEFAULT '',
    target_weight_lb REAL,
    target_bp_sys INTEGER DEFAULT 120,
    target_bp_dia INTEGER DEFAULT 80,
    target_sleep_hours REAL DEFAULT 7.5,
    goals_text TEXT NOT NULL DEFAULT '',
    health_notes TEXT NOT NULL DEFAULT '',
    doctor_questions_json TEXT NOT NULL DEFAULT '[]',
    sample_seeded INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS health_entries (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    entry_type TEXT NOT NULL,
    local_date TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    title TEXT NOT NULL,
    raw_input TEXT NOT NULL DEFAULT '',
    meal_slot TEXT NOT NULL DEFAULT '',
    tags_json TEXT NOT NULL DEFAULT '[]',
    metrics_json TEXT NOT NULL DEFAULT '{}',
    confidence TEXT NOT NULL DEFAULT 'high',
    needs_review INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT 'manual',
    parse_status TEXT NOT NULL DEFAULT 'ready',
    batch_id TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    is_sample INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_entries_user_date ON health_entries(user_id, local_date DESC, occurred_at DESC);
CREATE INDEX IF NOT EXISTS idx_entries_user_type ON health_entries(user_id, entry_type, local_date DESC);

CREATE TABLE IF NOT EXISTS vitals (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    vital_type TEXT NOT NULL,
    local_date TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    time_of_day TEXT NOT NULL DEFAULT '',
    weight_lb REAL,
    body_fat_pct REAL,
    systolic INTEGER,
    diastolic INTEGER,
    pulse INTEGER,
    sleep_hours REAL,
    sleep_quality INTEGER,
    bedtime TEXT NOT NULL DEFAULT '',
    wake_time TEXT NOT NULL DEFAULT '',
    awakenings INTEGER,
    hrv_ms REAL,
    resting_hr INTEGER,
    energy INTEGER,
    mood INTEGER,
    stress INTEGER,
    source TEXT NOT NULL DEFAULT 'manual',
    needs_review INTEGER NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT '',
    is_sample INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_vitals_user_date ON vitals(user_id, local_date DESC, recorded_at DESC);
CREATE INDEX IF NOT EXISTS idx_vitals_user_type ON vitals(user_id, vital_type, local_date DESC);

CREATE TABLE IF NOT EXISTS med_regimen (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'medication',
    dose TEXT NOT NULL DEFAULT '',
    schedule_slot TEXT NOT NULL DEFAULT 'morning',
    schedule_day TEXT NOT NULL DEFAULT '',
    active INTEGER NOT NULL DEFAULT 1,
    started_on TEXT NOT NULL DEFAULT '',
    ended_on TEXT NOT NULL DEFAULT '',
    change_note TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    is_sample INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_med_regimen_user ON med_regimen(user_id, active DESC, schedule_slot, name);

CREATE TABLE IF NOT EXISTS med_events (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    regimen_id TEXT REFERENCES med_regimen(id) ON DELETE SET NULL,
    med_name TEXT NOT NULL,
    dose TEXT NOT NULL DEFAULT '',
    schedule_slot TEXT NOT NULL DEFAULT 'prn',
    local_date TEXT NOT NULL,
    taken_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'taken',
    notes TEXT NOT NULL DEFAULT '',
    is_sample INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_med_events_user_date ON med_events(user_id, local_date DESC, taken_at DESC);

CREATE TABLE IF NOT EXISTS lab_results (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    test_date TEXT NOT NULL,
    panel_name TEXT NOT NULL DEFAULT 'General',
    biomarker TEXT NOT NULL,
    value_num REAL,
    value_text TEXT NOT NULL DEFAULT '',
    unit TEXT NOT NULL DEFAULT '',
    ref_low REAL,
    ref_high REAL,
    flag TEXT NOT NULL DEFAULT 'normal',
    attachment_name TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    is_sample INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_labs_user_date ON lab_results(user_id, test_date DESC, biomarker);

CREATE TABLE IF NOT EXISTS interventions (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    rule_text TEXT NOT NULL,
    hypothesis TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'testing',
    target_metric TEXT NOT NULL DEFAULT 'sleep_hours',
    target_direction TEXT NOT NULL DEFAULT 'higher',
    auto_detect_rule TEXT NOT NULL DEFAULT '',
    outcome_lag_days INTEGER NOT NULL DEFAULT 0,
    start_date TEXT NOT NULL,
    planned_end_date TEXT NOT NULL DEFAULT '',
    graduated_at TEXT NOT NULL DEFAULT '',
    archived_at TEXT NOT NULL DEFAULT '',
    baseline_days INTEGER NOT NULL DEFAULT 14,
    proven_effect_summary TEXT NOT NULL DEFAULT '',
    outcome_notes TEXT NOT NULL DEFAULT '',
    is_sample INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_interventions_user_status ON interventions(user_id, status, updated_at DESC);

CREATE TABLE IF NOT EXISTS protocols (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    when_to_use TEXT NOT NULL DEFAULT '',
    body_md TEXT NOT NULL DEFAULT '',
    tags_json TEXT NOT NULL DEFAULT '[]',
    source TEXT NOT NULL DEFAULT 'manual',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_protocols_user ON protocols(user_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS intervention_checkins (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    intervention_id TEXT NOT NULL REFERENCES interventions(id) ON DELETE CASCADE,
    local_date TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'done',
    source TEXT NOT NULL DEFAULT 'manual',
    notes TEXT NOT NULL DEFAULT '',
    is_sample INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    UNIQUE(intervention_id, local_date)
);
CREATE INDEX IF NOT EXISTS idx_int_checkins_user_date ON intervention_checkins(user_id, local_date DESC);

CREATE TABLE IF NOT EXISTS advisor_threads (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL DEFAULT 'Health Advisor',
    conversation_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_threads_user ON advisor_threads(user_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS advisor_messages (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL REFERENCES advisor_threads(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    steps_json TEXT NOT NULL DEFAULT '[]',
    model TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_thread ON advisor_messages(thread_id, created_at ASC);

CREATE TABLE IF NOT EXISTS advisor_proposals (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL REFERENCES advisor_threads(id) ON DELETE CASCADE,
    message_id TEXT NOT NULL DEFAULT '',
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    action TEXT NOT NULL,
    title TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    applied_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_proposals_user ON advisor_proposals(user_id, thread_id, created_at DESC);

CREATE TABLE IF NOT EXISTS weekly_reviews (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    week_end_date TEXT NOT NULL,
    content TEXT NOT NULL,
    model TEXT NOT NULL DEFAULT '',
    is_sample INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_reviews_user ON weekly_reviews(user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS usage_events (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    workflow TEXT NOT NULL,
    model TEXT NOT NULL DEFAULT '',
    auth_mode TEXT NOT NULL DEFAULT 'subscription',
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cached_tokens INTEGER NOT NULL DEFAULT 0,
    est_usd REAL NOT NULL DEFAULT 0.0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_usage_user_created ON usage_events(user_id, created_at DESC);
"""


def _row_to_entry(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["tags"] = _json_loads(d.pop("tags_json", "[]"), [])
    d["metrics"] = _json_loads(d.pop("metrics_json", "{}"), {})
    d["needs_review"] = bool(d.get("needs_review"))
    d["is_sample"] = bool(d.get("is_sample"))
    return d


def _row_to_vital(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["needs_review"] = bool(d.get("needs_review"))
    d["is_sample"] = bool(d.get("is_sample"))
    return d


_SAMPLE_TABLES = (
    "med_events",
    "intervention_checkins",
    "health_entries",
    "vitals",
    "med_regimen",
    "lab_results",
    "interventions",
    "weekly_reviews",
)

_SAMPLE_GOALS_TEXT = (
    "Drop ~8 lbs steadily without strict calorie counting, keep BP under 125/80, and average 7.5h sleep."
)
_SAMPLE_HEALTH_NOTES = (
    "Tend to wake up at 3 AM when having late caffeine or heavy/salty dinners. "
    "Evening walks reliably help me wind down."
)
_SAMPLE_DOCTOR_QUESTIONS = [
    "LDL-C was 128 mg/dL in October — worth rechecking ApoB in 6 months?",
    "Morning BP averages ~124/79 since adding daily walks; keep current Amlodipine 5 mg?",
]


def _row_to_profile(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["doctor_questions"] = _json_loads(d.pop("doctor_questions_json", "[]"), [])
    d["sample_seeded"] = bool(d.get("sample_seeded"))
    return d


def _row_to_proposal(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["payload"] = _json_loads(d.pop("payload_json", "{}"), {})
    return d


def _row_to_protocol(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["tags"] = _json_loads(d.pop("tags_json", "[]"), [])
    return d


VALID_INTERVENTION_STATUSES = frozenset({"playbook", "testing", "idea", "paused", "archived"})
_SLEEP_LAG_RULES = frozenset(
    {
        "no_alcohol",
        "no_caffeine_after_13",
        "no_caffeine_after_14",
        "dinner_before_1930",
        "walk_30m",
        "activity_30m",
    }
)
_BP_LAG_RULES = frozenset({"sodium_under_2300", "walk_30m", "activity_30m", "no_alcohol"})
_SLEEP_LAG_TEXT_RE = re.compile(
    r"\b(night|evening|bed|bedtime|pre[- ]?bed|alcohol|caffeine|coffee|dinner|wind[- ]?down|brain\s*dump)\b",
    re.IGNORECASE,
)


def infer_outcome_lag_days(
    *,
    target_metric: str,
    auto_detect_rule: str = "",
    title: str = "",
    rule_text: str = "",
    hypothesis: str = "",
) -> int:
    metric = str(target_metric or "").strip().lower()
    rule = str(auto_detect_rule or "").strip().lower()
    if metric in {"sleep_hours", "sleep_quality"}:
        if rule in _SLEEP_LAG_RULES:
            return 1
        combined = f"{title} {rule_text} {hypothesis}"
        if _SLEEP_LAG_TEXT_RE.search(combined):
            return 1
    if metric in {"bp_systolic", "bp_diastolic"} and rule in _BP_LAG_RULES:
        return 1
    return 0


def _clean_tags(raw_tags: Any) -> list[str]:
    if isinstance(raw_tags, str):
        items = raw_tags.split(",")
    elif isinstance(raw_tags, list):
        items = raw_tags
    else:
        return []
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        t = str(item or "").strip().lower().replace(" ", "_")[:36]
        if not t or t in seen:
            continue
        seen.add(t)
        out.append(t)
        if len(out) >= 12:
            break
    return out


class Database:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA foreign_keys = ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(SCHEMA_SQL)
            # Safe additive migrations for existing DBs
            med_cols = {r["name"] for r in conn.execute("PRAGMA table_info(med_regimen)").fetchall()}
            if "schedule_day" not in med_cols:
                conn.execute("ALTER TABLE med_regimen ADD COLUMN schedule_day TEXT NOT NULL DEFAULT ''")
            int_cols = {r["name"] for r in conn.execute("PRAGMA table_info(interventions)").fetchall()}
            if "outcome_lag_days" not in int_cols:
                conn.execute("ALTER TABLE interventions ADD COLUMN outcome_lag_days INTEGER NOT NULL DEFAULT 0")
            for tbl in _SAMPLE_TABLES:
                cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({tbl})").fetchall()}
                if "is_sample" not in cols:
                    conn.execute(f"ALTER TABLE {tbl} ADD COLUMN is_sample INTEGER NOT NULL DEFAULT 0")
                    if tbl in {"health_entries", "vitals"}:
                        conn.execute(f"UPDATE {tbl} SET is_sample = 1 WHERE source = 'sample'")

    # ── Users & Profile ───────────────────────────────────────────────────────

    def upsert_user(self, *, email: str, name: str, picture: str, role: str) -> dict[str, Any]:
        now = utc_now()
        norm_email = email.strip().lower()
        with self.connect() as conn:
            existing = conn.execute("SELECT * FROM users WHERE email = ?", (norm_email,)).fetchone()
            if existing:
                conn.execute(
                    "UPDATE users SET name = ?, picture = ?, role = ?, last_login_at = ? WHERE id = ?",
                    (name or existing["name"], picture or existing["picture"], role, now, existing["id"]),
                )
                uid = str(existing["id"])
            else:
                uid = new_id("usr")
                conn.execute(
                    "INSERT INTO users (id, email, name, picture, role, created_at, last_login_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (uid, norm_email, name or norm_email.split("@")[0], picture, role, now, now),
                )
            self._ensure_profile_conn(conn, uid, now)
            row = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
            return dict(row)

    def _ensure_profile_conn(self, conn: sqlite3.Connection, user_id: str, now: str) -> None:
        exists = conn.execute("SELECT 1 FROM user_profile WHERE user_id = ?", (user_id,)).fetchone()
        if not exists:
            conn.execute(
                "INSERT INTO user_profile (user_id, updated_at) VALUES (?, ?)",
                (user_id, now),
            )

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return dict(row) if row else None

    def get_profile(self, user_id: str) -> dict[str, Any]:
        now = utc_now()
        with self.connect() as conn:
            self._ensure_profile_conn(conn, user_id, now)
            row = conn.execute("SELECT * FROM user_profile WHERE user_id = ?", (user_id,)).fetchone()
            return _row_to_profile(row)

    def update_profile(self, user_id: str, updates: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        allowed = {
            "age",
            "sex",
            "height_in",
            "units",
            "timezone",
            "target_weight_lb",
            "target_bp_sys",
            "target_bp_dia",
            "target_sleep_hours",
            "goals_text",
            "health_notes",
            "doctor_questions",
            "sample_seeded",
        }
        cols: list[str] = []
        vals: list[Any] = []
        for k, v in updates.items():
            if k not in allowed:
                continue
            if k == "doctor_questions":
                cols.append("doctor_questions_json = ?")
                vals.append(_json_dumps(v if isinstance(v, list) else []))
            elif k == "sample_seeded":
                cols.append("sample_seeded = ?")
                vals.append(1 if v else 0)
            else:
                cols.append(f"{k} = ?")
                vals.append(v)
        with self.connect() as conn:
            self._ensure_profile_conn(conn, user_id, now)
            if cols:
                cols.append("updated_at = ?")
                vals.append(now)
                vals.append(user_id)
                conn.execute(f"UPDATE user_profile SET {', '.join(cols)} WHERE user_id = ?", vals)
            row = conn.execute("SELECT * FROM user_profile WHERE user_id = ?", (user_id,)).fetchone()
            return _row_to_profile(row)

    # ── Health Entries ────────────────────────────────────────────────────────

    def create_entry(self, user_id: str, data: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        eid = data.get("id") or new_id("ent")
        local_date = str(data.get("local_date") or date.today().isoformat())[:10]
        occurred_at = str(data.get("occurred_at") or f"{local_date}T12:00")
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO health_entries (
                    id, user_id, entry_type, local_date, occurred_at, title, raw_input,
                    meal_slot, tags_json, metrics_json, confidence, needs_review, source,
                    parse_status, batch_id, notes, is_sample, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    eid,
                    user_id,
                    str(data.get("entry_type") or "note"),
                    local_date,
                    occurred_at,
                    str(data.get("title") or "Entry").strip()[:200],
                    str(data.get("raw_input") or "")[:1000],
                    str(data.get("meal_slot") or ""),
                    _json_dumps(data.get("tags") or []),
                    _json_dumps(data.get("metrics") or {}),
                    str(data.get("confidence") or "high"),
                    1 if data.get("needs_review") else 0,
                    str(data.get("source") or "manual"),
                    str(data.get("parse_status") or "ready"),
                    str(data.get("batch_id") or ""),
                    str(data.get("notes") or "")[:2000],
                    1 if data.get("is_sample") else 0,
                    now,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM health_entries WHERE id = ? AND user_id = ?", (eid, user_id)
            ).fetchone()
            return _row_to_entry(row)

    def list_entries(
        self,
        user_id: str,
        *,
        start_date: str | None = None,
        end_date: str | None = None,
        entry_type: str | None = None,
        needs_review_only: bool = False,
        search: str = "",
        limit: int = 400,
    ) -> list[dict[str, Any]]:
        clauses = ["user_id = ?"]
        params: list[Any] = [user_id]
        if start_date:
            clauses.append("local_date >= ?")
            params.append(start_date)
        if end_date:
            clauses.append("local_date <= ?")
            params.append(end_date)
        if entry_type and entry_type != "all":
            clauses.append("entry_type = ?")
            params.append(entry_type)
        if needs_review_only:
            clauses.append("needs_review = 1")
        if search.strip():
            like = f"%{search.strip()}%"
            clauses.append("(title LIKE ? OR tags_json LIKE ? OR raw_input LIKE ? OR notes LIKE ?)")
            params.extend([like, like, like, like])
        params.append(max(1, min(limit, 2000)))
        sql = (
            f"SELECT * FROM health_entries WHERE {' AND '.join(clauses)} "
            "ORDER BY local_date DESC, occurred_at DESC, created_at DESC LIMIT ?"
        )
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [_row_to_entry(r) for r in rows]

    def get_entry(self, user_id: str, entry_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM health_entries WHERE id = ? AND user_id = ?", (entry_id, user_id)
            ).fetchone()
            return _row_to_entry(row) if row else None

    def update_entry(self, user_id: str, entry_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {
            "entry_type",
            "local_date",
            "occurred_at",
            "title",
            "meal_slot",
            "tags",
            "metrics",
            "confidence",
            "needs_review",
            "parse_status",
            "notes",
        }
        cols: list[str] = []
        vals: list[Any] = []
        for k, v in updates.items():
            if k not in allowed:
                continue
            if k == "tags":
                cols.append("tags_json = ?")
                vals.append(_json_dumps(v if isinstance(v, list) else []))
            elif k == "metrics":
                cols.append("metrics_json = ?")
                vals.append(_json_dumps(v if isinstance(v, dict) else {}))
            elif k == "needs_review":
                cols.append("needs_review = ?")
                vals.append(1 if v else 0)
            else:
                cols.append(f"{k} = ?")
                vals.append(v)
        if not cols:
            return self.get_entry(user_id, entry_id)
        cols.append("updated_at = ?")
        vals.append(utc_now())
        vals.extend([entry_id, user_id])
        with self.connect() as conn:
            cur = conn.execute(
                f"UPDATE health_entries SET {', '.join(cols)} WHERE id = ? AND user_id = ?", vals
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute(
                "SELECT * FROM health_entries WHERE id = ? AND user_id = ?", (entry_id, user_id)
            ).fetchone()
            return _row_to_entry(row) if row else None

    def delete_entry(self, user_id: str, entry_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM health_entries WHERE id = ? AND user_id = ?", (entry_id, user_id)
            )
            return cur.rowcount > 0

    # ── Vitals ────────────────────────────────────────────────────────────────

    def create_vital(self, user_id: str, data: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        vid = data.get("id") or new_id("vit")
        local_date = str(data.get("local_date") or date.today().isoformat())[:10]
        recorded_at = str(data.get("recorded_at") or f"{local_date}T08:00")
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO vitals (
                    id, user_id, vital_type, local_date, recorded_at, time_of_day,
                    weight_lb, body_fat_pct, systolic, diastolic, pulse,
                    sleep_hours, sleep_quality, bedtime, wake_time, awakenings, hrv_ms, resting_hr,
                    energy, mood, stress, source, needs_review, notes, is_sample, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    vid,
                    user_id,
                    str(data.get("vital_type") or "weight"),
                    local_date,
                    recorded_at,
                    str(data.get("time_of_day") or ""),
                    data.get("weight_lb"),
                    data.get("body_fat_pct"),
                    data.get("systolic"),
                    data.get("diastolic"),
                    data.get("pulse"),
                    data.get("sleep_hours"),
                    data.get("sleep_quality"),
                    str(data.get("bedtime") or ""),
                    str(data.get("wake_time") or ""),
                    data.get("awakenings"),
                    data.get("hrv_ms"),
                    data.get("resting_hr"),
                    data.get("energy"),
                    data.get("mood"),
                    data.get("stress"),
                    str(data.get("source") or "manual"),
                    1 if data.get("needs_review") else 0,
                    str(data.get("notes") or "")[:1000],
                    1 if data.get("is_sample") else 0,
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM vitals WHERE id = ? AND user_id = ?", (vid, user_id)).fetchone()
            return _row_to_vital(row)

    def list_vitals(
        self,
        user_id: str,
        *,
        start_date: str | None = None,
        end_date: str | None = None,
        vital_type: str | None = None,
        limit: int = 600,
    ) -> list[dict[str, Any]]:
        clauses = ["user_id = ?"]
        params: list[Any] = [user_id]
        if start_date:
            clauses.append("local_date >= ?")
            params.append(start_date)
        if end_date:
            clauses.append("local_date <= ?")
            params.append(end_date)
        if vital_type and vital_type != "all":
            clauses.append("vital_type = ?")
            params.append(vital_type)
        params.append(max(1, min(limit, 3000)))
        sql = (
            f"SELECT * FROM vitals WHERE {' AND '.join(clauses)} "
            "ORDER BY local_date DESC, recorded_at DESC, created_at DESC LIMIT ?"
        )
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [_row_to_vital(r) for r in rows]

    def upsert_daily_checkin(
        self,
        user_id: str,
        *,
        local_date: str,
        recorded_at: str,
        energy: int | None = None,
        mood: int | None = None,
        stress: int | None = None,
        notes: str = "",
    ) -> dict[str, Any]:
        """Create or update today's single subjective check-in row without overwriting unset ratings."""
        now = utc_now()
        ld = local_date[:10]
        with self.connect() as conn:
            existing = conn.execute(
                "SELECT * FROM vitals WHERE user_id = ? AND vital_type = 'checkin' AND local_date = ? "
                "ORDER BY created_at DESC LIMIT 1",
                (user_id, ld),
            ).fetchone()
            if existing:
                new_e = energy if energy is not None else existing["energy"]
                new_m = mood if mood is not None else existing["mood"]
                new_s = stress if stress is not None else existing["stress"]
                new_notes = notes if notes else existing["notes"]
                conn.execute(
                    "UPDATE vitals SET recorded_at = ?, energy = ?, mood = ?, stress = ?, notes = ?, updated_at = ? "
                    "WHERE id = ?",
                    (recorded_at, new_e, new_m, new_s, new_notes[:1000], now, existing["id"]),
                )
                row = conn.execute("SELECT * FROM vitals WHERE id = ?", (existing["id"],)).fetchone()
                return _row_to_vital(row)
        return self.create_vital(
            user_id,
            {
                "vital_type": "checkin",
                "local_date": ld,
                "recorded_at": recorded_at,
                "energy": energy,
                "mood": mood,
                "stress": stress,
                "notes": notes,
            },
        )

    def update_vital(self, user_id: str, vital_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {
            "local_date",
            "recorded_at",
            "time_of_day",
            "weight_lb",
            "body_fat_pct",
            "systolic",
            "diastolic",
            "pulse",
            "sleep_hours",
            "sleep_quality",
            "bedtime",
            "wake_time",
            "awakenings",
            "hrv_ms",
            "resting_hr",
            "energy",
            "mood",
            "stress",
            "needs_review",
            "notes",
        }
        cols: list[str] = []
        vals: list[Any] = []
        for k, v in updates.items():
            if k not in allowed:
                continue
            if k == "needs_review":
                cols.append("needs_review = ?")
                vals.append(1 if v else 0)
            else:
                cols.append(f"{k} = ?")
                vals.append(v)
        if not cols:
            return None
        cols.append("updated_at = ?")
        vals.append(utc_now())
        vals.extend([vital_id, user_id])
        with self.connect() as conn:
            cur = conn.execute(f"UPDATE vitals SET {', '.join(cols)} WHERE id = ? AND user_id = ?", vals)
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM vitals WHERE id = ? AND user_id = ?", (vital_id, user_id)).fetchone()
            return _row_to_vital(row) if row else None

    def delete_vital(self, user_id: str, vital_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM vitals WHERE id = ? AND user_id = ?", (vital_id, user_id))
            return cur.rowcount > 0

    # ── Medications & Supplements ─────────────────────────────────────────────

    def create_med(self, user_id: str, data: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        mid = data.get("id") or new_id("med")
        slot = str(data.get("schedule_slot") or "morning").strip().lower()
        sched_day = str(data.get("schedule_day") or "").strip().lower() if slot == "weekly" else ""
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO med_regimen (
                    id, user_id, name, kind, dose, schedule_slot, schedule_day, active,
                    started_on, ended_on, change_note, notes, is_sample, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    mid,
                    user_id,
                    str(data.get("name") or "").strip()[:120],
                    str(data.get("kind") or "medication"),
                    str(data.get("dose") or "").strip()[:80],
                    slot,
                    sched_day[:16],
                    1 if data.get("active", True) else 0,
                    str(data.get("started_on") or date.today().isoformat())[:10],
                    str(data.get("ended_on") or "")[:10],
                    str(data.get("change_note") or "")[:300],
                    str(data.get("notes") or "")[:1000],
                    1 if data.get("is_sample") else 0,
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM med_regimen WHERE id = ? AND user_id = ?", (mid, user_id)).fetchone()
            d = dict(row)
            d["active"] = bool(d["active"])
            return d

    def list_meds(self, user_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM med_regimen WHERE user_id = ? ORDER BY active DESC, schedule_slot ASC, name ASC",
                (user_id,),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["active"] = bool(d["active"])
                out.append(d)
            return out

    def update_med(self, user_id: str, med_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {"name", "kind", "dose", "schedule_slot", "schedule_day", "active", "started_on", "ended_on", "change_note", "notes"}
        cols: list[str] = []
        vals: list[Any] = []
        for k, v in updates.items():
            if k not in allowed:
                continue
            if k == "active":
                cols.append("active = ?")
                vals.append(1 if v else 0)
            else:
                cols.append(f"{k} = ?")
                vals.append(v)
        if not cols:
            return None
        cols.append("updated_at = ?")
        vals.append(utc_now())
        vals.extend([med_id, user_id])
        with self.connect() as conn:
            cur = conn.execute(f"UPDATE med_regimen SET {', '.join(cols)} WHERE id = ? AND user_id = ?", vals)
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM med_regimen WHERE id = ? AND user_id = ?", (med_id, user_id)).fetchone()
            d = dict(row)
            d["active"] = bool(d["active"])
            return d

    def delete_med(self, user_id: str, med_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM med_regimen WHERE id = ? AND user_id = ?", (med_id, user_id))
            return cur.rowcount > 0

    def log_med_event(self, user_id: str, data: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        ev_id = data.get("id") or new_id("mev")
        local_date = str(data.get("local_date") or date.today().isoformat())[:10]
        taken_at = str(data.get("taken_at") or f"{local_date}T08:00")
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO med_events (
                    id, user_id, regimen_id, med_name, dose, schedule_slot,
                    local_date, taken_at, status, notes, is_sample, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ev_id,
                    user_id,
                    data.get("regimen_id"),
                    str(data.get("med_name") or "").strip()[:120],
                    str(data.get("dose") or "").strip()[:80],
                    str(data.get("schedule_slot") or "prn"),
                    local_date,
                    taken_at,
                    str(data.get("status") or "taken"),
                    str(data.get("notes") or "")[:500],
                    1 if data.get("is_sample") else 0,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM med_events WHERE id = ? AND user_id = ?", (ev_id, user_id)).fetchone()
            return dict(row)

    def log_med_stack(
        self,
        user_id: str,
        *,
        schedule_slot: str,
        local_date: str,
        taken_at: str,
        schedule_day: str = "",
    ) -> list[dict[str, Any]]:
        now = utc_now()
        created: list[dict[str, Any]] = []
        with self.connect() as conn:
            if schedule_slot == "weekly" and schedule_day:
                meds = conn.execute(
                    "SELECT * FROM med_regimen WHERE user_id = ? AND active = 1 "
                    "AND schedule_slot = 'weekly' AND lower(schedule_day) = ?",
                    (user_id, schedule_day.strip().lower()),
                ).fetchall()
            else:
                meds = conn.execute(
                    "SELECT * FROM med_regimen WHERE user_id = ? AND active = 1 AND schedule_slot = ?",
                    (user_id, schedule_slot),
                ).fetchall()
            for m in meds:
                exists = conn.execute(
                    "SELECT * FROM med_events WHERE user_id = ? AND regimen_id = ? AND local_date = ?",
                    (user_id, m["id"], local_date),
                ).fetchone()
                if exists:
                    created.append(dict(exists))
                    continue
                ev_id = new_id("mev")
                conn.execute(
                    """
                    INSERT INTO med_events (
                        id, user_id, regimen_id, med_name, dose, schedule_slot,
                        local_date, taken_at, status, notes, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'taken', '', ?)
                    """,
                    (ev_id, user_id, m["id"], m["name"], m["dose"], schedule_slot, local_date, taken_at, now),
                )
                row = conn.execute("SELECT * FROM med_events WHERE id = ?", (ev_id,)).fetchone()
                created.append(dict(row))
        return created

    def list_med_events(
        self,
        user_id: str,
        *,
        start_date: str | None = None,
        end_date: str | None = None,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        clauses = ["user_id = ?"]
        params: list[Any] = [user_id]
        if start_date:
            clauses.append("local_date >= ?")
            params.append(start_date)
        if end_date:
            clauses.append("local_date <= ?")
            params.append(end_date)
        params.append(max(1, min(limit, 2000)))
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM med_events WHERE {' AND '.join(clauses)} "
                "ORDER BY local_date DESC, taken_at DESC LIMIT ?",
                params,
            ).fetchall()
            return [dict(r) for r in rows]

    def delete_med_event(self, user_id: str, event_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM med_events WHERE id = ? AND user_id = ?", (event_id, user_id))
            return cur.rowcount > 0

    # ── Labs ──────────────────────────────────────────────────────────────────

    def create_lab(self, user_id: str, data: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        lid = data.get("id") or new_id("lab")
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO lab_results (
                    id, user_id, test_date, panel_name, biomarker, value_num, value_text,
                    unit, ref_low, ref_high, flag, attachment_name, notes, is_sample, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    lid,
                    user_id,
                    str(data.get("test_date") or date.today().isoformat())[:10],
                    str(data.get("panel_name") or "General")[:100],
                    str(data.get("biomarker") or "").strip()[:120],
                    data.get("value_num"),
                    str(data.get("value_text") or "")[:80],
                    str(data.get("unit") or "")[:40],
                    data.get("ref_low"),
                    data.get("ref_high"),
                    str(data.get("flag") or "normal"),
                    str(data.get("attachment_name") or "")[:200],
                    str(data.get("notes") or "")[:500],
                    1 if data.get("is_sample") else 0,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM lab_results WHERE id = ? AND user_id = ?", (lid, user_id)).fetchone()
            return dict(row)

    def list_labs(self, user_id: str, limit: int = 300) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM lab_results WHERE user_id = ? ORDER BY test_date DESC, panel_name ASC, biomarker ASC LIMIT ?",
                (user_id, max(1, min(limit, 1000))),
            ).fetchall()
            return [dict(r) for r in rows]

    def update_lab(self, user_id: str, lab_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {
            "test_date",
            "panel_name",
            "biomarker",
            "value_num",
            "value_text",
            "unit",
            "ref_low",
            "ref_high",
            "flag",
            "attachment_name",
            "notes",
        }
        cols: list[str] = []
        vals: list[Any] = []
        for k, v in updates.items():
            if k not in allowed:
                continue
            cols.append(f"{k} = ?")
            vals.append(v)
        if not cols:
            return None
        vals.extend([lab_id, user_id])
        with self.connect() as conn:
            cur = conn.execute(f"UPDATE lab_results SET {', '.join(cols)} WHERE id = ? AND user_id = ?", vals)
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM lab_results WHERE id = ? AND user_id = ?", (lab_id, user_id)).fetchone()
            return dict(row) if row else None

    def upsert_parsed_lab(self, user_id: str, data: dict[str, Any]) -> dict[str, Any]:
        """Insert a parsed lab result, updating in place if the exact (date, panel, biomarker) already exists."""
        test_date = str(data.get("test_date") or date.today().isoformat())[:10]
        panel_name = str(data.get("panel_name") or "General").strip()[:100]
        biomarker = str(data.get("biomarker") or "").strip()[:120]
        with self.connect() as conn:
            existing = conn.execute(
                """
                SELECT id FROM lab_results
                WHERE user_id = ? AND test_date = ? AND lower(biomarker) = lower(?)
                  AND (lower(panel_name) = lower(?) OR value_text = '')
                ORDER BY created_at DESC LIMIT 1
                """,
                (user_id, test_date, biomarker, panel_name),
            ).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE lab_results
                    SET panel_name = ?, biomarker = ?, value_num = ?, value_text = ?,
                        unit = ?, ref_low = ?, ref_high = ?, flag = ?,
                        attachment_name = CASE WHEN ? != '' THEN ? ELSE attachment_name END,
                        notes = ?, is_sample = ?
                    WHERE id = ? AND user_id = ?
                    """,
                    (
                        panel_name,
                        biomarker,
                        data.get("value_num"),
                        str(data.get("value_text") or "")[:80],
                        str(data.get("unit") or "")[:40],
                        data.get("ref_low"),
                        data.get("ref_high"),
                        str(data.get("flag") or "normal"),
                        str(data.get("attachment_name") or "")[:200],
                        str(data.get("attachment_name") or "")[:200],
                        str(data.get("notes") or "")[:500],
                        1 if data.get("is_sample") else 0,
                        existing["id"],
                        user_id,
                    ),
                )
                row = conn.execute(
                    "SELECT * FROM lab_results WHERE id = ? AND user_id = ?", (existing["id"], user_id)
                ).fetchone()
                return dict(row)
        return self.create_lab(user_id, data)

    def delete_lab(self, user_id: str, lab_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM lab_results WHERE id = ? AND user_id = ?", (lab_id, user_id))
            return cur.rowcount > 0

    # ── Interventions & Playbook ──────────────────────────────────────────────

    def create_intervention(self, user_id: str, data: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        iid = data.get("id") or new_id("int")
        start_dt = str(data.get("start_date") or date.today().isoformat())[:10]
        raw_status = str(data.get("status") or "testing").strip().lower()
        status = raw_status if raw_status in VALID_INTERVENTION_STATUSES else "testing"
        planned_end = str(data.get("planned_end_date") or "")[:10]
        if not planned_end and status in {"testing", "idea"}:
            dur = max(3, min(180, int(data.get("duration_days") or 14)))
            try:
                planned_end = (date.fromisoformat(start_dt) + timedelta(days=dur)).isoformat()
            except ValueError:
                planned_end = ""
        graduated_at = str(data.get("graduated_at") or (now if status == "playbook" else ""))
        archived_at = str(data.get("archived_at") or (now if status == "archived" else ""))
        title = str(data.get("title") or "").strip()[:140]
        rule_text = str(data.get("rule_text") or data.get("title") or "").strip()[:240]
        hypothesis = str(data.get("hypothesis") or "")[:600]
        target_metric = str(data.get("target_metric") or "sleep_hours")
        auto_detect_rule = str(data.get("auto_detect_rule") or "")
        raw_lag = data.get("outcome_lag_days")
        if raw_lag is None or raw_lag == "":
            outcome_lag_days = infer_outcome_lag_days(
                target_metric=target_metric,
                auto_detect_rule=auto_detect_rule,
                title=title,
                rule_text=rule_text,
                hypothesis=hypothesis,
            )
        else:
            outcome_lag_days = max(0, min(3, int(raw_lag)))
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO interventions (
                    id, user_id, title, rule_text, hypothesis, status,
                    target_metric, target_direction, auto_detect_rule, outcome_lag_days,
                    start_date, planned_end_date, graduated_at, archived_at,
                    baseline_days, proven_effect_summary, outcome_notes, is_sample, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    iid,
                    user_id,
                    title,
                    rule_text,
                    hypothesis,
                    status,
                    target_metric,
                    str(data.get("target_direction") or "higher"),
                    auto_detect_rule,
                    outcome_lag_days,
                    start_dt,
                    planned_end,
                    graduated_at,
                    archived_at,
                    int(data.get("baseline_days") or 14),
                    str(data.get("proven_effect_summary") or "")[:300],
                    str(data.get("outcome_notes") or "")[:1200],
                    1 if data.get("is_sample") else 0,
                    now,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM interventions WHERE id = ? AND user_id = ?", (iid, user_id)
            ).fetchone()
            return dict(row)

    def list_interventions(self, user_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM interventions WHERE user_id = ?
                ORDER BY
                  CASE status
                    WHEN 'playbook' THEN 0
                    WHEN 'testing' THEN 1
                    WHEN 'idea' THEN 2
                    WHEN 'paused' THEN 3
                    ELSE 4
                  END,
                  updated_at DESC
                """,
                (user_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_intervention(self, user_id: str, intervention_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM interventions WHERE id = ? AND user_id = ?", (intervention_id, user_id)
            ).fetchone()
            return dict(row) if row else None

    def update_intervention(
        self,
        user_id: str,
        intervention_id: str,
        updates: dict[str, Any],
        *,
        today_date: date | None = None,
    ) -> dict[str, Any] | None:
        allowed = {
            "title",
            "rule_text",
            "hypothesis",
            "status",
            "target_metric",
            "target_direction",
            "auto_detect_rule",
            "outcome_lag_days",
            "start_date",
            "planned_end_date",
            "graduated_at",
            "archived_at",
            "baseline_days",
            "proven_effect_summary",
            "outcome_notes",
        }
        now = utc_now()
        data = dict(updates)
        if "status" in data:
            norm_status = str(data["status"] or "").strip().lower()
            if norm_status in VALID_INTERVENTION_STATUSES:
                data["status"] = norm_status
            else:
                data.pop("status", None)
        if "outcome_lag_days" in data and data["outcome_lag_days"] is not None:
            data["outcome_lag_days"] = max(0, min(3, int(data["outcome_lag_days"])))
        if data.get("status") == "playbook" and "graduated_at" not in data:
            data["graduated_at"] = now
        if data.get("status") == "archived" and "archived_at" not in data:
            data["archived_at"] = now
        with self.connect() as conn:
            if data.get("status") == "testing":
                existing = conn.execute(
                    "SELECT status, start_date, planned_end_date FROM interventions WHERE id = ? AND user_id = ?",
                    (intervention_id, user_id),
                ).fetchone()
                if existing and existing["status"] == "idea":
                    planned_days = 14
                    if existing["start_date"] and existing["planned_end_date"]:
                        try:
                            diff = (
                                date.fromisoformat(str(existing["planned_end_date"])[:10])
                                - date.fromisoformat(str(existing["start_date"])[:10])
                            ).days
                            if 3 <= diff <= 180:
                                planned_days = diff
                        except ValueError:
                            planned_days = 14
                    ref_today = today_date or date.today()
                    if not str(data.get("start_date") or "").strip():
                        data["start_date"] = ref_today.isoformat()
                    if not str(data.get("planned_end_date") or "").strip():
                        try:
                            data["planned_end_date"] = (
                                date.fromisoformat(str(data["start_date"])[:10]) + timedelta(days=planned_days)
                            ).isoformat()
                        except ValueError:
                            data["planned_end_date"] = (ref_today + timedelta(days=planned_days)).isoformat()
            cols: list[str] = []
            vals: list[Any] = []
            for k, v in data.items():
                if k not in allowed:
                    continue
                cols.append(f"{k} = ?")
                vals.append(v)
            if not cols:
                row = conn.execute(
                    "SELECT * FROM interventions WHERE id = ? AND user_id = ?", (intervention_id, user_id)
                ).fetchone()
                return dict(row) if row else None
            cols.append("updated_at = ?")
            vals.append(now)
            vals.extend([intervention_id, user_id])
            cur = conn.execute(
                f"UPDATE interventions SET {', '.join(cols)} WHERE id = ? AND user_id = ?", vals
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute(
                "SELECT * FROM interventions WHERE id = ? AND user_id = ?", (intervention_id, user_id)
            ).fetchone()
            return dict(row) if row else None

    def delete_intervention(self, user_id: str, intervention_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM interventions WHERE id = ? AND user_id = ?", (intervention_id, user_id)
            )
            return cur.rowcount > 0

    def upsert_intervention_checkin(
        self,
        user_id: str,
        intervention_id: str,
        *,
        local_date: str,
        status: str = "done",
        source: str = "manual",
        notes: str = "",
        is_sample: bool = False,
    ) -> dict[str, Any]:
        now = utc_now()
        cid = new_id("ichk")
        with self.connect() as conn:
            owner = conn.execute(
                "SELECT 1 FROM interventions WHERE id = ? AND user_id = ?", (intervention_id, user_id)
            ).fetchone()
            if not owner:
                raise KeyError("Intervention not found.")
            conn.execute(
                """
                INSERT INTO intervention_checkins (
                    id, user_id, intervention_id, local_date, status, source, notes, is_sample, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(intervention_id, local_date) DO UPDATE SET
                    status = excluded.status,
                    source = excluded.source,
                    notes = excluded.notes,
                    is_sample = excluded.is_sample
                """,
                (
                    cid,
                    user_id,
                    intervention_id,
                    local_date[:10],
                    status,
                    source,
                    notes[:400],
                    1 if is_sample else 0,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM intervention_checkins WHERE intervention_id = ? AND local_date = ?",
                (intervention_id, local_date[:10]),
            ).fetchone()
            return dict(row)

    def delete_intervention_checkin(self, user_id: str, intervention_id: str, local_date: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM intervention_checkins WHERE user_id = ? AND intervention_id = ? AND local_date = ?",
                (user_id, intervention_id, local_date[:10]),
            )
            return cur.rowcount > 0

    def list_intervention_checkins(
        self,
        user_id: str,
        *,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses = ["user_id = ?"]
        params: list[Any] = [user_id]
        if start_date:
            clauses.append("local_date >= ?")
            params.append(start_date)
        if end_date:
            clauses.append("local_date <= ?")
            params.append(end_date)
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM intervention_checkins WHERE {' AND '.join(clauses)} ORDER BY local_date DESC",
                params,
            ).fetchall()
            return [dict(r) for r in rows]

    # ── Saved Protocols & Reference Guides ────────────────────────────────────

    def create_protocol(self, user_id: str, data: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        pid = data.get("id") or new_id("pro")
        tags = _clean_tags(data.get("tags"))
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO protocols (
                    id, user_id, title, when_to_use, body_md, tags_json, source, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pid,
                    user_id,
                    str(data.get("title") or "Saved Protocol").strip()[:160],
                    str(data.get("when_to_use") or "").strip()[:240],
                    str(data.get("body_md") or "").strip()[:20000],
                    _json_dumps(tags),
                    str(data.get("source") or "manual").strip()[:40],
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM protocols WHERE id = ? AND user_id = ?", (pid, user_id)).fetchone()
            return _row_to_protocol(row)

    def list_protocols(self, user_id: str, limit: int = 200) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM protocols WHERE user_id = ? ORDER BY updated_at DESC, created_at DESC LIMIT ?",
                (user_id, max(1, min(limit, 500))),
            ).fetchall()
            return [_row_to_protocol(r) for r in rows]

    def get_protocol(self, user_id: str, protocol_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM protocols WHERE id = ? AND user_id = ?", (protocol_id, user_id)
            ).fetchone()
            return _row_to_protocol(row) if row else None

    def update_protocol(
        self, user_id: str, protocol_id: str, updates: dict[str, Any]
    ) -> dict[str, Any] | None:
        allowed = {"title", "when_to_use", "body_md", "tags"}
        cols: list[str] = []
        vals: list[Any] = []
        for k, v in updates.items():
            if k not in allowed:
                continue
            if k == "tags":
                cols.append("tags_json = ?")
                vals.append(_json_dumps(_clean_tags(v)))
            elif k == "title":
                cols.append("title = ?")
                vals.append(str(v or "").strip()[:160])
            elif k == "when_to_use":
                cols.append("when_to_use = ?")
                vals.append(str(v or "").strip()[:240])
            elif k == "body_md":
                cols.append("body_md = ?")
                vals.append(str(v or "").strip()[:20000])
        if not cols:
            return self.get_protocol(user_id, protocol_id)
        cols.append("updated_at = ?")
        vals.append(utc_now())
        vals.extend([protocol_id, user_id])
        with self.connect() as conn:
            cur = conn.execute(f"UPDATE protocols SET {', '.join(cols)} WHERE id = ? AND user_id = ?", vals)
            if cur.rowcount == 0:
                return None
            row = conn.execute(
                "SELECT * FROM protocols WHERE id = ? AND user_id = ?", (protocol_id, user_id)
            ).fetchone()
            return _row_to_protocol(row) if row else None

    def delete_protocol(self, user_id: str, protocol_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM protocols WHERE id = ? AND user_id = ?", (protocol_id, user_id))
            return cur.rowcount > 0

    # ── Advisor Threads, Messages, Proposals & Weekly Reviews ─────────────────

    def create_thread(self, user_id: str, title: str = "Health Advisor") -> dict[str, Any]:
        now = utc_now()
        tid = new_id("thr")
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO advisor_threads (id, user_id, title, conversation_id, created_at, updated_at) "
                "VALUES (?, ?, ?, '', ?, ?)",
                (tid, user_id, title[:120], now, now),
            )
            row = conn.execute("SELECT * FROM advisor_threads WHERE id = ?", (tid,)).fetchone()
            return dict(row)

    def list_threads(self, user_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM advisor_threads WHERE user_id = ? ORDER BY updated_at DESC LIMIT 40",
                (user_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_thread(self, user_id: str, thread_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM advisor_threads WHERE id = ? AND user_id = ?", (thread_id, user_id)
            ).fetchone()
            return dict(row) if row else None

    def update_thread(
        self, user_id: str, thread_id: str, *, title: str | None = None, conversation_id: str | None = None
    ) -> None:
        cols = ["updated_at = ?"]
        vals: list[Any] = [utc_now()]
        if title is not None:
            cols.append("title = ?")
            vals.append(title[:120])
        if conversation_id is not None:
            cols.append("conversation_id = ?")
            vals.append(conversation_id)
        vals.extend([thread_id, user_id])
        with self.connect() as conn:
            conn.execute(
                f"UPDATE advisor_threads SET {', '.join(cols)} WHERE id = ? AND user_id = ?", vals
            )

    def delete_thread(self, user_id: str, thread_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM advisor_threads WHERE id = ? AND user_id = ?", (thread_id, user_id)
            )
            return cur.rowcount > 0

    def add_message(
        self,
        user_id: str,
        thread_id: str,
        *,
        role: str,
        content: str,
        steps: list[dict[str, Any]] | None = None,
        model: str = "",
    ) -> dict[str, Any]:
        now = utc_now()
        mid = new_id("msg")
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO advisor_messages (id, thread_id, user_id, role, content, steps_json, model, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (mid, thread_id, user_id, role, content, _json_dumps(steps or []), model, now),
            )
            conn.execute("UPDATE advisor_threads SET updated_at = ? WHERE id = ?", (now, thread_id))
            row = conn.execute("SELECT * FROM advisor_messages WHERE id = ?", (mid,)).fetchone()
            d = dict(row)
            d["steps"] = _json_loads(d.pop("steps_json", "[]"), [])
            return d

    def list_messages(self, user_id: str, thread_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM advisor_messages WHERE user_id = ? AND thread_id = ? ORDER BY created_at ASC",
                (user_id, thread_id),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["steps"] = _json_loads(d.pop("steps_json", "[]"), [])
                out.append(d)
            return out

    def create_proposals(
        self, user_id: str, thread_id: str, message_id: str, proposals: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        now = utc_now()
        created: list[dict[str, Any]] = []
        with self.connect() as conn:
            for p in proposals:
                pid = new_id("prop")
                conn.execute(
                    """
                    INSERT INTO advisor_proposals (
                        id, thread_id, message_id, user_id, action, title, summary, payload_json, status, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
                    """,
                    (
                        pid,
                        thread_id,
                        message_id,
                        user_id,
                        str(p.get("action") or ""),
                        str(p.get("title") or "Suggested change")[:160],
                        str(p.get("summary") or "")[:400],
                        _json_dumps(p.get("payload") or {}),
                        now,
                    ),
                )
                row = conn.execute("SELECT * FROM advisor_proposals WHERE id = ?", (pid,)).fetchone()
                created.append(_row_to_proposal(row))
        return created

    def list_proposals(self, user_id: str, thread_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM advisor_proposals WHERE user_id = ? AND thread_id = ? ORDER BY created_at ASC, rowid ASC",
                (user_id, thread_id),
            ).fetchall()
            return [_row_to_proposal(r) for r in rows]

    def get_proposal(self, user_id: str, proposal_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM advisor_proposals WHERE id = ? AND user_id = ?", (proposal_id, user_id)
            ).fetchone()
            return _row_to_proposal(row) if row else None

    def set_proposal_status(self, user_id: str, proposal_id: str, status: str) -> dict[str, Any] | None:
        now = utc_now() if status == "applied" else ""
        with self.connect() as conn:
            cur = conn.execute(
                "UPDATE advisor_proposals SET status = ?, applied_at = ? WHERE id = ? AND user_id = ?",
                (status, now, proposal_id, user_id),
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM advisor_proposals WHERE id = ?", (proposal_id,)).fetchone()
            return _row_to_proposal(row)

    def create_weekly_review(
        self, user_id: str, *, week_end_date: str, content: str, model: str, is_sample: bool = False
    ) -> dict[str, Any]:
        now = utc_now()
        rid = new_id("rev")
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO weekly_reviews (id, user_id, week_end_date, content, model, is_sample, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (rid, user_id, week_end_date[:10], content, model, 1 if is_sample else 0, now),
            )
            row = conn.execute("SELECT * FROM weekly_reviews WHERE id = ?", (rid,)).fetchone()
            return dict(row)

    def list_weekly_reviews(self, user_id: str, limit: int = 12) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM weekly_reviews WHERE user_id = ? ORDER BY created_at DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
            return [dict(r) for r in rows]

    # ── Usage & Caps ──────────────────────────────────────────────────────────

    def record_usage(
        self,
        user_id: str,
        *,
        workflow: str,
        model: str,
        auth_mode: str,
        usage: dict[str, int] | None,
    ) -> None:
        u = usage or {}
        in_tok = int(u.get("input_tokens") or 0)
        out_tok = int(u.get("output_tokens") or 0)
        cached = int(u.get("cached_tokens") or 0)
        # Rough blended Gemini API estimate for cap accounting when auth_mode == api_key
        est_usd = round(((max(0, in_tok - cached) * 1.25 + cached * 0.30 + out_tok * 5.0) / 1_000_000), 5)
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO usage_events (
                    id, user_id, workflow, model, auth_mode,
                    input_tokens, output_tokens, cached_tokens, est_usd, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (new_id("use"), user_id, workflow, model, auth_mode, in_tok, out_tok, cached, est_usd, utc_now()),
            )

    def monthly_usage(self, user_id: str | None = None) -> dict[str, Any]:
        month_prefix = datetime.now(UTC).strftime("%Y-%m")
        with self.connect() as conn:
            if user_id:
                row = conn.execute(
                    """
                    SELECT
                      COALESCE(SUM(input_tokens + output_tokens), 0) AS total_tokens,
                      COALESCE(SUM(est_usd), 0.0) AS total_usd
                    FROM usage_events
                    WHERE user_id = ? AND auth_mode = 'api_key' AND created_at LIKE ?
                    """,
                    (user_id, f"{month_prefix}%"),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT
                      COALESCE(SUM(input_tokens + output_tokens), 0) AS total_tokens,
                      COALESCE(SUM(est_usd), 0.0) AS total_usd
                    FROM usage_events
                    WHERE auth_mode = 'api_key' AND created_at LIKE ?
                    """,
                    (f"{month_prefix}%",),
                ).fetchone()
            return {
                "total_tokens": int(row["total_tokens"] or 0),
                "total_usd": round(float(row["total_usd"] or 0.0), 4),
            }

    # ── Sample Data Seeder & Clear ────────────────────────────────────────────

    def clear_sample_data(self, user_id: str) -> dict[str, int]:
        """Remove ONLY rows tagged is_sample=1; real user entries, vitals, meds, labs, and notes are preserved."""
        removed: dict[str, int] = {}
        with self.connect() as conn:
            for tbl in _SAMPLE_TABLES:
                cur = conn.execute(f"DELETE FROM {tbl} WHERE user_id = ? AND is_sample = 1", (user_id,))
                removed[tbl] = cur.rowcount

            prof = conn.execute("SELECT * FROM user_profile WHERE user_id = ?", (user_id,)).fetchone()
            if prof:
                existing_qs = _json_loads(prof["doctor_questions_json"], [])
                sample_q_set = set(_SAMPLE_DOCTOR_QUESTIONS)
                kept_qs = [q for q in existing_qs if q not in sample_q_set]
                new_goals = "" if (prof["goals_text"] or "").strip() == _SAMPLE_GOALS_TEXT else prof["goals_text"]
                new_notes = (
                    "" if (prof["health_notes"] or "").strip() == _SAMPLE_HEALTH_NOTES else prof["health_notes"]
                )
                conn.execute(
                    "UPDATE user_profile SET sample_seeded = 0, goals_text = ?, health_notes = ?, "
                    "doctor_questions_json = ?, updated_at = ? WHERE user_id = ?",
                    (new_goals, new_notes, _json_dumps(kept_qs), utc_now(), user_id),
                )
        return removed

    def clear_user_health_data(self, user_id: str) -> None:
        with self.connect() as conn:
            for tbl in _SAMPLE_TABLES:
                conn.execute(f"DELETE FROM {tbl} WHERE user_id = ?", (user_id,))
            conn.execute(
                "UPDATE user_profile SET sample_seeded = 0, goals_text = '', health_notes = '', "
                "doctor_questions_json = '[]', updated_at = ? WHERE user_id = ?",
                (utc_now(), user_id),
            )

    def seed_sample_data(self, user_id: str, today: date | None = None) -> dict[str, int]:
        """Populate 35 days of realistic personal health data showcasing correlations & playbook drift."""
        self.clear_sample_data(user_id)
        ref = today or date.today()
        existing_prof = self.get_profile(user_id)
        merged_qs = list(existing_prof.get("doctor_questions") or [])
        for sq in _SAMPLE_DOCTOR_QUESTIONS:
            if sq not in merged_qs:
                merged_qs.append(sq)
        prof_updates: dict[str, Any] = {
            "sample_seeded": True,
            "doctor_questions": merged_qs,
        }
        if existing_prof.get("age") is None:
            prof_updates["age"] = 41
        if not (existing_prof.get("sex") or "").strip():
            prof_updates["sex"] = "M"
        if existing_prof.get("height_in") is None:
            prof_updates["height_in"] = 70.0
        if existing_prof.get("target_weight_lb") is None:
            prof_updates["target_weight_lb"] = 178.0
        if not (existing_prof.get("goals_text") or "").strip():
            prof_updates["goals_text"] = _SAMPLE_GOALS_TEXT
        if not (existing_prof.get("health_notes") or "").strip():
            prof_updates["health_notes"] = _SAMPLE_HEALTH_NOTES
        self.update_profile(user_id, prof_updates)

        # Medications & Supplements (with a realistic change date 20 days ago)
        m1 = self.create_med(
            user_id,
            {
                "name": "Amlodipine",
                "kind": "medication",
                "dose": "5 mg",
                "schedule_slot": "morning",
                "started_on": (ref - timedelta(days=120)).isoformat(),
                "notes": "BP management — take with breakfast",
                "is_sample": True,
            },
        )
        m2 = self.create_med(
            user_id,
            {
                "name": "Vitamin D3",
                "kind": "supplement",
                "dose": "2000 IU",
                "schedule_slot": "morning",
                "started_on": (ref - timedelta(days=90)).isoformat(),
                "is_sample": True,
            },
        )
        m3 = self.create_med(
            user_id,
            {
                "name": "Magnesium Glycinate",
                "kind": "supplement",
                "dose": "400 mg",
                "schedule_slot": "bedtime",
                "started_on": (ref - timedelta(days=18)).isoformat(),
                "change_note": "Started 400mg before bed to test sleep continuity",
                "is_sample": True,
            },
        )

        # Labs
        lab_dt = (ref - timedelta(days=48)).isoformat()
        for row in (
            ("Lipid Panel", "LDL Cholesterol", 128.0, "mg/dL", 0.0, 99.0, "high"),
            ("Lipid Panel", "HDL Cholesterol", 54.0, "mg/dL", 40.0, 100.0, "normal"),
            ("Lipid Panel", "Triglycerides", 118.0, "mg/dL", 0.0, 149.0, "normal"),
            ("Metabolic", "HbA1c", 5.4, "%", 4.0, 5.6, "normal"),
            ("Metabolic", "Fasting Glucose", 94.0, "mg/dL", 70.0, 99.0, "normal"),
            ("Vitamins", "Vitamin D, 25-OH", 36.0, "ng/mL", 30.0, 100.0, "normal"),
        ):
            self.create_lab(
                user_id,
                {
                    "test_date": lab_dt,
                    "panel_name": row[0],
                    "biomarker": row[1],
                    "value_num": row[2],
                    "value_text": str(row[2]),
                    "unit": row[3],
                    "ref_low": row[4],
                    "ref_high": row[5],
                    "flag": row[6],
                    "is_sample": True,
                },
            )

        # Interventions showcasing ALL 3 lifecycle states!
        # 1. Graduated Playbook habit (recently slipping -> triggers Regression Watch!)
        i_play = self.create_intervention(
            user_id,
            {
                "title": "No caffeine after 1:00 PM",
                "rule_text": "Keep all coffee/tea/espresso before 1:00 PM",
                "hypothesis": "Afternoon caffeine delays deep sleep and causes 3 AM awakenings.",
                "status": "playbook",
                "target_metric": "sleep_hours",
                "target_direction": "higher",
                "auto_detect_rule": "no_caffeine_after_13",
                "start_date": (ref - timedelta(days=34)).isoformat(),
                "planned_end_date": (ref - timedelta(days=20)).isoformat(),
                "graduated_at": (ref - timedelta(days=20)).isoformat() + "T12:00:00Z",
                "proven_effect_summary": "+0.7h avg sleep & fewer awakenings vs. baseline",
                "outcome_notes": "Clear win during 14-day trial. Graduated to permanent Playbook.",
                "is_sample": True,
            },
        )
        # 2. Currently Testing N-of-1 Experiment
        i_test = self.create_intervention(
            user_id,
            {
                "title": "30-min brisk walk after dinner",
                "rule_text": "Walk at least 30 minutes most evenings after dinner",
                "hypothesis": "Post-dinner walks lower next-morning systolic BP and help weight trend.",
                "status": "testing",
                "target_metric": "bp_systolic",
                "target_direction": "lower",
                "auto_detect_rule": "walk_30m",
                "start_date": (ref - timedelta(days=10)).isoformat(),
                "planned_end_date": (ref + timedelta(days=4)).isoformat(),
                "baseline_days": 14,
                "is_sample": True,
            },
        )
        # 3. Tried & Archived (didn't help — AI won't re-suggest)
        self.create_intervention(
            user_id,
            {
                "title": "Tart cherry juice before bed",
                "rule_text": "Drink 4 oz unsweetened tart cherry juice 60 min before bed",
                "hypothesis": "Natural melatonin might improve sleep duration.",
                "status": "archived",
                "target_metric": "sleep_hours",
                "target_direction": "higher",
                "start_date": (ref - timedelta(days=60)).isoformat(),
                "planned_end_date": (ref - timedelta(days=46)).isoformat(),
                "archived_at": (ref - timedelta(days=45)).isoformat() + "T12:00:00Z",
                "proven_effect_summary": "No measurable change (+0.05h sleep) and added sugar",
                "outcome_notes": "Did not improve sleep continuity; added unnecessary evening carbs.",
                "is_sample": True,
            },
        )

        # 35 days of realistic logs with genuine, discoverable statistical signals:
        # - Late caffeine (>13:00) reduces sleep by ~0.75h & sleep quality by 1
        # - Days with 30m walk lower next-morning systolic BP by ~5 mmHg
        # - High-sodium dinners raise next-morning systolic BP by ~4 mmHg
        # - Playbook adherence on "No caffeine after 1 PM" was strong in weeks 2-4, slipped in last 5 days!
        entries_count = 0
        vitals_count = 0
        for offset in range(34, -1, -1):
            d = ref - timedelta(days=offset)
            ds = d.isoformat()
            day_idx = 34 - offset

            # Morning coffee every day
            self.create_entry(
                user_id,
                {
                    "entry_type": "caffeine",
                    "local_date": ds,
                    "occurred_at": f"{ds}T07:45",
                    "title": "Black coffee",
                    "tags": ["coffee", "caffeine"],
                    "metrics": {"caffeine_mg": 140},
                    "source": "sample",
                    "is_sample": True,
                },
            )
            entries_count += 1

            # Afternoon caffeine pattern: frequent in baseline (days 0-12), rare in playbook peak (13-28),
            # slipping again in last 6 days (29-34) to demonstrate Regression Watch!
            late_caffeine = (
                (day_idx <= 12 and day_idx % 2 == 0)
                or (day_idx in {19, 25})
                or (day_idx >= 29 and day_idx % 2 == 1)
            )
            if late_caffeine:
                self.create_entry(
                    user_id,
                    {
                        "entry_type": "caffeine",
                        "local_date": ds,
                        "occurred_at": f"{ds}T15:15",
                        "title": "Afternoon iced latte",
                        "tags": ["coffee", "caffeine", "dairy"],
                        "metrics": {"caffeine_mg": 120, "kcal": 140},
                        "source": "sample",
                        "is_sample": True,
                    },
                )
                entries_count += 1

            # Alcohol ~2 nights/week
            had_alcohol = day_idx % 4 == 3
            if had_alcohol:
                self.create_entry(
                    user_id,
                    {
                        "entry_type": "alcohol",
                        "local_date": ds,
                        "occurred_at": f"{ds}T20:15",
                        "title": "2 craft IPAs",
                        "tags": ["alcohol", "beer", "evening"],
                        "metrics": {"std_drinks": 2.2, "kcal": 380},
                        "source": "sample",
                        "is_sample": True,
                    },
                )
                entries_count += 1

            # Lunch (occasional French dip sandwich / high sodium)
            high_sodium_day = day_idx % 3 == 1
            if high_sodium_day:
                self.create_entry(
                    user_id,
                    {
                        "entry_type": "meal",
                        "local_date": ds,
                        "occurred_at": f"{ds}T12:40",
                        "title": "French dip sandwich with au jus",
                        "meal_slot": "lunch",
                        "tags": ["beef", "refined_carbs", "high_sodium", "restaurant"],
                        "metrics": {"kcal": 780, "protein_g": 44, "fiber_g": 3, "sodium_mg": 1650},
                        "source": "sample",
                        "is_sample": True,
                    },
                )
            else:
                self.create_entry(
                    user_id,
                    {
                        "entry_type": "meal",
                        "local_date": ds,
                        "occurred_at": f"{ds}T12:30",
                        "title": "Grilled chicken grain bowl",
                        "meal_slot": "lunch",
                        "tags": ["poultry", "high_protein", "high_fiber", "whole_foods"],
                        "metrics": {"kcal": 560, "protein_g": 46, "fiber_g": 11, "sodium_mg": 620},
                        "source": "sample",
                        "is_sample": True,
                    },
                )
            entries_count += 1

            # Dinner
            self.create_entry(
                user_id,
                {
                    "entry_type": "meal",
                    "local_date": ds,
                    "occurred_at": f"{ds}T19:00" if not had_alcohol else f"{ds}T20:30",
                    "title": "Salmon, roasted broccoli & rice" if day_idx % 2 == 0 else "Turkey chili with avocado",
                    "meal_slot": "dinner",
                    "tags": ["high_protein", "vegetables", "whole_foods"],
                    "metrics": {"kcal": 640, "protein_g": 42, "fiber_g": 9, "sodium_mg": 680},
                    "source": "sample",
                    "is_sample": True,
                },
            )
            entries_count += 1

            # Activity: 30m walk (sparse before experiment day 24, consistent during experiment!)
            did_walk = (day_idx < 24 and day_idx % 3 == 0) or (day_idx >= 24 and day_idx % 5 != 0)
            if did_walk:
                self.create_entry(
                    user_id,
                    {
                        "entry_type": "activity",
                        "local_date": ds,
                        "occurred_at": f"{ds}T19:45",
                        "title": "30-min evening walk",
                        "tags": ["walking", "cardio", "low_impact"],
                        "metrics": {"duration_min": 32, "intensity": "moderate", "distance_mi": 1.8, "active_kcal": 165},
                        "source": "sample",
                        "is_sample": True,
                    },
                )
                entries_count += 1

            # Weight trend: slowly dropping from 186.8 -> 183.4 with realistic daily noise
            if day_idx % 2 == 0 or offset == 0:
                w = round(186.8 - (day_idx * 0.095) + (0.45 if high_sodium_day else -0.2), 1)
                self.create_vital(
                    user_id,
                    {
                        "vital_type": "weight",
                        "local_date": ds,
                        "recorded_at": f"{ds}T07:15",
                        "time_of_day": "am",
                        "weight_lb": w,
                        "source": "sample",
                        "is_sample": True,
                    },
                )
                vitals_count += 1

            # Blood Pressure (driven by yesterday's walk & sodium)
            prev_walk = ((day_idx - 1) < 24 and (day_idx - 1) % 3 == 0) or ((day_idx - 1) >= 24 and (day_idx - 1) % 5 != 0)
            prev_sodium = (day_idx - 1) % 3 == 1
            sys_bp = int(round(127 - (5 if prev_walk else 0) + (4 if prev_sodium else 0) + ((day_idx % 3) - 1)))
            dia_bp = int(round(81 - (3 if prev_walk else 0) + (2 if prev_sodium else 0)))
            self.create_vital(
                user_id,
                {
                    "vital_type": "bp",
                    "local_date": ds,
                    "recorded_at": f"{ds}T07:25",
                    "time_of_day": "am",
                    "systolic": sys_bp,
                    "diastolic": dia_bp,
                    "pulse": 64 if prev_walk else 68,
                    "source": "sample",
                    "is_sample": True,
                },
            )
            vitals_count += 1

            # Sleep (affected strongly by late caffeine & alcohol, modestly improved by walk)
            sleep_h = round(
                7.6
                - (0.85 if late_caffeine else 0.0)
                - (0.55 if had_alcohol else 0.0)
                + (0.25 if did_walk else 0.0)
                + (((day_idx % 5) - 2) * 0.08),
                2,
            )
            sleep_q = max(1, min(5, int(round(4 - (1 if late_caffeine else 0) - (1 if had_alcohol else 0) + (0.4 if did_walk else 0)))))
            self.create_vital(
                user_id,
                {
                    "vital_type": "sleep",
                    "local_date": ds,
                    "recorded_at": f"{ds}T07:05",
                    "sleep_hours": sleep_h,
                    "sleep_quality": sleep_q,
                    "bedtime": "22:45" if not had_alcohol else "23:30",
                    "wake_time": "06:30",
                    "awakenings": 2 if late_caffeine else 0,
                    "resting_hr": 58 + (4 if had_alcohol else 0),
                    "source": "sample",
                    "is_sample": True,
                },
            )
            vitals_count += 1

            # Daily Check-in
            energy = max(1, min(5, 4 if sleep_h >= 7.2 else 2))
            mood = max(1, min(5, 4 if did_walk else 3))
            stress = 3 if late_caffeine else 2
            self.create_vital(
                user_id,
                {
                    "vital_type": "checkin",
                    "local_date": ds,
                    "recorded_at": f"{ds}T21:00",
                    "energy": energy,
                    "mood": mood,
                    "stress": stress,
                    "source": "sample",
                    "is_sample": True,
                },
            )
            vitals_count += 1

            # Med stack check-offs (most days)
            if day_idx % 9 != 0:
                self.log_med_event(
                    user_id,
                    {
                        "regimen_id": m1["id"],
                        "med_name": m1["name"],
                        "dose": m1["dose"],
                        "schedule_slot": "morning",
                        "local_date": ds,
                        "taken_at": f"{ds}T08:00",
                        "is_sample": True,
                    },
                )
                self.log_med_event(
                    user_id,
                    {
                        "regimen_id": m2["id"],
                        "med_name": m2["name"],
                        "dose": m2["dose"],
                        "schedule_slot": "morning",
                        "local_date": ds,
                        "taken_at": f"{ds}T08:00",
                        "is_sample": True,
                    },
                )
            if day_idx >= 16:
                self.log_med_event(
                    user_id,
                    {
                        "regimen_id": m3["id"],
                        "med_name": m3["name"],
                        "dose": m3["dose"],
                        "schedule_slot": "bedtime",
                        "local_date": ds,
                        "taken_at": f"{ds}T22:00",
                        "is_sample": True,
                    },
                )

            # Intervention check-ins for playbook & active experiment
            if day_idx >= 0:
                self.upsert_intervention_checkin(
                    user_id,
                    i_play["id"],
                    local_date=ds,
                    status="missed" if late_caffeine else "done",
                    source="auto",
                    is_sample=True,
                )
            if day_idx >= 24:
                self.upsert_intervention_checkin(
                    user_id,
                    i_test["id"],
                    local_date=ds,
                    status="done" if did_walk else "missed",
                    source="auto",
                    is_sample=True,
                )

        return {"entries": entries_count, "vitals": vitals_count}
