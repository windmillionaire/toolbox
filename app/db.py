from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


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
    default_level TEXT NOT NULL DEFAULT 'college',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS topics (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    agy_conversation_id TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    effort TEXT NOT NULL DEFAULT 'high',
    level TEXT NOT NULL DEFAULT 'college',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS turns (
    id TEXT PRIMARY KEY,
    topic_id TEXT NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
    user_prompt TEXT NOT NULL,
    attachments_json TEXT NOT NULL DEFAULT '[]',
    response_md TEXT NOT NULL DEFAULT '',
    steps_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'RUNNING',
    error TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    effort TEXT NOT NULL DEFAULT '',
    level TEXT NOT NULL DEFAULT '',
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    thinking_tokens INTEGER NOT NULL DEFAULT 0,
    cache_read_tokens INTEGER NOT NULL DEFAULT 0,
    duration_seconds REAL NOT NULL DEFAULT 0.0,
    is_pinned INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS uploads (
    id TEXT PRIMARY KEY,
    topic_id TEXT NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
    filename TEXT NOT NULL,
    original_name TEXT NOT NULL,
    mime_type TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_topics_user ON topics(user_id, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_turns_topic ON turns(topic_id, created_at ASC);
CREATE INDEX IF NOT EXISTS idx_uploads_topic ON uploads(topic_id, created_at DESC);
"""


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
            ("users", "default_level", "TEXT NOT NULL DEFAULT 'college'"),
            ("topics", "level", "TEXT NOT NULL DEFAULT 'college'"),
            ("turns", "level", "TEXT NOT NULL DEFAULT ''"),
            ("turns", "is_pinned", "INTEGER NOT NULL DEFAULT 0"),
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

    def upsert_user(self, *, email: str, name: str, role: str, picture: str = "") -> dict[str, Any]:
        email = email.strip().lower()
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

    def set_user_default_level(self, user_id: str, level: str) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE users SET default_level = ? WHERE id = ?", (level, user_id))

    def list_topics(self, user_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT t.*,
                       (SELECT COUNT(*) FROM turns tr WHERE tr.topic_id = t.id) AS turn_count,
                       (SELECT COUNT(*) FROM uploads u WHERE u.topic_id = t.id) AS upload_count
                FROM topics t
                WHERE t.user_id = ?
                ORDER BY t.updated_at DESC
                """,
                (user_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def create_topic(
        self,
        *,
        user_id: str,
        title: str,
        description: str = "",
        model: str = "",
        effort: str = "high",
        level: str = "college",
    ) -> dict[str, Any]:
        topic_id = uuid.uuid4().hex[:12]
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO topics (id, user_id, title, description, model, effort, level, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (topic_id, user_id, title.strip() or "Untitled Topic", description.strip(), model, effort, level, now, now),
            )
            row = conn.execute("SELECT * FROM topics WHERE id = ?", (topic_id,)).fetchone()
            return dict(row)

    def get_topic(self, topic_id: str, user_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM topics WHERE id = ? AND user_id = ?",
                (topic_id, user_id),
            ).fetchone()
            return dict(row) if row else None

    def update_topic(self, topic_id: str, user_id: str, **fields: Any) -> dict[str, Any] | None:
        allowed = {"title", "description", "agy_conversation_id", "model", "effort", "level"}
        updates = {k: v for k, v in fields.items() if k in allowed and v is not None}
        if not updates:
            return self.get_topic(topic_id, user_id)
        updates["updated_at"] = utc_now()
        cols = ", ".join(f"{k} = ?" for k in updates)
        values = [*updates.values(), topic_id, user_id]
        with self.connect() as conn:
            conn.execute(f"UPDATE topics SET {cols} WHERE id = ? AND user_id = ?", values)
            row = conn.execute(
                "SELECT * FROM topics WHERE id = ? AND user_id = ?",
                (topic_id, user_id),
            ).fetchone()
            return dict(row) if row else None

    def delete_topic(self, topic_id: str, user_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM topics WHERE id = ? AND user_id = ?",
                (topic_id, user_id),
            )
            return cur.rowcount > 0

    def list_turns(self, topic_id: str, *, pinned_only: bool = False) -> list[dict[str, Any]]:
        with self.connect() as conn:
            if pinned_only:
                rows = conn.execute(
                    "SELECT * FROM turns WHERE topic_id = ? AND is_pinned = 1 ORDER BY created_at ASC, rowid ASC",
                    (topic_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM turns WHERE topic_id = ? ORDER BY created_at ASC, rowid ASC",
                    (topic_id,),
                ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["attachments"] = json.loads(d.pop("attachments_json") or "[]")
                d["steps"] = json.loads(d.pop("steps_json") or "[]")
                d["is_pinned"] = bool(d.get("is_pinned"))
                out.append(d)
            return out

    def set_turn_pinned(
        self,
        topic_id: str,
        turn_id: str,
        user_id: str,
        is_pinned: bool,
    ) -> dict[str, Any] | None:
        with self.connect() as conn:
            topic = conn.execute(
                "SELECT id FROM topics WHERE id = ? AND user_id = ?",
                (topic_id, user_id),
            ).fetchone()
            if not topic:
                return None
            cur = conn.execute(
                "UPDATE turns SET is_pinned = ? WHERE id = ? AND topic_id = ?",
                (1 if is_pinned else 0, turn_id, topic_id),
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM turns WHERE id = ?", (turn_id,)).fetchone()
            if not row:
                return None
            d = dict(row)
            d["attachments"] = json.loads(d.pop("attachments_json") or "[]")
            d["steps"] = json.loads(d.pop("steps_json") or "[]")
            d["is_pinned"] = bool(d.get("is_pinned"))
            return d

    def last_turn_level(self, topic_id: str) -> str:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT level FROM turns WHERE topic_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (topic_id,),
            ).fetchone()
            return str(row["level"]) if row and row["level"] else ""

    def create_turn(
        self,
        *,
        topic_id: str,
        user_prompt: str,
        attachments: list[str],
        model: str,
        effort: str,
        level: str = "",
    ) -> dict[str, Any]:
        turn_id = uuid.uuid4().hex[:12]
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO turns (id, topic_id, user_prompt, attachments_json, model, effort, level, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'RUNNING', ?)
                """,
                (turn_id, topic_id, user_prompt, json.dumps(attachments), model, effort, level, now),
            )
            conn.execute("UPDATE topics SET updated_at = ? WHERE id = ?", (now, topic_id))
            row = conn.execute("SELECT * FROM turns WHERE id = ?", (turn_id,)).fetchone()
            d = dict(row)
            d["attachments"] = attachments
            d["steps"] = []
            d["is_pinned"] = bool(d.get("is_pinned"))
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

    def add_upload(
        self,
        *,
        topic_id: str,
        filename: str,
        original_name: str,
        mime_type: str,
        size_bytes: int,
    ) -> dict[str, Any]:
        upload_id = uuid.uuid4().hex[:12]
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO uploads (id, topic_id, filename, original_name, mime_type, size_bytes, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (upload_id, topic_id, filename, original_name, mime_type, size_bytes, now),
            )
            conn.execute("UPDATE topics SET updated_at = ? WHERE id = ?", (now, topic_id))
            row = conn.execute("SELECT * FROM uploads WHERE id = ?", (upload_id,)).fetchone()
            return dict(row)

    def list_uploads(self, topic_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM uploads WHERE topic_id = ? ORDER BY created_at DESC",
                (topic_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_upload(self, upload_id: str, topic_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM uploads WHERE id = ? AND topic_id = ?",
                (upload_id, topic_id),
            ).fetchone()
            return dict(row) if row else None

    def delete_upload(self, upload_id: str, topic_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM uploads WHERE id = ? AND topic_id = ?",
                (upload_id, topic_id),
            ).fetchone()
            if not row:
                return None
            conn.execute("DELETE FROM uploads WHERE id = ?", (upload_id,))
            return dict(row)

    def topic_token_totals(self, topic_id: str, *, exclude_turn_id: str = "") -> dict[str, int]:
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT
                    COALESCE(SUM(input_tokens), 0) AS input_tokens,
                    COALESCE(SUM(output_tokens), 0) AS output_tokens,
                    COALESCE(SUM(thinking_tokens), 0) AS thinking_tokens,
                    COALESCE(SUM(cache_read_tokens), 0) AS cache_read_tokens
                FROM turns
                WHERE topic_id = ? AND id != ?
                """,
                (topic_id, exclude_turn_id),
            ).fetchone()
            return {
                "input_tokens": int(row["input_tokens"]),
                "output_tokens": int(row["output_tokens"]),
                "thinking_tokens": int(row["thinking_tokens"]),
                "cache_read_tokens": int(row["cache_read_tokens"]),
            }

    def user_monthly_usage(self, user_id: str, month_prefix: str | None = None) -> dict[str, Any]:
        prefix = (month_prefix or current_month_prefix()) + "%"
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    tr.model,
                    COUNT(tr.id) AS turns,
                    COALESCE(SUM(tr.input_tokens), 0) AS input_tokens,
                    COALESCE(SUM(tr.output_tokens), 0) AS output_tokens,
                    COALESCE(SUM(tr.thinking_tokens), 0) AS thinking_tokens,
                    COALESCE(SUM(tr.cache_read_tokens), 0) AS cache_read_tokens
                FROM turns tr
                JOIN topics t ON t.id = tr.topic_id
                WHERE t.user_id = ? AND tr.created_at LIKE ?
                GROUP BY tr.model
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
                out["estimated_cost_usd"] += estimate_turn_cost_usd(r["model"], inp, out_tok, cache)
            out["estimated_cost_usd"] = round(out["estimated_cost_usd"], 4)
            return out

    def app_monthly_member_usage(self, month_prefix: str | None = None) -> dict[str, Any]:
        prefix = (month_prefix or current_month_prefix()) + "%"
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    tr.model,
                    COUNT(tr.id) AS turns,
                    COALESCE(SUM(tr.input_tokens), 0) AS input_tokens,
                    COALESCE(SUM(tr.output_tokens), 0) AS output_tokens,
                    COALESCE(SUM(tr.thinking_tokens), 0) AS thinking_tokens,
                    COALESCE(SUM(tr.cache_read_tokens), 0) AS cache_read_tokens
                FROM turns tr
                JOIN topics t ON t.id = tr.topic_id
                JOIN users u ON u.id = t.user_id
                WHERE u.role = 'member' AND tr.created_at LIKE ?
                GROUP BY tr.model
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
            model_rows = conn.execute(
                """
                SELECT
                    t.user_id,
                    tr.model,
                    COUNT(tr.id) AS turns,
                    COALESCE(SUM(tr.input_tokens), 0) AS input_tokens,
                    COALESCE(SUM(tr.output_tokens), 0) AS output_tokens,
                    COALESCE(SUM(tr.thinking_tokens), 0) AS thinking_tokens,
                    COALESCE(SUM(tr.cache_read_tokens), 0) AS cache_read_tokens
                FROM turns tr
                JOIN topics t ON t.id = tr.topic_id
                WHERE tr.created_at LIKE ?
                GROUP BY t.user_id, tr.model
                """,
                (prefix,),
            ).fetchall()
            for r in model_rows:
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
                entry["estimated_cost_usd"] += estimate_turn_cost_usd(r["model"], inp, out, cache)
            result = list(by_user.values())
            for entry in result:
                entry["estimated_cost_usd"] = round(entry["estimated_cost_usd"], 2)
            return result

    def list_usage_months(self) -> list[str]:
        current = current_month_prefix()
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT DISTINCT substr(created_at, 1, 7) AS month
                FROM turns
                WHERE length(created_at) >= 7
                ORDER BY month DESC
                """
            ).fetchall()
        months = [str(r["month"]) for r in rows if r["month"]]
        if current not in months:
            months.insert(0, current)
        return months

    @staticmethod
    def _escape_like(text: str) -> str:
        return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")

    @staticmethod
    def _build_snippet(text: str, query: str, max_len: int = 140) -> str:
        collapsed = " ".join((text or "").split()).strip()
        if not collapsed:
            return ""
        idx = collapsed.lower().find(query.lower())
        if idx < 0:
            return collapsed[:max_len] + ("…" if len(collapsed) > max_len else "")
        half = max(24, (max_len - len(query)) // 2)
        start = max(0, idx - half)
        end = min(len(collapsed), idx + len(query) + half)
        if start > 0:
            sp = collapsed.find(" ", start, idx)
            if sp != -1 and sp < idx:
                start = sp + 1
        if end < len(collapsed):
            sp = collapsed.rfind(" ", idx + len(query), end)
            if sp != -1 and sp > idx + len(query):
                end = sp
        prefix = "…" if start > 0 else ""
        suffix = "…" if end < len(collapsed) else ""
        return f"{prefix}{collapsed[start:end]}{suffix}"

    def search_user_content(
        self,
        user_id: str,
        query: str,
        *,
        limit: int = 20,
    ) -> dict[str, Any]:
        q = " ".join((query or "").split()).strip()
        if len(q) < 2:
            return {"query": q, "topics": [], "turns": [], "uploads": []}
        pattern = f"%{self._escape_like(q.lower())}%"
        capped = max(1, min(50, int(limit or 20)))
        topic_lim = min(capped, 10)
        turn_lim = min(capped, 15)
        upload_lim = min(capped, 10)

        with self.connect() as conn:
            topic_rows = conn.execute(
                """
                SELECT id, title, description, updated_at
                FROM topics
                WHERE user_id = ?
                  AND (LOWER(title) LIKE ? ESCAPE '\\' OR LOWER(description) LIKE ? ESCAPE '\\')
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (user_id, pattern, pattern, topic_lim),
            ).fetchall()

            turn_rows = conn.execute(
                """
                SELECT tr.id, tr.topic_id, t.title AS topic_title,
                       tr.user_prompt, tr.response_md, tr.is_pinned, tr.created_at
                FROM turns tr
                JOIN topics t ON t.id = tr.topic_id
                WHERE t.user_id = ?
                  AND (LOWER(tr.user_prompt) LIKE ? ESCAPE '\\' OR LOWER(tr.response_md) LIKE ? ESCAPE '\\')
                ORDER BY tr.created_at DESC
                LIMIT ?
                """,
                (user_id, pattern, pattern, turn_lim),
            ).fetchall()

            upload_rows = conn.execute(
                """
                SELECT u.id, u.topic_id, t.title AS topic_title,
                       u.filename, u.original_name, u.mime_type, u.size_bytes, u.created_at
                FROM uploads u
                JOIN topics t ON t.id = u.topic_id
                WHERE t.user_id = ?
                  AND (LOWER(u.filename) LIKE ? ESCAPE '\\' OR LOWER(u.original_name) LIKE ? ESCAPE '\\')
                ORDER BY u.created_at DESC
                LIMIT ?
                """,
                (user_id, pattern, pattern, upload_lim),
            ).fetchall()

        q_lower = q.lower()
        turns_out: list[dict[str, Any]] = []
        for r in turn_rows:
            prompt_text = str(r["user_prompt"] or "")
            resp_text = str(r["response_md"] or "")
            if q_lower in prompt_text.lower():
                matched_in = "prompt"
                snippet = self._build_snippet(prompt_text, q)
            else:
                matched_in = "response"
                snippet = self._build_snippet(resp_text, q)
            turns_out.append({
                "id": r["id"],
                "topic_id": r["topic_id"],
                "topic_title": r["topic_title"],
                "matched_in": matched_in,
                "snippet": snippet,
                "is_pinned": bool(r["is_pinned"]),
                "created_at": r["created_at"],
            })

        return {
            "query": q,
            "topics": [dict(r) for r in topic_rows],
            "turns": turns_out,
            "uploads": [dict(r) for r in upload_rows],
        }
