"""WAL-safe SQLite + persistent files + Toolbox repo overlay backup & restore engine."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import tarfile
import tempfile
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from fnmatch import fnmatch
from pathlib import Path
from typing import Any

from suite.catalog import Catalog, discover_configured_apps, load_catalog


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _utc_now_slug() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


def load_backup_config(root_dir: Path) -> dict[str, Any]:
    cfg_path = root_dir.resolve() / ".setup" / "backup.json"
    if not cfg_path.is_file():
        return {}
    return json.loads(cfg_path.read_text(encoding="utf-8"))


def save_backup_config(root_dir: Path, cfg: dict[str, Any]) -> Path:
    cfg_path = root_dir.resolve() / ".setup" / "backup.json"
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    os.chmod(cfg_path, 0o600)
    return cfg_path


@contextlib.contextmanager
def _backup_lock(root_dir: Path) -> Iterator[Path]:
    candidates = [Path("/run/suite-backup"), root_dir / ".setup"]
    lock_path: Path | None = None
    for parent in candidates:
        try:
            parent.mkdir(parents=True, exist_ok=True)
            cand = parent / "active.lock"
            cand.write_text(f"{os.getpid()}\n", encoding="utf-8")
            lock_path = cand
            break
        except OSError:
            continue
    try:
        yield lock_path or (root_dir / ".setup" / "active.lock")
    finally:
        if lock_path is not None:
            with contextlib.suppress(OSError):
                lock_path.unlink(missing_ok=True)


def _wal_safe_sqlite_snapshot(src_db: Path, dst_db: Path) -> dict[str, Any]:
    """Take an online WAL-consistent SQLite backup and verify PRAGMA integrity_check."""
    dst_db.parent.mkdir(parents=True, exist_ok=True)
    if dst_db.exists():
        dst_db.unlink()
    with (
        contextlib.closing(sqlite3.connect(f"file:{src_db}?mode=ro", uri=True, timeout=30.0)) as src_conn,
        contextlib.closing(sqlite3.connect(dst_db)) as dst_conn,
    ):
        src_conn.backup(dst_conn)
    os.chmod(dst_db, 0o600)
    with contextlib.closing(sqlite3.connect(dst_db)) as chk:
        row = chk.execute("PRAGMA integrity_check").fetchone()
        integrity = str(row[0]) if row else "unknown"
    if integrity.lower() != "ok":
        raise RuntimeError(f"SQLite integrity check failed for {src_db.name}: {integrity}")
    return {
        "bytes": dst_db.stat().st_size,
        "sha256": _sha256_file(dst_db),
        "integrity": integrity,
    }


def _matches_any(rel_posix: str, globs: Sequence[str]) -> bool:
    for pat in globs:
        # Support `dir/**` prefix matching cleanly in addition to fnmatch
        if pat.endswith("/**"):
            prefix = pat[:-3]
            if fnmatch(rel_posix, prefix) or rel_posix.startswith(prefix + "/") or fnmatch(rel_posix, pat):
                return True
            # Handle wildcards before /** like data/users/*/topics/**
            parts = prefix.split("/")
            rel_parts = rel_posix.split("/")
            if len(rel_parts) >= len(parts) and all(
                fnmatch(rel_parts[i], parts[i]) for i in range(len(parts))
            ):
                return True
        elif fnmatch(rel_posix, pat):
            return True
    return False


def _collect_app_files(
    app_dir: Path,
    include_globs: Sequence[str],
    exclude_globs: Sequence[str],
) -> list[Path]:
    if not include_globs:
        return []
    data_dir = app_dir / "data"
    if not data_dir.is_dir():
        return []
    always_exclude = ("*.db-wal", "*.db-shm", "**/.env", ".env")
    matched: list[Path] = []
    for path in sorted(data_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(app_dir).as_posix()
        if any(fnmatch(path.name, ex) for ex in ("*.db-wal", "*.db-shm", ".env")):
            continue
        if _matches_any(rel, [*exclude_globs, *always_exclude]):
            continue
        if _matches_any(rel, include_globs):
            matched.append(path)
    return matched


def _capture_toolbox_overlay(root: Path, dst_overlay: Path) -> dict[str, Any]:
    """Capture non-secret Toolbox state, local allowlists, and any unpushed local git commits/diffs."""
    dst_overlay.mkdir(parents=True, exist_ok=True)
    meta: dict[str, Any] = {}

    # 1. Non-secret .setup files (answers.json, backup.json — never secrets)
    setup_dir = root / ".setup"
    for fname in ("answers.json", "backup.json"):
        src = setup_dir / fname
        if src.is_file():
            shutil.copy2(src, dst_overlay / fname)
            meta[fname] = _sha256_file(dst_overlay / fname)

    # 2. Local allowlist files if present under ~/.config/toolbox/allowlists
    local_al = Path.home() / ".config" / "toolbox" / "allowlists"
    if local_al.is_dir():
        al_dst = dst_overlay / "local-allowlists"
        al_dst.mkdir(parents=True, exist_ok=True)
        for jf in sorted(local_al.glob("*.json")):
            if not jf.name.startswith("."):
                shutil.copy2(jf, al_dst / jf.name)

    # 3. Git overlay (HEAD SHA, branch, diff patch, and bundle of unpushed commits if any)
    git_dir = root / ".git"
    if git_dir.exists():
        def _git(*args: str) -> tuple[int, str]:
            proc = subprocess.run(
                ["git", "-C", str(root), *args],
                capture_output=True,
                text=True,
                check=False,
            )
            return proc.returncode, (proc.stdout or "").strip()

        _, head_sha = _git("rev-parse", "HEAD")
        _, branch = _git("rev-parse", "--abbrev-ref", "HEAD")
        _, status_txt = _git("status", "--porcelain")
        meta["git_head"] = head_sha
        meta["git_branch"] = branch
        meta["git_dirty"] = bool(status_txt)

        if status_txt:
            _, diff_txt = _git("diff", "HEAD")
            if diff_txt:
                patch_path = dst_overlay / "local-uncommitted.patch"
                patch_path.write_text(diff_txt + "\n", encoding="utf-8")
                meta["uncommitted_patch_sha256"] = _sha256_file(patch_path)

        # Bundle unpushed local commits if upstream exists and HEAD is ahead
        rc_up, upstream = _git("rev-parse", "--abbrev-ref", "@{u}")
        if rc_up == 0 and upstream:
            _, ahead = _git("rev-list", "--count", f"{upstream}..HEAD")
            if ahead.isdigit() and int(ahead) > 0:
                bundle_path = dst_overlay / "unpushed-commits.bundle"
                rc_b = subprocess.run(
                    ["git", "-C", str(root), "bundle", "create", str(bundle_path), f"{upstream}..HEAD"],
                    capture_output=True,
                    check=False,
                ).returncode
                if rc_b == 0 and bundle_path.is_file():
                    meta["unpushed_commits"] = int(ahead)
                    meta["unpushed_bundle_sha256"] = _sha256_file(bundle_path)

    (dst_overlay / "overlay-meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    return meta


def stage_backup(
    root_dir: Path,
    staging_dir: Path,
    *,
    apps: Sequence[str] | None = None,
    catalog: Catalog | None = None,
) -> dict[str, Any]:
    """Create a clean, verified WAL-safe backup staging tree and manifest.json."""
    root = root_dir.resolve()
    cat = catalog or load_catalog(root)
    target_keys = list(apps) if apps is not None else discover_configured_apps(root, cat)

    if staging_dir.exists():
        shutil.rmtree(staging_dir)
    staging_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(staging_dir, 0o700)

    apps_manifest: dict[str, Any] = {}
    digest_inputs: list[str] = []

    for key in target_keys:
        spec = cat.get(key)
        app_dir = spec.app_dir(root)
        app_stage = staging_dir / "apps" / key
        app_entry: dict[str, Any] = {"name": spec.name, "db": None, "files": {}}

        src_db = spec.db_path(root)
        if src_db.is_file():
            dst_db = app_stage / src_db.name
            db_info = _wal_safe_sqlite_snapshot(src_db, dst_db)
            app_entry["db"] = {"filename": src_db.name, **db_info}
            digest_inputs.append(f"{key}:db:{db_info['sha256']}")

        files = _collect_app_files(app_dir, spec.backup.include_globs, spec.backup.exclude_globs)
        for src_file in files:
            rel = src_file.relative_to(app_dir).as_posix()
            dst_file = app_stage / "files" / rel
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_file, dst_file)
            sha = _sha256_file(dst_file)
            app_entry["files"][rel] = {"bytes": dst_file.stat().st_size, "sha256": sha}
            digest_inputs.append(f"{key}:file:{rel}:{sha}")

        apps_manifest[key] = app_entry

    overlay_meta = _capture_toolbox_overlay(root, staging_dir / "toolbox-git-overlay")
    digest_inputs.append("overlay:" + json.dumps(overlay_meta, sort_keys=True))

    content_digest = hashlib.sha256("\n".join(sorted(digest_inputs)).encode("utf-8")).hexdigest()
    manifest = {
        "schema_version": 1,
        "timestamp": _utc_now_iso(),
        "hostname": socket.gethostname(),
        "content_digest": content_digest,
        "apps": apps_manifest,
        "toolbox_overlay": overlay_meta,
    }
    manifest_path = staging_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def _encrypt_staging_age(staging_dir: Path, age_recipient: str, out_dir: Path) -> Path:
    if shutil.which("age") is None:
        raise RuntimeError("`age` CLI not found in PATH; install age or set encrypt='none'.")
    out_dir.mkdir(parents=True, exist_ok=True)
    slug = _utc_now_slug()
    tar_path = out_dir / f"toolbox-backup-{slug}.tar.gz"
    age_path = out_dir / f"toolbox-backup-{slug}.tar.gz.age"
    try:
        with tarfile.open(tar_path, "w:gz") as tf:
            tf.add(staging_dir, arcname="toolbox-backup")
        proc = subprocess.run(
            ["age", "-r", age_recipient.strip(), "-o", str(age_path), str(tar_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"age encryption failed: {proc.stderr.strip()}")
        os.chmod(age_path, 0o600)
        return age_path
    finally:
        tar_path.unlink(missing_ok=True)


def _sync_to_backend(
    src_path: Path,
    *,
    backend: str,
    target: str,
    gcloud_account: str = "",
    is_archive: bool = False,
) -> dict[str, Any]:
    backend_norm = backend.strip().lower()
    if not target.strip():
        raise ValueError("Backup target is required.")

    if backend_norm == "local":
        dst = Path(target).expanduser().resolve()
        dst.mkdir(parents=True, exist_ok=True)
        if is_archive:
            final = dst / src_path.name
            shutil.copy2(src_path, final)
            os.chmod(final, 0o600)
            return {"backend": "local", "destination": str(final)}
        latest = dst / "latest"
        if latest.exists():
            shutil.rmtree(latest)
        shutil.copytree(src_path, latest)
        return {"backend": "local", "destination": str(latest)}

    if backend_norm == "gcs":
        if shutil.which("gcloud") is None:
            raise RuntimeError("gcloud CLI not found in PATH.")
        acct_args = [f"--account={gcloud_account.strip()}"] if gcloud_account.strip() else []
        bucket_base = target.rstrip("/")
        if is_archive:
            dest_uri = f"{bucket_base}/snapshots/{src_path.name}"
            cmd = ["gcloud", *acct_args, "storage", "cp", str(src_path), dest_uri]
        else:
            dest_uri = f"{bucket_base}/latest"
            cmd = [
                "gcloud",
                *acct_args,
                "storage",
                "rsync",
                "-r",
                "--delete-unmatched-destination-objects",
                str(src_path),
                dest_uri,
            ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f"GCS sync failed: {(proc.stderr or proc.stdout).strip()[:400]}")
        return {"backend": "gcs", "destination": dest_uri}

    if backend_norm == "rsync":
        if shutil.which("rsync") is None:
            raise RuntimeError("rsync not found in PATH.")
        if is_archive:
            cmd = ["rsync", "-az", str(src_path), target.rstrip("/") + "/"]
        else:
            cmd = ["rsync", "-az", "--delete", str(src_path) + "/", target.rstrip("/") + "/latest/"]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f"rsync failed: {(proc.stderr or proc.stdout).strip()[:400]}")
        return {"backend": "rsync", "destination": target}

    if backend_norm == "rclone":
        if shutil.which("rclone") is None:
            raise RuntimeError("rclone not found in PATH.")
        if is_archive:
            dest_uri = target.rstrip("/") + "/snapshots"
            cmd = ["rclone", "copy", str(src_path), dest_uri]
        else:
            dest_uri = target.rstrip("/") + "/latest"
            cmd = ["rclone", "sync", str(src_path), dest_uri]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f"rclone failed: {(proc.stderr or proc.stdout).strip()[:400]}")
        return {"backend": "rclone", "destination": dest_uri}

    raise ValueError(f"Unsupported backup backend: {backend!r} (choose gcs, rsync, rclone, or local)")


def run_backup(
    root_dir: Path,
    *,
    backend: str | None = None,
    target: str | None = None,
    apps: Sequence[str] | None = None,
    if_changed: bool = False,
    encrypt: str | None = None,
    age_recipient: str | None = None,
    gcloud_account: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Run a complete WAL-safe Toolbox backup."""
    root = root_dir.resolve()
    cfg = load_backup_config(root)
    eff_backend = (backend or cfg.get("backend") or "local").strip().lower()
    eff_target = (target or cfg.get("target") or "").strip()
    eff_encrypt = (encrypt or cfg.get("encrypt") or "none").strip().lower()
    eff_recipient = (age_recipient or cfg.get("age_recipient") or "").strip()
    eff_acct = (gcloud_account if gcloud_account is not None else str(cfg.get("gcloud_account") or "")).strip()

    if not eff_target and not dry_run:
        raise ValueError(
            "No backup target configured. Pass --target or configure .setup/backup.json."
        )

    last_record_path = root / ".setup" / "last-backup.json"
    prev_digest = ""
    if last_record_path.is_file():
        with contextlib.suppress(OSError, ValueError):
            prev_digest = str(json.loads(last_record_path.read_text(encoding="utf-8")).get("content_digest") or "")

    with _backup_lock(root), tempfile.TemporaryDirectory(prefix="toolbox-backup-") as tmp:
        tmp_path = Path(tmp)
        staging = tmp_path / "staging"
        manifest = stage_backup(root, staging, apps=apps)

        if if_changed and prev_digest and manifest["content_digest"] == prev_digest:
            return {
                "ok": True,
                "status": "unchanged",
                "message": "No database, file, or repo changes since last backup; skipped upload.",
                "content_digest": manifest["content_digest"],
                "apps": sorted(manifest["apps"].keys()),
            }

        sync_info: dict[str, Any] = {"backend": eff_backend, "destination": eff_target, "dry_run": dry_run}
        if not dry_run:
            if eff_encrypt == "age":
                if not eff_recipient:
                    raise ValueError("age_recipient public key is required when encrypt='age'.")
                archive_path = _encrypt_staging_age(staging, eff_recipient, tmp_path / "enc")
                sync_info = _sync_to_backend(
                    archive_path,
                    backend=eff_backend,
                    target=eff_target,
                    gcloud_account=eff_acct,
                    is_archive=True,
                )
            elif eff_encrypt in {"none", ""}:
                sync_info = _sync_to_backend(
                    staging,
                    backend=eff_backend,
                    target=eff_target,
                    gcloud_account=eff_acct,
                    is_archive=False,
                )
            else:
                raise ValueError(f"Unsupported encrypt mode: {eff_encrypt!r} (use 'none' or 'age')")

        record = {
            "ok": True,
            "status": "ok",
            "timestamp": manifest["timestamp"],
            "content_digest": manifest["content_digest"],
            "backend": eff_backend,
            "destination": sync_info.get("destination", eff_target),
            "encrypt": eff_encrypt,
            "dry_run": dry_run,
            "apps": {
                k: {
                    "db_bytes": (v["db"] or {}).get("bytes", 0),
                    "file_count": len(v["files"]),
                    "integrity": (v["db"] or {}).get("integrity", "none"),
                }
                for k, v in manifest["apps"].items()
            },
        }
        if not dry_run:
            last_record_path.parent.mkdir(parents=True, exist_ok=True)
            last_record_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
            os.chmod(last_record_path, 0o600)
        return record


