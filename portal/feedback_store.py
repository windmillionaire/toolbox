from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import tempfile
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger("wake_hub.feedback_store")

APP_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
EVENT_ID_RE = re.compile(r"^[a-zA-Z0-9._-]{4,80}$")

VALID_CATEGORIES = (
    "missing_tool",
    "ux_friction",
    "bug_or_parser",
    "feature_idea",
    "prompt_or_context",
)
VALID_SEVERITIES = ("low", "medium", "high")
VALID_TRIGGERS = ("agent_observation", "user_request")
VALID_STATUSES = ("new", "triaged", "planned", "done", "wontfix")

_SEVERITY_RANK = {"low": 0, "medium": 1, "high": 2}
OPEN_STATUSES = frozenset({"new", "triaged", "planned"})
MERGEABLE_STATUSES = frozenset({"new", "triaged", "planned"})
MAX_ITEMS = 1000
MAX_SEEN_IDS_PER_ITEM = 50

# Defense-in-depth PII redaction patterns (mirrors host-side scrubbing)
_SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_EIN_RE = re.compile(r"\b\d{2}-\d{7}\b")
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_LONG_DIGITS_RE = re.compile(r"\b(?:\d[ -]?){9,19}\d\b")
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


class FeedbackValidationError(ValueError):
    pass


def _utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def scrub_text(raw: Any, *, max_len: int) -> str:
    text = str(raw or "")
    text = _CTRL_RE.sub("", text).strip()
    if not text:
        return ""
    text = _SSN_RE.sub("[REDACTED-SSN]", text)
    text = _EIN_RE.sub("[REDACTED-EIN]", text)
    text = _EMAIL_RE.sub("[REDACTED-EMAIL]", text)
    text = _LONG_DIGITS_RE.sub("[REDACTED-NUM]", text)
    if len(text) > max_len:
        text = text[: max_len - 1].rstrip() + "…"
    return text


def compute_fingerprint(app_key: str, category: str, title: str) -> str:
    norm_title = re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()
    digest = hashlib.sha256(f"{app_key}|{category}|{norm_title}".encode()).hexdigest()
    return digest[:16]


def _default_doc() -> dict[str, Any]:
    return {
        "version": 1,
        "updated_at": "",
        "items": [],
    }


