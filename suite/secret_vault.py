"""Localhost one-shot browser secret vault for AI-assisted Personal Toolbox installs.

Binds strictly to ``127.0.0.1`` on an ephemeral port with a 256-bit single-use URL
token, per-session CSRF token, strict Host/Origin validation, ``no-store`` headers,
and immediate shutdown after one validated submission. Submitted credentials live
strictly in RAM during validation and are fanned out directly to selected apps'
``.env`` files (chmod 600) without ever being printed to stdout/stderr or written
to chat-visible files.
"""

from __future__ import annotations

import hmac
import html
import json
import re
import secrets
import threading
import webbrowser
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs

import requests

MAX_FORM_BODY_BYTES = 64 * 1024
DEFAULT_VAULT_TIMEOUT_SECONDS = 15 * 60
GOOGLE_CLIENT_ID_RE = re.compile(r"^[A-Za-z0-9._-]+\.apps\.googleusercontent\.com$")
SENTRY_DSN_RE = re.compile(r"^https://[^@\s]+@[^/\s]+/\d+$")
_NO_AUTOFILL_ATTRS = (
    'autocomplete="off" data-1p-ignore="true" data-lpignore="true" '
    'data-bwignore="true" data-form-type="other"'
)


class VaultError(RuntimeError):
    """Secret-free error raised when the localhost secret vault fails or expires."""


@dataclass(frozen=True)
class VaultLink:
    label: str
    url: str


@dataclass(frozen=True)
class VaultCopyItem:
    label: str
    value: str


@dataclass(frozen=True)
class VaultField:
    name: str
    label: str
    secret: bool = True
    required: bool = True
    placeholder: str = ""
    help_text: str = ""
    multiline: bool = False
    accept_file: str = ""
    file_label: str = ""


@dataclass(frozen=True)
class VaultSection:
    section_id: str
    title: str
    description: str
    fields: tuple[VaultField, ...]
    links: tuple[VaultLink, ...] = ()
    copy_items: tuple[VaultCopyItem, ...] = ()
    steps: tuple[str, ...] = ()


@dataclass(frozen=True)
class VaultSubmitResult:
    ok: bool
    summary: tuple[str, ...] = ()
    error: str = ""
    field_errors: Mapping[str, str] = field(default_factory=dict)


def extract_google_client_id(raw: str) -> str:
    """Extract a Google OAuth Web Client ID from a raw ID or downloaded OAuth JSON."""
    text = (raw or "").strip()
    if not text:
        return ""
    if text.startswith("{"):
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError("Uploaded or pasted OAuth JSON is not valid JSON.") from exc
        if not isinstance(data, dict):
            raise ValueError("OAuth JSON must be a JSON object.")
        container = data.get("web") if isinstance(data.get("web"), dict) else data
        client_id = str(container.get("client_id") or "").strip()
        if not client_id:
            raise ValueError("Could not find a Web `client_id` in the OAuth JSON.")
        text = client_id
    if not GOOGLE_CLIENT_ID_RE.match(text):
        raise ValueError(
            "Expected a Google OAuth Web Client ID ending in `.apps.googleusercontent.com`."
        )
    return text


def probe_gemini_api_key(api_key: str, *, timeout: float = 8.0) -> tuple[bool, str]:
    """Validate a Gemini API key against the read-only models list endpoint."""
    key = (api_key or "").strip()
    if len(key) < 20:
        return False, "API key looks too short. Copy the full key from Google AI Studio."
    try:
        resp = requests.get(
            "https://generativelanguage.googleapis.com/v1beta/models",
            params={"pageSize": 1},
            headers={"x-goog-api-key": key},
            timeout=timeout,
        )
    except requests.RequestException:
        return True, "Saved (skipped live Gemini API check because the network was unreachable)."
    if resp.status_code == 200:
        return True, "Gemini API key verified live against Google AI Studio."
    if resp.status_code in {400, 401, 403}:
        return (
            False,
            (
                f"Google AI Studio rejected that API key (HTTP {resp.status_code}). "
                "Check for typos or disabled Generative Language API access."
            ),
        )
    return True, f"Saved (Gemini API returned HTTP {resp.status_code}; verify after startup)."