def get_backup_status(root_dir: Path) -> dict[str, Any]:
    root = root_dir.resolve()
    cfg = load_backup_config(root)
    last_path = root / ".setup" / "last-backup.json"
    last = None
    if last_path.is_file():
        with contextlib.suppress(OSError, ValueError):
            last = json.loads(last_path.read_text(encoding="utf-8"))
    return {
        "ok": True,
        "status": "ok",
        "configured": bool(cfg.get("target")),
        "config": {k: v for k, v in cfg.items() if "SECRET" not in k.upper() and "KEY" not in k.upper()},
        "last_backup": last,
    }


def _verify_staged_manifest(source_dir: Path, target_apps: Sequence[str] | None = None) -> dict[str, Any]:
    manifest_path = source_dir / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Backup manifest.json not found in {source_dir}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    apps_section = manifest.get("apps") or {}
    keys = list(target_apps) if target_apps else list(apps_section.keys())

    verified: dict[str, Any] = {}
    for key in keys:
        if key not in apps_section:
            raise KeyError(f"App {key!r} is not present in backup manifest.")
        entry = apps_section[key]
        db_meta = entry.get("db")
        if db_meta:
            db_file = source_dir / "apps" / key / db_meta["filename"]
            if not db_file.is_file():
                raise FileNotFoundError(f"Missing DB in backup: {db_file}")
            actual_sha = _sha256_file(db_file)
            if actual_sha != db_meta["sha256"]:
                raise ValueError(f"SHA-256 mismatch for {key}/{db_meta['filename']}")
            with contextlib.closing(sqlite3.connect(db_file)) as conn:
                res = conn.execute("PRAGMA integrity_check").fetchone()[0]
                if str(res).lower() != "ok":
                    raise ValueError(f"SQLite integrity check failed for {key}: {res}")
        for rel, fmeta in (entry.get("files") or {}).items():
            fpath = source_dir / "apps" / key / "files" / rel
            if not fpath.is_file():
                raise FileNotFoundError(f"Missing file in backup: {fpath}")
            if _sha256_file(fpath) != fmeta["sha256"]:
                raise ValueError(f"SHA-256 mismatch for {key}/{rel}")
        verified[key] = {"db_verified": bool(db_meta), "files_verified": len(entry.get("files") or {})}
    return {"manifest": manifest, "verified_apps": verified}


