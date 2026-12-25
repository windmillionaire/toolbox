from __future__ import annotations

import json
import re
import secrets
import sqlite3
import threading
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    picture TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT 'member',
    created_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_profile (
    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    timezone TEXT NOT NULL DEFAULT '',
    med_name TEXT NOT NULL DEFAULT '',
    med_typical_dose TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    facet_config_json TEXT NOT NULL DEFAULT '',
    facet_history_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS daily_logs (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    local_date TEXT NOT NULL,
    focus INTEGER,
    mood INTEGER,
    energy INTEGER,
    med_status TEXT NOT NULL DEFAULT '',
    med_time_slot TEXT NOT NULL DEFAULT '',
    med_feel_tags_json TEXT NOT NULL DEFAULT '[]',
    context_tags_json TEXT NOT NULL DEFAULT '[]',
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(user_id, local_date)
);
CREATE INDEX IF NOT EXISTS idx_daily_logs_user_date ON daily_logs(user_id, local_date DESC);

CREATE TABLE IF NOT EXISTS moment_pulses (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    local_date TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    time_label TEXT NOT NULL DEFAULT '',
    tz TEXT NOT NULL DEFAULT '',
    focus INTEGER,
    mood INTEGER,
    energy INTEGER,
    med_event TEXT NOT NULL DEFAULT '',
    med_id TEXT NOT NULL DEFAULT '',
    med_name TEXT NOT NULL DEFAULT '',
    med_events_json TEXT NOT NULL DEFAULT '[]',
    tags_json TEXT NOT NULL DEFAULT '[]',
    activity TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    client_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pulses_user_date ON moment_pulses(user_id, local_date DESC, occurred_at DESC);
CREATE INDEX IF NOT EXISTS idx_pulses_user_client ON moment_pulses(user_id, client_id);

CREATE TABLE IF NOT EXISTS experiments (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    catalog_key TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    rule_text TEXT NOT NULL,
    why_it_helps TEXT NOT NULL DEFAULT '',
    goal TEXT NOT NULL DEFAULT 'custom',
    lift TEXT NOT NULL DEFAULT 'micro',
    status TEXT NOT NULL DEFAULT 'active',
    start_date TEXT NOT NULL,
    target_days INTEGER NOT NULL DEFAULT 7,
    verdict_helped TEXT NOT NULL DEFAULT '',
    verdict_effort TEXT NOT NULL DEFAULT '',
    verdict_note TEXT NOT NULL DEFAULT '',
    rotated_count INTEGER NOT NULL DEFAULT 0,
    rotate_after_date TEXT NOT NULL DEFAULT '',
    graduated_at TEXT NOT NULL DEFAULT '',
    shelved_at TEXT NOT NULL DEFAULT '',
    archived_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_experiments_user_status ON experiments(user_id, status, updated_at DESC);

CREATE TABLE IF NOT EXISTS experiment_checkins (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    experiment_id TEXT NOT NULL REFERENCES experiments(id) ON DELETE CASCADE,
    local_date TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'done',
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE(experiment_id, local_date)
);
CREATE INDEX IF NOT EXISTS idx_exp_checkins_user_date ON experiment_checkins(user_id, local_date DESC);

CREATE TABLE IF NOT EXISTS coach_threads (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    conversation_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_coach_threads_user ON coach_threads(user_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS coach_messages (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL REFERENCES coach_threads(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    steps_json TEXT NOT NULL DEFAULT '[]',
    model TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_coach_messages_thread ON coach_messages(thread_id, created_at ASC);

CREATE TABLE IF NOT EXISTS coach_proposals (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL REFERENCES coach_threads(id) ON DELETE CASCADE,
    message_id TEXT NOT NULL REFERENCES coach_messages(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    action_type TEXT NOT NULL,
    title TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'pending',
    applied_result_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_coach_proposals_thread ON coach_proposals(thread_id, created_at ASC);

CREATE TABLE IF NOT EXISTS usage_events (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    workflow TEXT NOT NULL,
    model TEXT NOT NULL DEFAULT '',
    auth_mode TEXT NOT NULL DEFAULT 'api_key',
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cached_tokens INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_usage_user_created ON usage_events(user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS user_tags (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    slug TEXT NOT NULL,
    label TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'context',
    source TEXT NOT NULL DEFAULT 'user',
    active INTEGER NOT NULL DEFAULT 1,
    sort_order INTEGER NOT NULL DEFAULT 100,
    created_at TEXT NOT NULL,
    UNIQUE(user_id, slug)
);
CREATE INDEX IF NOT EXISTS idx_user_tags_user ON user_tags(user_id, active, sort_order ASC);

CREATE TABLE IF NOT EXISTS medications (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    dose TEXT NOT NULL DEFAULT '',
    med_type TEXT NOT NULL DEFAULT 'stimulant',
    active INTEGER NOT NULL DEFAULT 1,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_medications_user ON medications(user_id, active DESC, created_at ASC);

CREATE TABLE IF NOT EXISTS catalog_ideas (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    key TEXT NOT NULL,
    title TEXT NOT NULL,
    rule_text TEXT NOT NULL,
    why_it_helps TEXT NOT NULL DEFAULT '',
    goal TEXT NOT NULL DEFAULT 'custom',
    effort TEXT NOT NULL DEFAULT 'low',
    target_days INTEGER NOT NULL DEFAULT 7,
    source TEXT NOT NULL DEFAULT 'user',
    archived INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    UNIQUE(user_id, key)
);
CREATE INDEX IF NOT EXISTS idx_catalog_ideas_user ON catalog_ideas(user_id, archived, created_at DESC);

CREATE TABLE IF NOT EXISTS dismissed_tag_suggestions (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    slug TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (user_id, slug)
);
"""

DEFAULT_USER_TAGS: list[tuple[str, str, str]] = [
    ("bad_sleep", "Rough sleep", "context"),
    ("good_sleep", "Good sleep", "context"),
    ("ate_protein", "Ate protein", "context"),
    ("skipped_meal", "Skipped meal", "context"),
    ("caffeine", "Caffeine", "context"),
    ("got_outside", "Outside", "context"),
    ("moved", "Moved", "context"),
    ("phone_spiral", "Screen spiral", "context"),
    ("in_flow", "In flow", "context"),
    ("stuck", "Stuck", "context"),
    ("smooth", "Smooth", "feel"),
    ("flat", "Flat", "feel"),
    ("wired", "Wired", "feel"),
    ("anxious", "Anxious", "feel"),
    ("no_appetite", "No appetite", "feel"),
    ("headache", "Headache", "feel"),
]

FACET_SLOTS: tuple[str, ...] = ("focus", "mood", "energy")

DEFAULT_FACETS: dict[str, dict[str, Any]] = {
    "focus": {
        "label": "Focus",
        "options": {"1": "Low", "2": "Okay", "3": "High"},
        "enabled": True,
        "effective_from": "",
    },
    "mood": {
        "label": "Mood",
        "options": {"1": "Low", "2": "Flat", "3": "Good"},
        "enabled": True,
        "effective_from": "",
    },
    "energy": {
        "label": "Energy",
        "options": {"1": "Low", "2": "Steady", "3": "Wired"},
        "enabled": True,
        "effective_from": "",
    },
}


def default_facet_config() -> dict[str, Any]:
    return {
        "facets": {
            slot: {
                "label": spec["label"],
                "options": dict(spec["options"]),
                "enabled": bool(spec["enabled"]),
                "effective_from": "",
            }
            for slot, spec in DEFAULT_FACETS.items()
        },
        "show_meds": None,
        "history": [],
    }


def _normalize_options(raw_opts: Any, fallback: dict[str, str]) -> dict[str, str]:
    out = dict(fallback)
    if isinstance(raw_opts, list) and len(raw_opts) == 3:
        for idx, k in enumerate(("1", "2", "3")):
            val = str(raw_opts[idx] or "").strip()[:20]
            if val:
                out[k] = val
    elif isinstance(raw_opts, dict):
        for k in ("1", "2", "3"):
            raw_v = raw_opts.get(k)
            if raw_v is None:
                raw_v = raw_opts.get(int(k))
            if raw_v is not None:
                val = str(raw_v or "").strip()[:20]
                if val:
                    out[k] = val
    return out


def _normalize_facet_config(raw_cfg: Any, raw_history: Any = None) -> dict[str, Any]:
    base = default_facet_config()
    if isinstance(raw_cfg, dict):
        raw_facets = raw_cfg.get("facets") if isinstance(raw_cfg.get("facets"), dict) else raw_cfg
        for slot in FACET_SLOTS:
            item = raw_facets.get(slot) if isinstance(raw_facets, dict) else None
            if not isinstance(item, dict):
                continue
            cur = base["facets"][slot]
            lbl = str(item.get("label") or "").strip()[:24]
            if lbl:
                cur["label"] = lbl
            if "options" in item:
                cur["options"] = _normalize_options(item.get("options"), cur["options"])
            if "enabled" in item:
                cur["enabled"] = bool(item.get("enabled"))
            if "effective_from" in item:
                cur["effective_from"] = str(item.get("effective_from") or "").strip()[:40]
        if "show_meds" in raw_cfg:
            sm = raw_cfg.get("show_meds")
            base["show_meds"] = None if sm is None else bool(sm)
    if isinstance(raw_history, list):
        base["history"] = [h for h in raw_history if isinstance(h, dict)][-50:]
    return base


def _clean_value_map(raw_map: Any) -> dict[int, int] | None:
    if not isinstance(raw_map, dict):
        return None
    out: dict[int, int] = {1: 1, 2: 2, 3: 3}
    changed = False
    for k in (1, 2, 3):
        raw_v = raw_map.get(str(k))
        if raw_v is None:
            raw_v = raw_map.get(k)
        if raw_v is None:
            continue
        try:
            iv = int(raw_v)
        except (TypeError, ValueError):
            continue
        if iv in VALID_SCALES:
            if iv != k:
                changed = True
            out[k] = iv
    return out if changed else None

VALID_MED_TYPES = {
    "stimulant",
    "non_stimulant",
    "antidepressant",
    "mood",
    "mood_anxiety",
    "anxiety_sleep",
    "sleep",
    "supplement",
    "other",
}
MED_TYPE_LABELS: dict[str, str] = {
    "stimulant": "Stimulant",
    "non_stimulant": "Non-stimulant",
    "antidepressant": "Antidepressant",
    "mood": "Antidepressant",
    "mood_anxiety": "Anxiety / Sleep",
    "anxiety_sleep": "Anxiety / Sleep",
    "sleep": "Sleep",
    "supplement": "Supplement",
    "other": "Other",
}
VALID_TAG_CATEGORIES = {"feel", "context"}
_SLUG_RE = re.compile(r"[^a-z0-9]+")


def slugify_tag(raw: str) -> str:
    return _SLUG_RE.sub("_", str(raw or "").strip().lower()).strip("_")[:40]

VALID_SCALES = {1, 2, 3}
VALID_MED_STATUS = {"", "none", "taken", "half"}
VALID_MED_SLOTS = {"", "morning", "midday", "afternoon"}
VALID_MED_EVENTS = {"", "no_med", "took_med", "kicking_in", "peaking", "wearing_off", "crash"}
VALID_GOALS = {"start", "focus", "mood", "meds", "sleep", "custom"}
VALID_LIFTS = {"low", "medium", "high", "micro", "light"}
VALID_EXP_STATUS = {"active", "playbook", "shelved", "archived"}
VALID_CHECKIN_STATUS = {"done", "partial", "skipped"}
VALID_HELPED = {"", "helped", "meh", "worse"}
VALID_EFFORT = {"", "easy", "medium", "too_hard"}


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(7)}"


def _loads_json(raw: str | None, fallback: Any) -> Any:
    if not raw:
        return fallback
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return fallback


def _clean_scale(val: Any) -> int | None:
    if val is None or val == "":
        return None
    try:
        iv = int(val)
    except (TypeError, ValueError):
        return None
    return iv if iv in VALID_SCALES else None


def _clean_tags(raw: Any, *, max_items: int = 16) -> list[str]:
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        s = str(item or "").strip().lower()[:40]
        if s and s not in seen:
            seen.add(s)
            out.append(s)
            if len(out) >= max_items:
                break
    return out


class FocusDB:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._lock = threading.RLock()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(SCHEMA_SQL)
            # Idempotent migrations for existing DBs
            cols = {row["name"] for row in conn.execute("PRAGMA table_info(moment_pulses)").fetchall()}
            if "activity" not in cols:
                conn.execute("ALTER TABLE moment_pulses ADD COLUMN activity TEXT NOT NULL DEFAULT ''")
            if "med_id" not in cols:
                conn.execute("ALTER TABLE moment_pulses ADD COLUMN med_id TEXT NOT NULL DEFAULT ''")
            if "med_name" not in cols:
                conn.execute("ALTER TABLE moment_pulses ADD COLUMN med_name TEXT NOT NULL DEFAULT ''")
            if "med_events_json" not in cols:
                conn.execute("ALTER TABLE moment_pulses ADD COLUMN med_events_json TEXT NOT NULL DEFAULT '[]'")
            if "tz" not in cols:
                conn.execute("ALTER TABLE moment_pulses ADD COLUMN tz TEXT NOT NULL DEFAULT ''")
            prof_cols = {row["name"] for row in conn.execute("PRAGMA table_info(user_profile)").fetchall()}
            if "facet_config_json" not in prof_cols:
                conn.execute("ALTER TABLE user_profile ADD COLUMN facet_config_json TEXT NOT NULL DEFAULT ''")
            if "facet_history_json" not in prof_cols:
                conn.execute("ALTER TABLE user_profile ADD COLUMN facet_history_json TEXT NOT NULL DEFAULT '[]'")

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    # ── Users & Profile ──────────────────────────────────────────────────────

    def upsert_user(self, *, email: str, name: str, picture: str, role: str) -> dict[str, Any]:
        now = utc_now_iso()
        norm_email = email.strip().lower()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE email = ?", (norm_email,)).fetchone()
            if row:
                uid = str(row["id"])
                conn.execute(
                    "UPDATE users SET name = ?, picture = ?, role = ?, last_seen_at = ? WHERE id = ?",
                    (name or row["name"], picture or row["picture"], role, now, uid),
                )
            else:
                uid = new_id("usr")
                conn.execute(
                    "INSERT INTO users (id, email, name, picture, role, created_at, last_seen_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (uid, norm_email, name or norm_email.split("@")[0], picture or "", role, now, now),
                )
            conn.execute(
                """
                INSERT OR IGNORE INTO user_profile (user_id, timezone, med_name, med_typical_dose, notes, created_at, updated_at)
                VALUES (?, '', '', '', '', ?, ?)
                """,
                (uid, now, now),
            )
            updated = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
            assert updated is not None
            return dict(updated)

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return dict(row) if row else None

    def get_profile(self, user_id: str) -> dict[str, Any]:
        now = utc_now_iso()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM user_profile WHERE user_id = ?", (user_id,)).fetchone()
            if not row:
                conn.execute(
                    "INSERT OR IGNORE INTO user_profile (user_id, timezone, med_name, med_typical_dose, notes, created_at, updated_at) VALUES (?, '', '', '', '', ?, ?)",
                    (user_id, now, now),
                )
                row = conn.execute("SELECT * FROM user_profile WHERE user_id = ?", (user_id,)).fetchone()
            assert row is not None
            return dict(row)

    def update_profile(self, user_id: str, updates: dict[str, Any]) -> dict[str, Any]:
        self.get_profile(user_id)
        allowed = {"timezone", "med_name", "med_typical_dose", "notes"}
        cols: list[str] = []
        vals: list[Any] = []
        for k, v in updates.items():
            if k not in allowed:
                continue
            limit = 1000 if k == "notes" else 120
            cols.append(f"{k} = ?")
            vals.append(str(v or "").strip()[:limit])
        if cols:
            cols.append("updated_at = ?")
            vals.append(utc_now_iso())
            vals.append(user_id)
            with self._lock, self._connect() as conn:
                conn.execute(f"UPDATE user_profile SET {', '.join(cols)} WHERE user_id = ?", vals)
        return self.get_profile(user_id)

    def get_facet_config(self, user_id: str) -> dict[str, Any]:
        prof = self.get_profile(user_id)
        raw_cfg = _loads_json(prof.get("facet_config_json"), {})
        raw_hist = _loads_json(prof.get("facet_history_json"), [])
        return _normalize_facet_config(raw_cfg, raw_hist)

    def update_facet_config(
        self,
        user_id: str,
        updates: dict[str, Any],
        *,
        continuity: str = "mapped",
        value_maps: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        cur = self.get_facet_config(user_id)
        now = utc_now_iso()
        facets_in = updates.get("facets") if isinstance(updates.get("facets"), dict) else {}
        # Also allow flat slot keys at top level for resilience with LLM payloads
        for slot in FACET_SLOTS:
            if slot not in facets_in and isinstance(updates.get(slot), dict):
                facets_in = {**facets_in, slot: updates[slot]}

        def _norm_cont(raw_c: Any) -> str:
            c = str(raw_c or continuity or "mapped").strip().lower()
            if c in {"discontinuous", "fresh", "reset", "new", "new_metric", "break"}:
                return "discontinuous"
            return "mapped"

        history = list(cur.get("history") or [])
        remaps_to_apply: list[tuple[str, dict[int, int]]] = []
        vmaps_dict = value_maps if isinstance(value_maps, dict) else {}

        for slot in FACET_SLOTS:
            patch = facets_in.get(slot)
            if not isinstance(patch, dict):
                continue
            prev = cur["facets"][slot]
            next_label = prev["label"]
            if "label" in patch and str(patch.get("label") or "").strip():
                next_label = str(patch["label"]).strip()[:24]
            next_options = (
                _normalize_options(patch.get("options"), prev["options"])
                if "options" in patch
                else dict(prev["options"])
            )
            next_enabled = bool(patch["enabled"]) if "enabled" in patch else bool(prev["enabled"])
            slot_cont = _norm_cont(patch.get("continuity") or continuity)

            raw_vm = patch.get("value_map") if "value_map" in patch else vmaps_dict.get(slot)
            clean_vm = _clean_value_map(raw_vm) if slot_cont == "mapped" else None

            meaning_changed = next_label != prev["label"] or next_options != prev["options"]
            next_eff = prev.get("effective_from", "")
            if meaning_changed or clean_vm:
                if slot_cont == "discontinuous":
                    next_eff = now
                elif clean_vm:
                    remaps_to_apply.append((slot, clean_vm))
                history.append(
                    {
                        "changed_at": now,
                        "slot": slot,
                        "old_label": prev["label"],
                        "old_options": dict(prev["options"]),
                        "new_label": next_label,
                        "new_options": dict(next_options),
                        "continuity": slot_cont,
                        "value_map": {str(k): v for k, v in clean_vm.items()} if clean_vm else None,
                    }
                )
            elif slot_cont == "discontinuous" and patch.get("reset_effective_from"):
                next_eff = now

            cur["facets"][slot] = {
                "label": next_label,
                "options": next_options,
                "enabled": next_enabled,
                "effective_from": next_eff,
            }

        if "show_meds" in updates:
            sm = updates.get("show_meds")
            cur["show_meds"] = None if sm is None else bool(sm)

        history = history[-50:]
        stored_cfg = {"facets": cur["facets"], "show_meds": cur["show_meds"]}

        with self._lock, self._connect() as conn:
            for slot, vm in remaps_to_apply:
                if slot not in FACET_SLOTS:
                    continue
                conn.execute(
                    f"""
                    UPDATE moment_pulses
                    SET {slot} = CASE {slot}
                        WHEN 1 THEN ?
                        WHEN 2 THEN ?
                        WHEN 3 THEN ?
                        ELSE {slot}
                    END
                    WHERE user_id = ? AND {slot} IN (1, 2, 3)
                    """,
                    (vm[1], vm[2], vm[3], user_id),
                )
                conn.execute(
                    f"""
                    UPDATE daily_logs
                    SET {slot} = CASE {slot}
                        WHEN 1 THEN ?
                        WHEN 2 THEN ?
                        WHEN 3 THEN ?
                        ELSE {slot}
                    END
                    WHERE user_id = ? AND {slot} IN (1, 2, 3)
                    """,
                    (vm[1], vm[2], vm[3], user_id),
                )
            conn.execute(
                """
                UPDATE user_profile
                SET facet_config_json = ?, facet_history_json = ?, updated_at = ?
                WHERE user_id = ?
                """,
                (json.dumps(stored_cfg), json.dumps(history), now, user_id),
            )
        return self.get_facet_config(user_id)

    def reset_facet_config(self, user_id: str) -> dict[str, Any]:
        cur = self.get_facet_config(user_id)
        defaults = default_facet_config()
        now = utc_now_iso()
        history = list(cur.get("history") or [])
        for slot in FACET_SLOTS:
            prev = cur["facets"][slot]
            dflt = defaults["facets"][slot]
            if prev["label"] != dflt["label"] or prev["options"] != dflt["options"] or prev.get("effective_from"):
                history.append(
                    {
                        "changed_at": now,
                        "slot": slot,
                        "old_label": prev["label"],
                        "old_options": dict(prev["options"]),
                        "new_label": dflt["label"],
                        "new_options": dict(dflt["options"]),
                        "continuity": "mapped",
                        "value_map": None,
                    }
                )
        history = history[-50:]
        stored_cfg = {"facets": defaults["facets"], "show_meds": None}
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE user_profile
                SET facet_config_json = ?, facet_history_json = ?, updated_at = ?
                WHERE user_id = ?
                """,
                (json.dumps(stored_cfg), json.dumps(history), now, user_id),
            )
        return self.get_facet_config(user_id)

    # ── Daily Logs ───────────────────────────────────────────────────────────

    @staticmethod
    def _row_to_daily(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["med_feel_tags"] = _loads_json(d.pop("med_feel_tags_json", "[]"), [])
        d["context_tags"] = _loads_json(d.pop("context_tags_json", "[]"), [])
        return d

    def upsert_daily_log(self, user_id: str, local_date: str, data: dict[str, Any]) -> dict[str, Any]:
        day = str(local_date)[:10]
        now = utc_now_iso()
        with self._lock, self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM daily_logs WHERE user_id = ? AND local_date = ?", (user_id, day)
            ).fetchone()
            cur = self._row_to_daily(existing) if existing else {}

            focus = _clean_scale(data["focus"]) if "focus" in data else cur.get("focus")
            mood = _clean_scale(data["mood"]) if "mood" in data else cur.get("mood")
            energy = _clean_scale(data["energy"]) if "energy" in data else cur.get("energy")

            med_status = str(data.get("med_status", cur.get("med_status", ""))).strip().lower()
            if med_status not in VALID_MED_STATUS:
                med_status = cur.get("med_status", "")

            med_time_slot = str(data.get("med_time_slot", cur.get("med_time_slot", ""))).strip().lower()
            if med_time_slot not in VALID_MED_SLOTS:
                med_time_slot = ""
            if med_status == "none":
                med_time_slot = ""

            med_feel_tags = (
                _clean_tags(data["med_feel_tags"])
                if "med_feel_tags" in data
                else list(cur.get("med_feel_tags") or [])
            )
            if med_status == "none":
                med_feel_tags = []

            context_tags = (
                _clean_tags(data["context_tags"])
                if "context_tags" in data
                else list(cur.get("context_tags") or [])
            )
            note = (
                str(data["note"] or "").strip()[:500]
                if "note" in data
                else str(cur.get("note") or "")
            )

            lid = str(existing["id"]) if existing else new_id("day")
            conn.execute(
                """
                INSERT INTO daily_logs (
                    id, user_id, local_date, focus, mood, energy,
                    med_status, med_time_slot, med_feel_tags_json, context_tags_json,
                    note, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, local_date) DO UPDATE SET
                    focus = excluded.focus,
                    mood = excluded.mood,
                    energy = excluded.energy,
                    med_status = excluded.med_status,
                    med_time_slot = excluded.med_time_slot,
                    med_feel_tags_json = excluded.med_feel_tags_json,
                    context_tags_json = excluded.context_tags_json,
                    note = excluded.note,
                    updated_at = excluded.updated_at
                """,
                (
                    lid,
                    user_id,
                    day,
                    focus,
                    mood,
                    energy,
                    med_status,
                    med_time_slot,
                    json.dumps(med_feel_tags),
                    json.dumps(context_tags),
                    note,
                    now,
                    now,
                ),
            )
            saved = conn.execute(
                "SELECT * FROM daily_logs WHERE user_id = ? AND local_date = ?", (user_id, day)
            ).fetchone()
            assert saved is not None
            return self._row_to_daily(saved)

    def get_daily_log(self, user_id: str, local_date: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM daily_logs WHERE user_id = ? AND local_date = ?",
                (user_id, str(local_date)[:10]),
            ).fetchone()
            return self._row_to_daily(row) if row else None

    def list_daily_logs(self, user_id: str, *, since_date: str = "", limit: int = 120) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            if since_date:
                rows = conn.execute(
                    "SELECT * FROM daily_logs WHERE user_id = ? AND local_date >= ? ORDER BY local_date DESC LIMIT ?",
                    (user_id, since_date[:10], limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM daily_logs WHERE user_id = ? ORDER BY local_date DESC LIMIT ?",
                    (user_id, limit),
                ).fetchall()
            return [self._row_to_daily(r) for r in rows]

    # ── Anytime Moment Pulses ────────────────────────────────────────────────

    @staticmethod
    def _row_to_pulse(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["tags"] = _loads_json(d.pop("tags_json", "[]"), [])
        raw_me = _loads_json(d.pop("med_events_json", "[]"), [])
        med_events: list[dict[str, str]] = []
        if isinstance(raw_me, list):
            for item in raw_me:
                if not isinstance(item, dict):
                    continue
                ev = str(item.get("event") or item.get("med_event") or "").strip().lower()
                if not ev or ev not in VALID_MED_EVENTS:
                    continue
                med_events.append(
                    {
                        "med_id": str(item.get("med_id") or "").strip()[:60],
                        "med_name": str(item.get("med_name") or "").strip()[:120],
                        "med_type": str(item.get("med_type") or "").strip().lower()[:40],
                        "event": ev,
                    }
                )
        if not med_events and str(d.get("med_event") or "").strip():
            legacy_ev = str(d.get("med_event") or "").strip().lower()
            if legacy_ev in VALID_MED_EVENTS and legacy_ev:
                med_events = [
                    {
                        "med_id": str(d.get("med_id") or "").strip()[:60],
                        "med_name": str(d.get("med_name") or "").strip()[:120],
                        "med_type": "",
                        "event": legacy_ev,
                    }
                ]
        d["med_events"] = med_events
        return d

    @staticmethod
    def _pick_primary_med_event(med_events: list[dict[str, str]]) -> dict[str, str] | None:
        if not med_events:
            return None
        for item in med_events:
            if item.get("med_type") == "stimulant":
                return item
        return med_events[0]

    @staticmethod
    def _normalize_med_events(
        conn: sqlite3.Connection,
        user_id: str,
        raw_med_events: Any,
    ) -> list[dict[str, str]]:
        if not isinstance(raw_med_events, list):
            return []
        med_rows = conn.execute(
            "SELECT id, name, dose, med_type FROM medications WHERE user_id = ?",
            (user_id,),
        ).fetchall()
        meds_by_id = {str(r["id"]): r for r in med_rows}

        out: list[dict[str, str]] = []
        idx_by_key: dict[str, int] = {}
        for item in raw_med_events:
            if not isinstance(item, dict):
                continue
            ev = str(item.get("event") or item.get("med_event") or "").strip().lower()
            if not ev or ev not in VALID_MED_EVENTS:
                continue
            mid = str(item.get("med_id") or "").strip()[:60]
            mname = str(item.get("med_name") or "").strip()[:120]
            mtype = str(item.get("med_type") or "").strip().lower()[:40]
            if mid:
                mrow = meds_by_id.get(mid)
                if mrow is not None:
                    if not mname:
                        mname = f"{mrow['name']} {mrow['dose']}".strip()[:120]
                    if not mtype or mtype not in VALID_MED_TYPES:
                        mtype = str(mrow["med_type"] or "").strip().lower()
                else:
                    mid = ""
            if mtype and mtype not in VALID_MED_TYPES:
                mtype = ""

            entry = {
                "med_id": mid,
                "med_name": mname,
                "med_type": mtype,
                "event": ev,
            }
            dedupe_key = f"id:{mid}" if mid else (f"name:{mname.lower()}" if mname else "generic")
            if dedupe_key in idx_by_key:
                out[idx_by_key[dedupe_key]] = entry
            else:
                if len(out) >= 24:
                    continue
                idx_by_key[dedupe_key] = len(out)
                out.append(entry)
        return out

    def create_pulse(self, user_id: str, data: dict[str, Any]) -> dict[str, Any]:
        now = utc_now_iso()
        client_id = str(data.get("client_id") or "").strip()[:80]
        with self._lock, self._connect() as conn:
            if client_id:
                dup = conn.execute(
                    "SELECT * FROM moment_pulses WHERE user_id = ? AND client_id = ?",
                    (user_id, client_id),
                ).fetchone()
                if dup:
                    return self._row_to_pulse(dup)

            local_date = str(data.get("local_date") or date.today().isoformat())[:10]
            occurred_at = str(data.get("occurred_at") or now)[:40]
            time_label = str(data.get("time_label") or "")[:16]
            tz = str(data.get("tz") or "").strip()[:64]
            focus = _clean_scale(data.get("focus"))
            mood = _clean_scale(data.get("mood"))
            energy = _clean_scale(data.get("energy"))

            med_events = self._normalize_med_events(conn, user_id, data.get("med_events"))
            if med_events:
                primary = self._pick_primary_med_event(med_events)
                assert primary is not None
                med_event = primary["event"]
                med_id = primary["med_id"]
                med_name = primary["med_name"]
            else:
                med_event = str(data.get("med_event") or "").strip().lower()
                if med_event not in VALID_MED_EVENTS:
                    med_event = ""
                med_id = str(data.get("med_id") or "").strip()[:60]
                med_name = str(data.get("med_name") or "").strip()[:120]
                med_type = ""
                if med_id:
                    mrow = conn.execute(
                        "SELECT name, dose, med_type FROM medications WHERE id = ? AND user_id = ?",
                        (med_id, user_id),
                    ).fetchone()
                    if mrow:
                        if not med_name:
                            med_name = f"{mrow['name']} {mrow['dose']}".strip()[:120]
                        med_type = str(mrow["med_type"] or "").strip().lower()
                    else:
                        med_id = ""
                if not med_event:
                    med_id = ""
                    med_name = ""
                    med_events = []
                else:
                    if med_event == "no_med" and not med_id and not med_name:
                        med_id = ""
                        med_name = ""
                    med_events = [
                        {
                            "med_id": med_id,
                            "med_name": med_name,
                            "med_type": med_type if med_type in VALID_MED_TYPES else "",
                            "event": med_event,
                        }
                    ]

            tags = _clean_tags(data.get("tags"))
            activity = str(data.get("activity") or "").strip()[:120]
            note = str(data.get("note") or "").strip()[:300]

            pid = new_id("pls")
            conn.execute(
                """
                INSERT INTO moment_pulses (
                    id, user_id, local_date, occurred_at, time_label, tz,
                    focus, mood, energy, med_event, med_id, med_name,
                    med_events_json, tags_json, activity, note, client_id, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pid,
                    user_id,
                    local_date,
                    occurred_at,
                    time_label,
                    tz,
                    focus,
                    mood,
                    energy,
                    med_event,
                    med_id,
                    med_name,
                    json.dumps(med_events),
                    json.dumps(tags),
                    activity,
                    note,
                    client_id,
                    now,
                ),
            )
            saved = conn.execute("SELECT * FROM moment_pulses WHERE id = ?", (pid,)).fetchone()
            assert saved is not None
            return self._row_to_pulse(saved)

    def list_pulses(
        self,
        user_id: str,
        *,
        local_date: str = "",
        since_date: str = "",
        limit: int = 300,
    ) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            if local_date:
                rows = conn.execute(
                    "SELECT * FROM moment_pulses WHERE user_id = ? AND local_date = ? ORDER BY occurred_at ASC LIMIT ?",
                    (user_id, local_date[:10], limit),
                ).fetchall()
            elif since_date:
                rows = conn.execute(
                    "SELECT * FROM moment_pulses WHERE user_id = ? AND local_date >= ? ORDER BY occurred_at DESC LIMIT ?",
                    (user_id, since_date[:10], limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM moment_pulses WHERE user_id = ? ORDER BY occurred_at DESC LIMIT ?",
                    (user_id, limit),
                ).fetchall()
            return [self._row_to_pulse(r) for r in rows]

    def get_pulse(self, user_id: str, pulse_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM moment_pulses WHERE id = ? AND user_id = ?",
                (pulse_id, user_id),
            ).fetchone()
            return self._row_to_pulse(row) if row else None

    def update_pulse(
        self, user_id: str, pulse_id: str, updates: dict[str, Any]
    ) -> dict[str, Any] | None:
        cur = self.get_pulse(user_id, pulse_id)
        if not cur:
            return None

        local_date = (
            str(updates["local_date"])[:10]
            if "local_date" in updates and str(updates["local_date"] or "").strip()
            else cur["local_date"]
        )
        time_label = (
            str(updates["time_label"] or "").strip()[:16]
            if "time_label" in updates
            else cur["time_label"]
        )
        if "occurred_at" in updates and str(updates["occurred_at"] or "").strip():
            occurred_at = str(updates["occurred_at"]).strip()[:40]
        elif (
            ("local_date" in updates and local_date != cur["local_date"])
            or ("time_label" in updates and time_label != cur["time_label"])
        ):
            hhmm = time_label if (len(time_label) == 5 and time_label[2] == ":") else "12:00"
            occurred_at = f"{local_date}T{hhmm}:00+00:00"
        else:
            occurred_at = cur["occurred_at"]

        focus = _clean_scale(updates["focus"]) if "focus" in updates else cur["focus"]
        mood = _clean_scale(updates["mood"]) if "mood" in updates else cur["mood"]
        energy = _clean_scale(updates["energy"]) if "energy" in updates else cur["energy"]

        tags = _clean_tags(updates["tags"]) if "tags" in updates else list(cur["tags"])
        activity = (
            str(updates["activity"] or "").strip()[:120]
            if "activity" in updates
            else cur["activity"]
        )
        note = str(updates["note"] or "").strip()[:300] if "note" in updates else cur["note"]

        with self._lock, self._connect() as conn:
            has_med_events_update = "med_events" in updates and updates["med_events"] is not None
            has_legacy_med_update = any(k in updates for k in ("med_event", "med_id", "med_name"))

            if has_med_events_update:
                med_events = self._normalize_med_events(conn, user_id, updates["med_events"])
                if med_events:
                    primary = self._pick_primary_med_event(med_events)
                    assert primary is not None
                    med_event = primary["event"]
                    med_id = primary["med_id"]
                    med_name = primary["med_name"]
                else:
                    # Explicit empty med_events clears meds unless legacy med_event was also supplied
                    legacy_ev = (
                        str(updates.get("med_event") or "").strip().lower()
                        if "med_event" in updates
                        else ""
                    )
                    if legacy_ev in VALID_MED_EVENTS and legacy_ev:
                        med_event = legacy_ev
                        med_id = str(updates.get("med_id") or "").strip()[:60]
                        med_name = str(updates.get("med_name") or "").strip()[:120]
                        med_type = ""
                        if med_id:
                            mrow = conn.execute(
                                "SELECT name, dose, med_type FROM medications WHERE id = ? AND user_id = ?",
                                (med_id, user_id),
                            ).fetchone()
                            if mrow:
                                if not med_name:
                                    med_name = f"{mrow['name']} {mrow['dose']}".strip()[:120]
                                med_type = str(mrow["med_type"] or "").strip().lower()
                            else:
                                med_id = ""
                        med_events = [
                            {
                                "med_id": med_id,
                                "med_name": med_name,
                                "med_type": med_type if med_type in VALID_MED_TYPES else "",
                                "event": med_event,
                            }
                        ]
                    else:
                        med_event = ""
                        med_id = ""
                        med_name = ""
                        med_events = []
            elif has_legacy_med_update:
                if "med_event" in updates:
                    med_event = str(updates["med_event"] or "").strip().lower()
                    if med_event not in VALID_MED_EVENTS:
                        med_event = ""
                else:
                    med_event = cur["med_event"]

                med_id = str(updates["med_id"] or "").strip()[:60] if "med_id" in updates else cur["med_id"]
                med_name = (
                    str(updates["med_name"] or "").strip()[:120]
                    if "med_name" in updates
                    else cur["med_name"]
                )
                med_type = ""
                if not med_event:
                    med_id = ""
                    med_name = ""
                    med_events = []
                else:
                    if med_id:
                        mrow = conn.execute(
                            "SELECT name, dose, med_type FROM medications WHERE id = ? AND user_id = ?",
                            (med_id, user_id),
                        ).fetchone()
                        if mrow:
                            if "med_id" in updates and not ("med_name" in updates and med_name):
                                med_name = f"{mrow['name']} {mrow['dose']}".strip()[:120]
                            elif not med_name:
                                med_name = f"{mrow['name']} {mrow['dose']}".strip()[:120]
                            med_type = str(mrow["med_type"] or "").strip().lower()
                        else:
                            med_id = ""
                            if not ("med_name" in updates and med_name):
                                med_name = ""
                    if med_event == "no_med" and "med_id" not in updates and "med_name" not in updates:
                        # Preserve legacy clear behavior when caller switches to bare no_med
                        if not cur.get("med_id") and not cur.get("med_name"):
                            med_id = ""
                            med_name = ""
                    med_events = [
                        {
                            "med_id": med_id,
                            "med_name": med_name,
                            "med_type": med_type if med_type in VALID_MED_TYPES else "",
                            "event": med_event,
                        }
                    ]
            else:
                med_event = cur["med_event"]
                med_id = cur["med_id"]
                med_name = cur["med_name"]
                med_events = list(cur.get("med_events") or [])

            if (
                focus is None
                and mood is None
                and energy is None
                and not med_event
                and not med_events
                and not tags
                and not activity
                and not note
            ):
                raise ValueError("Select at least one facet, tag, activity, or note.")

            conn.execute(
                """
                UPDATE moment_pulses
                SET local_date = ?, occurred_at = ?, time_label = ?,
                    focus = ?, mood = ?, energy = ?,
                    med_event = ?, med_id = ?, med_name = ?, med_events_json = ?,
                    tags_json = ?, activity = ?, note = ?
                WHERE id = ? AND user_id = ?
                """,
                (
                    local_date,
                    occurred_at,
                    time_label,
                    focus,
                    mood,
                    energy,
                    med_event,
                    med_id,
                    med_name,
                    json.dumps(med_events),
                    json.dumps(tags),
                    activity,
                    note,
                    pulse_id,
                    user_id,
                ),
            )
            row = conn.execute(
                "SELECT * FROM moment_pulses WHERE id = ? AND user_id = ?",
                (pulse_id, user_id),
            ).fetchone()
            return self._row_to_pulse(row) if row else None

    def delete_pulse(self, user_id: str, pulse_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM moment_pulses WHERE id = ? AND user_id = ?",
                (pulse_id, user_id),
            )
            return cur.rowcount > 0

    # ── Custom Context Tags ──────────────────────────────────────────────────

    def _ensure_default_tags(self, conn: sqlite3.Connection, user_id: str) -> None:
        count = conn.execute(
            "SELECT COUNT(1) AS n FROM user_tags WHERE user_id = ?", (user_id,)
        ).fetchone()
        if count and int(count["n"]) > 0:
            return
        now = utc_now_iso()
        for idx, (slug, label, cat) in enumerate(DEFAULT_USER_TAGS):
            conn.execute(
                """
                INSERT OR IGNORE INTO user_tags (id, user_id, slug, label, category, source, active, sort_order, created_at)
                VALUES (?, ?, ?, ?, ?, 'default', 1, ?, ?)
                """,
                (new_id("tag"), user_id, slug, label, cat, idx, now),
            )

    def list_user_tags(self, user_id: str, *, include_inactive: bool = False) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            self._ensure_default_tags(conn, user_id)
            if include_inactive:
                rows = conn.execute(
                    "SELECT * FROM user_tags WHERE user_id = ? ORDER BY active DESC, sort_order ASC, created_at ASC",
                    (user_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM user_tags WHERE user_id = ? AND active = 1 ORDER BY sort_order ASC, created_at ASC",
                    (user_id,),
                ).fetchall()
            return [dict(r) for r in rows]

    def add_user_tag(
        self,
        user_id: str,
        *,
        label: str,
        slug: str = "",
        category: str = "context",
        source: str = "user",
    ) -> dict[str, Any]:
        clean_label = str(label or "").strip()[:40]
        clean_slug = slugify_tag(slug or clean_label)
        if not clean_slug:
            raise ValueError("Tag label must include letters or numbers.")
        if not clean_label:
            clean_label = clean_slug.replace("_", " ").capitalize()
        cat = category.strip().lower()
        if cat not in VALID_TAG_CATEGORIES:
            cat = "context"
        src = source.strip().lower() if source.strip().lower() in {"default", "user", "advisor", "research"} else "user"
        now = utc_now_iso()
        with self._lock, self._connect() as conn:
            self._ensure_default_tags(conn, user_id)
            conn.execute(
                "DELETE FROM dismissed_tag_suggestions WHERE user_id = ? AND slug = ?",
                (user_id, clean_slug),
            )
            existing = conn.execute(
                "SELECT * FROM user_tags WHERE user_id = ? AND slug = ?",
                (user_id, clean_slug),
            ).fetchone()
            if existing:
                conn.execute(
                    "UPDATE user_tags SET label = ?, category = ?, active = 1 WHERE id = ?",
                    (clean_label, cat, existing["id"]),
                )
                row = conn.execute("SELECT * FROM user_tags WHERE id = ?", (existing["id"],)).fetchone()
                assert row is not None
                return dict(row)
            max_row = conn.execute(
                "SELECT COALESCE(MAX(sort_order), 50) AS m FROM user_tags WHERE user_id = ?",
                (user_id,),
            ).fetchone()
            next_order = int(max_row["m"]) + 1 if max_row else 100
            tid = new_id("tag")
            conn.execute(
                """
                INSERT INTO user_tags (id, user_id, slug, label, category, source, active, sort_order, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (tid, user_id, clean_slug, clean_label, cat, src, next_order, now),
            )
            row = conn.execute("SELECT * FROM user_tags WHERE id = ?", (tid,)).fetchone()
            assert row is not None
            return dict(row)

    def remove_user_tag(self, user_id: str, slug: str) -> bool:
        clean_slug = slugify_tag(slug)
        with self._lock, self._connect() as conn:
            self._ensure_default_tags(conn, user_id)
            row = conn.execute(
                "SELECT id, source FROM user_tags WHERE user_id = ? AND slug = ?",
                (user_id, clean_slug),
            ).fetchone()
            if not row:
                return False
            if row["source"] == "default":
                conn.execute("UPDATE user_tags SET active = 0 WHERE id = ?", (row["id"],))
            else:
                conn.execute("DELETE FROM user_tags WHERE id = ?", (row["id"],))
            return True

    def rename_user_tag(
        self,
        user_id: str,
        old_slug: str,
        new_label: str,
        *,
        category: str | None = None,
    ) -> dict[str, Any] | None:
        clean_old = slugify_tag(old_slug)
        clean_label = str(new_label or "").strip()[:40]
        clean_new = slugify_tag(clean_label)
        if not clean_old or not clean_new:
            raise ValueError("Tag label must include letters or numbers.")
        now = utc_now_iso()
        with self._lock, self._connect() as conn:
            self._ensure_default_tags(conn, user_id)
            src_row = conn.execute(
                "SELECT * FROM user_tags WHERE user_id = ? AND slug = ?",
                (user_id, clean_old),
            ).fetchone()
            if not src_row:
                return None
            next_cat = (
                category.strip().lower()
                if category and category.strip().lower() in VALID_TAG_CATEGORIES
                else str(src_row["category"] or "context")
            )
            if clean_new == clean_old:
                conn.execute(
                    "UPDATE user_tags SET label = ?, category = ?, active = 1 WHERE id = ?",
                    (clean_label, next_cat, src_row["id"]),
                )
                row = conn.execute("SELECT * FROM user_tags WHERE id = ?", (src_row["id"],)).fetchone()
                assert row is not None
                return dict(row)

            # Check if destination slug already exists (merge cleanly)
            dst_row = conn.execute(
                "SELECT * FROM user_tags WHERE user_id = ? AND slug = ?",
                (user_id, clean_new),
            ).fetchone()
            if dst_row:
                conn.execute(
                    "UPDATE user_tags SET label = ?, category = ?, active = 1 WHERE id = ?",
                    (clean_label, next_cat, dst_row["id"]),
                )
                if src_row["source"] == "default":
                    conn.execute("UPDATE user_tags SET active = 0 WHERE id = ?", (src_row["id"],))
                else:
                    conn.execute("DELETE FROM user_tags WHERE id = ?", (src_row["id"],))
                target_id = dst_row["id"]
            elif src_row["source"] == "default":
                conn.execute("UPDATE user_tags SET active = 0 WHERE id = ?", (src_row["id"],))
                target_id = new_id("tag")
                conn.execute(
                    """
                    INSERT INTO user_tags (id, user_id, slug, label, category, source, active, sort_order, created_at)
                    VALUES (?, ?, ?, ?, ?, 'user', 1, ?, ?)
                    """,
                    (target_id, user_id, clean_new, clean_label, next_cat, int(src_row["sort_order"]), now),
                )
            else:
                conn.execute(
                    "UPDATE user_tags SET slug = ?, label = ?, category = ?, active = 1 WHERE id = ?",
                    (clean_new, clean_label, next_cat, src_row["id"]),
                )
                target_id = src_row["id"]

            # Migrate historical tag slugs in pulses and legacy daily_logs
            pulse_rows = conn.execute(
                "SELECT id, tags_json FROM moment_pulses WHERE user_id = ? AND tags_json LIKE ?",
                (user_id, f'%"{clean_old}"%'),
            ).fetchall()
            for pr in pulse_rows:
                tags = _loads_json(pr["tags_json"], [])
                if not isinstance(tags, list) or clean_old not in tags:
                    continue
                replaced: list[str] = []
                for t in tags:
                    nt = clean_new if t == clean_old else t
                    if nt and nt not in replaced:
                        replaced.append(nt)
                conn.execute(
                    "UPDATE moment_pulses SET tags_json = ? WHERE id = ?",
                    (json.dumps(replaced), pr["id"]),
                )

            daily_rows = conn.execute(
                "SELECT id, context_tags_json FROM daily_logs WHERE user_id = ? AND context_tags_json LIKE ?",
                (user_id, f'%"{clean_old}"%'),
            ).fetchall()
            for dr in daily_rows:
                tags = _loads_json(dr["context_tags_json"], [])
                if not isinstance(tags, list) or clean_old not in tags:
                    continue
                replaced = []
                for t in tags:
                    nt = clean_new if t == clean_old else t
                    if nt and nt not in replaced:
                        replaced.append(nt)
                conn.execute(
                    "UPDATE daily_logs SET context_tags_json = ? WHERE id = ?",
                    (json.dumps(replaced), dr["id"]),
                )

            row = conn.execute("SELECT * FROM user_tags WHERE id = ?", (target_id,)).fetchone()
            assert row is not None
            return dict(row)

    def restore_default_tags(self, user_id: str) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            self._ensure_default_tags(conn, user_id)
            conn.execute(
                "UPDATE user_tags SET active = 1 WHERE user_id = ? AND source = 'default'",
                (user_id,),
            )
        return self.list_user_tags(user_id)

    def list_dismissed_tag_suggestions(self, user_id: str) -> set[str]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT slug FROM dismissed_tag_suggestions WHERE user_id = ?",
                (user_id,),
            ).fetchall()
            return {str(r["slug"]) for r in rows if r["slug"]}

    def dismiss_tag_suggestion(self, user_id: str, slug: str) -> str:
        clean_slug = slugify_tag(slug)
        if not clean_slug:
            raise ValueError("Invalid tag suggestion slug.")
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO dismissed_tag_suggestions (user_id, slug, created_at) VALUES (?, ?, ?)",
                (user_id, clean_slug, utc_now_iso()),
            )
        return clean_slug

    def undismiss_tag_suggestion(self, user_id: str, slug: str) -> bool:
        clean_slug = slugify_tag(slug)
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM dismissed_tag_suggestions WHERE user_id = ? AND slug = ?",
                (user_id, clean_slug),
            )
            return cur.rowcount > 0

    def list_recent_activities(self, user_id: str, *, limit: int = 24) -> list[str]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT activity, COUNT(1) AS cnt, MAX(occurred_at) AS last_seen
                FROM moment_pulses
                WHERE user_id = ? AND TRIM(activity) != ''
                GROUP BY LOWER(TRIM(activity))
                ORDER BY cnt DESC, last_seen DESC
                LIMIT ?
                """,
                (user_id, limit),
            ).fetchall()
            return [str(r["activity"]).strip() for r in rows if str(r["activity"]).strip()]

    # ── Medications ──────────────────────────────────────────────────────────

    def list_medications(self, user_id: str, *, active_only: bool = False) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM medications WHERE user_id = ? ORDER BY active DESC, created_at ASC",
                (user_id,),
            ).fetchall()
            if not rows:
                # Seamless migration from legacy profile.med_name if populated
                prof = conn.execute(
                    "SELECT med_name, med_typical_dose FROM user_profile WHERE user_id = ?",
                    (user_id,),
                ).fetchone()
                if prof and str(prof["med_name"] or "").strip():
                    now = utc_now_iso()
                    conn.execute(
                        """
                        INSERT INTO medications (id, user_id, name, dose, med_type, active, notes, created_at, updated_at)
                        VALUES (?, ?, ?, ?, 'stimulant', 1, '', ?, ?)
                        """,
                        (
                            new_id("med"),
                            user_id,
                            str(prof["med_name"]).strip()[:80],
                            str(prof["med_typical_dose"] or "").strip()[:60],
                            now,
                            now,
                        ),
                    )
                    rows = conn.execute(
                        "SELECT * FROM medications WHERE user_id = ? ORDER BY active DESC, created_at ASC",
                        (user_id,),
                    ).fetchall()
            items = [dict(r) for r in rows]
            if active_only:
                items = [m for m in items if int(m.get("active") or 0) == 1]
            return items

    def create_medication(self, user_id: str, data: dict[str, Any]) -> dict[str, Any]:
        name = str(data.get("name") or "").strip()[:80]
        if not name:
            raise ValueError("Medication name is required.")
        dose = str(data.get("dose") or "").strip()[:60]
        med_type = str(data.get("med_type") or "stimulant").strip().lower()
        if med_type not in VALID_MED_TYPES:
            med_type = "other"
        notes = str(data.get("notes") or "").strip()[:300]
        now = utc_now_iso()
        mid = new_id("med")
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO medications (id, user_id, name, dose, med_type, active, notes, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?)
                """,
                (mid, user_id, name, dose, med_type, notes, now, now),
            )
            # If the user had manually hidden meds earlier, re-enable auto-visibility upon adding a med
            prof_row = conn.execute(
                "SELECT facet_config_json FROM user_profile WHERE user_id = ?",
                (user_id,),
            ).fetchone()
            if prof_row and prof_row["facet_config_json"]:
                cfg_obj = _loads_json(prof_row["facet_config_json"], {})
                if isinstance(cfg_obj, dict) and cfg_obj.get("show_meds") is False:
                    cfg_obj["show_meds"] = None
                    conn.execute(
                        "UPDATE user_profile SET facet_config_json = ?, updated_at = ? WHERE user_id = ?",
                        (json.dumps(cfg_obj), now, user_id),
                    )
            row = conn.execute("SELECT * FROM medications WHERE id = ?", (mid,)).fetchone()
            assert row is not None
            return dict(row)

    def update_medication(
        self, user_id: str, med_id: str, updates: dict[str, Any]
    ) -> dict[str, Any] | None:
        cols: list[str] = []
        vals: list[Any] = []
        if "name" in updates and str(updates["name"]).strip():
            cols.append("name = ?")
            vals.append(str(updates["name"]).strip()[:80])
        if "dose" in updates:
            cols.append("dose = ?")
            vals.append(str(updates["dose"] or "").strip()[:60])
        if "med_type" in updates and str(updates["med_type"]).strip().lower() in VALID_MED_TYPES:
            cols.append("med_type = ?")
            vals.append(str(updates["med_type"]).strip().lower())
        if "active" in updates:
            cols.append("active = ?")
            vals.append(1 if bool(updates["active"]) else 0)
        if "notes" in updates:
            cols.append("notes = ?")
            vals.append(str(updates["notes"] or "").strip()[:300])
        if not cols:
            with self._lock, self._connect() as conn:
                row = conn.execute(
                    "SELECT * FROM medications WHERE id = ? AND user_id = ?", (med_id, user_id)
                ).fetchone()
                return dict(row) if row else None
        cols.append("updated_at = ?")
        vals.append(utc_now_iso())
        vals.extend([med_id, user_id])
        with self._lock, self._connect() as conn:
            conn.execute(
                f"UPDATE medications SET {', '.join(cols)} WHERE id = ? AND user_id = ?",
                vals,
            )
            row = conn.execute(
                "SELECT * FROM medications WHERE id = ? AND user_id = ?",
                (med_id, user_id),
            ).fetchone()
            return dict(row) if row else None

    def delete_medication(self, user_id: str, med_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM medications WHERE id = ? AND user_id = ?",
                (med_id, user_id),
            )
            return cur.rowcount > 0

    # ── Custom Lab Deck Ideas ────────────────────────────────────────────────

    def list_custom_ideas(
        self, user_id: str, *, include_archived: bool = False
    ) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            if include_archived:
                rows = conn.execute(
                    "SELECT * FROM catalog_ideas WHERE user_id = ? ORDER BY created_at DESC",
                    (user_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM catalog_ideas WHERE user_id = ? AND archived = 0 ORDER BY created_at DESC",
                    (user_id,),
                ).fetchall()
            return [dict(r) for r in rows]

    def create_custom_idea(self, user_id: str, data: dict[str, Any]) -> dict[str, Any]:
        title = str(data.get("title") or "").strip()[:140]
        if not title:
            raise ValueError("Idea title is required.")
        rule_text = str(data.get("rule_text") or title).strip()[:320]
        why = str(data.get("why_it_helps") or "").strip()[:360]
        goal = str(data.get("goal") or "custom").strip().lower()
        if goal not in VALID_GOALS:
            goal = "custom"
        effort = str(data.get("effort") or data.get("lift") or "low").strip().lower()
        if effort == "micro":
            effort = "low"
        elif effort == "light":
            effort = "medium"
        if effort not in {"low", "medium", "high"}:
            effort = "low"
        try:
            target_days = max(3, min(30, int(data.get("target_days") or 7)))
        except (TypeError, ValueError):
            target_days = 7
        source = str(data.get("source") or "user").strip().lower()
        if source not in {"user", "advisor", "research"}:
            source = "user"
        base_key = slugify_tag(data.get("key") or title) or new_id("idea")
        key = f"custom_{base_key}" if not base_key.startswith("custom_") else base_key
        now = utc_now_iso()

        with self._lock, self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM catalog_ideas WHERE user_id = ? AND key = ?",
                (user_id, key),
            ).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE catalog_ideas
                    SET title = ?, rule_text = ?, why_it_helps = ?, goal = ?, effort = ?, target_days = ?, archived = 0
                    WHERE id = ?
                    """,
                    (title, rule_text, why, goal, effort, target_days, existing["id"]),
                )
                row = conn.execute("SELECT * FROM catalog_ideas WHERE id = ?", (existing["id"],)).fetchone()
                assert row is not None
                return dict(row)
            iid = new_id("ida")
            conn.execute(
                """
                INSERT INTO catalog_ideas (
                    id, user_id, key, title, rule_text, why_it_helps,
                    goal, effort, target_days, source, archived, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (iid, user_id, key, title, rule_text, why, goal, effort, target_days, source, now),
            )
            row = conn.execute("SELECT * FROM catalog_ideas WHERE id = ?", (iid,)).fetchone()
            assert row is not None
            return dict(row)

    def delete_custom_idea(self, user_id: str, idea_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM catalog_ideas WHERE id = ? AND user_id = ?",
                (idea_id, user_id),
            )
            return cur.rowcount > 0

    # ── Experiments & Playbook ───────────────────────────────────────────────

    def create_experiment(self, user_id: str, data: dict[str, Any]) -> dict[str, Any]:
        now = utc_now_iso()
        eid = new_id("exp")
        title = str(data.get("title") or "").strip()[:140]
        rule_text = str(data.get("rule_text") or title).strip()[:320]
        why = str(data.get("why_it_helps") or "").strip()[:360]
        catalog_key = str(data.get("catalog_key") or "").strip()[:80]
        goal = str(data.get("goal") or "custom").strip().lower()
        if goal not in VALID_GOALS:
            goal = "custom"
        lift = str(data.get("effort") or data.get("lift") or "low").strip().lower()
        if lift == "micro":
            lift = "low"
        elif lift == "light":
            lift = "medium"
        if lift not in {"low", "medium", "high"}:
            lift = "low"
        status = str(data.get("status") or "active").strip().lower()
        if status not in VALID_EXP_STATUS:
            status = "active"
        start_date = str(data.get("start_date") or date.today().isoformat())[:10]
        try:
            target_days = max(3, min(30, int(data.get("target_days") or 7)))
        except (TypeError, ValueError):
            target_days = 7

        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO experiments (
                    id, user_id, catalog_key, title, rule_text, why_it_helps,
                    goal, lift, status, start_date, target_days,
                    created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    eid,
                    user_id,
                    catalog_key,
                    title,
                    rule_text,
                    why,
                    goal,
                    lift,
                    status,
                    start_date,
                    target_days,
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM experiments WHERE id = ?", (eid,)).fetchone()
            assert row is not None
            return dict(row)

    def list_experiments(self, user_id: str) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM experiments WHERE user_id = ?
                ORDER BY
                    CASE status
                        WHEN 'active' THEN 0
                        WHEN 'playbook' THEN 1
                        WHEN 'shelved' THEN 2
                        ELSE 3
                    END,
                    updated_at DESC
                """,
                (user_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_experiment(self, user_id: str, experiment_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM experiments WHERE id = ? AND user_id = ?",
                (experiment_id, user_id),
            ).fetchone()
            return dict(row) if row else None

    def update_experiment(
        self,
        user_id: str,
        experiment_id: str,
        updates: dict[str, Any],
        *,
        today_date: date | None = None,
    ) -> dict[str, Any] | None:
        cur = self.get_experiment(user_id, experiment_id)
        if not cur:
            return None
        now = utc_now_iso()
        cols: list[str] = []
        vals: list[Any] = []

        if "title" in updates and str(updates["title"]).strip():
            cols.append("title = ?")
            vals.append(str(updates["title"]).strip()[:140])
        if "rule_text" in updates and str(updates["rule_text"]).strip():
            cols.append("rule_text = ?")
            vals.append(str(updates["rule_text"]).strip()[:320])
        if "why_it_helps" in updates:
            cols.append("why_it_helps = ?")
            vals.append(str(updates["why_it_helps"] or "").strip()[:360])
        if "goal" in updates and str(updates["goal"]).strip().lower() in VALID_GOALS:
            cols.append("goal = ?")
            vals.append(str(updates["goal"]).strip().lower())
        if "effort" in updates or "lift" in updates:
            raw_eff = str(updates.get("effort") or updates.get("lift") or "").strip().lower()
            if raw_eff == "micro":
                raw_eff = "low"
            elif raw_eff == "light":
                raw_eff = "medium"
            if raw_eff in {"low", "medium", "high"}:
                cols.append("lift = ?")
                vals.append(raw_eff)
        if "target_days" in updates:
            try:
                td = max(3, min(30, int(updates["target_days"])))
                cols.append("target_days = ?")
                vals.append(td)
            except (TypeError, ValueError):
                pass
        if "verdict_helped" in updates:
            vh = str(updates["verdict_helped"] or "").strip().lower()
            if vh in VALID_HELPED:
                cols.append("verdict_helped = ?")
                vals.append(vh)
        if "verdict_effort" in updates:
            ve = str(updates["verdict_effort"] or "").strip().lower()
            if ve in VALID_EFFORT:
                cols.append("verdict_effort = ?")
                vals.append(ve)
        if "verdict_note" in updates:
            cols.append("verdict_note = ?")
            vals.append(str(updates["verdict_note"] or "").strip()[:400])

        if "status" in updates:
            new_status = str(updates["status"]).strip().lower()
            if new_status in VALID_EXP_STATUS:
                cols.append("status = ?")
                vals.append(new_status)
                if new_status == "playbook":
                    cols.append("graduated_at = ?")
                    vals.append(now)
                elif new_status == "shelved":
                    cols.append("shelved_at = ?")
                    vals.append(now)
                    rotate_days = 30
                    try:
                        if updates.get("rotate_days"):
                            rotate_days = max(7, min(180, int(updates["rotate_days"])))
                    except (TypeError, ValueError):
                        pass
                    ref_today = today_date or date.today()
                    rotate_date = (ref_today + timedelta(days=rotate_days)).isoformat()
                    cols.append("rotate_after_date = ?")
                    vals.append(str(updates.get("rotate_after_date") or rotate_date)[:10])
                elif new_status == "archived":
                    cols.append("archived_at = ?")
                    vals.append(now)
                elif new_status == "active" and cur["status"] != "active":
                    ref_today = today_date or date.today()
                    cols.append("start_date = ?")
                    vals.append(str(updates.get("start_date") or ref_today.isoformat())[:10])
                    cols.append("rotated_count = ?")
                    vals.append(int(cur.get("rotated_count") or 0) + 1)

        if not cols:
            return cur
        cols.append("updated_at = ?")
        vals.append(now)
        vals.extend([experiment_id, user_id])
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE experiments SET {', '.join(cols)} WHERE id = ? AND user_id = ?", vals)
            row = conn.execute(
                "SELECT * FROM experiments WHERE id = ? AND user_id = ?",
                (experiment_id, user_id),
            ).fetchone()
            return dict(row) if row else None

    def delete_experiment(self, user_id: str, experiment_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM experiments WHERE id = ? AND user_id = ?",
                (experiment_id, user_id),
            )
            return cur.rowcount > 0

    def upsert_experiment_checkin(
        self,
        user_id: str,
        experiment_id: str,
        local_date: str,
        status: str = "done",
        note: str = "",
    ) -> dict[str, Any] | None:
        st = status.strip().lower()
        if st not in VALID_CHECKIN_STATUS:
            st = "done"
        day = str(local_date)[:10]
        now = utc_now_iso()
        with self._lock, self._connect() as conn:
            owner = conn.execute(
                "SELECT 1 FROM experiments WHERE id = ? AND user_id = ?",
                (experiment_id, user_id),
            ).fetchone()
            if not owner:
                return None
            cid = new_id("chk")
            conn.execute(
                """
                INSERT INTO experiment_checkins (id, user_id, experiment_id, local_date, status, note, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(experiment_id, local_date) DO UPDATE SET
                    status = excluded.status,
                    note = excluded.note
                """,
                (cid, user_id, experiment_id, day, st, str(note or "").strip()[:300], now),
            )
            row = conn.execute(
                "SELECT * FROM experiment_checkins WHERE experiment_id = ? AND local_date = ?",
                (experiment_id, day),
            ).fetchone()
            return dict(row) if row else None

    def delete_experiment_checkin(self, user_id: str, experiment_id: str, local_date: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM experiment_checkins WHERE user_id = ? AND experiment_id = ? AND local_date = ?",
                (user_id, experiment_id, str(local_date)[:10]),
            )
            return cur.rowcount > 0

    def list_experiment_checkins(
        self, user_id: str, *, experiment_id: str = "", since_date: str = ""
    ) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            clauses = ["user_id = ?"]
            params: list[Any] = [user_id]
            if experiment_id:
                clauses.append("experiment_id = ?")
                params.append(experiment_id)
            if since_date:
                clauses.append("local_date >= ?")
                params.append(since_date[:10])
            rows = conn.execute(
                f"SELECT * FROM experiment_checkins WHERE {' AND '.join(clauses)} ORDER BY local_date DESC",
                params,
            ).fetchall()
            return [dict(r) for r in rows]

    # ── AI Coach Threads, Messages, Proposals & Usage ────────────────────────

    def create_thread(self, user_id: str, title: str = "Advisor") -> dict[str, Any]:
        now = utc_now_iso()
        tid = new_id("thr")
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO coach_threads (id, user_id, title, conversation_id, created_at, updated_at) VALUES (?, ?, ?, '', ?, ?)",
                (tid, user_id, title.strip()[:80] or "Advisor", now, now),
            )
            row = conn.execute("SELECT * FROM coach_threads WHERE id = ?", (tid,)).fetchone()
            assert row is not None
            return dict(row)

    def list_threads(self, user_id: str, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM coach_threads WHERE user_id = ? ORDER BY updated_at DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_thread(self, user_id: str, thread_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM coach_threads WHERE id = ? AND user_id = ?",
                (thread_id, user_id),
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
        cols: list[str] = ["updated_at = ?"]
        vals: list[Any] = [utc_now_iso()]
        if title is not None:
            cols.append("title = ?")
            vals.append(title.strip()[:80])
        if conversation_id is not None:
            cols.append("conversation_id = ?")
            vals.append(conversation_id)
        vals.extend([thread_id, user_id])
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE coach_threads SET {', '.join(cols)} WHERE id = ? AND user_id = ?", vals)

    def delete_thread(self, user_id: str, thread_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM coach_threads WHERE id = ? AND user_id = ?",
                (thread_id, user_id),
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
        now = utc_now_iso()
        mid = new_id("msg")
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO coach_messages (id, thread_id, user_id, role, content, steps_json, model, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (mid, thread_id, user_id, role, content, json.dumps(steps or []), model, now),
            )
            conn.execute("UPDATE coach_threads SET updated_at = ? WHERE id = ?", (now, thread_id))
            row = conn.execute("SELECT * FROM coach_messages WHERE id = ?", (mid,)).fetchone()
            assert row is not None
            d = dict(row)
            d["steps"] = _loads_json(d.pop("steps_json", "[]"), [])
            return d

    def list_messages(self, user_id: str, thread_id: str) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM coach_messages WHERE user_id = ? AND thread_id = ? ORDER BY created_at ASC",
                (user_id, thread_id),
            ).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                d["steps"] = _loads_json(d.pop("steps_json", "[]"), [])
                out.append(d)
            return out

    def create_proposals(
        self,
        user_id: str,
        thread_id: str,
        message_id: str,
        proposals: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        now = utc_now_iso()
        saved: list[dict[str, Any]] = []
        with self._lock, self._connect() as conn:
            for item in proposals:
                pid = new_id("prp")
                action_type = str(item.get("action_type") or "start_experiment").strip()
                title = str(item.get("title") or "Suggested experiment").strip()[:140]
                summary = str(item.get("summary") or "").strip()[:360]
                payload = item.get("payload") if isinstance(item.get("payload"), dict) else {}
                conn.execute(
                    """
                    INSERT INTO coach_proposals (
                        id, thread_id, message_id, user_id, action_type, title, summary,
                        payload_json, status, applied_result_json, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', '{}', ?, ?)
                    """,
                    (pid, thread_id, message_id, user_id, action_type, title, summary, json.dumps(payload), now, now),
                )
                row = conn.execute("SELECT * FROM coach_proposals WHERE id = ?", (pid,)).fetchone()
                if row:
                    d = dict(row)
                    d["payload"] = _loads_json(d.pop("payload_json", "{}"), {})
                    d["applied_result"] = _loads_json(d.pop("applied_result_json", "{}"), {})
                    saved.append(d)
        return saved

    def list_proposals(self, user_id: str, thread_id: str) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM coach_proposals WHERE user_id = ? AND thread_id = ? ORDER BY created_at ASC",
                (user_id, thread_id),
            ).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                d["payload"] = _loads_json(d.pop("payload_json", "{}"), {})
                d["applied_result"] = _loads_json(d.pop("applied_result_json", "{}"), {})
                out.append(d)
            return out

    def get_proposal(self, user_id: str, proposal_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM coach_proposals WHERE id = ? AND user_id = ?",
                (proposal_id, user_id),
            ).fetchone()
            if not row:
                return None
            d = dict(row)
            d["payload"] = _loads_json(d.pop("payload_json", "{}"), {})
            d["applied_result"] = _loads_json(d.pop("applied_result_json", "{}"), {})
            return d

    def mark_proposal(
        self,
        user_id: str,
        proposal_id: str,
        status: str,
        applied_result: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        now = utc_now_iso()
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE coach_proposals SET status = ?, applied_result_json = ?, updated_at = ? WHERE id = ? AND user_id = ?",
                (status, json.dumps(applied_result or {}), now, proposal_id, user_id),
            )
        return self.get_proposal(user_id, proposal_id)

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
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO usage_events (id, user_id, workflow, model, auth_mode, input_tokens, output_tokens, cached_tokens, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_id("usg"),
                    user_id,
                    workflow,
                    model,
                    auth_mode,
                    int(u.get("input_tokens") or 0),
                    int(u.get("output_tokens") or 0),
                    int(u.get("cached_tokens") or 0),
                    utc_now_iso(),
                ),
            )

    def monthly_token_usage(self, user_id: str | None = None) -> int:
        month_prefix = datetime.now(UTC).strftime("%Y-%m")
        with self._lock, self._connect() as conn:
            if user_id:
                row = conn.execute(
                    """
                    SELECT COALESCE(SUM(input_tokens + output_tokens), 0) AS total
                    FROM usage_events
                    WHERE user_id = ? AND auth_mode = 'api_key' AND created_at LIKE ?
                    """,
                    (user_id, f"{month_prefix}%"),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT COALESCE(SUM(input_tokens + output_tokens), 0) AS total
                    FROM usage_events
                    WHERE auth_mode = 'api_key' AND created_at LIKE ?
                    """,
                    (f"{month_prefix}%",),
                ).fetchone()
            return int(row["total"]) if row else 0
