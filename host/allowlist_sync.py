#!/usr/bin/env python3
"""Pulls per-app allowlists from wake-hub /internal/allowlists and writes atomic JSON files.

Standard-library only so it can run directly with system python3 on the host VM.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import shutil
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

APP_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")

logger = logging.getLogger("wake_hub.sync")


def _atomic_write(path: Path, data: bytes, mode: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        os.write(fd, data)
        os.fchmod(fd, mode)
    finally:
        os.close(fd)
    os.replace(tmp_name, path)


def _validate_payload(payload: Any) -> tuple[str, dict[str, dict[str, Any]]]:
    if not isinstance(payload, dict) or not isinstance(payload.get("apps"), dict):
        raise TypeError("Allowlist payload must contain an 'apps' object.")
    updated_at = str(payload.get("updated_at") or "")
    cleaned: dict[str, dict[str, Any]] = {}
    for key, entry in payload["apps"].items():
        if not isinstance(key, str) or not APP_KEY_RE.match(key):
            raise ValueError(f"Invalid app key in payload: {key!r}")
        if not isinstance(entry, dict):
            raise TypeError(f"Invalid allowlist entry for {key!r}")
        admins = entry.get("admins", [])
        members = entry.get("members", [])
        if not isinstance(admins, list) or not isinstance(members, list):
            raise TypeError(f"admins/members must be lists for {key!r}")
        item: dict[str, Any] = {
            "admins": sorted({str(e).strip().lower() for e in admins if str(e).strip()}),
            "members": sorted({str(e).strip().lower() for e in members if str(e).strip()}),
        }
        raw_limits = entry.get("limits")
        if isinstance(raw_limits, dict) and raw_limits:
            clean_limits: dict[str, int | float] = {}
            for lk in ("member_monthly_token_limit", "app_monthly_token_limit"):
                if lk in raw_limits and raw_limits[lk] not in (None, "", 0):
                    clean_limits[lk] = max(0, int(raw_limits[lk]))
            for lk in ("member_monthly_usd_limit", "app_monthly_usd_limit"):
                if lk in raw_limits and raw_limits[lk] not in (None, "", 0, 0.0):
                    clean_limits[lk] = max(0.0, round(float(raw_limits[lk]), 2))
            if clean_limits:
                item["limits"] = clean_limits
        raw_defaults = entry.get("model_defaults")
        if isinstance(raw_defaults, dict) and raw_defaults:
            clean_defaults = {
                str(k): str(v).strip()
                for k, v in raw_defaults.items()
                if k in {"admin_chat", "admin_heavy", "member_chat", "member_heavy"} and str(v or "").strip()
            }
            if clean_defaults:
                item["model_defaults"] = clean_defaults
        cleaned[key] = item
    return updated_at, cleaned


def sync_allowlists(
    *,
    hub_url: str,
    sync_token: str,
    output_dir: Path,
    file_mode: int = 0o600,
    prune_removed: bool = True,
    timeout_sec: float = 10.0,
) -> dict[str, Any]:
    base = hub_url.strip().rstrip("/")
    if not base or not sync_token.strip():
        raise ValueError("WAKE_HUB_URL and SYNC_TOKEN are required.")

    output_dir.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(output_dir, 0o700 if file_mode == 0o600 else 0o750)
    except OSError:
        pass

    etag_file = output_dir / ".etag"
    cached_etag = etag_file.read_text(encoding="utf-8").strip() if etag_file.is_file() else ""

    headers = {
        "Authorization": f"Bearer {sync_token.strip()}",
        "Accept": "application/json",
        "User-Agent": "wake-hub-sync/1.0",
    }
    if cached_etag:
        headers["If-None-Match"] = cached_etag

    req = urllib.request.Request(f"{base}/internal/allowlists", headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            status = resp.status
            new_etag = (resp.headers.get("ETag") or "").strip()
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        if exc.code == 304:
            return {"status": "unchanged", "written": [], "pruned": []}
        raise RuntimeError(f"Allowlist sync HTTP {exc.code}: {exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Allowlist sync network error: {exc.reason}") from exc

    if status == 304:
        return {"status": "unchanged", "written": [], "pruned": []}

    payload = json.loads(raw.decode("utf-8"))
    updated_at, apps = _validate_payload(payload)

    written: list[str] = []
    for key, roles in apps.items():
        target = output_dir / f"{key}.json"
        doc: dict[str, Any] = {
            "admins": roles["admins"],
            "members": roles["members"],
            "updated_at": updated_at,
        }
        if roles.get("limits"):
            doc["limits"] = roles["limits"]
        if roles.get("model_defaults"):
            doc["model_defaults"] = roles["model_defaults"]
        encoded = (json.dumps(doc, indent=2, sort_keys=True) + "\n").encode("utf-8")
        if target.is_file():
            try:
                if target.read_bytes() == encoded:
                    continue
            except OSError:
                pass
        _atomic_write(target, encoded, file_mode)
        written.append(key)

    pruned: list[str] = []
    if prune_removed:
        valid_names = {f"{key}.json" for key in apps}
        for existing in output_dir.iterdir():
            if existing.name.startswith(".") or not existing.name.endswith(".json"):
                continue
            stem = existing.stem
            if APP_KEY_RE.match(stem) and existing.name not in valid_names:
                existing.unlink(missing_ok=True)
                pruned.append(stem)

    if new_etag:
        _atomic_write(etag_file, (new_etag + "\n").encode("utf-8"), 0o600)

    return {"status": "updated", "written": written, "pruned": pruned}


def flush_feedback_outbox(
    *,
    hub_url: str,
    sync_token: str,
    outbox_dir: Path,
    batch_size: int = 50,
    timeout_sec: float = 10.0,
) -> dict[str, int]:
    """Batch-POST queued feedback JSON files from outbox_dir to Wake Hub /internal/feedback."""
    summary = {
        "sent": 0,
        "accepted": 0,
        "merged": 0,
        "deduped": 0,
        "rejected": 0,
        "quarantined": 0,
    }
    base = hub_url.strip().rstrip("/")
    token = sync_token.strip()
    if not base or not token or not outbox_dir.is_dir():
        return summary

    files = sorted(
        p for p in outbox_dir.iterdir() if p.is_file() and not p.name.startswith(".") and p.suffix == ".json"
    )
    if not files:
        return summary

    corrupt_dir = outbox_dir / ".corrupt"
    batch_files: list[Path] = []
    events: list[dict[str, Any]] = []

    for path in files[: max(1, min(batch_size, 100))]:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise TypeError("Not a JSON object")
            events.append(raw)
            batch_files.append(path)
        except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
            logger.warning("Quarantining corrupt feedback file %s: %s", path.name, exc)
            try:
                corrupt_dir.mkdir(parents=True, exist_ok=True)
                shutil.move(str(path), str(corrupt_dir / path.name))
                summary["quarantined"] += 1
            except OSError:
                pass

    if not events:
        return summary

    body = json.dumps({"events": events}).encode("utf-8")
    req = urllib.request.Request(
        f"{base}/internal/feedback",
        data=body,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "wake-hub-sync/1.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            resp_data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            logger.info("Wake Hub does not expose /internal/feedback yet; keeping %d queued item(s).", len(batch_files))
            return summary
        raise RuntimeError(f"Feedback flush HTTP {exc.code}: {exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Feedback flush network error: {exc.reason}") from exc

    for path in batch_files:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass

    summary["sent"] = len(batch_files)
    for key in ("accepted", "merged", "deduped", "rejected"):
        summary[key] = int(resp_data.get(key) or 0)
    return summary


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="Sync per-app allowlists and flush feedback to wake-hub.")
    parser.add_argument("--hub-url", default=os.environ.get("WAKE_HUB_URL", ""))
    parser.add_argument("--sync-token", default=os.environ.get("SYNC_TOKEN", ""))
    parser.add_argument(
        "--output-dir",
        default=os.environ.get("ALLOWLIST_DIR", "/var/lib/wake-hub/allowlists"),
    )
    parser.add_argument(
        "--feedback-outbox",
        default=os.environ.get("FEEDBACK_OUTBOX_DIR", ""),
        help="Optional feedback outbox directory (defaults to <output-dir>/../feedback-outbox).",
    )
    parser.add_argument(
        "--mode",
        default=os.environ.get("ALLOWLIST_MODE", "0600"),
        help="Octal file mode for written allowlist JSON files (default: 0600).",
    )
    parser.add_argument(
        "--no-prune",
        action="store_true",
        help="Do not delete local JSON files for apps removed from wake-hub.",
    )
    args = parser.parse_args(argv)

    exit_code = 0
    out_dir = Path(args.output_dir)
    try:
        file_mode = int(args.mode, 8)
        result = sync_allowlists(
            hub_url=args.hub_url,
            sync_token=args.sync_token,
            output_dir=out_dir,
            file_mode=file_mode,
            prune_removed=not args.no_prune,
        )
        if result["status"] == "updated" and (result["written"] or result["pruned"]):
            logger.info(
                "Synced allowlists: written=%s pruned=%s",
                result["written"],
                result["pruned"],
            )
    except (OSError, RuntimeError, TypeError, ValueError) as exc:
        logger.error("%s", exc)
        exit_code = 1

    outbox_dir = (
        Path(args.feedback_outbox).expanduser()
        if args.feedback_outbox.strip()
        else out_dir.parent / "feedback-outbox"
    )
    try:
        fb_res = flush_feedback_outbox(
            hub_url=args.hub_url,
            sync_token=args.sync_token,
            outbox_dir=outbox_dir,
        )
        if fb_res["sent"] or fb_res["quarantined"]:
            logger.info(
                "Flushed feedback outbox: sent=%d accepted=%d merged=%d deduped=%d rejected=%d quarantined=%d",
                fb_res["sent"],
                fb_res["accepted"],
                fb_res["merged"],
                fb_res["deduped"],
                fb_res["rejected"],
                fb_res["quarantined"],
            )
    except (OSError, RuntimeError, ValueError) as exc:
        logger.error("%s", exc)

    return exit_code


if __name__ == "__main__":
    sys.exit(main())