def run_restore(
    root_dir: Path,
    *,
    source: str,
    apps: Sequence[str] | None = None,
    dry_run: bool = False,
    age_identity: str | None = None,
    gcloud_account: str = "",
    manage_systemd: bool = True,
) -> dict[str, Any]:
    """Verify checksums & SQLite integrity of a backup and optionally restore selected app(s)."""
    root = root_dir.resolve()
    cat = load_catalog(root)

    with tempfile.TemporaryDirectory(prefix="toolbox-restore-") as tmp:
        tmp_path = Path(tmp)
        work_dir = tmp_path / "source"
        work_dir.mkdir(parents=True, exist_ok=True)

        if source.startswith("gs://"):
            if shutil.which("gcloud") is None:
                raise RuntimeError("gcloud CLI required to restore from gs://")
            acct_args = [f"--account={gcloud_account.strip()}"] if gcloud_account.strip() else []
            src_uri = source.rstrip("/")
            if not src_uri.endswith(".age") and not src_uri.endswith("/latest"):
                src_uri = src_uri + "/latest"
            if src_uri.endswith(".age"):
                local_age = tmp_path / Path(src_uri).name
                cmd = ["gcloud", *acct_args, "storage", "cp", src_uri, str(local_age)]
                proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
                if proc.returncode != 0:
                    raise RuntimeError(f"GCS download failed: {proc.stderr.strip()}")
                src_path = local_age
            else:
                cmd = ["gcloud", *acct_args, "storage", "rsync", "-r", src_uri, str(work_dir)]
                proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
                if proc.returncode != 0:
                    raise RuntimeError(f"GCS rsync download failed: {proc.stderr.strip()}")
                src_path = work_dir
        else:
            src_path = Path(source).expanduser().resolve()
            if src_path.is_dir() and (src_path / "latest" / "manifest.json").is_file():
                src_path = src_path / "latest"

        if src_path.is_file() and src_path.name.endswith(".age"):
            if not age_identity:
                raise ValueError("--age-identity is required to decrypt .age backup archives.")
            if shutil.which("age") is None:
                raise RuntimeError("age CLI required to decrypt .age archive.")
            tar_out = tmp_path / "decrypted.tar.gz"
            proc = subprocess.run(
                ["age", "-d", "-i", str(Path(age_identity).expanduser()), "-o", str(tar_out), str(src_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            if proc.returncode != 0:
                raise RuntimeError(f"age decryption failed: {proc.stderr.strip()}")
            with tarfile.open(tar_out, "r:gz") as tf:
                tf.extractall(work_dir, filter="data")
            inner = work_dir / "toolbox-backup"
            backup_root = inner if inner.is_dir() else work_dir
        else:
            backup_root = src_path

        checked = _verify_staged_manifest(backup_root, apps)
        if dry_run:
            return {
                "ok": True,
                "status": "verified_dry_run",
                "timestamp": checked["manifest"].get("timestamp"),
                "verified_apps": checked["verified_apps"],
            }

        restored: list[str] = []
        ts_slug = _utc_now_slug()
        for key in checked["verified_apps"]:
            spec = cat.get(key)
            app_dir = spec.app_dir(root)
            svc = f"{spec.service_name}.service"
            was_active = False
            if manage_systemd and shutil.which("systemctl"):
                was_active = (
                    subprocess.run(["systemctl", "is-active", svc], capture_output=True, check=False).returncode == 0
                )
                if was_active:
                    subprocess.run(["sudo", "systemctl", "stop", svc], check=True)
            try:
                entry = checked["manifest"]["apps"][key]
                db_meta = entry.get("db")
                if db_meta:
                    live_db = spec.db_path(root)
                    live_db.parent.mkdir(parents=True, exist_ok=True)
                    if live_db.is_file():
                        shutil.copy2(live_db, live_db.with_name(f"{live_db.name}.pre-restore-{ts_slug}"))
                    for suffix in ("-wal", "-shm"):
                        wal_file = live_db.with_name(live_db.name + suffix)
                        wal_file.unlink(missing_ok=True)
                    tmp_restore = live_db.with_name(f".{live_db.name}.restore-{ts_slug}.tmp")
                    shutil.copy2(backup_root / "apps" / key / db_meta["filename"], tmp_restore)
                    os.chmod(tmp_restore, 0o600)
                    os.replace(tmp_restore, live_db)

                for rel in (entry.get("files") or {}):
                    src_f = backup_root / "apps" / key / "files" / rel
                    dst_f = app_dir / rel
                    dst_f.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src_f, dst_f)
                restored.append(key)
            finally:
                if was_active:
                    subprocess.run(["sudo", "systemctl", "start", svc], check=False)

        return {
            "ok": True,
            "status": "restored",
            "timestamp": checked["manifest"].get("timestamp"),
            "restored_apps": restored,
        }