def build_suite_vault_sections(
    *,
    authorized_origins: Sequence[tuple[str, str]],
    need_gemini_key: bool,
    need_google_client_id: bool,
    need_tiingo_key: bool = False,
    need_youtube_key: bool = False,
    need_sentry_backend: bool = False,
    need_sentry_frontend: bool = False,
) -> list[VaultSection]:
    """Build only the credential sections still missing across selected Toolbox apps."""
    sections: list[VaultSection] = []

    if need_gemini_key:
        sections.append(
            VaultSection(
                section_id="gemini",
                title="Gemini API Key (Shared Across Enabled Apps)",
                description=(
                    "Powers AI turns, receipt/lab extraction, and member sessions across every "
                    "enabled Toolbox app. Ideal for monthly Google AI Studio / Ultra credits."
                ),
                links=(
                    VaultLink("Open Google AI Studio API Keys", "https://aistudio.google.com/apikey"),
                ),
                steps=(
                    "Click Create API key in Google AI Studio (or copy an existing key).",
                    "Paste it once below — we verify it live and write it to each selected app's .env (chmod 600).",
                ),
                fields=(
                    VaultField(
                        name="gemini_api_key",
                        label="Gemini API Key",
                        secret=True,
                        required=True,
                        placeholder="AIza...",
                    ),
                ),
            )
        )

    if need_google_client_id:
        copy_items = tuple(VaultCopyItem(label, origin) for label, origin in authorized_origins)
        sections.append(
            VaultSection(
                section_id="google_oauth",
                title="Google Sign-In (Shared OAuth Web Client ID)",
                description=(
                    "One Web OAuth Client ID signs users into every enabled Toolbox app. "
                    "Only basic sign-in scopes (email & profile) are used — no app review required."
                ),
                links=(
                    VaultLink(
                        "Open Google Auth Platform Clients",
                        "https://console.cloud.google.com/auth/clients",
                    ),
                    VaultLink(
                        "Open Google Auth Platform Audience",
                        "https://console.cloud.google.com/auth/audience",
                    ),
                ),
                copy_items=copy_items,
                steps=(
                    "Under Audience, choose External.",
                    "Under Clients, click Create Client → Web application.",
                    "Add every origin shown above under Authorized JavaScript origins (no redirect URI is required).",
                    "Paste the Client ID below, or load your downloaded OAuth client JSON file.",
                ),
                fields=(
                    VaultField(
                        name="google_oauth_client_id",
                        label="Google OAuth Web Client ID (or OAuth JSON)",
                        secret=False,
                        required=True,
                        placeholder="1234567890-abcdef.apps.googleusercontent.com",
                        accept_file=".json,application/json",
                        file_label="Load from downloaded OAuth JSON",
                    ),
                ),
            )
        )

    if need_tiingo_key:
        sections.append(
            VaultSection(
                section_id="tiingo",
                title="Tiingo Market Data Token (Optional — Portfolio Planner)",
                description=(
                    "Used as the primary quote & 3-year return source in Portfolio Planner. "
                    "Leave blank to use the built-in free yfinance fallback."
                ),
                links=(VaultLink("Open Tiingo API Token", "https://www.tiingo.com/account/api/token"),),
                fields=(
                    VaultField(
                        name="tiingo_api_key",
                        label="Tiingo API Token",
                        secret=True,
                        required=False,
                        placeholder="Optional",
                        help_text="Leave blank to skip Tiingo and use yfinance.",
                    ),
                ),
            )
        )

    if need_youtube_key:
        sections.append(
            VaultSection(
                section_id="youtube",
                title="YouTube Data API v3 Key (Optional — Language Lab)",
                description=(
                    "Powers curated YouTube immersion video discovery in Language Lab "
                    "(read-only public search, 10,000 free units/day, no OAuth review needed). "
                    "Leave blank to paste YouTube URLs manually."
                ),
                links=(
                    VaultLink(
                        "Open Google Cloud API Credentials",
                        "https://console.cloud.google.com/apis/credentials",
                    ),
                ),
                fields=(
                    VaultField(
                        name="youtube_api_key",
                        label="YouTube Data API v3 Key",
                        secret=True,
                        required=False,
                        placeholder="AIza... (optional)",
                        help_text="Leave blank to skip automatic YouTube search and paste URLs manually.",
                    ),
                ),
            )
        )

    if need_sentry_backend or need_sentry_frontend:
        sentry_fields: list[VaultField] = []
        if need_sentry_backend:
            sentry_fields.append(
                VaultField(
                    name="sentry_backend_dsn",
                    label="Sentry Backend DSN",
                    secret=True,
                    required=False,
                    placeholder="https://key@o12345.ingest.us.sentry.io/123456",
                    help_text="Optional. Leave blank to skip backend Sentry reporting.",
                )
            )
        if need_sentry_frontend:
            sentry_fields.append(
                VaultField(
                    name="sentry_frontend_dsn",
                    label="Sentry Frontend DSN",
                    secret=True,
                    required=False,
                    placeholder="https://key@o12345.ingest.us.sentry.io/789012",
                    help_text="Optional. Leave blank to skip browser Sentry reporting.",
                )
            )
        sections.append(
            VaultSection(
                section_id="sentry",
                title="Sentry Observability (Optional)",
                description="Capture backend exceptions and frontend browser errors in your own Sentry project.",
                links=(VaultLink("Open Sentry Projects", "https://sentry.io/settings/"),),
                fields=tuple(sentry_fields),
            )
        )

    return sections


