from __future__ import annotations

from html.parser import HTMLParser
from pathlib import Path

from app.practice_tests import render_practice_test_html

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

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k.lower(): (v or "") for k, v in attrs}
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


def test_practice_test_html_disables_autofill_on_static_and_dynamic_inputs() -> None:
    sample_test = {
        "title": "Practice Test 1: Derivatives",
        "instructions": "Show your steps.",
        "estimated_minutes": 10,
        "total_points": 20,
        "questions": [
            {
                "id": "q1",
                "type": "short_answer",
                "points": 10,
                "topic_tag": "power rule",
                "prompt": "Find $d/dx (x^3)$.",
                "choices": [],
                "answer_key": "3x^2",
                "rubric": "Power rule",
            },
            {
                "id": "q2",
                "type": "free_response",
                "points": 10,
                "topic_tag": "chain rule",
                "prompt": "Differentiate $\\sin(x^2)$.",
                "choices": [],
                "answer_key": "2x cos(x^2)",
                "rubric": "Chain rule",
            },
        ],
    }
    html = render_practice_test_html(
        slug="practice-test-1",
        test_number=1,
        status="ready",
        test_data=sample_test,
    )
    parser = _AutofillAuditParser("practice-test-1/index.html")
    parser.feed(html)
    assert not parser.violations, "Practice test HTML autofill violations:\n" + "\n".join(parser.violations)

    for key, val in REQUIRED_INPUT_ATTRS.items():
        assert key in html and val in html, f"Dynamic autofill attribute {key}={val} missing in practice_tests.py"
    assert "disableAutofill(containerEl)" in html
    assert "disableAutofill(ta)" in html
    # Guard against wiping parent-stored draft before draft-request restores it in opaque sandbox iframes
    assert 'if (countAnswered() > 0) {\n          postDraftState();\n        }\n        window.parent.postMessage({ type: "study-studio:draft-request"' in html
    assert 'id="photo-lightbox"' in html
    assert "@media print" in html
