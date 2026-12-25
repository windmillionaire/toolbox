from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from app.fsrs import preview_intervals, schedule_review, to_iso_utc, utc_now_dt
from app.starter_decks import PRESET_CATALOG, get_starter_cards, get_starter_drills
from app.tz import local_day_bounds_utc, today_in_tz, utc_iso_to_local_date

# Rough Gemini API pricing (USD per 1M tokens) for admin usage estimates
MODEL_PRICING_USD_PER_M: dict[str, tuple[float, float]] = {
    "gemini-4-neon": (3.00, 15.00),
    "gemini-helium": (0.30, 1.50),
    "gemini-3.8-flash-tts": (0.50, 10.00),
    "gemini-3.8-flash-lite-tts": (0.25, 5.00),
}


def utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def current_month_prefix() -> str:
    return datetime.now(UTC).strftime("%Y-%m")


def estimate_cost_usd(model: str, input_tokens: int, output_tokens: int, cached_tokens: int = 0) -> float:
    low = (model or "").lower()
    in_rate, out_rate = (3.0, 15.0)
    for prefix, rates in MODEL_PRICING_USD_PER_M.items():
        if low.startswith(prefix):
            in_rate, out_rate = rates
            break
    billable_in = max(0, int(input_tokens) - int(cached_tokens))
    cache_rate = in_rate * 0.1
    cost = (billable_in * in_rate + int(cached_tokens) * cache_rate + int(output_tokens) * out_rate) / 1_000_000.0
    return round(cost, 6)


def _new_id(prefix: str = "") -> str:
    tok = uuid.uuid4().hex[:12]
    return f"{prefix}_{tok}" if prefix else tok