def _security_headers(script_nonce: str = "") -> tuple[tuple[str, str], ...]:
    script_directive = f"script-src 'nonce-{script_nonce}'; " if script_nonce else ""
    csp = (
        f"default-src 'none'; style-src 'unsafe-inline'; {script_directive}"
        "form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
    )
    return (
        ("Cache-Control", "no-store, max-age=0"),
        ("Pragma", "no-cache"),
        ("X-Content-Type-Options", "nosniff"),
        ("X-Frame-Options", "DENY"),
        ("Referrer-Policy", "same-origin"),
        ("Content-Security-Policy", csp),
    )


def _render_vault_page(
    *,
    title: str,
    subtitle: str,
    sections: Sequence[VaultSection],
    action_path: str,
    csrf_token: str,
    script_nonce: str,
    error: str = "",
    field_errors: Mapping[str, str] | None = None,
    preserved_non_secret: Mapping[str, str] | None = None,
) -> str:
    field_errors = field_errors or {}
    preserved_non_secret = preserved_non_secret or {}
    error_banner = (
        f'<div class="alert error" role="alert">{html.escape(error)}</div>' if error else ""
    )

    section_blocks: list[str] = []
    copy_index = 0
    for section in sections:
        links_html = ""
        if section.links:
            rendered = " ".join(
                f'<a class="link-pill" href="{html.escape(link.url, quote=True)}" '
                f'target="_blank" rel="noopener noreferrer">{html.escape(link.label)} ↗</a>'
                for link in section.links
            )
            links_html = f'<div class="links">{rendered}</div>'

        copy_html = ""
        if section.copy_items:
            rows: list[str] = []
            for item in section.copy_items:
                copy_index += 1
                code_id = f"copy-val-{copy_index}"
                rows.append(
                    '<div class="copy-item">'
                    f'<div class="copy-label">{html.escape(item.label)}</div>'
                    '<div class="copy-row">'
                    f'<code id="{code_id}">{html.escape(item.value)}</code>'
                    f'<button type="button" class="copy-btn" data-copy-target="{code_id}">Copy</button>'
                    "</div></div>"
                )
            copy_html = f'<div class="copy-box">{"".join(rows)}</div>'

        steps_html = ""
        if section.steps:
            items = "".join(f"<li>{html.escape(step)}</li>" for step in section.steps)
            steps_html = f'<ol class="steps">{items}</ol>'

        fields_html: list[str] = []
        for f in section.fields:
            field_id = f"field-{html.escape(f.name, quote=True)}"
            err_msg = field_errors.get(f.name, "")
            err_html = (
                f'<div class="field-error" role="alert">{html.escape(err_msg)}</div>'
                if err_msg
                else ""
            )
            help_html = (
                f'<div class="help">{html.escape(f.help_text)}</div>' if f.help_text else ""
            )
            req_attr = " required" if f.required else ""
            req_badge = "" if f.required else ' <span class="opt">(optional)</span>'
            placeholder_attr = (
                f' placeholder="{html.escape(f.placeholder, quote=True)}"' if f.placeholder else ""
            )
            value_attr = ""
            if not f.secret and f.name in preserved_non_secret:
                value_attr = f' value="{html.escape(preserved_non_secret[f.name], quote=True)}"'

            if f.multiline:
                val = "" if f.secret else html.escape(preserved_non_secret.get(f.name, ""))
                control = (
                    f'<textarea id="{field_id}" name="{html.escape(f.name, quote=True)}" '
                    f'rows="4" {_NO_AUTOFILL_ATTRS}{req_attr}{placeholder_attr}>{val}</textarea>'
                )
            else:
                input_type = "password" if f.secret else "text"
                control = (
                    f'<input id="{field_id}" name="{html.escape(f.name, quote=True)}" '
                    f'type="{input_type}" {_NO_AUTOFILL_ATTRS} spellcheck="false"'
                    f"{req_attr}{placeholder_attr}{value_attr}>"
                )

            file_btn = ""
            if f.accept_file:
                file_input_id = f"{field_id}-file"
                file_btn = (
                    '<div class="file-pick">'
                    f'<label class="file-label" for="{file_input_id}">'
                    f"{html.escape(f.file_label or 'Load from file')}</label>"
                    f'<input id="{file_input_id}" type="file" accept="{html.escape(f.accept_file, quote=True)}" '
                    f'{_NO_AUTOFILL_ATTRS} data-fill-target="{field_id}" hidden>'
                    "</div>"
                )

            fields_html.append(
                f'<div class="field">'
                f'<label for="{field_id}">{html.escape(f.label)}{req_badge}</label>'
                f"{control}{file_btn}{help_html}{err_html}</div>"
            )

        section_blocks.append(
            f'<section class="card">'
            f"<h2>{html.escape(section.title)}</h2>"
            f'<p class="desc">{html.escape(section.description)}</p>'
            f"{links_html}{copy_html}{steps_html}"
            f'{"".join(fields_html)}'
            f"</section>"
        )

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
  <meta name="color-scheme" content="light dark">
  <meta name="theme-color" content="#f8f7f4" media="(prefers-color-scheme: light)">
  <meta name="theme-color" content="#131518" media="(prefers-color-scheme: dark)">
  <title>{html.escape(title)}</title>
  <style>
    :root {{
      color-scheme: light dark;
      --bg: #f8f7f4; --surface: #ffffff; --surface-2: #f0eee9; --border: #dedad1;
      --text: #1a1c1e; --muted: #5c626b; --accent: #1e4e79; --accent-fg: #ffffff;
      --danger: #a62626;
      font-family: system-ui, -apple-system, sans-serif;
    }}
    @media (prefers-color-scheme: dark) {{
      :root {{
        --bg: #131518; --surface: #1b1e23; --surface-2: #232830; --border: #303640;
        --text: #eceff4; --muted: #9aa3b2; --accent: #6cb2eb; --accent-fg: #0c1926;
        --danger: #f08080;
      }}
    }}
    body {{ margin: 0; padding: 2rem 1rem; background: var(--bg); color: var(--text); font-size: 0.9375rem; line-height: 1.5; }}
    main {{ max-width: 700px; margin: 0 auto; }}
    header {{ margin-bottom: 1.5rem; }}
    h1 {{ margin: 0 0 0.4rem; font-size: 1.55rem; }}
    h2 {{ margin: 0 0 0.4rem; font-size: 1.1rem; }}
    .subtitle, .desc {{ color: var(--muted); margin: 0 0 0.9rem; }}
    .trust {{ font-size: 0.9rem; padding: 0.75rem 1rem; border-radius: 10px;
      border: 1px solid var(--border); background: var(--surface-2); margin-bottom: 1.25rem; }}
    .card {{ border: 1px solid var(--border); background: var(--surface); border-radius: 12px; padding: 1.25rem; margin-bottom: 1rem; }}
    .links {{ display: flex; flex-wrap: wrap; gap: 0.5rem; margin-bottom: 0.9rem; }}
    .link-pill {{ display: inline-block; padding: 0.3rem 0.65rem; border-radius: 6px;
      border: 1px solid var(--border); background: var(--surface-2); text-decoration: none; color: inherit; font-size: 0.85rem; }}
    .copy-box {{ margin-bottom: 0.9rem; display: flex; flex-direction: column; gap: 0.45rem; }}
    .copy-label {{ font-size: 0.82rem; color: var(--muted); margin-bottom: 0.15rem; }}
    .copy-row {{ display: flex; gap: 0.5rem; align-items: center; }}
    .copy-row code {{ flex: 1; padding: 0.4rem 0.65rem; border-radius: 8px;
      border: 1px solid var(--border); background: var(--surface-2); font-size: 0.88rem; overflow-x: auto; }}
    .copy-btn, .file-label {{ padding: 0.4rem 0.75rem; border-radius: 8px; border: 1px solid var(--border);
      background: var(--surface-2); color: inherit; cursor: pointer; font-size: 0.85rem; }}
    .steps {{ margin: 0 0 1rem; padding-left: 1.25rem; font-size: 0.92rem; }}
    .field {{ margin-bottom: 0.9rem; }}
    .field:last-child {{ margin-bottom: 0; }}
    .field label {{ display: block; font-weight: 600; margin-bottom: 0.35rem; }}
    .opt {{ font-weight: 400; color: var(--muted); }}
    input[type="text"], input[type="password"], textarea {{
      width: 100%; box-sizing: border-box; padding: 0.6rem 0.75rem; border-radius: 8px;
      border: 1px solid var(--border); background: var(--surface-2); color: var(--text);
      font-family: inherit; line-height: inherit; font-size: max(1rem, 1em); }}
    @media (pointer: fine) {{
      input[type="text"], input[type="password"], textarea {{ font-size: 0.9375rem; }}
    }}
    .file-pick {{ margin-top: 0.5rem; }}
    .help {{ font-size: 0.84rem; color: var(--muted); margin-top: 0.3rem; }}
    .field-error {{ color: var(--danger); font-size: 0.88rem; margin-top: 0.35rem; font-weight: 500; }}
    .alert.error {{ padding: 0.85rem 1rem; border-radius: 10px; border: 1px solid var(--danger);
      color: var(--danger); margin-bottom: 1rem; font-weight: 500; }}
    .submit-btn {{ width: 100%; padding: 0.85rem 1.2rem; border-radius: 10px; border: none;
      background: var(--accent); color: var(--accent-fg); font-family: inherit; font-size: 1rem; font-weight: 600; cursor: pointer; }}
    .submit-btn:disabled {{ opacity: 0.65; cursor: progress; }}
  </style>
