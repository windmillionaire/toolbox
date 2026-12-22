"""CLI entrypoint for ``./setup.sh`` (interactive and ``--agent`` modes)."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

from installer.agent_mode import (
    EXIT_ERROR,
    EXIT_OK,
    SetupError,
    build_agent_image,
    emit_agent_result,
    run_agent_install,
    run_agent_secrets,
    run_agent_users,
)
from installer.doctor import run_doctor

SUBCOMMANDS = frozenset({"install", "doctor", "secrets", "build-image", "users"})


def _parse_args(argv: list[str]) -> argparse.Namespace:
    # Allow --agent / --json / --answers before OR after the subcommand (Lagniappe style).
    command = "install"
    rest: list[str] = []
    seen_cmd = False
    for tok in argv:
        if not seen_cmd and tok in SUBCOMMANDS:
            command = tok
            seen_cmd = True
        else:
            rest.append(tok)

    parser = argparse.ArgumentParser(
        prog="./setup.sh",
        description="Install, configure, or diagnose a self-hosted Study Studio instance.",
    )
    parser.add_argument(
        "--agent",
        action="store_true",
        help="Non-interactive agent-assisted mode (never prompts on stdin).",
    )
    parser.add_argument(
        "--answers",
        type=Path,
        default=None,
        help="Path to non-secret JSON answers file (secrets are rejected; use the browser vault).",
    )
    parser.add_argument(
        "--json",
        dest="json_output",
        action="store_true",
        help="Emit machine-readable JSON on stdout.",
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Print the localhost vault URL without auto-opening a browser tab.",
    )
    parser.add_argument(
        "--include-sentry",
        action="store_true",
        help="Include optional Sentry DSN fields when running the `secrets` subcommand.",
    )
    parser.add_argument(
        "--role",
        choices=("member", "admin"),
        default="member",
        help="Role for `users add` (default: member).",
    )
    parser.add_argument(
        "--no-restart",
        action="store_true",
        help="Do not restart study-studio.service after updating users.",
    )
    parser.add_argument(
        "extra",
        nargs="*",
        help="Subcommand arguments (e.g. `users list`, `users add kid@gmail.com`, `users remove kid@gmail.com`).",
    )
    args = parser.parse_args(rest)
    args.command = command
    return args


def _print_doctor_human(report: dict[str, Any]) -> None:
    print(f"Study Studio Doctor — {report['status'].upper()}")
    for item in report.get("checks", []):
        tag = {"ok": "OK  ", "warn": "WARN", "error": "FAIL"}.get(item["status"], "INFO")
        print(f"  [{tag}] {item['name']}: {item['detail']}")
    for warn in report.get("warnings", []):
        print(f"  Note: {warn}")


def _prompt_interactive_answers() -> dict[str, Any]:
    print("Study Studio Interactive Setup")
    print("Non-secret choices are asked here; API keys and OAuth IDs open in a local browser vault.\n")

    mode_raw = input("Hosting mode — [1] Local (127.0.0.1) or [2] Custom HTTPS domain [1]: ").strip()
    hosting_mode = "domain" if mode_raw in {"2", "domain", "https"} else "local"

    answers: dict[str, Any] = {"hosting_mode": hosting_mode}
    if hosting_mode == "domain":
        answers["base_domain"] = input("Base domain (e.g. example.com -> study./artifacts.): ").strip()

    answers["admin_emails"] = input("Admin Google email(s) (comma-separated): ").strip()
    members = input("Member Google email(s) (comma-separated, optional): ").strip()
    if members:
        answers["member_emails"] = members

    auth_raw = input(
        "Admin auth mode — [1] GEMINI_API_KEY for everyone (recommended) or [2] Separate Antigravity login [1]: "
    ).strip()
    answers["admin_auth_mode"] = "antigravity" if auth_raw in {"2", "antigravity"} else "api_key"

    sentry_raw = input("Enable optional Sentry error reporting? [y/N]: ").strip().lower()
    answers["sentry_enabled"] = sentry_raw in {"y", "yes"}
    return answers


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    root = Path(__file__).resolve().parents[1]

    if args.command == "doctor":
        report = run_doctor(root, check_runtime=True)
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
            {"status": "ok", "message": "Built study-agent:latest matching host UID/GID."},
            json_output=args.json_output,
        )
        return EXIT_OK

    if args.command == "secrets":
        code, payload = run_agent_secrets(
            root,
            open_browser=not args.no_browser,
            json_output=args.json_output,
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
            role=args.role,
            answers_path=args.answers,
            restart=not args.no_restart,
        )
        emit_agent_result(payload, json_output=args.json_output)
        return code

    # Default: install / configure
    if not args.agent and args.answers is None:
        answers = _prompt_interactive_answers()
        if args.no_browser:
            answers["open_browser"] = False
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".json", prefix="study-setup-", delete=False, encoding="utf-8"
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