def _compute_etag(doc: dict[str, Any]) -> str:
    canonical = json.dumps(doc, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return f'"{hashlib.sha256(canonical).hexdigest()[:24]}"'


def _sanitize_meta(raw: Any) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {"model": "", "release": "", "user_role": "", "active_tab": ""}
    role = str(raw.get("user_role") or "").strip().lower()
    if role not in {"admin", "member", ""}:
        role = ""
    return {
        "model": scrub_text(raw.get("model"), max_len=64),
        "release": scrub_text(raw.get("release"), max_len=64),
        "user_role": role,
        "active_tab": scrub_text(raw.get("active_tab"), max_len=48),
    }


def _normalize_incoming_event(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise FeedbackValidationError("Feedback event must be an object.")

    app_key = str(raw.get("app_key") or "").strip().lower()
    if not APP_KEY_RE.match(app_key):
        raise FeedbackValidationError(f"Invalid app_key: {app_key!r}")

    category = str(raw.get("category") or "").strip().lower()
    if category not in VALID_CATEGORIES:
        raise FeedbackValidationError(f"Invalid category: {category!r}")

    severity = str(raw.get("severity") or "medium").strip().lower()
    if severity not in VALID_SEVERITIES:
        severity = "medium"

    trigger = str(raw.get("trigger") or "agent_observation").strip().lower()
    if trigger not in VALID_TRIGGERS:
        trigger = "agent_observation"

    title = scrub_text(raw.get("title"), max_len=140)
    if len(title) < 3:
        raise FeedbackValidationError("Feedback title must be at least 3 characters.")

    detail = scrub_text(raw.get("detail"), max_len=1600)
    if len(detail) < 5:
        raise FeedbackValidationError("Feedback detail must be at least 5 characters.")

    user_context = scrub_text(raw.get("user_context"), max_len=600)
    suggested_fix = scrub_text(raw.get("suggested_fix"), max_len=800)

    created_at = str(raw.get("created_at") or "").strip()
    if not created_at or len(created_at) > 32:
        created_at = _utc_now_iso()

    raw_event_id = str(raw.get("event_id") or "").strip()
    if raw_event_id and EVENT_ID_RE.match(raw_event_id):
        event_id = raw_event_id
    else:
        basis = f"{app_key}|{category}|{title}|{detail[:120]}|{created_at}"
        event_id = f"ev_{hashlib.sha256(basis.encode('utf-8')).hexdigest()[:16]}"

    return {
        "event_id": event_id,
        "app_key": app_key,
        "category": category,
        "severity": severity,
        "trigger": trigger,
        "title": title,
        "detail": detail,
        "user_context": user_context,
        "suggested_fix": suggested_fix,
        "created_at": created_at,
        "meta": _sanitize_meta(raw.get("meta")),
        "fingerprint": compute_fingerprint(app_key, category, title),
    }


def _normalize_stored_item(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    item_id = str(raw.get("id") or "").strip()
    app_key = str(raw.get("app_key") or "").strip().lower()
    category = str(raw.get("category") or "").strip().lower()
    if not item_id or not APP_KEY_RE.match(app_key) or category not in VALID_CATEGORIES:
        return None

    severity = str(raw.get("severity") or "medium").strip().lower()
    if severity not in VALID_SEVERITIES:
        severity = "medium"

    trigger = str(raw.get("trigger") or "agent_observation").strip().lower()
    if trigger not in VALID_TRIGGERS:
        trigger = "agent_observation"

    status = str(raw.get("status") or "new").strip().lower()
    if status not in VALID_STATUSES:
        status = "new"

    title = scrub_text(raw.get("title"), max_len=140)
    detail = scrub_text(raw.get("detail"), max_len=1600)
    if not title or not detail:
        return None

    created_at = str(raw.get("created_at") or _utc_now_iso())[:32]
    last_seen_at = str(raw.get("last_seen_at") or created_at)[:32]
    updated_at = str(raw.get("updated_at") or last_seen_at)[:32]
    occurrences = max(1, int(raw.get("occurrences") or 1))
    raw_seen = raw.get("seen_event_ids")
    seen_ids = (
        [str(x).strip() for x in raw_seen if isinstance(x, str) and x.strip()][-MAX_SEEN_IDS_PER_ITEM:]
        if isinstance(raw_seen, list)
        else []
    )
    fingerprint = str(raw.get("fingerprint") or "").strip() or compute_fingerprint(
        app_key, category, title
    )

    return {
        "id": item_id,
        "app_key": app_key,
        "category": category,
        "severity": severity,
        "trigger": trigger,
        "status": status,
        "title": title,
        "detail": detail,
        "user_context": scrub_text(raw.get("user_context"), max_len=600),
        "suggested_fix": scrub_text(raw.get("suggested_fix"), max_len=800),
        "admin_notes": scrub_text(raw.get("admin_notes"), max_len=2000),
        "fingerprint": fingerprint,
        "occurrences": occurrences,
        "seen_event_ids": seen_ids,
        "created_at": created_at,
        "last_seen_at": last_seen_at,
        "updated_at": updated_at,
        "meta": _sanitize_meta(raw.get("meta")),
    }


def _public_item(item: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in item.items() if k != "seen_event_ids"}


def _trim_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if len(items) <= MAX_ITEMS:
        return items
    # Keep all open items first, then newest closed items up to MAX_ITEMS
    open_items = [it for it in items if it["status"] in OPEN_STATUSES]
    closed_items = [it for it in items if it["status"] not in OPEN_STATUSES]
    closed_items.sort(key=lambda x: x.get("last_seen_at", ""), reverse=True)
    keep_closed = max(0, MAX_ITEMS - len(open_items))
    combined = open_items + closed_items[:keep_closed]
    if len(combined) > MAX_ITEMS:
        combined.sort(key=lambda x: x.get("last_seen_at", ""), reverse=True)
        combined = combined[:MAX_ITEMS]
    return combined


@dataclass(frozen=True)
class FeedbackSnapshot:
    doc: dict[str, Any]
    generation: str
    etag: str

    @property
    def items(self) -> list[dict[str, Any]]:
        return self.doc["items"]

    def summary_counts(self) -> dict[str, int]:
        new_count = 0
        open_count = 0
        user_req_open = 0
        for item in self.items:
            st = item["status"]
            if st == "new":
                new_count += 1
            if st in OPEN_STATUSES:
                open_count += 1
                if item.get("trigger") == "user_request":
                    user_req_open += 1
        return {
            "new": new_count,
            "open": open_count,
            "user_requests_open": user_req_open,
            "total": len(self.items),
        }

    def detailed_counts(self) -> dict[str, Any]:
        by_status = {s: 0 for s in VALID_STATUSES}
        by_category = {c: 0 for c in VALID_CATEGORIES}
        by_trigger = {t: 0 for t in VALID_TRIGGERS}
        by_app: dict[str, int] = {}
        open_by_app: dict[str, int] = {}
        for item in self.items:
            st = item["status"]
            by_status[st] = by_status.get(st, 0) + 1
            by_category[item["category"]] = by_category.get(item["category"], 0) + 1
            by_trigger[item["trigger"]] = by_trigger.get(item["trigger"], 0) + 1
            app = item["app_key"]
            by_app[app] = by_app.get(app, 0) + 1
            if st in OPEN_STATUSES:
                open_by_app[app] = open_by_app.get(app, 0) + 1
        return {
            **self.summary_counts(),
            "by_status": by_status,
            "by_category": by_category,
            "by_trigger": by_trigger,
            "by_app": by_app,
            "open_by_app": open_by_app,
        }


class FeedbackStore:
    """Stores categorized agent/user-requested feedback in GCS or a local JSON file."""

    def __init__(
        self,
        *,
        gcs_bucket: str = "",
        gcs_object: str = "feedback.json",
        local_path: Path | None = None,
        cache_ttl_sec: float = 15.0,
    ) -> None:
        self._gcs_bucket = gcs_bucket.strip()
        self._gcs_object = gcs_object.strip() or "feedback.json"
        self._local_path = local_path
        self._cache_ttl_sec = max(0.0, cache_ttl_sec)
        self._lock = threading.Lock()
        self._cached: FeedbackSnapshot | None = None
        self._cached_at: float = 0.0
        self._gcs_client: Any = None

    def _get_gcs_blob(self) -> Any:
        if self._gcs_client is None:
            from google.cloud import storage

            self._gcs_client = storage.Client()
        return self._gcs_client.bucket(self._gcs_bucket).blob(self._gcs_object)

    def _parse_doc(self, raw_bytes: bytes) -> dict[str, Any]:
        parsed = json.loads(raw_bytes.decode("utf-8"))
        if not isinstance(parsed, dict):
            return _default_doc()
        raw_items = parsed.get("items")
        items: list[dict[str, Any]] = []
        if isinstance(raw_items, list):
            for entry in raw_items:
                norm = _normalize_stored_item(entry)
                if norm is not None:
                    items.append(norm)
        items.sort(key=lambda x: x.get("last_seen_at", ""), reverse=True)
        return {
            "version": int(parsed.get("version", 1)),
            "updated_at": str(parsed.get("updated_at") or ""),
            "items": items,
        }

    def _read_uncached(self) -> FeedbackSnapshot:
        if self._gcs_bucket:
            from google.api_core.exceptions import NotFound

            blob = self._get_gcs_blob()
            try:
                raw = blob.download_as_bytes()
                generation = str(blob.generation or 0)
                doc = self._parse_doc(raw)
                return FeedbackSnapshot(doc=doc, generation=generation, etag=_compute_etag(doc))
            except NotFound:
                doc = _default_doc()
                return FeedbackSnapshot(doc=doc, generation="0", etag=_compute_etag(doc))

        assert self._local_path is not None
        if not self._local_path.is_file():
            doc = _default_doc()
            return FeedbackSnapshot(doc=doc, generation="0", etag=_compute_etag(doc))
        raw = self._local_path.read_bytes()
        doc = self._parse_doc(raw)
        generation = hashlib.sha256(raw).hexdigest()[:16]
        return FeedbackSnapshot(doc=doc, generation=generation, etag=_compute_etag(doc))

    def _write_doc(self, doc: dict[str, Any], expected_generation: str) -> FeedbackSnapshot:
        doc["items"] = _trim_items(doc["items"])
        doc["items"].sort(key=lambda x: x.get("last_seen_at", ""), reverse=True)
        doc["updated_at"] = _utc_now_iso()
        payload = (json.dumps(doc, indent=2, sort_keys=True) + "\n").encode("utf-8")

        if self._gcs_bucket:
            blob = self._get_gcs_blob()
            kwargs: dict[str, Any] = {"content_type": "application/json"}
            if expected_generation != "":
                kwargs["if_generation_match"] = int(expected_generation)
            blob.upload_from_string(payload, **kwargs)
            snap = FeedbackSnapshot(
                doc=doc,
                generation=str(blob.generation or 0),
                etag=_compute_etag(doc),
            )
        else:
            assert self._local_path is not None
            self._local_path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(
                prefix=".feedback.", suffix=".tmp", dir=str(self._local_path.parent)
            )
            try:
                os.write(fd, payload)
                os.fchmod(fd, 0o600)
            finally:
                os.close(fd)
            os.replace(tmp_name, self._local_path)
            generation = hashlib.sha256(payload).hexdigest()[:16]
            snap = FeedbackSnapshot(doc=doc, generation=generation, etag=_compute_etag(doc))

        self._cached = snap
        self._cached_at = time.monotonic()
        return snap

    def _mutate_with_retry(self, mutator: Any) -> Any:
        with self._lock:
            for attempt in range(4):
                snap = self._read_uncached()
                doc_copy = {
                    "version": snap.doc.get("version", 1),
                    "updated_at": snap.doc.get("updated_at", ""),
                    "items": [dict(item) for item in snap.items],
                }
                result, changed = mutator(doc_copy)
                if not changed:
                    self._cached = snap
                    self._cached_at = time.monotonic()
                    return result
                try:
                    self._write_doc(doc_copy, snap.generation)
                    return result
                except Exception as exc:
                    if exc.__class__.__name__ == "PreconditionFailed" and attempt < 3:
                        continue
                    raise
            raise RuntimeError("Exceeded retry attempts saving feedback store.")

    def load(self, *, force_refresh: bool = False) -> FeedbackSnapshot:
        with self._lock:
            now = time.monotonic()
            if (
                not force_refresh
                and self._cached is not None
                and (now - self._cached_at) < self._cache_ttl_sec
            ):
                return self._cached
            snap = self._read_uncached()
            self._cached = snap
            self._cached_at = now
            return snap

    def summary_counts(self) -> dict[str, int]:
        return self.load().summary_counts()

    def list_items(
        self,
        *,
        status: str = "",
        app_key: str = "",
        category: str = "",
        trigger: str = "",
        limit: int = 0,
        force_refresh: bool = False,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        snap = self.load(force_refresh=force_refresh)
        items = snap.items
        if status == "open":
            items = [it for it in items if it["status"] in OPEN_STATUSES]
        elif status in VALID_STATUSES:
            items = [it for it in items if it["status"] == status]
        if app_key:
            key = app_key.strip().lower()
            items = [it for it in items if it["app_key"] == key]
        if category in VALID_CATEGORIES:
            items = [it for it in items if it["category"] == category]
        if trigger in VALID_TRIGGERS:
            items = [it for it in items if it["trigger"] == trigger]
        if limit > 0:
            items = items[:limit]
        return [_public_item(it) for it in items], snap.detailed_counts()

    def ingest_batch(self, raw_events: list[Any]) -> dict[str, int]:
        if not isinstance(raw_events, list):
            raise FeedbackValidationError("'events' must be a list.")
        if len(raw_events) > 100:
            raise FeedbackValidationError("At most 100 feedback events per request.")

        normalized: list[dict[str, Any]] = []
        rejected = 0
        for raw in raw_events:
            try:
                normalized.append(_normalize_incoming_event(raw))
            except FeedbackValidationError as exc:
                logger.warning("Rejected invalid feedback event: %s", exc)
                rejected += 1

        if not normalized:
            return {"accepted": 0, "merged": 0, "deduped": 0, "rejected": rejected}

        def _apply(doc: dict[str, Any]) -> tuple[dict[str, int], bool]:
            items: list[dict[str, Any]] = doc["items"]
            seen_global: set[str] = set()
            open_by_fp: dict[str, dict[str, Any]] = {}
            for item in items:
                for eid in item.get("seen_event_ids") or []:
                    seen_global.add(eid)
                if item["status"] in MERGEABLE_STATUSES:
                    open_by_fp.setdefault(item["fingerprint"], item)

            accepted = 0
            merged = 0
            deduped = 0
            changed = False
            now_iso = _utc_now_iso()

            for ev in normalized:
                eid = ev["event_id"]
                if eid in seen_global:
                    deduped += 1
                    continue
                seen_global.add(eid)
                changed = True

                existing = open_by_fp.get(ev["fingerprint"])
                if existing is not None:
                    existing["occurrences"] = int(existing.get("occurrences") or 1) + 1
                    existing["last_seen_at"] = max(existing["last_seen_at"], ev["created_at"])
                    existing["updated_at"] = now_iso
                    if _SEVERITY_RANK[ev["severity"]] > _SEVERITY_RANK[existing["severity"]]:
                        existing["severity"] = ev["severity"]
                    if ev["trigger"] == "user_request":
                        existing["trigger"] = "user_request"
                    if ev["user_context"] and ev["user_context"] not in existing.get("user_context", ""):
                        prev_ctx = existing.get("user_context", "").strip()
                        combined_ctx = f"{prev_ctx}\n• {ev['user_context']}" if prev_ctx else ev["user_context"]
                        existing["user_context"] = scrub_text(combined_ctx, max_len=600)
                    if ev["suggested_fix"] and not existing.get("suggested_fix"):
                        existing["suggested_fix"] = ev["suggested_fix"]
                    seen_list = list(existing.get("seen_event_ids") or [])
                    seen_list.append(eid)
                    existing["seen_event_ids"] = seen_list[-MAX_SEEN_IDS_PER_ITEM:]
                    merged += 1
                else:
                    new_item = {
                        "id": f"fb_{secrets.token_hex(8)}",
                        "app_key": ev["app_key"],
                        "category": ev["category"],
                        "severity": ev["severity"],
                        "trigger": ev["trigger"],
                        "status": "new",
                        "title": ev["title"],
                        "detail": ev["detail"],
                        "user_context": ev["user_context"],
                        "suggested_fix": ev["suggested_fix"],
                        "admin_notes": "",
                        "fingerprint": ev["fingerprint"],
                        "occurrences": 1,
                        "seen_event_ids": [eid],
                        "created_at": ev["created_at"],
                        "last_seen_at": ev["created_at"],
                        "updated_at": now_iso,
                        "meta": ev["meta"],
                    }
                    items.append(new_item)
                    open_by_fp[ev["fingerprint"]] = new_item
                    accepted += 1

            return {
                "accepted": accepted,
                "merged": merged,
                "deduped": deduped,
                "rejected": rejected,
            }, changed

        return self._mutate_with_retry(_apply)

    def update_item(
        self,
        item_id: str,
        *,
        status: str | None = None,
        severity: str | None = None,
        category: str | None = None,
        admin_notes: str | None = None,
    ) -> dict[str, Any] | None:
        if status is not None and status not in VALID_STATUSES:
            raise FeedbackValidationError(f"Invalid status: {status!r}")
        if severity is not None and severity not in VALID_SEVERITIES:
            raise FeedbackValidationError(f"Invalid severity: {severity!r}")
        if category is not None and category not in VALID_CATEGORIES:
            raise FeedbackValidationError(f"Invalid category: {category!r}")

        def _apply(doc: dict[str, Any]) -> tuple[dict[str, Any] | None, bool]:
            for item in doc["items"]:
                if item["id"] != item_id:
                    continue
                changed = False
                if status is not None and item["status"] != status:
                    item["status"] = status
                    changed = True
                if severity is not None and item["severity"] != severity:
                    item["severity"] = severity
                    changed = True
                if category is not None and item["category"] != category:
                    item["category"] = category
                    item["fingerprint"] = compute_fingerprint(
                        item["app_key"], category, item["title"]
                    )
                    changed = True
                if admin_notes is not None:
                    cleaned = scrub_text(admin_notes, max_len=2000)
                    if item.get("admin_notes", "") != cleaned:
                        item["admin_notes"] = cleaned
                        changed = True
                if changed:
                    item["updated_at"] = _utc_now_iso()
                return _public_item(item), changed
            return None, False

        return self._mutate_with_retry(_apply)

    def bulk_update(self, item_ids: list[str], *, status: str) -> int:
        if status not in VALID_STATUSES:
            raise FeedbackValidationError(f"Invalid status: {status!r}")
        targets = {str(i).strip() for i in item_ids if str(i).strip()}
        if not targets:
            return 0

        def _apply(doc: dict[str, Any]) -> tuple[int, bool]:
            updated = 0
            now_iso = _utc_now_iso()
            for item in doc["items"]:
                if item["id"] in targets and item["status"] != status:
                    item["status"] = status
                    item["updated_at"] = now_iso
                    updated += 1
            return updated, updated > 0

        return self._mutate_with_retry(_apply)

    def delete_item(self, item_id: str) -> bool:
        def _apply(doc: dict[str, Any]) -> tuple[bool, bool]:
            before = len(doc["items"])
            doc["items"] = [it for it in doc["items"] if it["id"] != item_id]
            removed = len(doc["items"]) < before
            return removed, removed

        return self._mutate_with_retry(_apply)