def _json_loads(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return default


SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    email TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    picture TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT 'member',
    active_profile_id TEXT NOT NULL DEFAULT '',
    accent_mode TEXT NOT NULL DEFAULT 'neon',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS language_profiles (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    preset_key TEXT NOT NULL DEFAULT 'custom',
    target_lang TEXT NOT NULL DEFAULT 'es',
    spoken_dialect TEXT NOT NULL DEFAULT 'es-MX',
    listening_dialect TEXT NOT NULL DEFAULT 'es-ES',
    secondary_lang TEXT NOT NULL DEFAULT '',
    cefr_level TEXT NOT NULL DEFAULT 'A2',
    goal_title TEXT NOT NULL DEFAULT '',
    goal_date TEXT NOT NULL DEFAULT '',
    interests_json TEXT NOT NULL DEFAULT '[]',
    notes TEXT NOT NULL DEFAULT '',
    daily_new_limit INTEGER NOT NULL DEFAULT 12,
    placement_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cards (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    profile_id TEXT NOT NULL REFERENCES language_profiles(id) ON DELETE CASCADE,
    deck TEXT NOT NULL DEFAULT 'General',
    card_type TEXT NOT NULL DEFAULT 'recall',
    front TEXT NOT NULL,
    back TEXT NOT NULL,
    example TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    voice_dialect TEXT NOT NULL DEFAULT 'es-MX',
    source TEXT NOT NULL DEFAULT 'manual',
    video_id TEXT NOT NULL DEFAULT '',
    clip_start_sec INTEGER NOT NULL DEFAULT 0,
    clip_end_sec INTEGER NOT NULL DEFAULT 0,
    suspended INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_cards_profile ON cards(user_id, profile_id, suspended);

CREATE TABLE IF NOT EXISTS card_reviews (
    card_id TEXT PRIMARY KEY REFERENCES cards(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    profile_id TEXT NOT NULL REFERENCES language_profiles(id) ON DELETE CASCADE,
    state TEXT NOT NULL DEFAULT 'new',
    stability REAL NOT NULL DEFAULT 0.0,
    difficulty REAL NOT NULL DEFAULT 0.0,
    reps INTEGER NOT NULL DEFAULT 0,
    lapses INTEGER NOT NULL DEFAULT 0,
    interval_days REAL NOT NULL DEFAULT 0.0,
    due_at TEXT NOT NULL,
    last_reviewed_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_card_reviews_due ON card_reviews(user_id, profile_id, due_at);

CREATE TABLE IF NOT EXISTS review_logs (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    profile_id TEXT NOT NULL REFERENCES language_profiles(id) ON DELETE CASCADE,
    card_id TEXT NOT NULL REFERENCES cards(id) ON DELETE CASCADE,
    grade INTEGER NOT NULL,
    elapsed_ms INTEGER NOT NULL DEFAULT 0,
    speaking_attempt_id TEXT NOT NULL DEFAULT '',
    client_review_id TEXT NOT NULL DEFAULT '',
    reviewed_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_review_logs_user ON review_logs(user_id, profile_id, reviewed_at);

CREATE TABLE IF NOT EXISTS videos (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    profile_id TEXT NOT NULL REFERENCES language_profiles(id) ON DELETE CASCADE,
    youtube_id TEXT NOT NULL,
    title TEXT NOT NULL,
    channel TEXT NOT NULL DEFAULT '',
    duration_sec INTEGER NOT NULL DEFAULT 0,
    thumbnail_url TEXT NOT NULL DEFAULT '',
    topic_tag TEXT NOT NULL DEFAULT '',
    dialect_tag TEXT NOT NULL DEFAULT '',
    cefr_estimate TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'queued',
    breakdown_json TEXT NOT NULL DEFAULT '{}',
    analyzed_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(user_id, profile_id, youtube_id)
);
CREATE INDEX IF NOT EXISTS idx_videos_profile ON videos(user_id, profile_id, status);

CREATE TABLE IF NOT EXISTS speak_drills (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    profile_id TEXT NOT NULL REFERENCES language_profiles(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'scenario',
    difficulty TEXT NOT NULL DEFAULT 'A2',
    prompt TEXT NOT NULL,
    target_phrase TEXT NOT NULL DEFAULT '',
    focus_sounds_json TEXT NOT NULL DEFAULT '[]',
    source TEXT NOT NULL DEFAULT 'starter',
    completed_count INTEGER NOT NULL DEFAULT 0,
    last_intelligibility TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_drills_profile ON speak_drills(user_id, profile_id);

CREATE TABLE IF NOT EXISTS speaking_attempts (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    profile_id TEXT NOT NULL REFERENCES language_profiles(id) ON DELETE CASCADE,
    card_id TEXT NOT NULL DEFAULT '',
    video_id TEXT NOT NULL DEFAULT '',
    drill_id TEXT NOT NULL DEFAULT '',
    prompt_text TEXT NOT NULL DEFAULT '',
    target_text TEXT NOT NULL DEFAULT '',
    audio_filename TEXT NOT NULL DEFAULT '',
    audio_mime TEXT NOT NULL DEFAULT '',
    duration_sec REAL NOT NULL DEFAULT 0.0,
    blind_heard TEXT NOT NULL DEFAULT '',
    intelligibility TEXT NOT NULL DEFAULT 'understood_with_accent',
    headline TEXT NOT NULL DEFAULT '',
    fixes_json TEXT NOT NULL DEFAULT '[]',
    natural_alt TEXT NOT NULL DEFAULT '',
    trouble_tags_json TEXT NOT NULL DEFAULT '[]',
    model_used TEXT NOT NULL DEFAULT '',
    eval_mode TEXT NOT NULL DEFAULT 'neon',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_speaking_profile ON speaking_attempts(user_id, profile_id, created_at);

CREATE TABLE IF NOT EXISTS trouble_spots (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    profile_id TEXT NOT NULL REFERENCES language_profiles(id) ON DELETE CASCADE,
    tag TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'accent',
    label TEXT NOT NULL,
    hit_count INTEGER NOT NULL DEFAULT 1,
    recent_example TEXT NOT NULL DEFAULT '',
    last_tip TEXT NOT NULL DEFAULT '',
    resolved INTEGER NOT NULL DEFAULT 0,
    last_seen_at TEXT NOT NULL,
    UNIQUE(user_id, profile_id, tag)
);

CREATE TABLE IF NOT EXISTS advisor_threads (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    profile_id TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT 'Language Tutor',
    conversation_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS advisor_messages (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL REFERENCES advisor_threads(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    proposals_json TEXT NOT NULL DEFAULT '[]',
    steps_json TEXT NOT NULL DEFAULT '[]',
    model TEXT NOT NULL DEFAULT '',
    duration_seconds REAL NOT NULL DEFAULT 0.0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS usage_logs (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    workflow TEXT NOT NULL,
    model TEXT NOT NULL,
    auth_mode TEXT NOT NULL DEFAULT 'api_key',
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cached_tokens INTEGER NOT NULL DEFAULT 0,
    estimated_usd REAL NOT NULL DEFAULT 0.0,
    month_key TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_usage_month ON usage_logs(month_key, user_id);
"""


class Database:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=20.0)
        conn.row_factory = sqlite3.Row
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

    # ── Users ──

    def upsert_user(self, *, email: str, name: str, picture: str, role: str) -> dict[str, Any]:
        norm_email = email.strip().lower()
        now = utc_now()
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE email = ?", (norm_email,)).fetchone()
            if row:
                conn.execute(
                    "UPDATE users SET name = ?, picture = ?, role = ?, updated_at = ? WHERE id = ?",
                    (name or row["name"], picture or row["picture"], role, now, row["id"]),
                )
                uid = str(row["id"])
            else:
                uid = _new_id("usr")
                conn.execute(
                    """INSERT INTO users (id, email, name, picture, role, active_profile_id, accent_mode, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, '', 'neon', ?, ?)""",
                    (uid, norm_email, name or norm_email.split("@")[0], picture or "", role, now, now),
                )
            updated = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
            assert updated is not None
            user = dict(updated)

        # Seed default Barcelona profile on first sign-in so the app is immediately rich & usable
        profiles = self.list_profiles(user["id"])
        if not profiles:
            created = self.create_profile_from_preset(user["id"], "barcelona_from_mx")
            user["active_profile_id"] = created["id"]
        elif not user.get("active_profile_id"):
            self.set_active_profile(user["id"], profiles[0]["id"])
            user["active_profile_id"] = profiles[0]["id"]
        return user

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return dict(row) if row else None

    def set_active_profile(self, user_id: str, profile_id: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE users SET active_profile_id = ?, updated_at = ? WHERE id = ?",
                (profile_id, utc_now(), user_id),
            )

    def set_user_accent_mode(self, user_id: str, mode: str) -> str:
        clean = "fast" if mode == "fast" else "neon"
        with self.connect() as conn:
            conn.execute(
                "UPDATE users SET accent_mode = ?, updated_at = ? WHERE id = ?",
                (clean, utc_now(), user_id),
            )
        return clean

    # ── Language Profiles ──

    def _hydrate_profile(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["interests"] = _json_loads(d.pop("interests_json", "[]"), [])
        d["placement"] = _json_loads(d.pop("placement_json", "{}"), {})
        return d

    def list_profiles(self, user_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM language_profiles WHERE user_id = ? ORDER BY created_at ASC",
                (user_id,),
            ).fetchall()
            return [self._hydrate_profile(r) for r in rows]

    def get_profile(self, user_id: str, profile_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM language_profiles WHERE user_id = ? AND id = ?",
                (user_id, profile_id),
            ).fetchone()
            return self._hydrate_profile(row) if row else None

    def get_active_profile(self, user_id: str) -> dict[str, Any]:
        user = self.get_user(user_id)
        if user and user.get("active_profile_id"):
            prof = self.get_profile(user_id, user["active_profile_id"])
            if prof:
                return prof
        profiles = self.list_profiles(user_id)
        if profiles:
            self.set_active_profile(user_id, profiles[0]["id"])
            return profiles[0]
        return self.create_profile_from_preset(user_id, "barcelona_from_mx")

    def create_profile_from_preset(
        self,
        user_id: str,
        preset_key: str,
        overrides: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        preset = PRESET_CATALOG.get(preset_key)
        base = dict(preset["profile"]) if preset else {
            "name": "New Language",
            "target_lang": "es",
            "spoken_dialect": "es-MX",
            "listening_dialect": "es-ES",
            "secondary_lang": "",
            "cefr_level": "A2",
            "goal_title": "",
            "goal_date": "",
            "interests": [],
            "notes": "",
            "daily_new_limit": 12,
        }
        if overrides:
            for k, v in overrides.items():
                if v is not None and k in base:
                    base[k] = v

        pid = _new_id("prof")
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO language_profiles (
                    id, user_id, name, preset_key, target_lang, spoken_dialect, listening_dialect,
                    secondary_lang, cefr_level, goal_title, goal_date, interests_json, notes,
                    daily_new_limit, placement_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '{}', ?, ?)""",
                (
                    pid,
                    user_id,
                    str(base["name"]).strip()[:80] or "Language Profile",
                    preset_key if preset else "custom",
                    str(base["target_lang"]).strip().lower()[:12] or "es",
                    str(base["spoken_dialect"]).strip()[:20] or "es-MX",
                    str(base["listening_dialect"]).strip()[:20] or "es-ES",
                    str(base["secondary_lang"]).strip().lower()[:12],
                    str(base["cefr_level"]).strip().upper()[:12] or "A2",
                    str(base["goal_title"]).strip()[:80],
                    str(base["goal_date"]).strip()[:20],
                    json.dumps(base.get("interests") or [], ensure_ascii=False),
                    str(base["notes"]).strip()[:1200],
                    max(1, min(100, int(base.get("daily_new_limit") or 12))),
                    now,
                    now,
                ),
            )
            conn.execute(
                "UPDATE users SET active_profile_id = ?, updated_at = ? WHERE id = ?",
                (pid, now, user_id),
            )

        # Seed starter cards and drills for the preset
        starter_cards = get_starter_cards(preset_key)
        if starter_cards:
            self.add_cards_bulk(user_id, pid, starter_cards, source="starter")
        starter_drills = get_starter_drills(preset_key)
        for drill in starter_drills:
            self.add_speak_drill(
                user_id,
                pid,
                title=drill["title"],
                category=drill.get("category", "scenario"),
                difficulty=drill.get("difficulty", "A2"),
                prompt=drill["prompt"],
                target_phrase=drill.get("target_phrase", ""),
                focus_sounds=drill.get("focus_sounds") or [],
                source="starter",
            )

        prof = self.get_profile(user_id, pid)
        assert prof is not None
        return prof

    def update_profile(self, user_id: str, profile_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        existing = self.get_profile(user_id, profile_id)
        if not existing:
            return None
        allowed = {
            "name",
            "target_lang",
            "spoken_dialect",
            "listening_dialect",
            "secondary_lang",
            "cefr_level",
            "goal_title",
            "goal_date",
            "notes",
            "daily_new_limit",
        }
        updates: dict[str, Any] = {}
        for key in allowed:
            if key in patch and patch[key] is not None:
                if key == "daily_new_limit":
                    updates[key] = max(1, min(100, int(patch[key])))
                else:
                    updates[key] = str(patch[key]).strip()
        if "interests" in patch and isinstance(patch["interests"], list):
            updates["interests_json"] = json.dumps(
                [str(x).strip()[:80] for x in patch["interests"] if str(x).strip()][:15],
                ensure_ascii=False,
            )
        if "placement" in patch and isinstance(patch["placement"], dict):
            updates["placement_json"] = json.dumps(patch["placement"], ensure_ascii=False)
        if not updates:
            return existing
        updates["updated_at"] = utc_now()
        cols = ", ".join(f"{k} = ?" for k in updates)
        with self.connect() as conn:
            conn.execute(
                f"UPDATE language_profiles SET {cols} WHERE user_id = ? AND id = ?",
                (*updates.values(), user_id, profile_id),
            )
        return self.get_profile(user_id, profile_id)

    def delete_profile(self, user_id: str, profile_id: str) -> bool:
        profiles = self.list_profiles(user_id)
        if len(profiles) <= 1:
            return False
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM language_profiles WHERE user_id = ? AND id = ?",
                (user_id, profile_id),
            )
            deleted = cur.rowcount > 0
        if deleted:
            remaining = self.list_profiles(user_id)
            if remaining:
                self.set_active_profile(user_id, remaining[0]["id"])
        return deleted

    # ── Cards & FSRS Reviews ──

    def _hydrate_card(self, row: sqlite3.Row, *, include_previews: bool = False) -> dict[str, Any]:
        d = dict(row)
        d["suspended"] = bool(d.get("suspended"))
        if include_previews:
            d["interval_previews"] = preview_intervals(d)
        return d

    def add_card(
        self,
        user_id: str,
        profile_id: str,
        *,
        deck: str,
        card_type: str,
        front: str,
        back: str,
        example: str = "",
        notes: str = "",
        voice_dialect: str = "es-MX",
        source: str = "manual",
        video_id: str = "",
        clip_start_sec: int = 0,
        clip_end_sec: int = 0,
    ) -> dict[str, Any]:
        cid = _new_id("crd")
        now = utc_now()
        clean_type = card_type if card_type in {"recall", "cloze", "listen", "speak", "sign"} else "recall"
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO cards (
                    id, user_id, profile_id, deck, card_type, front, back, example, notes,
                    voice_dialect, source, video_id, clip_start_sec, clip_end_sec, suspended,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)""",
                (
                    cid,
                    user_id,
                    profile_id,
                    (deck or "General").strip()[:60] or "General",
                    clean_type,
                    front.strip()[:500],
                    back.strip()[:500],
                    example.strip()[:500],
                    notes.strip()[:800],
                    (voice_dialect or "es-MX").strip()[:20],
                    (source or "manual").strip()[:24],
                    (video_id or "").strip()[:40],
                    max(0, int(clip_start_sec or 0)),
                    max(0, int(clip_end_sec or 0)),
                    now,
                    now,
                ),
            )
            conn.execute(
                """INSERT INTO card_reviews (
                    card_id, user_id, profile_id, state, stability, difficulty, reps, lapses,
                    interval_days, due_at, last_reviewed_at
                ) VALUES (?, ?, ?, 'new', 0.0, 0.0, 0, 0, 0.0, ?, '')""",
                (cid, user_id, profile_id, now),
            )
        card = self.get_card(user_id, cid)
        assert card is not None
        return card

    def add_cards_bulk(
        self,
        user_id: str,
        profile_id: str,
        items: list[dict[str, Any]],
        *,
        source: str = "ai",
    ) -> list[dict[str, Any]]:
        """Insert cards, skipping exact (front, back) duplicates within the profile."""
        created: list[dict[str, Any]] = []
        with self.connect() as conn:
            existing_rows = conn.execute(
                "SELECT lower(front) AS f, lower(back) AS b FROM cards WHERE user_id = ? AND profile_id = ?",
                (user_id, profile_id),
            ).fetchall()
            seen = {(str(r["f"]).strip(), str(r["b"]).strip()) for r in existing_rows}

        for item in items:
            front = str(item.get("front") or "").strip()
            back = str(item.get("back") or "").strip()
            if not front or not back:
                continue
            key = (front.lower(), back.lower())
            if key in seen:
                continue
            seen.add(key)
            card = self.add_card(
                user_id,
                profile_id,
                deck=str(item.get("deck") or "General"),
                card_type=str(item.get("card_type") or "recall"),
                front=front,
                back=back,
                example=str(item.get("example") or ""),
                notes=str(item.get("notes") or ""),
                voice_dialect=str(item.get("voice_dialect") or "es-MX"),
                source=str(item.get("source") or source),
                video_id=str(item.get("video_id") or ""),
                clip_start_sec=int(item.get("clip_start_sec") or 0),
                clip_end_sec=int(item.get("clip_end_sec") or 0),
            )
            created.append(card)
        return created

    def get_card(self, user_id: str, card_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                """SELECT c.*, r.state, r.stability, r.difficulty, r.reps, r.lapses,
                          r.interval_days, r.due_at, r.last_reviewed_at
                   FROM cards c
                   JOIN card_reviews r ON r.card_id = c.id
                   WHERE c.user_id = ? AND c.id = ?""",
                (user_id, card_id),
            ).fetchone()
            return self._hydrate_card(row, include_previews=True) if row else None

    def list_cards(
        self,
        user_id: str,
        profile_id: str,
        *,
        deck: str = "",
        card_type: str = "",
        search: str = "",
        include_suspended: bool = True,
    ) -> list[dict[str, Any]]:
        clauses = ["c.user_id = ?", "c.profile_id = ?"]
        params: list[Any] = [user_id, profile_id]
        if deck:
            clauses.append("c.deck = ?")
            params.append(deck)
        if card_type:
            clauses.append("c.card_type = ?")
            params.append(card_type)
        if not include_suspended:
            clauses.append("c.suspended = 0")
        if search.strip():
            like = f"%{search.strip().lower()}%"
            clauses.append("(lower(c.front) LIKE ? OR lower(c.back) LIKE ? OR lower(c.notes) LIKE ?)")
            params.extend([like, like, like])
        where = " AND ".join(clauses)
        with self.connect() as conn:
            rows = conn.execute(
                f"""SELECT c.*, r.state, r.stability, r.difficulty, r.reps, r.lapses,
                           r.interval_days, r.due_at, r.last_reviewed_at
                    FROM cards c
                    JOIN card_reviews r ON r.card_id = c.id
                    WHERE {where}
                    ORDER BY c.suspended ASC, r.due_at ASC, c.created_at DESC""",
                params,
            ).fetchall()
            return [self._hydrate_card(r) for r in rows]

    def update_card(self, user_id: str, card_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        existing = self.get_card(user_id, card_id)
        if not existing:
            return None
        allowed = {"deck", "card_type", "front", "back", "example", "notes", "voice_dialect", "suspended"}
        updates: dict[str, Any] = {}
        for k in allowed:
            if k in patch and patch[k] is not None:
                if k == "suspended":
                    updates[k] = 1 if bool(patch[k]) else 0
                elif k == "card_type":
                    val = str(patch[k]).strip().lower()
                    if val in {"recall", "cloze", "listen", "speak", "sign"}:
                        updates[k] = val
                else:
                    updates[k] = str(patch[k]).strip()
        if not updates:
            return existing
        updates["updated_at"] = utc_now()
        cols = ", ".join(f"{k} = ?" for k in updates)
        with self.connect() as conn:
            conn.execute(
                f"UPDATE cards SET {cols} WHERE user_id = ? AND id = ?",
                (*updates.values(), user_id, card_id),
            )
        return self.get_card(user_id, card_id)

    def delete_card(self, user_id: str, card_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM cards WHERE user_id = ? AND id = ?", (user_id, card_id))
            return cur.rowcount > 0

    def get_due_queue(
        self,
        user_id: str,
        profile_id: str,
        *,
        deck: str = "",
        limit: int = 30,
        include_new_limit: int | None = None,
        tz_name: str = "UTC",
    ) -> dict[str, Any]:
        now = utc_now_dt()
        now_iso = to_iso_utc(now)
        today_local = today_in_tz(tz_name)
        day_start_utc, _ = local_day_bounds_utc(today_local, tz_name)
        day_start_iso = to_iso_utc(day_start_utc)

        prof = self.get_profile(user_id, profile_id)
        daily_new_cap = include_new_limit if include_new_limit is not None else int(
            (prof or {}).get("daily_new_limit") or 12
        )

        deck_clause = " AND c.deck = ?" if deck else ""
        deck_params = [deck] if deck else []

        with self.connect() as conn:
            reviewed_today = int(
                conn.execute(
                    """SELECT COUNT(*) FROM review_logs
                       WHERE user_id = ? AND profile_id = ? AND reviewed_at >= ?""",
                    (user_id, profile_id, day_start_iso),
                ).fetchone()[0]
            )
            new_introduced_today = int(
                conn.execute(
                    """SELECT COUNT(DISTINCT rl.card_id)
                       FROM review_logs rl
                       JOIN card_reviews r ON r.card_id = rl.card_id
                       WHERE rl.user_id = ? AND rl.profile_id = ?
                         AND rl.reviewed_at >= ?
                         AND r.reps = 1""",
                    (user_id, profile_id, day_start_iso),
                ).fetchone()[0]
            )
            due_reviews = conn.execute(
                f"""SELECT c.*, r.state, r.stability, r.difficulty, r.reps, r.lapses,
                           r.interval_days, r.due_at, r.last_reviewed_at
                    FROM cards c
                    JOIN card_reviews r ON r.card_id = c.id
                    WHERE c.user_id = ? AND c.profile_id = ? AND c.suspended = 0
                      AND r.state != 'new' AND r.due_at <= ?{deck_clause}
                    ORDER BY r.due_at ASC
                    LIMIT ?""",
                [user_id, profile_id, now_iso, *deck_params, limit],
            ).fetchall()

            remaining_new = max(0, daily_new_cap - new_introduced_today)
            new_cards = []
            if remaining_new > 0 and len(due_reviews) < limit:
                new_cards = conn.execute(
                    f"""SELECT c.*, r.state, r.stability, r.difficulty, r.reps, r.lapses,
                               r.interval_days, r.due_at, r.last_reviewed_at
                        FROM cards c
                        JOIN card_reviews r ON r.card_id = c.id
                        WHERE c.user_id = ? AND c.profile_id = ? AND c.suspended = 0
                          AND r.state = 'new'{deck_clause}
                        ORDER BY c.created_at ASC
                        LIMIT ?""",
                    [user_id, profile_id, *deck_params, min(remaining_new, limit - len(due_reviews))],
                ).fetchall()

            total_cards = int(
                conn.execute(
                    "SELECT COUNT(*) FROM cards WHERE user_id = ? AND profile_id = ? AND suspended = 0",
                    (user_id, profile_id),
                ).fetchone()[0]
            )
            deck_counts = conn.execute(
                """SELECT c.deck,
                          COUNT(*) AS total,
                          SUM(CASE WHEN r.state != 'new' AND r.due_at <= ? THEN 1 ELSE 0 END) AS due_review,
                          SUM(CASE WHEN r.state = 'new' THEN 1 ELSE 0 END) AS new_count
                   FROM cards c
                   JOIN card_reviews r ON r.card_id = c.id
                   WHERE c.user_id = ? AND c.profile_id = ? AND c.suspended = 0
                   GROUP BY c.deck
                   ORDER BY c.deck ASC""",
                (now_iso, user_id, profile_id),
            ).fetchall()

        combined = [self._hydrate_card(r, include_previews=True) for r in due_reviews] + [
            self._hydrate_card(r, include_previews=True) for r in new_cards
        ]
        return {
            "cards": combined,
            "due_review_count": len(due_reviews),
            "new_available_count": len(new_cards),
            "due_total": len(combined),
            "reviewed_today": reviewed_today,
            "total_cards": total_cards,
            "streak_days": self.compute_streak_days(user_id, profile_id, tz_name=tz_name),
            "decks": [dict(r) for r in deck_counts],
        }

    def record_review(
        self,
        user_id: str,
        card_id: str,
        *,
        grade: int,
        elapsed_ms: int = 0,
        speaking_attempt_id: str = "",
        client_review_id: str = "",
        reviewed_at: datetime | None = None,
    ) -> dict[str, Any] | None:
        card = self.get_card(user_id, card_id)
        if not card:
            return None

        if client_review_id:
            with self.connect() as conn:
                dup = conn.execute(
                    "SELECT id FROM review_logs WHERE user_id = ? AND client_review_id = ?",
                    (user_id, client_review_id),
                ).fetchone()
                if dup:
                    return {"card": card, "deduped": True}

        scheduled = schedule_review(card, grade, now=reviewed_at)
        log_id = _new_id("rev")
        with self.connect() as conn:
            conn.execute(
                """UPDATE card_reviews
                   SET state = ?, stability = ?, difficulty = ?, reps = ?, lapses = ?,
                       interval_days = ?, due_at = ?, last_reviewed_at = ?
                   WHERE card_id = ? AND user_id = ?""",
                (
                    scheduled["state"],
                    scheduled["stability"],
                    scheduled["difficulty"],
                    scheduled["reps"],
                    scheduled["lapses"],
                    scheduled["interval_days"],
                    scheduled["due_at"],
                    scheduled["last_reviewed_at"],
                    card_id,
                    user_id,
                ),
            )
            conn.execute(
                """INSERT INTO review_logs (
                    id, user_id, profile_id, card_id, grade, elapsed_ms,
                    speaking_attempt_id, client_review_id, reviewed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    log_id,
                    user_id,
                    card["profile_id"],
                    card_id,
                    int(grade),
                    max(0, int(elapsed_ms or 0)),
                    (speaking_attempt_id or "").strip(),
                    (client_review_id or "").strip(),
                    scheduled["last_reviewed_at"],
                ),
            )
        updated = self.get_card(user_id, card_id)
        return {"card": updated, "scheduled": scheduled, "deduped": False}

    def compute_streak_days(self, user_id: str, profile_id: str, *, tz_name: str = "UTC") -> int:
        cutoff_iso = to_iso_utc(utc_now_dt() - timedelta(days=105))
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT reviewed_at AS ts FROM review_logs
                   WHERE user_id = ? AND profile_id = ? AND reviewed_at >= ?
                   UNION ALL
                   SELECT created_at AS ts FROM speaking_attempts
                   WHERE user_id = ? AND profile_id = ? AND created_at >= ?""",
                (user_id, profile_id, cutoff_iso, user_id, profile_id, cutoff_iso),
            ).fetchall()
        days = {utc_iso_to_local_date(str(r["ts"]), tz_name) for r in rows if r["ts"]}
        days.discard("")
        if not days:
            return 0
        today = today_in_tz(tz_name)
        streak = 0
        cursor = today if today.isoformat() in days else (today - timedelta(days=1))
        while cursor.isoformat() in days:
            streak += 1
            cursor -= timedelta(days=1)
        return streak

    # ── Videos (YouTube Immersion) ──

    def _hydrate_video(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["breakdown"] = _json_loads(d.pop("breakdown_json", "{}"), {})
        return d

    def upsert_video(
        self,
        user_id: str,
        profile_id: str,
        *,
        youtube_id: str,
        title: str,
        channel: str = "",
        duration_sec: int = 0,
        thumbnail_url: str = "",
        topic_tag: str = "",
        dialect_tag: str = "",
        cefr_estimate: str = "",
        status: str = "queued",
    ) -> dict[str, Any]:
        now = utc_now()
        yt_id = youtube_id.strip()[:32]
        with self.connect() as conn:
            existing = conn.execute(
                "SELECT id FROM videos WHERE user_id = ? AND profile_id = ? AND youtube_id = ?",
                (user_id, profile_id, yt_id),
            ).fetchone()
            if existing:
                vid = str(existing["id"])
                conn.execute(
                    """UPDATE videos
                       SET title = COALESCE(NULLIF(?, ''), title),
                           channel = COALESCE(NULLIF(?, ''), channel),
                           duration_sec = CASE WHEN ? > 0 THEN ? ELSE duration_sec END,
                           thumbnail_url = COALESCE(NULLIF(?, ''), thumbnail_url),
                           topic_tag = COALESCE(NULLIF(?, ''), topic_tag),
                           dialect_tag = COALESCE(NULLIF(?, ''), dialect_tag),
                           cefr_estimate = COALESCE(NULLIF(?, ''), cefr_estimate),
                           updated_at = ?
                       WHERE id = ?""",
                    (
                        title.strip()[:200],
                        channel.strip()[:120],
                        int(duration_sec or 0),
                        int(duration_sec or 0),
                        thumbnail_url.strip()[:300],
                        topic_tag.strip()[:60],
                        dialect_tag.strip()[:40],
                        cefr_estimate.strip()[:20],
                        now,
                        vid,
                    ),
                )
            else:
                vid = _new_id("vid")
                conn.execute(
                    """INSERT INTO videos (
                        id, user_id, profile_id, youtube_id, title, channel, duration_sec,
                        thumbnail_url, topic_tag, dialect_tag, cefr_estimate, status,
                        breakdown_json, analyzed_at, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '{}', '', ?, ?)""",
                    (
                        vid,
                        user_id,
                        profile_id,
                        yt_id,
                        title.strip()[:200] or f"YouTube Video ({yt_id})",
                        channel.strip()[:120],
                        max(0, int(duration_sec or 0)),
                        thumbnail_url.strip()[:300] or f"https://i.ytimg.com/vi/{yt_id}/hqdefault.jpg",
                        topic_tag.strip()[:60],
                        dialect_tag.strip()[:40],
                        cefr_estimate.strip()[:20],
                        status if status in {"queued", "watched", "archived"} else "queued",
                        now,
                        now,
                    ),
                )
        video = self.get_video(user_id, vid)
        assert video is not None
        return video

    def get_video(self, user_id: str, video_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM videos WHERE user_id = ? AND id = ?",
                (user_id, video_id),
            ).fetchone()
            return self._hydrate_video(row) if row else None

    def list_videos(
        self,
        user_id: str,
        profile_id: str,
        *,
        status: str = "",
        topic_tag: str = "",
    ) -> list[dict[str, Any]]:
        clauses = ["user_id = ?", "profile_id = ?"]
        params: list[Any] = [user_id, profile_id]
        if status and status != "all":
            clauses.append("status = ?")
            params.append(status)
        if topic_tag:
            clauses.append("topic_tag = ?")
            params.append(topic_tag)
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM videos WHERE {' AND '.join(clauses)} ORDER BY updated_at DESC",
                params,
            ).fetchall()
            return [self._hydrate_video(r) for r in rows]

    def save_video_breakdown(
        self,
        user_id: str,
        video_id: str,
        breakdown: dict[str, Any],
        *,
        dialect_tag: str = "",
        cefr_estimate: str = "",
    ) -> dict[str, Any] | None:
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """UPDATE videos
                   SET breakdown_json = ?,
                       dialect_tag = COALESCE(NULLIF(?, ''), dialect_tag),
                       cefr_estimate = COALESCE(NULLIF(?, ''), cefr_estimate),
                       analyzed_at = ?,
                       updated_at = ?
                   WHERE user_id = ? AND id = ?""",
                (
                    json.dumps(breakdown, ensure_ascii=False),
                    dialect_tag.strip()[:40],
                    cefr_estimate.strip()[:20],
                    now,
                    now,
                    user_id,
                    video_id,
                ),
            )
        return self.get_video(user_id, video_id)

    def update_video_status(self, user_id: str, video_id: str, status: str) -> dict[str, Any] | None:
        if status not in {"queued", "watched", "archived"}:
            return None
        with self.connect() as conn:
            conn.execute(
                "UPDATE videos SET status = ?, updated_at = ? WHERE user_id = ? AND id = ?",
                (status, utc_now(), user_id, video_id),
            )
        return self.get_video(user_id, video_id)

    def delete_video(self, user_id: str, video_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM videos WHERE user_id = ? AND id = ?", (user_id, video_id))
            return cur.rowcount > 0

    def analyzed_youtube_seconds_today(self) -> int:
        day_prefix = utc_now()[:10]
        with self.connect() as conn:
            row = conn.execute(
                """SELECT COALESCE(SUM(CASE WHEN duration_sec > 0 THEN duration_sec ELSE 360 END), 0)
                   FROM videos WHERE analyzed_at LIKE ?""",
                (f"{day_prefix}%",),
            ).fetchone()
            return int(row[0] or 0)

    # ── Speaking Drills, Attempts & Trouble Spots ──

    def add_speak_drill(
        self,
        user_id: str,
        profile_id: str,
        *,
        title: str,
        category: str = "scenario",
        difficulty: str = "A2",
        prompt: str,
        target_phrase: str = "",
        focus_sounds: list[str] | None = None,
        source: str = "manual",
    ) -> dict[str, Any]:
        did = _new_id("drl")
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO speak_drills (
                    id, user_id, profile_id, title, category, difficulty, prompt,
                    target_phrase, focus_sounds_json, source, completed_count,
                    last_intelligibility, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, '', ?)""",
                (
                    did,
                    user_id,
                    profile_id,
                    title.strip()[:120] or "Speaking Drill",
                    category.strip()[:30] or "scenario",
                    difficulty.strip()[:20] or "A2",
                    prompt.strip()[:800],
                    target_phrase.strip()[:500],
                    json.dumps(focus_sounds or [], ensure_ascii=False),
                    source.strip()[:24],
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM speak_drills WHERE id = ?", (did,)).fetchone()
            assert row is not None
            d = dict(row)
            d["focus_sounds"] = _json_loads(d.pop("focus_sounds_json", "[]"), [])
            return d

    def list_speak_drills(self, user_id: str, profile_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT * FROM speak_drills
                   WHERE user_id = ? AND profile_id = ?
                   ORDER BY completed_count ASC, created_at DESC""",
                (user_id, profile_id),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["focus_sounds"] = _json_loads(d.pop("focus_sounds_json", "[]"), [])
            out.append(d)
        return out

    def record_speaking_attempt(
        self,
        user_id: str,
        profile_id: str,
        *,
        card_id: str = "",
        video_id: str = "",
        drill_id: str = "",
        prompt_text: str = "",
        target_text: str = "",
        audio_filename: str = "",
        audio_mime: str = "",
        duration_sec: float = 0.0,
        blind_heard: str = "",
        intelligibility: str = "understood_with_accent",
        headline: str = "",
        fixes: list[dict[str, Any]] | None = None,
        natural_alt: str = "",
        trouble_tags: list[dict[str, Any]] | None = None,
        model_used: str = "",
        eval_mode: str = "neon",
    ) -> dict[str, Any]:
        aid = _new_id("spk")
        now = utc_now()
        fixes_list = fixes or []
        tags_list = trouble_tags or []
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO speaking_attempts (
                    id, user_id, profile_id, card_id, video_id, drill_id, prompt_text,
                    target_text, audio_filename, audio_mime, duration_sec, blind_heard,
                    intelligibility, headline, fixes_json, natural_alt, trouble_tags_json,
                    model_used, eval_mode, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    aid,
                    user_id,
                    profile_id,
                    card_id,
                    video_id,
                    drill_id,
                    prompt_text[:600],
                    target_text[:600],
                    audio_filename[:160],
                    audio_mime[:60],
                    round(float(duration_sec or 0.0), 2),
                    blind_heard[:600],
                    intelligibility,
                    headline[:300],
                    json.dumps(fixes_list, ensure_ascii=False),
                    natural_alt[:400],
                    json.dumps(tags_list, ensure_ascii=False),
                    model_used[:60],
                    eval_mode[:20],
                    now,
                ),
            )
            if drill_id:
                conn.execute(
                    """UPDATE speak_drills
                       SET completed_count = completed_count + 1, last_intelligibility = ?
                       WHERE user_id = ? AND id = ?""",
                    (intelligibility, user_id, drill_id),
                )
            for t in tags_list:
                tag_key = str(t.get("tag") or "").strip().lower()[:60]
                if not tag_key:
                    continue
                label = str(t.get("label") or tag_key.replace("_", " ").title()).strip()[:100]
                cat = str(t.get("category") or "accent").strip().lower()
                if cat not in {"accent", "grammar", "listening"}:
                    cat = "accent"
                tip = str(t.get("tip") or "").strip()[:240]
                example = (target_text or blind_heard or "")[:160]
                existing = conn.execute(
                    "SELECT id, hit_count FROM trouble_spots WHERE user_id = ? AND profile_id = ? AND tag = ?",
                    (user_id, profile_id, tag_key),
                ).fetchone()
                if existing:
                    conn.execute(
                        """UPDATE trouble_spots
                           SET hit_count = hit_count + 1, label = ?, recent_example = ?,
                               last_tip = COALESCE(NULLIF(?, ''), last_tip),
                               resolved = 0, last_seen_at = ?
                           WHERE id = ?""",
                        (label, example, tip, now, existing["id"]),
                    )
                else:
                    conn.execute(
                        """INSERT INTO trouble_spots (
                            id, user_id, profile_id, tag, category, label, hit_count,
                            recent_example, last_tip, resolved, last_seen_at
                        ) VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, 0, ?)""",
                        (_new_id("trb"), user_id, profile_id, tag_key, cat, label, example, tip, now),
                    )
            row = conn.execute("SELECT * FROM speaking_attempts WHERE id = ?", (aid,)).fetchone()
            assert row is not None
            return self._hydrate_attempt(row)

    def _hydrate_attempt(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["fixes"] = _json_loads(d.pop("fixes_json", "[]"), [])
        d["trouble_tags"] = _json_loads(d.pop("trouble_tags_json", "[]"), [])
        return d

    def list_speaking_attempts(
        self,
        user_id: str,
        profile_id: str,
        *,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT * FROM speaking_attempts
                   WHERE user_id = ? AND profile_id = ?
                   ORDER BY created_at DESC LIMIT ?""",
                (user_id, profile_id, limit),
            ).fetchall()
            return [self._hydrate_attempt(r) for r in rows]

    def list_trouble_spots(self, user_id: str, profile_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT * FROM trouble_spots
                   WHERE user_id = ? AND profile_id = ?
                   ORDER BY resolved ASC, hit_count DESC, last_seen_at DESC""",
                (user_id, profile_id),
            ).fetchall()
            return [{**dict(r), "resolved": bool(r["resolved"])} for r in rows]

    def toggle_trouble_spot_resolved(self, user_id: str, trouble_id: str, resolved: bool) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "UPDATE trouble_spots SET resolved = ? WHERE user_id = ? AND id = ?",
                (1 if resolved else 0, user_id, trouble_id),
            )
            return cur.rowcount > 0

    # ── AI Tutor Threads & Messages ──

    def list_threads(self, user_id: str, profile_id: str = "") -> list[dict[str, Any]]:
        with self.connect() as conn:
            if profile_id:
                rows = conn.execute(
                    """SELECT * FROM advisor_threads
                       WHERE user_id = ? AND (profile_id = ? OR profile_id = '')
                       ORDER BY updated_at DESC""",
                    (user_id, profile_id),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM advisor_threads WHERE user_id = ? ORDER BY updated_at DESC",
                    (user_id,),
                ).fetchall()
            return [dict(r) for r in rows]

    def create_thread(self, user_id: str, profile_id: str, title: str = "Language Tutor") -> dict[str, Any]:
        tid = _new_id("thr")
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO advisor_threads (id, user_id, profile_id, title, conversation_id, created_at, updated_at)
                   VALUES (?, ?, ?, ?, '', ?, ?)""",
                (tid, user_id, profile_id, title.strip()[:100] or "Language Tutor", now, now),
            )
            row = conn.execute("SELECT * FROM advisor_threads WHERE id = ?", (tid,)).fetchone()
            assert row is not None
            return dict(row)

    def get_thread(self, user_id: str, thread_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM advisor_threads WHERE user_id = ? AND id = ?",
                (user_id, thread_id),
            ).fetchone()
            return dict(row) if row else None

    def update_thread(
        self,
        user_id: str,
        thread_id: str,
        *,
        title: str | None = None,
        conversation_id: str | None = None,
    ) -> None:
        updates: dict[str, Any] = {"updated_at": utc_now()}
        if title is not None:
            updates["title"] = title.strip()[:100]
        if conversation_id is not None:
            updates["conversation_id"] = conversation_id.strip()
        cols = ", ".join(f"{k} = ?" for k in updates)
        with self.connect() as conn:
            conn.execute(
                f"UPDATE advisor_threads SET {cols} WHERE user_id = ? AND id = ?",
                (*updates.values(), user_id, thread_id),
            )

    def delete_thread(self, user_id: str, thread_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM advisor_threads WHERE user_id = ? AND id = ?",
                (user_id, thread_id),
            )
            return cur.rowcount > 0

    def list_messages(self, user_id: str, thread_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT * FROM advisor_messages
                   WHERE user_id = ? AND thread_id = ?
                   ORDER BY created_at ASC""",
                (user_id, thread_id),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["proposals"] = _json_loads(d.pop("proposals_json", "[]"), [])
            d["steps"] = _json_loads(d.pop("steps_json", "[]"), [])
            out.append(d)
        return out

    def add_message(
        self,
        user_id: str,
        thread_id: str,
        *,
        role: str,
        content: str,
        proposals: list[dict[str, Any]] | None = None,
        steps: list[dict[str, Any]] | None = None,
        model: str = "",
        duration_seconds: float = 0.0,
    ) -> dict[str, Any]:
        mid = _new_id("msg")
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO advisor_messages (
                    id, thread_id, user_id, role, content, proposals_json, steps_json,
                    model, duration_seconds, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    mid,
                    thread_id,
                    user_id,
                    role,
                    content,
                    json.dumps(proposals or [], ensure_ascii=False),
                    json.dumps(steps or [], ensure_ascii=False),
                    model,
                    round(float(duration_seconds or 0.0), 2),
                    now,
                ),
            )
            conn.execute(
                "UPDATE advisor_threads SET updated_at = ? WHERE id = ?",
                (now, thread_id),
            )
            row = conn.execute("SELECT * FROM advisor_messages WHERE id = ?", (mid,)).fetchone()
            assert row is not None
            d = dict(row)
            d["proposals"] = _json_loads(d.pop("proposals_json", "[]"), [])
            d["steps"] = _json_loads(d.pop("steps_json", "[]"), [])
            return d

    def update_message_proposals(self, user_id: str, message_id: str, proposals: list[dict[str, Any]]) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE advisor_messages SET proposals_json = ? WHERE user_id = ? AND id = ?",
                (json.dumps(proposals, ensure_ascii=False), user_id, message_id),
            )

    # ── Usage & Caps ──

    def log_usage(
        self,
        *,
        user_id: str,
        workflow: str,
        model: str,
        auth_mode: str = "api_key",
        input_tokens: int = 0,
        output_tokens: int = 0,
        cached_tokens: int = 0,
    ) -> None:
        est = estimate_cost_usd(model, input_tokens, output_tokens, cached_tokens)
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO usage_logs (
                    id, user_id, workflow, model, auth_mode, input_tokens, output_tokens,
                    cached_tokens, estimated_usd, month_key, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    _new_id("usg"),
                    user_id,
                    workflow,
                    model,
                    auth_mode,
                    int(input_tokens or 0),
                    int(output_tokens or 0),
                    int(cached_tokens or 0),
                    est,
                    current_month_prefix(),
                    utc_now(),
                ),
            )

    def get_monthly_usage(self, *, month_key: str | None = None, user_id: str | None = None) -> dict[str, Any]:
        mk = month_key or current_month_prefix()
        clauses = ["month_key = ?"]
        params: list[Any] = [mk]
        if user_id:
            clauses.append("user_id = ?")
            params.append(user_id)
        where = " AND ".join(clauses)
        with self.connect() as conn:
            tot = conn.execute(
                f"""SELECT COALESCE(SUM(input_tokens), 0) AS input_tokens,
                           COALESCE(SUM(output_tokens), 0) AS output_tokens,
                           COALESCE(SUM(cached_tokens), 0) AS cached_tokens,
                           COALESCE(SUM(estimated_usd), 0.0) AS estimated_usd,
                           COUNT(*) AS calls
                    FROM usage_logs WHERE {where}""",
                params,
            ).fetchone()
            by_wf = conn.execute(
                f"""SELECT workflow, model, COUNT(*) AS calls,
                           SUM(input_tokens + output_tokens) AS total_tokens,
                           ROUND(SUM(estimated_usd), 4) AS estimated_usd
                    FROM usage_logs WHERE {where}
                    GROUP BY workflow, model
                    ORDER BY total_tokens DESC""",
                params,
            ).fetchall()
        in_tok = int(tot["input_tokens"])
        out_tok = int(tot["output_tokens"])
        return {
            "month": mk,
            "input_tokens": in_tok,
            "output_tokens": out_tok,
            "total_tokens": in_tok + out_tok,
            "cached_tokens": int(tot["cached_tokens"]),
            "estimated_usd": round(float(tot["estimated_usd"]), 4),
            "calls": int(tot["calls"]),
            "breakdown": [dict(r) for r in by_wf],
        }

    # ── Export ──

    def export_user_data(self, user_id: str, profile_id: str) -> dict[str, Any]:
        profile = self.get_profile(user_id, profile_id)
        return {
            "exported_at": utc_now(),
            "app": "language-lab",
            "profile": profile,
            "cards": self.list_cards(user_id, profile_id, include_suspended=True),
            "videos": self.list_videos(user_id, profile_id, status="all"),
            "speak_drills": self.list_speak_drills(user_id, profile_id),
            "speaking_attempts": self.list_speaking_attempts(user_id, profile_id, limit=100),
            "trouble_spots": self.list_trouble_spots(user_id, profile_id),
        }
