"""Tests for catalog.json integrity, portal accent parity, and bundled agent skills."""

from __future__ import annotations

from pathlib import Path

from suite.catalog import build_catalog_report, load_catalog

ROOT = Path(__file__).resolve().parents[1]


def test_catalog_loads_all_nine_apps_and_paths_exist() -> None:
    cat = load_catalog(ROOT)
    assert set(cat.apps.keys()) == {"study", "travel", "portfolio", "spending", "health", "focus", "language", "giving", "tax"}
    for key, spec in cat.apps.items():
        assert spec.app_dir(ROOT).is_dir(), f"Missing app dir for {key}: {spec.path}"
        assert (spec.app_dir(ROOT) / "pyproject.toml").is_file()
        assert (spec.app_dir(ROOT) / "tests" / "test_autofill_hygiene.py").is_file()


def test_catalog_accent_keys_match_portal_static_assets() -> None:
    cat = load_catalog(ROOT)
    app_js = (ROOT / "portal" / "static" / "app.js").read_text(encoding="utf-8")
    admin_js = (ROOT / "portal" / "static" / "admin.js").read_text(encoding="utf-8")
    styles_css = (ROOT / "portal" / "static" / "styles.css").read_text(encoding="utf-8")
    for key in cat.apps:
        assert f'"{key}"' in app_js
        assert f'"{key}"' in admin_js
        assert f'data-app-key="{key}"' in styles_css


def test_catalog_report_lists_modules_and_bridges() -> None:
    report = build_catalog_report(ROOT, check_runtime=False)
    assert report["status"] == "ok"
    assert len(report["apps"]) == 9
    spending = next(a for a in report["apps"] if a["key"] == "spending")
    assert spending["optional_bridge_from"] == "portfolio"
    giving = next(a for a in report["apps"] if a["key"] == "giving")
    assert giving["optional_bridge_from"] == "portfolio"
    tax = next(a for a in report["apps"] if a["key"] == "tax")
    assert tax["optional_bridges_from"] == ["portfolio", "giving", "spending"]


def test_bundled_agent_skills_and_entrypoints_present() -> None:
    assert (ROOT / "AGENTS.md").is_file()
    assert (ROOT / "CLAUDE.md").is_file()
    assert (ROOT / ".agents" / "rules" / "toolbox-rules.md").is_file()
    for skill in ("toolbox-ux", "toolbox-hosting", "toolbox-install", "toolbox-customize"):
        skill_file = ROOT / ".agents" / "skills" / skill / "SKILL.md"
        assert skill_file.is_file(), f"Missing bundled skill: {skill}"
        text = skill_file.read_text(encoding="utf-8")
        assert f"name: {skill}" in text
        # Public-repo hygiene check inside bundled skills
        for forbidden in ("cwright.esq", "cwright-devbox", "study-wake-gate", "lagniappe"):
            assert forbidden not in text.lower()
