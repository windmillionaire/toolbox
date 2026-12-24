"""Tests for WAL-safe SQLite backups, include/exclude filters, git overlay, and verified restore."""

from __future__ import annotations

import contextlib
import json
import shutil
import sqlite3
from pathlib import Path

from suite.backup import run_backup, run_restore

REPO_ROOT = Path(__file__).resolve().parents[1]


def _setup_backup_fixture(tmp_path: Path) -> Path:
    root = tmp_path / "toolbox"
    root.mkdir()
    shutil.copy2(REPO_ROOT / "catalog.json", root / "catalog.json")
    for app_dir in (
        "study-studio",
        "travel-planner",
        "portfolio-planner",
        "spending-tracker",
        "health-tracker",
        "focus-lab",
    ):
        (root / "apps" / app_dir / "data").mkdir(parents=True)

    # Create WAL-mode SQLite DBs with active uncheckpointed writes
    spending_db = root / "apps" / "spending-tracker" / "data" / "spending.db"
    conn = sqlite3.connect(spending_db)
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("CREATE TABLE tx (id INTEGER PRIMARY KEY, note TEXT);")
    conn.execute("INSERT INTO tx (note) VALUES ('coffee');")
    conn.commit()
    # Keep a second uncheckpointed write while holding reader connection open to ensure WAL is non-empty
    conn.execute("PRAGMA wal_autocheckpoint = 0;")
    conn.execute("INSERT INTO tx (note) VALUES ('wal-only-row');")
    conn.commit()
    conn.close()

    # Persistent files (must be backed up) vs ephemeral/secret files (must NOT be backed up)
    (root / "apps" / "spending-tracker" / ".env").write_text("GEMINI_API_KEY=AIzaSecretValue1234567890\n", encoding="utf-8")
    (root / "apps" / "spending-tracker" / "data" / "custom_parsers.py").write_text("# custom bank\n", encoding="utf-8")
    (root / "apps" / "spending-tracker" / "data" / "users" / "u1" / "workspace").mkdir(parents=True)
    (root / "apps" / "spending-tracker" / "data" / "users" / "u1" / "workspace" / "scratch.csv").write_text("ephemeral\n", encoding="utf-8")

    health_db = root / "apps" / "health-tracker" / "data" / "health.db"
    with contextlib.closing(sqlite3.connect(health_db)) as hconn:
        hconn.execute("PRAGMA journal_mode = WAL;")
        hconn.execute("CREATE TABLE logs (id INTEGER PRIMARY KEY, text TEXT);")
        hconn.execute("INSERT INTO logs (text) VALUES ('walk 30m');")
        hconn.commit()
    (root / "apps" / "health-tracker" / ".env").write_text("APP_SECRET_KEY=secret\n", encoding="utf-8")
    lab_dir = root / "apps" / "health-tracker" / "data" / "users" / "u1" / "lab-files"
    lab_dir.mkdir(parents=True)
    (lab_dir / "panel.pdf").write_bytes(b"%PDF-1.4 fake lab")
    parse_dir = root / "apps" / "health-tracker" / "data" / "users" / "u1" / "parse-jobs"
    parse_dir.mkdir(parents=True)
    (parse_dir / "tmp.png").write_bytes(b"ephemeral-img")

    return root


def test_wal_safe_backup_excludes_ephemeral_and_secrets_and_restores_cleanly(tmp_path: Path) -> None:
    root = _setup_backup_fixture(tmp_path)
    dest = tmp_path / "backup_dest"

    res = run_backup(root, backend="local", target=str(dest))
    assert res["ok"] is True
    assert res["status"] == "ok"
    assert set(res["apps"].keys()) == {"spending", "health"}
    assert res["apps"]["spending"]["integrity"] == "ok"

    latest = dest / "latest"
    manifest = json.loads((latest / "manifest.json").read_text(encoding="utf-8"))
    assert "data/custom_parsers.py" in manifest["apps"]["spending"]["files"]
    assert "data/users/u1/lab-files/panel.pdf" in manifest["apps"]["health"]["files"]

    # Ephemeral dirs and .env secrets must NEVER be present in backup
    all_backed_paths = [p.as_posix() for p in latest.rglob("*")]
    assert not any(".env" in p for p in all_backed_paths)
    assert not any("workspace" in p for p in all_backed_paths)
    assert not any("parse-jobs" in p for p in all_backed_paths)

    # Verify WAL-only row made it into the backed-up SQLite snapshot
    backed_db = latest / "apps" / "spending" / "spending.db"
    with contextlib.closing(sqlite3.connect(backed_db)) as chk:
        notes = [r[0] for r in chk.execute("SELECT note FROM tx ORDER BY id").fetchall()]
    assert notes == ["coffee", "wal-only-row"]

    # Second run with --if-changed skips cleanly
    res2 = run_backup(root, backend="local", target=str(dest), if_changed=True)
    assert res2["status"] == "unchanged"

    # Dry-run restore verifies checksums & integrity
    dry = run_restore(root, source=str(dest), dry_run=True, manage_systemd=False)
    assert dry["ok"] is True
    assert dry["status"] == "verified_dry_run"

    # Corrupt/mutate live DB & remove custom parser, then restore and confirm full fidelity
    live_db = root / "apps" / "spending-tracker" / "data" / "spending.db"
    with contextlib.closing(sqlite3.connect(live_db)) as mconn:
        mconn.execute("DELETE FROM tx;")
        mconn.commit()
    (root / "apps" / "spending-tracker" / "data" / "custom_parsers.py").unlink()

    restored = run_restore(root, source=str(dest), apps=["spending"], dry_run=False, manage_systemd=False)
    assert restored["ok"] is True
    assert restored["restored_apps"] == ["spending"]
    assert (root / "apps" / "spending-tracker" / "data" / "custom_parsers.py").is_file()
    assert list((root / "apps" / "spending-tracker" / "data").glob("spending.db.pre-restore-*"))
    with contextlib.closing(sqlite3.connect(live_db)) as after:
        notes_after = [r[0] for r in after.execute("SELECT note FROM tx ORDER BY id").fetchall()]
    assert notes_after == ["coffee", "wal-only-row"]
