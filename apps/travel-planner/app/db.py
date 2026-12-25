from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from app.tz import infer_destination_tz, validate_tz

STAGES: tuple[str, ...] = ("destinations", "flights", "accommodations", "schedule")


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def current_month_prefix() -> str:
    return datetime.now(UTC).strftime("%Y-%m")


# Paid Gemini API rates per 1M tokens: (input, output_incl_thinking, cache_read)
MODEL_PRICING_PER_1M: tuple[tuple[str, tuple[float, float, float]], ...] = (
    ("gemini-4-carbon", (4.00, 20.00, 0.20)),
    ("gemini-4-neon", (3.00, 15.00, 0.15)),
    ("gemini-helium", (1.50, 7.50, 0.075)),
    ("gemini-4-helium", (1.50, 7.50, 0.075)),
    ("gemini-4-hydrogen", (1.50, 7.50, 0.075)),
    ("gemini-3.8-flash", (1.50, 7.50, 0.15)),
)
DEFAULT_PRICING_PER_1M: tuple[float, float, float] = (3.00, 15.00, 0.15)


def estimate_turn_cost_usd(
    model: str,
    input_tokens: int,
    output_tokens: int,
    cache_read_tokens: int,
) -> float:
    m = (model or "").lower()
    in_rate, out_rate, cache_rate = DEFAULT_PRICING_PER_1M
    for prefix, rates in MODEL_PRICING_PER_1M:
        if prefix in m:
            in_rate, out_rate, cache_rate = rates
            break
    return (
        (input_tokens / 1_000_000) * in_rate
        + (output_tokens / 1_000_000) * out_rate
        + (cache_read_tokens / 1_000_000) * cache_rate
    )


SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    email TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL,
    picture TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS trips (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    home_origin TEXT NOT NULL DEFAULT '',
    budget_notes TEXT NOT NULL DEFAULT '',
    current_stage TEXT NOT NULL DEFAULT 'destinations',
    model TEXT NOT NULL DEFAULT '',
    effort TEXT NOT NULL DEFAULT 'high',
    created_by_email TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS trip_members (
    trip_id TEXT NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    email TEXT NOT NULL,
    added_by_email TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    PRIMARY KEY (trip_id, email)
);

CREATE TABLE IF NOT EXISTS trip_legs (
    id TEXT PRIMARY KEY,
    trip_id TEXT NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    position INTEGER NOT NULL DEFAULT 0,
    name TEXT NOT NULL,
    region TEXT NOT NULL DEFAULT '',
    country TEXT NOT NULL DEFAULT '',
    start_date TEXT NOT NULL DEFAULT '',
    end_date TEXT NOT NULL DEFAULT '',
    nights INTEGER NOT NULL DEFAULT 0,
    lat REAL,
    lng REAL,
    timezone TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS artifacts (
    id TEXT PRIMARY KEY,
    trip_id TEXT NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    slug TEXT NOT NULL,
    stage TEXT NOT NULL,
    template_type TEXT NOT NULL,
    title TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    leg_id TEXT NOT NULL DEFAULT '',
    data_json TEXT NOT NULL DEFAULT '{}',
    version INTEGER NOT NULL DEFAULT 1,
    created_by_email TEXT NOT NULL DEFAULT '',
    created_by_name TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (trip_id, slug)
);

CREATE TABLE IF NOT EXISTS artifact_comments (
    id TEXT PRIMARY KEY,
    artifact_id TEXT NOT NULL REFERENCES artifacts(id) ON DELETE CASCADE,
    option_id TEXT NOT NULL DEFAULT '',
    user_email TEXT NOT NULL,
    user_name TEXT NOT NULL DEFAULT '',
    body TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS artifact_approvals (
    artifact_id TEXT NOT NULL REFERENCES artifacts(id) ON DELETE CASCADE,
    option_id TEXT NOT NULL DEFAULT '',
    user_email TEXT NOT NULL,
    user_name TEXT NOT NULL DEFAULT '',
    vote TEXT NOT NULL DEFAULT 'yes',
    approved_at TEXT NOT NULL,
    PRIMARY KEY (artifact_id, option_id, user_email)
);

CREATE TABLE IF NOT EXISTS trip_decisions (
    id TEXT PRIMARY KEY,
    trip_id TEXT NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    stage TEXT NOT NULL,
    leg_id TEXT NOT NULL DEFAULT '',
    artifact_id TEXT NOT NULL DEFAULT '',
    option_id TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    details_json TEXT NOT NULL DEFAULT '{}',
    booking_status TEXT NOT NULL DEFAULT 'decided',
    booking_url TEXT NOT NULL DEFAULT '',
    confirmation_code TEXT NOT NULL DEFAULT '',
    estimated_cost REAL,
    currency TEXT NOT NULL DEFAULT 'USD',
    attachment_filename TEXT NOT NULL DEFAULT '',
    locked_by_email TEXT NOT NULL DEFAULT '',
    locked_by_name TEXT NOT NULL DEFAULT '',
    locked_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS schedule_items (
    id TEXT PRIMARY KEY,
    trip_id TEXT NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    leg_id TEXT NOT NULL DEFAULT '',
    day_date TEXT NOT NULL DEFAULT '',
    day_index INTEGER,
    time_slot TEXT NOT NULL DEFAULT 'anytime',
    start_time TEXT NOT NULL DEFAULT '',
    end_time TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'sight',
    location_name TEXT NOT NULL DEFAULT '',
    address TEXT NOT NULL DEFAULT '',
    lat REAL,
    lng REAL,
    notes TEXT NOT NULL DEFAULT '',
    booking_status TEXT NOT NULL DEFAULT 'idea',
    booking_url TEXT NOT NULL DEFAULT '',
    confirmation_code TEXT NOT NULL DEFAULT '',
    estimated_cost REAL,
    currency TEXT NOT NULL DEFAULT 'USD',
    attachment_filename TEXT NOT NULL DEFAULT '',
    source_artifact_id TEXT NOT NULL DEFAULT '',
    source_option_id TEXT NOT NULL DEFAULT '',
    position INTEGER NOT NULL DEFAULT 0,
    created_by_email TEXT NOT NULL DEFAULT '',
    created_by_name TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS schedule_item_comments (
    id TEXT PRIMARY KEY,
    item_id TEXT NOT NULL REFERENCES schedule_items(id) ON DELETE CASCADE,
    user_email TEXT NOT NULL,
    user_name TEXT NOT NULL DEFAULT '',
    body TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS schedule_item_approvals (
    item_id TEXT NOT NULL REFERENCES schedule_items(id) ON DELETE CASCADE,
    user_email TEXT NOT NULL,
    user_name TEXT NOT NULL DEFAULT '',
    vote TEXT NOT NULL DEFAULT 'yes',
    approved_at TEXT NOT NULL,
    PRIMARY KEY (item_id, user_email)
);

CREATE TABLE IF NOT EXISTS turns (
    id TEXT PRIMARY KEY,
    trip_id TEXT NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    user_email TEXT NOT NULL,
    user_name TEXT NOT NULL DEFAULT '',
    auth_mode TEXT NOT NULL DEFAULT 'api_key',
    stage_context TEXT NOT NULL DEFAULT 'destinations',
    user_prompt TEXT NOT NULL,
    attachments_json TEXT NOT NULL DEFAULT '[]',
    response_md TEXT NOT NULL DEFAULT '',
    steps_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'RUNNING',
    error TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    effort TEXT NOT NULL DEFAULT '',
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    thinking_tokens INTEGER NOT NULL DEFAULT 0,
    cache_read_tokens INTEGER NOT NULL DEFAULT 0,
    duration_seconds REAL NOT NULL DEFAULT 0.0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS trip_agent_sessions (
    trip_id TEXT NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    agy_conversation_id TEXT NOT NULL DEFAULT '',
    last_synced_seq INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (trip_id, user_id)
);

CREATE TABLE IF NOT EXISTS uploads (
    id TEXT PRIMARY KEY,
    trip_id TEXT NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    uploaded_by_email TEXT NOT NULL DEFAULT '',
    uploaded_by_name TEXT NOT NULL DEFAULT '',
    filename TEXT NOT NULL,
    original_name TEXT NOT NULL,
    mime_type TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    offline_include INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS pending_plan_updates (
    id TEXT PRIMARY KEY,
    trip_id TEXT NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    turn_id TEXT NOT NULL DEFAULT '',
    proposed_by_email TEXT NOT NULL,
    proposed_by_name TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    resolved_at TEXT NOT NULL DEFAULT '',
    resolved_by_email TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_trip_members_email ON trip_members(email);
CREATE INDEX IF NOT EXISTS idx_trip_legs_trip ON trip_legs(trip_id, position ASC);
CREATE INDEX IF NOT EXISTS idx_artifacts_trip ON artifacts(trip_id, stage, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_artifact_comments_art ON artifact_comments(artifact_id, created_at ASC);
CREATE INDEX IF NOT EXISTS idx_artifact_approvals_art ON artifact_approvals(artifact_id);
CREATE INDEX IF NOT EXISTS idx_decisions_trip ON trip_decisions(trip_id, stage, locked_at ASC);
CREATE INDEX IF NOT EXISTS idx_schedule_trip ON schedule_items(trip_id, day_date ASC, day_index ASC, position ASC);
CREATE INDEX IF NOT EXISTS idx_turns_trip ON turns(trip_id, seq ASC);
CREATE INDEX IF NOT EXISTS idx_turns_user_date ON turns(user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_uploads_trip ON uploads(trip_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_pending_updates_trip ON pending_plan_updates(trip_id, status, created_at ASC);
"""


def _norm_email(email: str) -> str:
    return (email or "").strip().lower()


def _safe_float_or_none(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


class Database:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.executescript(SCHEMA)
            self._migrate(conn)

    @staticmethod
    def _migrate(conn: sqlite3.Connection) -> None:
        migrations = (
            ("artifact_approvals", "vote", "TEXT NOT NULL DEFAULT 'yes'"),
            ("schedule_item_approvals", "vote", "TEXT NOT NULL DEFAULT 'yes'"),
            ("trip_legs", "timezone", "TEXT NOT NULL DEFAULT ''"),
        )
        for table, column, col_def in migrations:
            existing = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
            if column not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {col_def}")

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=30.0)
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

    # ── Users ────────────────────────────────────────────────────────────

    def upsert_user(self, *, email: str, name: str, role: str, picture: str = "") -> dict[str, Any]:
        email = _norm_email(email)
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
            if row:
                conn.execute(
                    "UPDATE users SET name = ?, role = ?, picture = ? WHERE id = ?",
                    (name or row["name"], role, picture or row["picture"], row["id"]),
                )
                updated = conn.execute("SELECT * FROM users WHERE id = ?", (row["id"],)).fetchone()
                return dict(updated)
            user_id = uuid.uuid4().hex[:12]
            now = utc_now()
            conn.execute(
                "INSERT INTO users (id, email, name, role, picture, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (user_id, email, name or email.split("@")[0], role, picture, now),
            )
            created = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return dict(created)

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return dict(row) if row else None

    def list_users_by_email(self) -> dict[str, dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM users").fetchall()
            return {r["email"]: dict(r) for r in rows}

    # ── Trips & Per-Trip Access ──────────────────────────────────────────

    def _hydrate_trip_summary(self, conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
        trip = dict(row)
        tid = trip["id"]
        members = conn.execute(
            """
            SELECT tm.email, tm.created_at,
                   COALESCE(u.name, '') AS name,
                   COALESCE(u.picture, '') AS picture,
                   COALESCE(u.role, 'member') AS known_role
            FROM trip_members tm
            LEFT JOIN users u ON u.email = tm.email
            WHERE tm.trip_id = ?
            ORDER BY tm.email ASC
            """,
            (tid,),
        ).fetchall()
        trip["members"] = [dict(m) for m in members]
        legs = conn.execute(
            "SELECT id, name, country, start_date, end_date, nights FROM trip_legs WHERE trip_id = ? ORDER BY position ASC",
            (tid,),
        ).fetchall()
        trip["legs_preview"] = [dict(leg) for leg in legs]
        decisions = conn.execute(
            "SELECT stage, COUNT(*) AS cnt FROM trip_decisions WHERE trip_id = ? GROUP BY stage",
            (tid,),
        ).fetchall()
        trip["decision_counts"] = {r["stage"]: int(r["cnt"]) for r in decisions}
        trip["turn_count"] = int(
            conn.execute("SELECT COUNT(*) FROM turns WHERE trip_id = ?", (tid,)).fetchone()[0]
        )
        trip["artifact_count"] = int(
            conn.execute("SELECT COUNT(*) FROM artifacts WHERE trip_id = ?", (tid,)).fetchone()[0]
        )
        return trip

    def list_trips_for_user(self, *, email: str, role: str) -> list[dict[str, Any]]:
        email = _norm_email(email)
        with self.connect() as conn:
            if role == "admin":
                rows = conn.execute("SELECT * FROM trips ORDER BY updated_at DESC").fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT t.*
                    FROM trips t
                    JOIN trip_members tm ON tm.trip_id = t.id
                    WHERE tm.email = ?
                    ORDER BY t.updated_at DESC
                    """,
                    (email,),
                ).fetchall()
            return [self._hydrate_trip_summary(conn, r) for r in rows]

    def user_can_access_trip(self, trip_id: str, *, email: str, role: str) -> bool:
        email = _norm_email(email)
        with self.connect() as conn:
            exists = conn.execute("SELECT 1 FROM trips WHERE id = ?", (trip_id,)).fetchone()
            if not exists:
                return False
            if role == "admin":
                return True
            row = conn.execute(
                "SELECT 1 FROM trip_members WHERE trip_id = ? AND email = ?",
                (trip_id, email),
            ).fetchone()
            return row is not None

    def get_trip(self, trip_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM trips WHERE id = ?", (trip_id,)).fetchone()
            return self._hydrate_trip_summary(conn, row) if row else None

    def create_trip(
        self,
        *,
        title: str,
        description: str = "",
        home_origin: str = "",
        budget_notes: str = "",
        current_stage: str = "destinations",
        model: str = "",
        effort: str = "high",
        created_by_email: str,
        member_emails: list[str] | None = None,
    ) -> dict[str, Any]:
        trip_id = uuid.uuid4().hex[:12]
        now = utc_now()
        stage = current_stage if current_stage in STAGES else "destinations"
        creator = _norm_email(created_by_email)
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO trips (
                    id, title, description, home_origin, budget_notes,
                    current_stage, model, effort, created_by_email, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    trip_id,
                    title.strip() or "Untitled Trip",
                    description.strip(),
                    home_origin.strip(),
                    budget_notes.strip(),
                    stage,
                    model,
                    effort,
                    creator,
                    now,
                    now,
                ),
            )
            cleaned = sorted({_norm_email(e) for e in (member_emails or []) if _norm_email(e)})
            for em in cleaned:
                conn.execute(
                    "INSERT OR IGNORE INTO trip_members (trip_id, email, added_by_email, created_at) VALUES (?, ?, ?, ?)",
                    (trip_id, em, creator, now),
                )
            row = conn.execute("SELECT * FROM trips WHERE id = ?", (trip_id,)).fetchone()
            return self._hydrate_trip_summary(conn, row)

    def update_trip(
        self,
        trip_id: str,
        *,
        title: str | None = None,
        description: str | None = None,
        home_origin: str | None = None,
        budget_notes: str | None = None,
        current_stage: str | None = None,
        model: str | None = None,
        effort: str | None = None,
        member_emails: list[str] | None = None,
        updated_by_email: str = "",
    ) -> dict[str, Any] | None:
        now = utc_now()
        updates: dict[str, Any] = {}
        if title is not None:
            updates["title"] = title.strip() or "Untitled Trip"
        if description is not None:
            updates["description"] = description.strip()
        if home_origin is not None:
            updates["home_origin"] = home_origin.strip()
        if budget_notes is not None:
            updates["budget_notes"] = budget_notes.strip()
        if current_stage is not None and current_stage in STAGES:
            updates["current_stage"] = current_stage
        if model is not None:
            updates["model"] = model
        if effort is not None:
            updates["effort"] = effort

        with self.connect() as conn:
            exists = conn.execute("SELECT 1 FROM trips WHERE id = ?", (trip_id,)).fetchone()
            if not exists:
                return None
            updates["updated_at"] = now
            cols = ", ".join(f"{k} = ?" for k in updates)
            conn.execute(f"UPDATE trips SET {cols} WHERE id = ?", [*updates.values(), trip_id])
            if member_emails is not None:
                cleaned = sorted({_norm_email(e) for e in member_emails if _norm_email(e)})
                conn.execute("DELETE FROM trip_members WHERE trip_id = ?", (trip_id,))
                adder = _norm_email(updated_by_email)
                for em in cleaned:
                    conn.execute(
                        "INSERT OR IGNORE INTO trip_members (trip_id, email, added_by_email, created_at) VALUES (?, ?, ?, ?)",
                        (trip_id, em, adder, now),
                    )
            row = conn.execute("SELECT * FROM trips WHERE id = ?", (trip_id,)).fetchone()
            return self._hydrate_trip_summary(conn, row) if row else None

    def delete_trip(self, trip_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM trips WHERE id = ?", (trip_id,))
            return cur.rowcount > 0

    def touch_trip(self, trip_id: str) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE trips SET updated_at = ? WHERE id = ?", (utc_now(), trip_id))

    # ── Trip Legs (Multi-city / Multi-stop) ──────────────────────────────

    def list_legs(self, trip_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM trip_legs WHERE trip_id = ? ORDER BY position ASC, created_at ASC",
                (trip_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def create_leg(
        self,
        trip_id: str,
        *,
        name: str,
        region: str = "",
        country: str = "",
        start_date: str = "",
        end_date: str = "",
        nights: int = 0,
        lat: float | None = None,
        lng: float | None = None,
        timezone: str = "",
        notes: str = "",
        position: int | None = None,
    ) -> dict[str, Any]:
        leg_id = uuid.uuid4().hex[:12]
        now = utc_now()
        eff_tz = validate_tz(timezone) or infer_destination_tz(name, region, country)
        with self.connect() as conn:
            if position is None:
                max_pos = conn.execute(
                    "SELECT COALESCE(MAX(position), -1) FROM trip_legs WHERE trip_id = ?",
                    (trip_id,),
                ).fetchone()[0]
                position = int(max_pos) + 1
            conn.execute(
                """
                INSERT INTO trip_legs (
                    id, trip_id, position, name, region, country,
                    start_date, end_date, nights, lat, lng, timezone, notes, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    leg_id,
                    trip_id,
                    position,
                    name.strip() or "Stop",
                    region.strip(),
                    country.strip(),
                    start_date.strip(),
                    end_date.strip(),
                    max(0, int(nights or 0)),
                    _safe_float_or_none(lat),
                    _safe_float_or_none(lng),
                    eff_tz,
                    notes.strip(),
                    now,
                    now,
                ),
            )
            conn.execute("UPDATE trips SET updated_at = ? WHERE id = ?", (now, trip_id))
            row = conn.execute("SELECT * FROM trip_legs WHERE id = ?", (leg_id,)).fetchone()
            return dict(row)

    def replace_legs(self, trip_id: str, legs_specs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        now = utc_now()
        created: list[dict[str, Any]] = []
        with self.connect() as conn:
            conn.execute("DELETE FROM trip_legs WHERE trip_id = ?", (trip_id,))
            for idx, spec in enumerate(legs_specs):
                leg_id = uuid.uuid4().hex[:12]
                l_name = str(spec.get("name") or f"Stop {idx + 1}").strip()
                l_region = str(spec.get("region") or "").strip()
                l_country = str(spec.get("country") or "").strip()
                l_tz = validate_tz(str(spec.get("timezone") or "")) or infer_destination_tz(
                    l_name, l_region, l_country
                )
                conn.execute(
                    """
                    INSERT INTO trip_legs (
                        id, trip_id, position, name, region, country,
                        start_date, end_date, nights, lat, lng, timezone, notes, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        leg_id,
                        trip_id,
                        idx,
                        l_name,
                        l_region,
                        l_country,
                        str(spec.get("start_date") or "").strip(),
                        str(spec.get("end_date") or "").strip(),
                        max(0, int(spec.get("nights") or 0)),
                        _safe_float_or_none(spec.get("lat")),
                        _safe_float_or_none(spec.get("lng")),
                        l_tz,
                        str(spec.get("notes") or "").strip(),
                        now,
                        now,
                    ),
                )
                row = conn.execute("SELECT * FROM trip_legs WHERE id = ?", (leg_id,)).fetchone()
                created.append(dict(row))
            conn.execute("UPDATE trips SET updated_at = ? WHERE id = ?", (now, trip_id))
        return created

    def update_leg(self, trip_id: str, leg_id: str, **fields: Any) -> dict[str, Any] | None:
        allowed = {
            "position",
            "name",
            "region",
            "country",
            "start_date",
            "end_date",
            "nights",
            "lat",
            "lng",
            "timezone",
            "notes",
        }
        updates: dict[str, Any] = {}
        for k, v in fields.items():
            if k not in allowed or v is None:
                continue
            if k in {"lat", "lng"}:
                updates[k] = _safe_float_or_none(v)
            elif k in {"position", "nights"}:
                updates[k] = max(0, int(v))
            elif k == "timezone":
                raw_tz = str(v).strip()
                updates[k] = validate_tz(raw_tz) or ""
            else:
                updates[k] = str(v).strip()
        if not updates:
            with self.connect() as conn:
                row = conn.execute(
                    "SELECT * FROM trip_legs WHERE id = ? AND trip_id = ?",
                    (leg_id, trip_id),
                ).fetchone()
                return dict(row) if row else None
        now = utc_now()
        updates["updated_at"] = now
        cols = ", ".join(f"{k} = ?" for k in updates)
        with self.connect() as conn:
            conn.execute(
                f"UPDATE trip_legs SET {cols} WHERE id = ? AND trip_id = ?",
                [*updates.values(), leg_id, trip_id],
            )
            conn.execute("UPDATE trips SET updated_at = ? WHERE id = ?", (now, trip_id))
            row = conn.execute(
                "SELECT * FROM trip_legs WHERE id = ? AND trip_id = ?",
                (leg_id, trip_id),
            ).fetchone()
            return dict(row) if row else None

    def delete_leg(self, trip_id: str, leg_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM trip_legs WHERE id = ? AND trip_id = ?", (leg_id, trip_id))
            if cur.rowcount > 0:
                conn.execute("UPDATE trips SET updated_at = ? WHERE id = ?", (utc_now(), trip_id))
                return True
            return False

    def reorder_legs(self, trip_id: str, leg_ids: list[str]) -> list[dict[str, Any]]:
        now = utc_now()
        with self.connect() as conn:
            existing = [
                str(r["id"])
                for r in conn.execute(
                    "SELECT id FROM trip_legs WHERE trip_id = ? ORDER BY position ASC, created_at ASC",
                    (trip_id,),
                ).fetchall()
            ]
            seen: set[str] = set()
            ordered: list[str] = []
            for lid in leg_ids:
                if lid in existing and lid not in seen:
                    seen.add(lid)
                    ordered.append(lid)
            for lid in existing:
                if lid not in seen:
                    ordered.append(lid)
            for pos, lid in enumerate(ordered):
                conn.execute(
                    "UPDATE trip_legs SET position = ?, updated_at = ? WHERE id = ? AND trip_id = ?",
                    (pos, now, lid, trip_id),
                )
            conn.execute("UPDATE trips SET updated_at = ? WHERE id = ?", (now, trip_id))
            rows = conn.execute(
                "SELECT * FROM trip_legs WHERE trip_id = ? ORDER BY position ASC, created_at ASC",
                (trip_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    # ── Artifacts, Comments & Approvals ──────────────────────────────────

    def _hydrate_artifact(self, conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
        art = dict(row)
        art["data"] = json.loads(art.pop("data_json") or "{}")
        comments = conn.execute(
            "SELECT * FROM artifact_comments WHERE artifact_id = ? ORDER BY created_at ASC, rowid ASC",
            (art["id"],),
        ).fetchall()
        approvals = conn.execute(
            "SELECT * FROM artifact_approvals WHERE artifact_id = ? ORDER BY approved_at ASC",
            (art["id"],),
        ).fetchall()
        art["comments"] = [dict(c) for c in comments]
        art["approvals"] = [dict(a) for a in approvals]
        return art

    def list_artifacts(self, trip_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM artifacts WHERE trip_id = ? ORDER BY updated_at DESC, created_at DESC",
                (trip_id,),
            ).fetchall()
            return [self._hydrate_artifact(conn, r) for r in rows]

    def get_artifact(self, trip_id: str, artifact_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM artifacts WHERE id = ? AND trip_id = ?",
                (artifact_id, trip_id),
            ).fetchone()
            return self._hydrate_artifact(conn, row) if row else None

    def get_artifact_by_slug(self, trip_id: str, slug: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM artifacts WHERE slug = ? AND trip_id = ?",
                (slug, trip_id),
            ).fetchone()
            return self._hydrate_artifact(conn, row) if row else None

    def upsert_artifact(
        self,
        *,
        trip_id: str,
        slug: str,
        stage: str,
        template_type: str,
        title: str,
        summary: str,
        data: dict[str, Any],
        leg_id: str = "",
        created_by_email: str = "",
        created_by_name: str = "",
    ) -> dict[str, Any]:
        now = utc_now()
        stage_clean = stage if stage in STAGES else "destinations"
        data_json = json.dumps(data, ensure_ascii=False)
        with self.connect() as conn:
            existing = conn.execute(
                "SELECT * FROM artifacts WHERE trip_id = ? AND slug = ?",
                (trip_id, slug),
            ).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE artifacts
                    SET stage = ?, template_type = ?, title = ?, summary = ?,
                        leg_id = ?, data_json = ?, version = version + 1, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        stage_clean,
                        template_type,
                        title.strip() or existing["title"],
                        summary.strip(),
                        leg_id if leg_id is not None else existing["leg_id"],
                        data_json,
                        now,
                        existing["id"],
                    ),
                )
                art_id = existing["id"]
            else:
                art_id = uuid.uuid4().hex[:12]
                conn.execute(
                    """
                    INSERT INTO artifacts (
                        id, trip_id, slug, stage, template_type, title, summary, leg_id,
                        data_json, version, created_by_email, created_by_name, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)
                    """,
                    (
                        art_id,
                        trip_id,
                        slug,
                        stage_clean,
                        template_type,
                        title.strip() or slug,
                        summary.strip(),
                        leg_id or "",
                        data_json,
                        _norm_email(created_by_email),
                        created_by_name.strip(),
                        now,
                        now,
                    ),
                )
            conn.execute("UPDATE trips SET updated_at = ? WHERE id = ?", (now, trip_id))
            row = conn.execute("SELECT * FROM artifacts WHERE id = ?", (art_id,)).fetchone()
            return self._hydrate_artifact(conn, row)

    def update_artifact_data(
        self,
        trip_id: str,
        artifact_id: str,
        *,
        title: str | None = None,
        summary: str | None = None,
        leg_id: str | None = None,
        data: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        now = utc_now()
        with self.connect() as conn:
            existing = conn.execute(
                "SELECT * FROM artifacts WHERE id = ? AND trip_id = ?",
                (artifact_id, trip_id),
            ).fetchone()
            if not existing:
                return None
            new_title = title.strip() if title is not None and title.strip() else existing["title"]
            new_summary = summary.strip() if summary is not None else existing["summary"]
            new_leg = leg_id if leg_id is not None else existing["leg_id"]
            new_json = json.dumps(data, ensure_ascii=False) if data is not None else existing["data_json"]
            conn.execute(
                """
                UPDATE artifacts
                SET title = ?, summary = ?, leg_id = ?, data_json = ?,
                    version = version + 1, updated_at = ?
                WHERE id = ?
                """,
                (new_title, new_summary, new_leg, new_json, now, artifact_id),
            )
            conn.execute("UPDATE trips SET updated_at = ? WHERE id = ?", (now, trip_id))
            row = conn.execute("SELECT * FROM artifacts WHERE id = ?", (artifact_id,)).fetchone()
            return self._hydrate_artifact(conn, row)

    def delete_artifact(self, trip_id: str, artifact_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM artifacts WHERE id = ? AND trip_id = ?",
                (artifact_id, trip_id),
            ).fetchone()
            if not row:
                return None
            conn.execute("DELETE FROM artifacts WHERE id = ?", (artifact_id,))
            conn.execute("UPDATE trips SET updated_at = ? WHERE id = ?", (utc_now(), trip_id))
            return dict(row)

    def add_artifact_comment(
        self,
        *,
        artifact_id: str,
        option_id: str,
        user_email: str,
        user_name: str,
        body: str,
    ) -> dict[str, Any]:
        cid = uuid.uuid4().hex[:12]
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO artifact_comments (id, artifact_id, option_id, user_email, user_name, body, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (cid, artifact_id, (option_id or "").strip(), _norm_email(user_email), user_name.strip(), body.strip(), now),
            )
            row = conn.execute("SELECT * FROM artifact_comments WHERE id = ?", (cid,)).fetchone()
            return dict(row)

    def delete_artifact_comment(
        self,
        *,
        artifact_id: str,
        comment_id: str,
        requester_email: str,
        requester_role: str,
    ) -> bool:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM artifact_comments WHERE id = ? AND artifact_id = ?",
                (comment_id, artifact_id),
            ).fetchone()
            if not row:
                return False
            if requester_role != "admin" and row["user_email"] != _norm_email(requester_email):
                return False
            conn.execute("DELETE FROM artifact_comments WHERE id = ?", (comment_id,))
            return True

    def toggle_artifact_approval(
        self,
        *,
        artifact_id: str,
        option_id: str,
        user_email: str,
        user_name: str,
        vote: str = "yes",
    ) -> tuple[str, list[dict[str, Any]]]:
        email = _norm_email(user_email)
        opt = (option_id or "").strip()
        clean_vote = vote if vote in {"yes", "maybe", "no"} else "yes"
        with self.connect() as conn:
            existing = conn.execute(
                "SELECT vote FROM artifact_approvals WHERE artifact_id = ? AND option_id = ? AND user_email = ?",
                (artifact_id, opt, email),
            ).fetchone()
            if existing and existing["vote"] == clean_vote:
                conn.execute(
                    "DELETE FROM artifact_approvals WHERE artifact_id = ? AND option_id = ? AND user_email = ?",
                    (artifact_id, opt, email),
                )
                active_vote = ""
            elif existing:
                conn.execute(
                    """
                    UPDATE artifact_approvals
                    SET vote = ?, user_name = ?, approved_at = ?
                    WHERE artifact_id = ? AND option_id = ? AND user_email = ?
                    """,
                    (clean_vote, user_name.strip(), utc_now(), artifact_id, opt, email),
                )
                active_vote = clean_vote
            else:
                conn.execute(
                    """
                    INSERT INTO artifact_approvals (artifact_id, option_id, user_email, user_name, vote, approved_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (artifact_id, opt, email, user_name.strip(), clean_vote, utc_now()),
                )
                active_vote = clean_vote
            rows = conn.execute(
                "SELECT * FROM artifact_approvals WHERE artifact_id = ? ORDER BY approved_at ASC",
                (artifact_id,),
            ).fetchall()
            return active_vote, [dict(r) for r in rows]

    # ── Canonical Decisions ──────────────────────────────────────────────

    def list_decisions(self, trip_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM trip_decisions WHERE trip_id = ? ORDER BY stage ASC, locked_at ASC",
                (trip_id,),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["details"] = json.loads(d.pop("details_json") or "{}")
                out.append(d)
            return out

    def create_decision(
        self,
        *,
        trip_id: str,
        stage: str,
        title: str,
        summary: str = "",
        leg_id: str = "",
        artifact_id: str = "",
        option_id: str = "",
        details: dict[str, Any] | None = None,
        booking_status: str = "decided",
        booking_url: str = "",
        confirmation_code: str = "",
        estimated_cost: float | None = None,
        currency: str = "USD",
        attachment_filename: str = "",
        locked_by_email: str = "",
        locked_by_name: str = "",
        replace_same_leg_stage: bool = False,
    ) -> dict[str, Any]:
        dec_id = uuid.uuid4().hex[:12]
        now = utc_now()
        stage_clean = stage if stage in STAGES else "destinations"
        with self.connect() as conn:
            if replace_same_leg_stage:
                if stage_clean == "destinations":
                    conn.execute(
                        "DELETE FROM trip_decisions WHERE trip_id = ? AND stage = 'destinations'",
                        (trip_id,),
                    )
                elif stage_clean == "accommodations" and leg_id:
                    conn.execute(
                        "DELETE FROM trip_decisions WHERE trip_id = ? AND stage = 'accommodations' AND leg_id = ?",
                        (trip_id, leg_id),
                    )
            conn.execute(
                """
                INSERT INTO trip_decisions (
                    id, trip_id, stage, leg_id, artifact_id, option_id, title, summary,
                    details_json, booking_status, booking_url, confirmation_code,
                    estimated_cost, currency, attachment_filename,
                    locked_by_email, locked_by_name, locked_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    dec_id,
                    trip_id,
                    stage_clean,
                    (leg_id or "").strip(),
                    (artifact_id or "").strip(),
                    (option_id or "").strip(),
                    title.strip() or "Decision",
                    summary.strip(),
                    json.dumps(details or {}, ensure_ascii=False),
                    booking_status if booking_status in {"decided", "to_book", "booked"} else "decided",
                    booking_url.strip(),
                    confirmation_code.strip(),
                    _safe_float_or_none(estimated_cost),
                    (currency or "USD").strip().upper()[:8] or "USD",
                    attachment_filename.strip(),
                    _norm_email(locked_by_email),
                    locked_by_name.strip(),
                    now,
                    now,
                ),
            )
            conn.execute("UPDATE trips SET updated_at = ? WHERE id = ?", (now, trip_id))
            row = conn.execute("SELECT * FROM trip_decisions WHERE id = ?", (dec_id,)).fetchone()
            d = dict(row)
            d["details"] = json.loads(d.pop("details_json") or "{}")
            return d

    def update_decision(self, trip_id: str, decision_id: str, **fields: Any) -> dict[str, Any] | None:
        allowed = {
            "leg_id",
            "title",
            "summary",
            "details",
            "booking_status",
            "booking_url",
            "confirmation_code",
            "estimated_cost",
            "currency",
            "attachment_filename",
        }
        updates: dict[str, Any] = {}
        for k, v in fields.items():
            if k not in allowed or v is None:
                continue
            if k == "details":
                updates["details_json"] = json.dumps(v, ensure_ascii=False)
            elif k == "estimated_cost":
                updates["estimated_cost"] = _safe_float_or_none(v)
            elif k == "booking_status":
                if v in {"decided", "to_book", "booked"}:
                    updates["booking_status"] = v
            elif k == "currency":
                updates["currency"] = str(v).strip().upper()[:8] or "USD"
            else:
                updates[k] = str(v).strip()
        if not updates:
            with self.connect() as conn:
                row = conn.execute(
                    "SELECT * FROM trip_decisions WHERE id = ? AND trip_id = ?",
                    (decision_id, trip_id),
                ).fetchone()
                if not row:
                    return None
                d = dict(row)
                d["details"] = json.loads(d.pop("details_json") or "{}")
                return d
        now = utc_now()
        updates["updated_at"] = now
        cols = ", ".join(f"{k} = ?" for k in updates)
        with self.connect() as conn:
            conn.execute(
                f"UPDATE trip_decisions SET {cols} WHERE id = ? AND trip_id = ?",
                [*updates.values(), decision_id, trip_id],
            )
            conn.execute("UPDATE trips SET updated_at = ? WHERE id = ?", (now, trip_id))
            row = conn.execute(
                "SELECT * FROM trip_decisions WHERE id = ? AND trip_id = ?",
                (decision_id, trip_id),
            ).fetchone()
            if not row:
                return None
            d = dict(row)
            d["details"] = json.loads(d.pop("details_json") or "{}")
            return d

    def delete_decision(self, trip_id: str, decision_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM trip_decisions WHERE id = ? AND trip_id = ?",
                (decision_id, trip_id),
            )
            if cur.rowcount > 0:
                conn.execute("UPDATE trips SET updated_at = ? WHERE id = ?", (utc_now(), trip_id))
                return True
            return False

    # ── Schedule Items & Ideas Pool ──────────────────────────────────────

    def _hydrate_schedule_item(self, conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        comments = conn.execute(
            "SELECT * FROM schedule_item_comments WHERE item_id = ? ORDER BY created_at ASC, rowid ASC",
            (item["id"],),
        ).fetchall()
        approvals = conn.execute(
            "SELECT * FROM schedule_item_approvals WHERE item_id = ? ORDER BY approved_at ASC",
            (item["id"],),
        ).fetchall()
        item["comments"] = [dict(c) for c in comments]
        item["approvals"] = [dict(a) for a in approvals]
        return item

    @staticmethod
    def _default_schedule_position(time_slot: str, start_time: str) -> int:
        slot_rank = {
            "morning": 1,
            "afternoon": 2,
            "evening": 3,
            "dinner": 4,
            "anytime": 5,
        }.get((time_slot or "anytime").strip().lower(), 5)
        st = (start_time or "").strip()
        minutes = 9999
        if len(st) >= 5 and st[2] == ":" and st[:2].isdigit() and st[3:5].isdigit():
            hh, mm = int(st[:2]), int(st[3:5])
            if 0 <= hh <= 23 and 0 <= mm <= 59:
                minutes = hh * 60 + mm
        return slot_rank * 10000 + minutes

    def list_schedule_items(self, trip_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM schedule_items
                WHERE trip_id = ?
                ORDER BY
                    CASE WHEN day_date = '' AND day_index IS NULL THEN 1 ELSE 0 END ASC,
                    day_date ASC,
                    COALESCE(day_index, 9999) ASC,
                    position ASC,
                    CASE time_slot
                        WHEN 'morning' THEN 1
                        WHEN 'afternoon' THEN 2
                        WHEN 'evening' THEN 3
                        WHEN 'dinner' THEN 4
                        ELSE 5
                    END ASC,
                    start_time ASC,
                    created_at ASC
                """,
                (trip_id,),
            ).fetchall()
            return [self._hydrate_schedule_item(conn, r) for r in rows]

    def get_schedule_item(self, trip_id: str, item_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM schedule_items WHERE id = ? AND trip_id = ?",
                (item_id, trip_id),
            ).fetchone()
            return self._hydrate_schedule_item(conn, row) if row else None

    def create_schedule_item(
        self,
        *,
        trip_id: str,
        title: str,
        leg_id: str = "",
        day_date: str = "",
        day_index: int | None = None,
        time_slot: str = "anytime",
        start_time: str = "",
        end_time: str = "",
        category: str = "sight",
        location_name: str = "",
        address: str = "",
        lat: float | None = None,
        lng: float | None = None,
        notes: str = "",
        booking_status: str = "idea",
        booking_url: str = "",
        confirmation_code: str = "",
        estimated_cost: float | None = None,
        currency: str = "USD",
        attachment_filename: str = "",
        source_artifact_id: str = "",
        source_option_id: str = "",
        created_by_email: str = "",
        created_by_name: str = "",
    ) -> dict[str, Any]:
        item_id = uuid.uuid4().hex[:12]
        now = utc_now()
        slot = time_slot if time_slot in {"morning", "afternoon", "evening", "dinner", "anytime"} else "anytime"
        bstatus = booking_status if booking_status in {"idea", "to_book", "booked"} else "idea"
        with self.connect() as conn:
            default_pos = self._default_schedule_position(slot, start_time)
            conn.execute(
                """
                INSERT INTO schedule_items (
                    id, trip_id, leg_id, day_date, day_index, time_slot, start_time, end_time,
                    title, category, location_name, address, lat, lng, notes,
                    booking_status, booking_url, confirmation_code, estimated_cost, currency,
                    attachment_filename, source_artifact_id, source_option_id, position,
                    created_by_email, created_by_name, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item_id,
                    trip_id,
                    (leg_id or "").strip(),
                    (day_date or "").strip(),
                    int(day_index) if day_index is not None else None,
                    slot,
                    (start_time or "").strip(),
                    (end_time or "").strip(),
                    title.strip() or "Activity",
                    (category or "sight").strip().lower(),
                    (location_name or "").strip(),
                    (address or "").strip(),
                    _safe_float_or_none(lat),
                    _safe_float_or_none(lng),
                    (notes or "").strip(),
                    bstatus,
                    (booking_url or "").strip(),
                    (confirmation_code or "").strip(),
                    _safe_float_or_none(estimated_cost),
                    (currency or "USD").strip().upper()[:8] or "USD",
                    (attachment_filename or "").strip(),
                    (source_artifact_id or "").strip(),
                    (source_option_id or "").strip(),
                    default_pos,
                    _norm_email(created_by_email),
                    created_by_name.strip(),
                    now,
                    now,
                ),
            )
            conn.execute("UPDATE trips SET updated_at = ? WHERE id = ?", (now, trip_id))
            row = conn.execute("SELECT * FROM schedule_items WHERE id = ?", (item_id,)).fetchone()
            return self._hydrate_schedule_item(conn, row)

    def update_schedule_item(
        self,
        trip_id: str,
        item_id: str,
        **fields: Any,
    ) -> dict[str, Any] | None:
        allowed = {
            "leg_id",
            "day_date",
            "day_index",
            "time_slot",
            "start_time",
            "end_time",
            "title",
            "category",
            "location_name",
            "address",
            "lat",
            "lng",
            "notes",
            "booking_status",
            "booking_url",
            "confirmation_code",
            "estimated_cost",
            "currency",
            "attachment_filename",
            "position",
        }
        updates: dict[str, Any] = {}
        for k, v in fields.items():
            if k not in allowed:
                continue
            if k == "day_index":
                updates[k] = int(v) if v is not None else None
            elif v is None and k not in {"estimated_cost", "lat", "lng"}:
                continue
            elif k in {"lat", "lng", "estimated_cost"}:
                updates[k] = _safe_float_or_none(v)
            elif k == "position":
                updates[k] = max(0, int(v))
            elif k == "time_slot":
                if v in {"morning", "afternoon", "evening", "dinner", "anytime"}:
                    updates[k] = v
            elif k == "booking_status":
                if v in {"idea", "to_book", "booked"}:
                    updates[k] = v
            elif k == "currency":
                updates[k] = str(v).strip().upper()[:8] or "USD"
            else:
                updates[k] = str(v).strip()

        if not updates:
            return self.get_schedule_item(trip_id, item_id)

        now = utc_now()
        updates["updated_at"] = now
        cols = ", ".join(f"{k} = ?" for k in updates)
        with self.connect() as conn:
            conn.execute(
                f"UPDATE schedule_items SET {cols} WHERE id = ? AND trip_id = ?",
                [*updates.values(), item_id, trip_id],
            )
            conn.execute("UPDATE trips SET updated_at = ? WHERE id = ?", (now, trip_id))
            row = conn.execute(
                "SELECT * FROM schedule_items WHERE id = ? AND trip_id = ?",
                (item_id, trip_id),
            ).fetchone()
            return self._hydrate_schedule_item(conn, row) if row else None

    def delete_schedule_item(self, trip_id: str, item_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM schedule_items WHERE id = ? AND trip_id = ?",
                (item_id, trip_id),
            )
            if cur.rowcount > 0:
                conn.execute("UPDATE trips SET updated_at = ? WHERE id = ?", (utc_now(), trip_id))
                return True
            return False

    def reorder_schedule_items(self, trip_id: str, item_ids: list[str]) -> int:
        now = utc_now()
        updated = 0
        with self.connect() as conn:
            for idx, item_id in enumerate(item_ids):
                cur = conn.execute(
                    "UPDATE schedule_items SET position = ?, updated_at = ? WHERE id = ? AND trip_id = ?",
                    ((idx + 1) * 10, now, item_id, trip_id),
                )
                if cur.rowcount > 0:
                    updated += 1
            if updated > 0:
                conn.execute("UPDATE trips SET updated_at = ? WHERE id = ?", (now, trip_id))
        return updated

    def shift_schedule_item_dates(self, trip_id: str, delta_days: int) -> int:
        if delta_days == 0:
            return 0
        now = utc_now()
        shifted = 0
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id, day_date FROM schedule_items WHERE trip_id = ? AND day_date != ''",
                (trip_id,),
            ).fetchall()
            for r in rows:
                raw_date = str(r["day_date"] or "").strip()
                if len(raw_date) != 10:
                    continue
                try:
                    new_date = (date.fromisoformat(raw_date) + timedelta(days=delta_days)).isoformat()
                except ValueError:
                    continue
                conn.execute(
                    "UPDATE schedule_items SET day_date = ?, updated_at = ? WHERE id = ? AND trip_id = ?",
                    (new_date, now, r["id"], trip_id),
                )
                shifted += 1
            if shifted > 0:
                conn.execute("UPDATE trips SET updated_at = ? WHERE id = ?", (now, trip_id))
        return shifted

    def clear_unbooked_day_items(
        self,
        trip_id: str,
        *,
        day_date: str = "",
        day_index: int | None = None,
    ) -> int:
        with self.connect() as conn:
            if day_date:
                cur = conn.execute(
                    "DELETE FROM schedule_items WHERE trip_id = ? AND day_date = ? AND booking_status != 'booked'",
                    (trip_id, day_date),
                )
                return cur.rowcount
            if day_index is not None:
                cur = conn.execute(
                    "DELETE FROM schedule_items WHERE trip_id = ? AND day_index = ? AND booking_status != 'booked'",
                    (trip_id, day_index),
                )
                return cur.rowcount
            return 0

    def add_schedule_comment(
        self,
        *,
        item_id: str,
        user_email: str,
        user_name: str,
        body: str,
    ) -> dict[str, Any]:
        cid = uuid.uuid4().hex[:12]
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO schedule_item_comments (id, item_id, user_email, user_name, body, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (cid, item_id, _norm_email(user_email), user_name.strip(), body.strip(), now),
            )
            row = conn.execute("SELECT * FROM schedule_item_comments WHERE id = ?", (cid,)).fetchone()
            return dict(row)

    def delete_schedule_comment(
        self,
        *,
        item_id: str,
        comment_id: str,
        requester_email: str,
        requester_role: str,
    ) -> bool:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM schedule_item_comments WHERE id = ? AND item_id = ?",
                (comment_id, item_id),
            ).fetchone()
            if not row:
                return False
            if requester_role != "admin" and row["user_email"] != _norm_email(requester_email):
                return False
            conn.execute("DELETE FROM schedule_item_comments WHERE id = ?", (comment_id,))
            return True

    def toggle_schedule_approval(
        self,
        *,
        item_id: str,
        user_email: str,
        user_name: str,
        vote: str = "yes",
    ) -> tuple[str, list[dict[str, Any]]]:
        email = _norm_email(user_email)
        clean_vote = vote if vote in {"yes", "maybe", "no"} else "yes"
        with self.connect() as conn:
            existing = conn.execute(
                "SELECT vote FROM schedule_item_approvals WHERE item_id = ? AND user_email = ?",
                (item_id, email),
            ).fetchone()
            if existing and existing["vote"] == clean_vote:
                conn.execute(
                    "DELETE FROM schedule_item_approvals WHERE item_id = ? AND user_email = ?",
                    (item_id, email),
                )
                active_vote = ""
            elif existing:
                conn.execute(
                    """
                    UPDATE schedule_item_approvals
                    SET vote = ?, user_name = ?, approved_at = ?
                    WHERE item_id = ? AND user_email = ?
                    """,
                    (clean_vote, user_name.strip(), utc_now(), item_id, email),
                )
                active_vote = clean_vote
            else:
                conn.execute(
                    """
                    INSERT INTO schedule_item_approvals (item_id, user_email, user_name, vote, approved_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (item_id, email, user_name.strip(), clean_vote, utc_now()),
                )
                active_vote = clean_vote
            rows = conn.execute(
                "SELECT * FROM schedule_item_approvals WHERE item_id = ? ORDER BY approved_at ASC",
                (item_id,),
            ).fetchall()
            return active_vote, [dict(r) for r in rows]

    # ── Shared Chat Turns & Per-Speaker Agent Sessions ───────────────────

    def list_turns(self, trip_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM turns WHERE trip_id = ? ORDER BY seq ASC, created_at ASC",
                (trip_id,),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["attachments"] = json.loads(d.pop("attachments_json") or "[]")
                d["steps"] = json.loads(d.pop("steps_json") or "[]")
                out.append(d)
            return out

    def create_turn(
        self,
        *,
        trip_id: str,
        user_id: str,
        user_email: str,
        user_name: str,
        auth_mode: str,
        stage_context: str,
        user_prompt: str,
        attachments: list[str],
        model: str,
        effort: str,
    ) -> dict[str, Any]:
        turn_id = uuid.uuid4().hex[:12]
        now = utc_now()
        with self.connect() as conn:
            max_seq = conn.execute(
                "SELECT COALESCE(MAX(seq), 0) FROM turns WHERE trip_id = ?",
                (trip_id,),
            ).fetchone()[0]
            seq = int(max_seq) + 1
            conn.execute(
                """
                INSERT INTO turns (
                    id, trip_id, seq, user_id, user_email, user_name, auth_mode, stage_context,
                    user_prompt, attachments_json, model, effort, status, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'RUNNING', ?)
                """,
                (
                    turn_id,
                    trip_id,
                    seq,
                    user_id,
                    _norm_email(user_email),
                    user_name.strip(),
                    auth_mode,
                    stage_context,
                    user_prompt,
                    json.dumps(attachments),
                    model,
                    effort,
                    now,
                ),
            )
            conn.execute("UPDATE trips SET updated_at = ? WHERE id = ?", (now, trip_id))
            row = conn.execute("SELECT * FROM turns WHERE id = ?", (turn_id,)).fetchone()
            d = dict(row)
            d["attachments"] = attachments
            d["steps"] = []
            return d

    def finish_turn(
        self,
        turn_id: str,
        *,
        status: str,
        response_md: str,
        steps: list[dict[str, Any]],
        error: str = "",
        input_tokens: int = 0,
        output_tokens: int = 0,
        thinking_tokens: int = 0,
        cache_read_tokens: int = 0,
        duration_seconds: float = 0.0,
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE turns
                SET status = ?, response_md = ?, steps_json = ?, error = ?,
                    input_tokens = ?, output_tokens = ?, thinking_tokens = ?,
                    cache_read_tokens = ?, duration_seconds = ?
                WHERE id = ?
                """,
                (
                    status,
                    response_md,
                    json.dumps(steps),
                    error,
                    input_tokens,
                    output_tokens,
                    thinking_tokens,
                    cache_read_tokens,
                    duration_seconds,
                    turn_id,
                ),
            )

    def get_agent_session(self, trip_id: str, user_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM trip_agent_sessions WHERE trip_id = ? AND user_id = ?",
                (trip_id, user_id),
            ).fetchone()
            return dict(row) if row else None

    def upsert_agent_session(
        self,
        trip_id: str,
        user_id: str,
        *,
        agy_conversation_id: str,
        last_synced_seq: int,
    ) -> None:
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO trip_agent_sessions (trip_id, user_id, agy_conversation_id, last_synced_seq, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(trip_id, user_id) DO UPDATE SET
                    agy_conversation_id = excluded.agy_conversation_id,
                    last_synced_seq = excluded.last_synced_seq,
                    updated_at = excluded.updated_at
                """,
                (trip_id, user_id, agy_conversation_id, last_synced_seq, now),
            )

    def turns_after_seq(self, trip_id: str, after_seq: int, *, exclude_turn_id: str = "") -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT seq, user_name, user_email, stage_context, user_prompt, response_md, status
                FROM turns
                WHERE trip_id = ? AND seq > ? AND id != ?
                ORDER BY seq ASC
                """,
                (trip_id, after_seq, exclude_turn_id),
            ).fetchall()
            return [dict(r) for r in rows]

    def session_token_totals(
        self,
        trip_id: str,
        user_id: str,
        *,
        exclude_turn_id: str = "",
    ) -> dict[str, int]:
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT
                    COALESCE(SUM(input_tokens), 0) AS input_tokens,
                    COALESCE(SUM(output_tokens), 0) AS output_tokens,
                    COALESCE(SUM(thinking_tokens), 0) AS thinking_tokens,
                    COALESCE(SUM(cache_read_tokens), 0) AS cache_read_tokens
                FROM turns
                WHERE trip_id = ? AND user_id = ? AND id != ?
                """,
                (trip_id, user_id, exclude_turn_id),
            ).fetchone()
            return {
                "input_tokens": int(row["input_tokens"]),
                "output_tokens": int(row["output_tokens"]),
                "thinking_tokens": int(row["thinking_tokens"]),
                "cache_read_tokens": int(row["cache_read_tokens"]),
            }

    # ── Uploads ──────────────────────────────────────────────────────────

    def add_upload(
        self,
        *,
        trip_id: str,
        uploaded_by_email: str,
        uploaded_by_name: str,
        filename: str,
        original_name: str,
        mime_type: str,
        size_bytes: int,
        offline_include: bool = False,
    ) -> dict[str, Any]:
        upload_id = uuid.uuid4().hex[:12]
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO uploads (
                    id, trip_id, uploaded_by_email, uploaded_by_name,
                    filename, original_name, mime_type, size_bytes, offline_include, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    upload_id,
                    trip_id,
                    _norm_email(uploaded_by_email),
                    uploaded_by_name.strip(),
                    filename,
                    original_name,
                    mime_type,
                    size_bytes,
                    1 if offline_include else 0,
                    now,
                ),
            )
            conn.execute("UPDATE trips SET updated_at = ? WHERE id = ?", (now, trip_id))
            row = conn.execute("SELECT * FROM uploads WHERE id = ?", (upload_id,)).fetchone()
            d = dict(row)
            d["offline_include"] = bool(d["offline_include"])
            return d

    def list_uploads(self, trip_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM uploads WHERE trip_id = ? ORDER BY created_at DESC",
                (trip_id,),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["offline_include"] = bool(d["offline_include"])
                out.append(d)
            return out

    def set_upload_offline(self, trip_id: str, upload_id: str, offline_include: bool) -> dict[str, Any] | None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE uploads SET offline_include = ? WHERE id = ? AND trip_id = ?",
                (1 if offline_include else 0, upload_id, trip_id),
            )
            row = conn.execute(
                "SELECT * FROM uploads WHERE id = ? AND trip_id = ?",
                (upload_id, trip_id),
            ).fetchone()
            if not row:
                return None
            d = dict(row)
            d["offline_include"] = bool(d["offline_include"])
            return d

    def delete_upload(self, upload_id: str, trip_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM uploads WHERE id = ? AND trip_id = ?",
                (upload_id, trip_id),
            ).fetchone()
            if not row:
                return None
            conn.execute("DELETE FROM uploads WHERE id = ?", (upload_id,))
            return dict(row)

    # ── Usage & Billing Summary ──────────────────────────────────────────

    def user_monthly_usage(self, user_id: str, month_prefix: str | None = None) -> dict[str, Any]:
        prefix = (month_prefix or current_month_prefix()) + "%"
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    model,
                    auth_mode,
                    COUNT(id) AS turns,
                    COALESCE(SUM(input_tokens), 0) AS input_tokens,
                    COALESCE(SUM(output_tokens), 0) AS output_tokens,
                    COALESCE(SUM(thinking_tokens), 0) AS thinking_tokens,
                    COALESCE(SUM(cache_read_tokens), 0) AS cache_read_tokens
                FROM turns
                WHERE user_id = ? AND created_at LIKE ?
                GROUP BY model, auth_mode
                """,
                (user_id, prefix),
            ).fetchall()
            out: dict[str, Any] = {
                "turns": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "thinking_tokens": 0,
                "cache_read_tokens": 0,
                "estimated_cost_usd": 0.0,
            }
            for r in rows:
                inp = int(r["input_tokens"])
                out_tok = int(r["output_tokens"])
                th = int(r["thinking_tokens"])
                cache = int(r["cache_read_tokens"])
                out["turns"] += int(r["turns"])
                out["input_tokens"] += inp
                out["output_tokens"] += out_tok
                out["thinking_tokens"] += th
                out["cache_read_tokens"] += cache
                if r["auth_mode"] == "api_key":
                    out["estimated_cost_usd"] += estimate_turn_cost_usd(r["model"], inp, out_tok, cache)
            out["estimated_cost_usd"] = round(out["estimated_cost_usd"], 4)
            return out

    def app_monthly_api_usage(self, month_prefix: str | None = None) -> dict[str, Any]:
        prefix = (month_prefix or current_month_prefix()) + "%"
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    model,
                    COUNT(id) AS turns,
                    COALESCE(SUM(input_tokens), 0) AS input_tokens,
                    COALESCE(SUM(output_tokens), 0) AS output_tokens,
                    COALESCE(SUM(thinking_tokens), 0) AS thinking_tokens,
                    COALESCE(SUM(cache_read_tokens), 0) AS cache_read_tokens
                FROM turns
                WHERE auth_mode = 'api_key' AND created_at LIKE ?
                GROUP BY model
                """,
                (prefix,),
            ).fetchall()
            out: dict[str, Any] = {
                "turns": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "thinking_tokens": 0,
                "cache_read_tokens": 0,
                "estimated_cost_usd": 0.0,
            }
            for r in rows:
                inp = int(r["input_tokens"])
                out_tok = int(r["output_tokens"])
                th = int(r["thinking_tokens"])
                cache = int(r["cache_read_tokens"])
                out["turns"] += int(r["turns"])
                out["input_tokens"] += inp
                out["output_tokens"] += out_tok
                out["thinking_tokens"] += th
                out["cache_read_tokens"] += cache
                out["estimated_cost_usd"] += estimate_turn_cost_usd(r["model"], inp, out_tok, cache)
            out["estimated_cost_usd"] = round(out["estimated_cost_usd"], 4)
            return out

    def all_users_monthly_usage(self, month_prefix: str | None = None) -> list[dict[str, Any]]:
        prefix = (month_prefix or current_month_prefix()) + "%"
        with self.connect() as conn:
            users = conn.execute(
                "SELECT id, email, name, role FROM users ORDER BY role ASC, email ASC"
            ).fetchall()
            by_user: dict[str, dict[str, Any]] = {
                u["id"]: {
                    "id": u["id"],
                    "email": u["email"],
                    "name": u["name"],
                    "role": u["role"],
                    "turns": 0,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "thinking_tokens": 0,
                    "cache_read_tokens": 0,
                    "estimated_cost_usd": 0.0,
                }
                for u in users
            }
            rows = conn.execute(
                """
                SELECT
                    user_id,
                    model,
                    auth_mode,
                    COUNT(id) AS turns,
                    COALESCE(SUM(input_tokens), 0) AS input_tokens,
                    COALESCE(SUM(output_tokens), 0) AS output_tokens,
                    COALESCE(SUM(thinking_tokens), 0) AS thinking_tokens,
                    COALESCE(SUM(cache_read_tokens), 0) AS cache_read_tokens
                FROM turns
                WHERE created_at LIKE ?
                GROUP BY user_id, model, auth_mode
                """,
                (prefix,),
            ).fetchall()
            for r in rows:
                entry = by_user.get(r["user_id"])
                if not entry:
                    continue
                inp = int(r["input_tokens"])
                out = int(r["output_tokens"])
                th = int(r["thinking_tokens"])
                cache = int(r["cache_read_tokens"])
                entry["turns"] += int(r["turns"])
                entry["input_tokens"] += inp
                entry["output_tokens"] += out
                entry["thinking_tokens"] += th
                entry["cache_read_tokens"] += cache
                if r["auth_mode"] == "api_key":
                    entry["estimated_cost_usd"] += estimate_turn_cost_usd(r["model"], inp, out, cache)
            result = list(by_user.values())
            for entry in result:
                entry["estimated_cost_usd"] = round(entry["estimated_cost_usd"], 2)
            return result

    # ── Pending Plan Updates (Member Confirmations Awaiting Admin Approval) ──

    def _hydrate_pending_update(self, row: sqlite3.Row) -> dict[str, Any]:
        rec = dict(row)
        rec["payload"] = json.loads(rec.pop("payload_json") or "{}")
        return rec

    def list_pending_plan_updates(self, trip_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM pending_plan_updates
                WHERE trip_id = ? AND status = 'pending'
                ORDER BY created_at ASC
                """,
                (trip_id,),
            ).fetchall()
            return [self._hydrate_pending_update(r) for r in rows]

    def get_pending_plan_update(self, trip_id: str, update_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM pending_plan_updates WHERE id = ? AND trip_id = ?",
                (update_id, trip_id),
            ).fetchone()
            return self._hydrate_pending_update(row) if row else None

    def create_pending_plan_update(
        self,
        *,
        trip_id: str,
        turn_id: str = "",
        proposed_by_email: str,
        proposed_by_name: str = "",
        summary: str = "",
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        uid = uuid.uuid4().hex[:12]
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO pending_plan_updates (
                    id, trip_id, turn_id, proposed_by_email, proposed_by_name,
                    summary, payload_json, status, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?)
                """,
                (
                    uid,
                    trip_id,
                    (turn_id or "").strip(),
                    _norm_email(proposed_by_email),
                    (proposed_by_name or "").strip(),
                    (summary or "").strip()[:240],
                    json.dumps(payload, ensure_ascii=False),
                    now,
                ),
            )
            conn.execute("UPDATE trips SET updated_at = ? WHERE id = ?", (now, trip_id))
            row = conn.execute("SELECT * FROM pending_plan_updates WHERE id = ?", (uid,)).fetchone()
            return self._hydrate_pending_update(row)

    def resolve_pending_plan_update(
        self,
        trip_id: str,
        update_id: str,
        *,
        status: str,
        resolved_by_email: str,
    ) -> bool:
        clean_status = status if status in {"approved", "dismissed"} else "dismissed"
        now = utc_now()
        with self.connect() as conn:
            cur = conn.execute(
                """
                UPDATE pending_plan_updates
                SET status = ?, resolved_at = ?, resolved_by_email = ?
                WHERE id = ? AND trip_id = ? AND status = 'pending'
                """,
                (clean_status, now, _norm_email(resolved_by_email), update_id, trip_id),
            )
            if cur.rowcount > 0:
                conn.execute("UPDATE trips SET updated_at = ? WHERE id = ?", (now, trip_id))
                return True
            return False
