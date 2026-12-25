from __future__ import annotations

import re
from html.parser import HTMLParser
from pathlib import Path

REQUIRED_INPUT_ATTRS = {
    "autocomplete": "off",
    "data-1p-ignore": "true",
    "data-lpignore": "true",
    "data-bwignore": "true",
    "data-form-type": "other",
}
SKIP_INPUT_TYPES = {"hidden", "submit", "button", "reset", "checkbox", "radio", "file", "range", "color"}


class _AutofillAuditParser(HTMLParser):
    def __init__(self, filename: str) -> None:
        super().__init__()
        self.filename = filename
        self.in_auth_form = 0
        self.violations: list[str] = []
        self.ids: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k.lower(): (v or "") for k, v in attrs}
        if a.get("id"):
            self.ids.add(a["id"])
        line, _ = self.getpos()
        if tag == "form":
            if a.get("data-auth-form") == "true":
                self.in_auth_form += 1
                return
            if a.get("autocomplete") != "off":
                self.violations.append(f"{self.filename}:{line} <form> missing autocomplete='off'")
        elif tag in {"input", "textarea"} and self.in_auth_form == 0:
            if tag == "input" and a.get("type", "text").lower() in SKIP_INPUT_TYPES:
                return
            missing = [f"{k}={v!r}" for k, v in REQUIRED_INPUT_ATTRS.items() if a.get(k) != v]
            if missing:
                ident = a.get("id") or a.get("name") or tag
                self.violations.append(f"{self.filename}:{line} <{tag} {ident}> missing {', '.join(missing)}")

    def handle_endtag(self, tag: str) -> None:
        if tag == "form" and self.in_auth_form > 0:
            self.in_auth_form -= 1


def test_static_html_disables_autofill_on_non_auth_forms() -> None:
    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    violations: list[str] = []
    for html_file in sorted(static_dir.glob("*.html")):
        parser = _AutofillAuditParser(html_file.name)
        parser.feed(html_file.read_text(encoding="utf-8"))
        violations.extend(parser.violations)
    assert not violations, "Autofill hygiene violations:\n" + "\n".join(violations)


def test_dark_mode_google_signin_compliance() -> None:
    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    css = (static_dir / "styles.css").read_text(encoding="utf-8")
    js = (static_dir / "app.js").read_text(encoding="utf-8")
    assert "color-scheme: light;" in css
    assert "background: transparent;" in css
    assert "#google-signin-slot iframe" in css
    assert 'darkSchemeMedia.matches ? "filled_black" : "outline"' in js
    assert 'darkSchemeMedia.addEventListener("change"' in js
    assert 'showAuthGate();\n    $("dev-login-wrap").hidden = !state.config.dev_bypass_enabled;\n    initGoogleSignIn();' in js


def test_dom_id_parity_and_no_native_popups() -> None:
    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    html_text = (static_dir / "index.html").read_text(encoding="utf-8")
    js_text = (static_dir / "app.js").read_text(encoding="utf-8")

    parser = _AutofillAuditParser("index.html")
    parser.feed(html_text)

    # Every static $("...") lookup in app.js (except dynamic IDs created in JS) must exist in index.html
    dynamic_ids = {"reveal-card-btn", "yt-player-inner"}
    referenced = set(re.findall(r'\$\("([a-z0-9_-]+)"\)', js_text))
    missing = sorted(referenced - parser.ids - dynamic_ids)
    assert not missing, f"DOM IDs referenced in app.js but missing in index.html: {missing}"

    # Zero native alert/confirm/prompt popups and zero manual dark/light toggles
    for forbidden in ("window.alert(", "window.confirm(", "window.prompt(", "data-theme"):
        assert forbidden not in js_text
        assert forbidden not in html_text