</head>
<body>
  <main>
    <header>
      <h1>{html.escape(title)}</h1>
      <p class="subtitle">{html.escape(subtitle)}</p>
    </header>
    <div class="trust">
      <strong>Local one-shot vault:</strong> Runs strictly on <code>127.0.0.1</code>,
      writes credentials directly to each selected app's <code>.env</code> (<code>chmod 600</code>),
      keeps secrets out of AI chat and terminal logs, and shuts down immediately after saving.
    </div>
    {error_banner}
    <form method="post" action="{html.escape(action_path, quote=True)}" id="vault-form" autocomplete="off">
      <input type="hidden" name="_csrf" value="{html.escape(csrf_token, quote=True)}">
      {"".join(section_blocks)}
      <button type="submit" class="submit-btn" id="submit-btn">Validate &amp; Save to .env</button>
    </form>
  </main>
  <script nonce="{html.escape(script_nonce, quote=True)}">
    document.querySelectorAll("[data-copy-target]").forEach((btn) => {{
      btn.addEventListener("click", async () => {{
        const target = document.getElementById(btn.getAttribute("data-copy-target"));
        if (!target) return;
        try {{
          await navigator.clipboard.writeText(target.textContent || "");
          const orig = btn.textContent;
          btn.textContent = "Copied";
          setTimeout(() => {{ btn.textContent = orig; }}, 1400);
        }} catch {{}}
      }});
    }});
    document.querySelectorAll("[data-fill-target]").forEach((input) => {{
      input.addEventListener("change", async () => {{
        const file = input.files && input.files[0];
        const target = document.getElementById(input.getAttribute("data-fill-target"));
        if (!file || !target) return;
        target.value = await file.text();
      }});
    }});
    const form = document.getElementById("vault-form");
    const btn = document.getElementById("submit-btn");
    if (form && btn) {{
      form.addEventListener("submit", () => {{
        btn.disabled = true;
        btn.textContent = "Validating & saving…";
      }});
    }}
  </script>
