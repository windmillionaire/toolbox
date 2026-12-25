from __future__ import annotations

import re
from pathlib import Path

STATIC_DIR = Path(__file__).resolve().parents[1] / "app" / "static"


def test_dom_id_parity_between_html_and_app_js() -> None:
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    html_ids = set(re.findall(r'\bid="([^"]+)"', html))
    js_ids = set(re.findall(r'\$\("([a-zA-Z0-9_-]+)"\)', js))
    js_ids |= set(re.findall(r'wirePopoverPositionFallback\("([^"]+)",\s*"([^"]+)"\)', js)[0] if False else set())
    for m in re.finditer(r'wirePopoverPositionFallback\("([^"]+)",\s*"([^"]+)"\)', js):
        js_ids.add(m.group(1))
        js_ids.add(m.group(2))

    missing = sorted(js_ids - html_ids)
    assert not missing, f"app.js references DOM IDs not found in index.html: {missing}"


def test_zero_native_popups_and_zero_manual_theme_toggles() -> None:
    for fname in ("app.js", "charts.js", "markdown.js", "index.html", "styles.css"):
        text = (STATIC_DIR / fname).read_text(encoding="utf-8")
        if fname.endswith(".js"):
            assert not re.search(r"\b(?:window\.)?(?:confirm|prompt|alert)\s*\(", text), f"Native popup in {fname}"
        assert "data-theme" not in text, f"Manual data-theme found in {fname}"
        assert "theme-toggle" not in text, f"Manual theme toggle found in {fname}"


def test_cache_bust_versions_consistent_across_html_js_and_sw() -> None:
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    sw = (STATIC_DIR / "sw.js").read_text(encoding="utf-8")

    versions = set(re.findall(r"\?v=(\d+)", html + "\n" + js + "\n" + sw))
    assert len(versions) == 1, f"Inconsistent ?v= cache-bust versions: {versions}"


def test_google_signin_dark_mode_css_rule_present() -> None:
    css = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")
    assert "#google-signin-slot iframe" in css
    assert "color-scheme: light;" in css
