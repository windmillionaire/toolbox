"""Personal Toolbox CLI entrypoint (`./setup.sh`)."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

from suite.agent_mode import (
    EXIT_ERROR,
    EXIT_OK,
    SetupError,
    build_agent_image,
    emit_agent_result,
    run_agent_install,
    run_agent_secrets,
    run_agent_users,
)
from suite.backup import get_backup_status, run_backup, run_restore
from suite.catalog import build_catalog_report, load_catalog
from suite.customize import inspect_csv_structure, validate_custom_hooks
from suite.doctor import run_doctor
from suite.feedback import (
    fetch_remote_feedback,
    read_local_outbox,
    resolve_outbox_dir,
    resolve_sync_credentials,
)
from suite.update import run_update

_SUBCOMMANDS = frozenset(
    {
        "catalog",
        "install",
        "doctor",
        "users",
        "secrets",
        "build-image",
        "customize",
        "backup",
        "restore",
        "update",
        "feedback",
    }
)


def _parse_args(argv: list[str]) -> argparse.Namespace:
    # Allow flags before OR after the subcommand
    command = "install"
    rest: list[str] = []
    found_cmd = False
    for tok in argv:
        if not found_cmd and tok in _SUBCOMMANDS:
            command = tok
            found_cmd = True
        else:
            rest.append(tok)

    parser = argparse.ArgumentParser(
        prog="./setup.sh",
        description="Personal Toolbox unified installer, diagnostics, customization, and backup CLI.",
    )
    parser.add_argument("--agent", action="store_true", help="Non-interactive agent mode.")
    parser.add_argument("--json", dest="json_output", action="store_true", help="Emit JSON output.")
    parser.add_argument("--answers", type=Path, default=None, help="Path to non-secret answers JSON.")
    parser.add_argument("--app", action="append", dest="apps", default=None, help="Target app key(s).")
    parser.add_argument("--role", default="member", choices=("admin", "member"), help="User role for `users add`.")
    parser.add_argument("--no-browser", action="store_true", help="Do not auto-open localhost browser vault.")
    parser.add_argument("--include-sentry", action="store_true", help="Include Sentry DSNs in vault.")
    parser.add_argument("--include-tiingo", action="store_true", help="Include Tiingo API token in vault.")
    parser.add_argument("--include-youtube", action="store_true", help="Include YouTube Data API key in vault.")
    parser.add_argument("--backend", default=None, help="Backup backend: gcs, rsync, rclone, local.")
    parser.add_argument("--target", default=None, help="Backup target URI or path.")
    parser.add_argument("--from", dest="restore_from", default=None, help="Backup source URI or path for restore.")
    parser.add_argument("--encrypt", default=None, help="Backup encryption mode: none or age.")
    parser.add_argument("--age-recipient", default=None, help="age public recipient key (age1...).")
    parser.add_argument("--age-identity", default=None, help="Path to age private identity file for restore.")
    parser.add_argument("--gcloud-account", default=None, help="Explicit gcloud account for GCS backup/restore.")
    parser.add_argument("--if-changed", action="store_true", help="Skip backup upload if content unchanged.")
    parser.add_argument("--dry-run", action="store_true", help="Dry-run without uploading or mutating live data.")
    parser.add_argument("--skip-backup", action="store_true", help="Skip pre-update backup.")
    parser.add_argument("--skip-pull", action="store_true", help="Skip git pull during update.")
    parser.add_argument("--no-restart", action="store_true", help="Do not restart systemd units during update.")
    parser.add_argument("--check-runtime", action="store_true", help="Probe live /healthz endpoints in catalog.")
    parser.add_argument("--status", default="open", help="Feedback status filter (open, new, triaged, planned, done, wontfix, all).")
    parser.add_argument("--category", default="", help="Feedback category filter.")
    parser.add_argument("--trigger", default="", help="Feedback trigger filter (agent_observation, user_request).")
    parser.add_argument("extra", nargs="*", help="Subcommand arguments.")

    args = parser.parse_args(rest)
    args.command = command
    return args


def _print_catalog_human(report: dict[str, Any]) -> None:
    print(f"{report['suite_name']} — Available Apps")
    for app in report["apps"]:
        state = "configured" if app["configured"] else "available"
        ports = ", ".join(f":{p}" for p in app["ports"].values())
        print(f"  - {app['key']:<10} {app['name']:<18} [{state}] ({ports}) — {app['tagline']}")
    print("\nOptional modules:")
    for mod in report["optional_modules"]:
        print(f"  - {mod['name']}: {mod['summary']}")


def _print_doctor_human(report: dict[str, Any]) -> None:
    print(f"Personal Toolbox Doctor — {report['status'].upper()}")
    for item in report.get("shared_checks", []):
        tag = {"ok": "OK  ", "warn": "WARN", "error": "FAIL"}.get(item["status"], "INFO")
        print(f"  [{tag}] {item['name']}: {item['detail']}")
    for key, app_rep in report.get("apps", {}).items():
        print(f"\n  App: {key} ({app_rep.get('origin') or 'unconfigured'})")
        for item in app_rep.get("checks", []):
            tag = {"ok": "OK  ", "warn": "WARN", "error": "FAIL"}.get(item["status"], "INFO")
            print(f"    [{tag}] {item['name']}: {item['detail']}")
    for warn in report.get("warnings", []):
        print(f"  Note: {warn}")


def _prompt_interactive_answers(root: Path) -> dict[str, Any]:
    cat = load_catalog(root)
    print("Personal Toolbox Interactive Setup")
    print("Non-secret choices are asked here; API keys and OAuth IDs open once in a local browser vault.\n")
    print("Available apps:", ", ".join(cat.apps.keys()))
    apps_raw = input("Apps to enable (comma-separated or 'all') [all]: ").strip() or "all"
    mode_raw = input("Hosting mode — [1] Local (127.0.0.1) or [2] Custom HTTPS domain [1]: ").strip()
    hosting_mode = "domain" if mode_raw in {"2", "domain", "https"} else "local"

    answers: dict[str, Any] = {"apps": apps_raw, "hosting_mode": hosting_mode}
    if hosting_mode == "domain":
        answers["base_domain"] = input("Base domain (e.g. example.com): ").strip()
        wake_raw = input("Wake mode — [1] Always-on local allowlists (recommended) or [2] On-demand GCE Wake Portal [1]: ").strip()
        answers["wake_mode"] = "gce" if wake_raw in {"2", "gce"} else "none"

    answers["admin_emails"] = input("Admin Google email(s) (comma-separated): ").strip()
    members = input("Member Google email(s) (comma-separated, optional): ").strip()
    if members:
        answers["member_emails"] = members

    auth_raw = input("Admin auth mode — [1] GEMINI_API_KEY for everyone (recommended) or [2] Separate Antigravity login [1]: ").strip()
    answers["admin_auth_mode"] = "antigravity" if auth_raw in {"2", "antigravity"} else "api_key"
    return answers


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    root = Path(__file__).resolve().parents[1]

    if args.command == "catalog":
        report = build_catalog_report(root, check_runtime=args.check_runtime)
        if args.json_output:
            emit_agent_result(report, json_output=True)
        else:
            _print_catalog_human(report)
        return EXIT_OK

    if args.command == "doctor":
        report = run_doctor(root, apps=args.apps, check_runtime=True)
        if args.json_output:
            emit_agent_result(report, json_output=True)
        else:
            _print_doctor_human(report)
        return EXIT_OK if report["ok"] else EXIT_ERROR

    if args.command == "build-image":
        try:
            build_agent_image(root)
        except SetupError as exc:
            emit_agent_result({"status": "error", "message": str(exc)}, json_output=args.json_output)
            return exc.exit_code
        emit_agent_result(
            {"status": "ok", "message": "Built shared sandbox Docker image matching host UID/GID."},
            json_output=args.json_output,
        )
        return EXIT_OK

    if args.command == "secrets":
        code, payload = run_agent_secrets(
            root,
            apps=args.apps,
            open_browser=not args.no_browser,
            json_output=args.json_output,
            include_tiingo=args.include_tiingo,
            include_youtube=args.include_youtube,
            include_sentry=args.include_sentry,
        )
        emit_agent_result(payload, json_output=args.json_output)
        return code

    if args.command == "users":
        extra = list(args.extra or [])
        user_action = extra[0] if extra else "list"
        user_emails = extra[1:] if len(extra) > 1 else []
        code, payload = run_agent_users(
            root,
            action=user_action,
            emails=user_emails,
            apps=args.apps,
            role=args.role,
        )
        emit_agent_result(payload, json_output=args.json_output)
        return code

    if args.command == "customize":
        extra = list(args.extra or [])
        sub = extra[0] if extra else "test-hooks"
        try:
            if sub == "inspect-csv":
                if len(extra) < 2:
                    raise ValueError("Usage: ./setup.sh customize inspect-csv <path/to/file.csv> [--json]")
                payload = inspect_csv_structure(Path(extra[1]).expanduser())
            elif sub == "test-hooks":
                target_app = args.apps[0] if args.apps else None
                payload = validate_custom_hooks(root, app_key=target_app)
            else:
                raise ValueError(f"Unknown customize subcommand: {sub!r} (expected inspect-csv or test-hooks)")
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            emit_agent_result({"ok": False, "status": "error", "message": str(exc)}, json_output=args.json_output)
            return EXIT_ERROR
        emit_agent_result(payload, json_output=args.json_output or True)
        return EXIT_OK if payload.get("ok") else EXIT_ERROR

    if args.command == "backup":
        extra = list(args.extra or [])
        sub = extra[0] if extra else "run"
        try:
            if sub == "status":
                payload = get_backup_status(root)
            else:
                payload = run_backup(
                    root,
                    backend=args.backend,
                    target=args.target,
                    apps=args.apps,
                    if_changed=args.if_changed,
                    encrypt=args.encrypt,
                    age_recipient=args.age_recipient,
                    gcloud_account=args.gcloud_account,
                    dry_run=args.dry_run,
                )
        except (OSError, RuntimeError, TypeError, ValueError, KeyError) as exc:
            emit_agent_result({"ok": False, "status": "error", "message": str(exc)}, json_output=args.json_output)
            return EXIT_ERROR
        emit_agent_result(payload, json_output=args.json_output or True)
        return EXIT_OK if payload.get("ok") else EXIT_ERROR

    if args.command == "restore":
        source = args.restore_from or (args.extra[0] if args.extra else "")
        if not source:
            emit_agent_result(
                {"ok": False, "status": "error", "message": "Specify --from <backup-uri-or-path>."},
                json_output=args.json_output,
            )
            return EXIT_ERROR
        try:
            payload = run_restore(
                root,
                source=source,
                apps=args.apps,
                dry_run=args.dry_run,
                age_identity=args.age_identity,
                gcloud_account=args.gcloud_account or "",
            )
        except (OSError, RuntimeError, TypeError, ValueError, KeyError) as exc:
            emit_agent_result({"ok": False, "status": "error", "message": str(exc)}, json_output=args.json_output)
            return EXIT_ERROR
        emit_agent_result(payload, json_output=args.json_output or True)
        return EXIT_OK if payload.get("ok") else EXIT_ERROR

    if args.command == "update":
        payload = run_update(
            root,
            apps=args.apps,
            skip_backup=args.skip_backup,
            skip_pull=args.skip_pull,
            restart_services=not args.no_restart,
        )
        emit_agent_result(payload, json_output=args.json_output or True)
        return EXIT_OK if payload.get("ok") else EXIT_ERROR

    if args.command == "feedback":
        app_filter = args.apps[0] if args.apps else ""
        hub_url, sync_token = resolve_sync_credentials()
        default_al = Path("/var/lib/wake-hub/allowlists/dummy.json")
        outbox_dir = resolve_outbox_dir(
            allowlist_file=default_al if default_al.parent.is_dir() else None
        )
        local_queued = read_local_outbox(outbox_dir)
        remote_items: list[dict[str, Any]] = []
        counts: dict[str, Any] = {}
        source = "local"
        if hub_url and sync_token:
            try:
                remote = fetch_remote_feedback(
                    hub_url=hub_url,
                    sync_token=sync_token,
                    status=args.status,
                    app_key=app_filter,
                    category=args.category,
                    trigger=args.trigger,
                )
                remote_items = remote.get("items") or []
                counts = remote.get("counts") or {}
                source = "wake_hub"
            except RuntimeError as exc:
                emit_agent_result(
                    {"ok": False, "status": "error", "message": str(exc)},
                    json_output=args.json_output,
                )
                return EXIT_ERROR

        payload = {
            "ok": True,
            "source": source,
            "counts": counts,
            "items": remote_items,
            "local_outbox_queued": local_queued,
        }
        if args.json_output:
            emit_agent_result(payload, json_output=True)
        else:
            print(f"Personal Toolbox Feedback ({source}) — {len(remote_items)} item(s)")
            for item in remote_items:
                trig = " [User Request]" if item.get("trigger") == "user_request" else ""
                occ = f" ({item['occurrences']}x)" if int(item.get("occurrences") or 1) > 1 else ""
                print(
                    f"  - [{item['app_key']}] ({item['category']}/{item['severity']}/{item['status']})"
                    f"{trig}{occ} {item['title']}"
                )
                print(f"      {item['detail']}")
                if item.get("user_context"):
                    print(f"      User context: {item['user_context']}")
                if item.get("suggested_fix"):
                    print(f"      Suggestion:   {item['suggested_fix']}")
            if local_queued:
                print(f"\nLocal outbox (pending sync): {len(local_queued)} item(s) in {outbox_dir}")
        return EXIT_OK

    # Default: install / configure
    if not args.agent and args.answers is None:
        answers = _prompt_interactive_answers(root)
        if args.no_browser:
            answers["open_browser"] = False
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".json", prefix="toolbox-setup-", delete=False, encoding="utf-8"
        ) as tmp:
            json.dump(answers, tmp)
            tmp_path = Path(tmp.name)
        try:
            code, payload = run_agent_install(
                root,
                answers_path=tmp_path,
                json_output=args.json_output,
            )
        finally:
            tmp_path.unlink(missing_ok=True)
        emit_agent_result(payload, json_output=args.json_output)
        return code

    code, payload = run_agent_install(
        root,
        answers_path=args.answers,
        json_output=args.json_output,
    )
    emit_agent_result(payload, json_output=args.json_output)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