</body>
</html>"""


def _render_success_page(*, title: str, summary: Sequence[str]) -> str:
    items = "".join(f"<li>{html.escape(line)}</li>" for line in summary)
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="light dark">
  <title>{html.escape(title)} — Saved</title>
  <style>
    :root {{ color-scheme: light dark; font-family: system-ui, -apple-system, sans-serif; }}
    body {{ margin: 0; padding: 3rem 1rem; background: Canvas; color: CanvasText; }}
    main {{ max-width: 560px; margin: 0 auto; border: 1px solid #8884; border-radius: 14px; padding: 1.75rem; }}
    h1 {{ margin: 0 0 0.5rem; font-size: 1.45rem; }}
    p, li {{ line-height: 1.5; }}
  </style>
</head>
<body>
  <main>
    <h1>Credentials saved</h1>
    <p>This one-shot local vault has shut down. You can close this tab and return to your assistant.</p>
    <ul>{items}</ul>
  </main>
</body>
</html>"""


def run_secret_vault(
    *,
    title: str,
    subtitle: str,
    sections: Sequence[VaultSection],
    on_submit: Callable[[Mapping[str, str]], VaultSubmitResult],
    timeout_seconds: float = DEFAULT_VAULT_TIMEOUT_SECONDS,
    open_browser: bool = True,
    on_ready: Callable[[str], None] | None = None,
) -> VaultSubmitResult:
    """Serve the one-shot localhost vault until one valid submission or timeout."""
    if not sections:
        return VaultSubmitResult(ok=True, summary=("No credentials needed.",))

    url_token = secrets.token_urlsafe(32)
    csrf_token = secrets.token_urlsafe(32)
    vault_path = f"/vault/{url_token}"
    done_event = threading.Event()
    state: dict[str, Any] = {"result": None}
    secret_field_names = {f.name for sec in sections for f in sec.fields if f.secret}

    class _VaultHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def _send_html(self, status: int, body: str, *, script_nonce: str = "") -> None:
            encoded = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(encoded)))
            for name, value in _security_headers(script_nonce):
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(encoded)

        def _valid_host(self) -> bool:
            host = (self.headers.get("Host") or "").strip().lower()
            port = self.server.server_address[1]
            return host in {f"127.0.0.1:{port}", f"localhost:{port}"}

        def _valid_origin(self) -> bool:
            origin = (self.headers.get("Origin") or "").strip().lower()
            if not origin:
                return True
            port = self.server.server_address[1]
            return origin in {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}

        def do_GET(self) -> None:
            if not self._valid_host():
                self._send_html(HTTPStatus.FORBIDDEN, "<h1>Forbidden Host</h1>")
                return
            if not hmac.compare_digest(self.path, vault_path):
                self._send_html(HTTPStatus.NOT_FOUND, "<h1>Not Found</h1>")
                return
            nonce = secrets.token_urlsafe(16)
            page = _render_vault_page(
                title=title,
                subtitle=subtitle,
                sections=sections,
                action_path=vault_path,
                csrf_token=csrf_token,
                script_nonce=nonce,
            )
            self._send_html(HTTPStatus.OK, page, script_nonce=nonce)

        def do_POST(self) -> None:
            if not self._valid_host() or not self._valid_origin():
                self._send_html(HTTPStatus.FORBIDDEN, "<h1>Forbidden Request Origin</h1>")
                return
            if not hmac.compare_digest(self.path, vault_path):
                self._send_html(HTTPStatus.NOT_FOUND, "<h1>Not Found</h1>")
                return
            if done_event.is_set():
                self._send_html(HTTPStatus.GONE, "<h1>Vault Already Completed</h1>")
                return

            raw_len = self.headers.get("Content-Length") or "0"
            try:
                content_len = int(raw_len)
            except ValueError:
                self._send_html(HTTPStatus.BAD_REQUEST, "<h1>Invalid Content-Length</h1>")
                return
            if content_len <= 0 or content_len > MAX_FORM_BODY_BYTES:
                self._send_html(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "<h1>Form Too Large</h1>")
                return

            raw_body = self.rfile.read(content_len).decode("utf-8", errors="replace")
            parsed = parse_qs(raw_body, keep_blank_values=True)
            submitted_csrf = (parsed.get("_csrf") or [""])[0]
            if not hmac.compare_digest(submitted_csrf, csrf_token):
                self._send_html(HTTPStatus.FORBIDDEN, "<h1>Invalid CSRF Token</h1>")
                return

            values = {
                key: vals[0].strip()
                for key, vals in parsed.items()
                if key != "_csrf" and vals
            }
            result = on_submit(values)
            if result.ok:
                state["result"] = result
                self._send_html(
                    HTTPStatus.OK,
                    _render_success_page(title=title, summary=result.summary),
                )
                done_event.set()
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return

            preserved = {k: v for k, v in values.items() if k not in secret_field_names}
            nonce = secrets.token_urlsafe(16)
            page = _render_vault_page(
                title=title,
                subtitle=subtitle,
                sections=sections,
                action_path=vault_path,
                csrf_token=csrf_token,
                script_nonce=nonce,
                error=result.error or "Please fix the highlighted fields.",
                field_errors=result.field_errors,
                preserved_non_secret=preserved,
            )
            self._send_html(HTTPStatus.BAD_REQUEST, page, script_nonce=nonce)

    server = ThreadingHTTPServer(("127.0.0.1", 0), _VaultHandler)
    port = server.server_address[1]
    url = f"http://127.0.0.1:{port}{vault_path}"

    serve_thread = threading.Thread(target=server.serve_forever, daemon=True)
    serve_thread.start()
    try:
        if on_ready is not None:
            on_ready(url)
        if open_browser:
            with suppress(Exception):
                webbrowser.open(url)
        completed = done_event.wait(timeout=timeout_seconds)
        if not completed or state["result"] is None:
            raise VaultError(
                "Timed out waiting for credentials in the localhost browser vault. "
                "Rerun ./setup.sh --agent to open a fresh vault link."
            )
        return state["result"]
    finally:
        with suppress(Exception):
            server.shutdown()
        with suppress(Exception):
            server.server_close()
        serve_thread.join(timeout=2.0)
