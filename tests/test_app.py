from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_health_app


class FakeRunner:
    def __init__(self, *, parse_response: dict[str, Any] | None = None, advisor_text: str = "") -> None:
        self.parse_response = parse_response
        self.advisor_text = advisor_text
        self.parse_calls: list[dict[str, Any]] = []
        self.turn_calls: list[dict[str, Any]] = []

    def auth_mode_for_role(self, user_role: str) -> str:
        return "subscription" if user_role == "admin" else "api_key"

    async def cancel(self, scope_key: str) -> bool:
        return True

    async def run_omni_parse(self, **kwargs: Any) -> dict[str, Any]:
        self.parse_calls.append(kwargs)
        if self.parse_response is None:
            return {"ok": False, "error": "fake disabled", "usage": {}}
        return {
            "ok": True,
            "parsed": self.parse_response,
            "usage": {"input_tokens": 120, "output_tokens": 80, "cached_tokens": 0},
            "model": "gemini-helium-low",
            "auth_mode": "subscription",
        }

    async def run_turn(self, **kwargs: Any):
        self.turn_calls.append(kwargs)
        yield {"type": "step", "step": {"index": 1, "tool": "run_command", "detail": "python stats", "duration": 0.4, "state": "DONE"}}
        yield {"type": "delta", "content": self.advisor_text}
        yield {
            "type": "done",
            "content": self.advisor_text,
            "conversation_id": "conv_fake_1",
            "usage": {"input_tokens": 500, "output_tokens": 200, "cached_tokens": 0},
            "steps": [{"index": 1, "tool": "run_command", "detail": "python stats", "duration": 0.4, "state": "DONE"}],
            "model": "gemini-4-neon-medium",
            "auth_mode": "subscription",
            "duration_seconds": 1.2,
        }


def make_settings(tmp_path: Path, allowlist_path: Path | None = None) -> Settings:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return Settings(
        root_dir=tmp_path,
        data_dir=data_dir,
        health_origin="http://127.0.0.1:8120",
        wake_origin="https://wake.example.com",
        google_oauth_client_id="fake-client",
        app_secret_key="test-secret-key-very-long-123456",
        admin_emails=frozenset({"admin@example.com"}),
        member_emails=frozenset({"member@example.com"}),
        gemini_api_key="fake-key",
        member_default_model="gemini-helium-high",
        member_default_effort="high",
        admin_default_model="gemini-4-neon-high",
        admin_default_effort="high",
        member_monthly_token_limit=0,
        admin_gemini_dir=tmp_path / "admin-gemini",
        agent_image="study-agent:latest",
        sandbox_network="study_sandbox_net",
        activity_touch_path=tmp_path / "last-active",
        dev_bypass_email="admin@example.com",
        allowlist_file=allowlist_path,
    )


def _login(client: TestClient, email: str = "admin@example.com") -> None:
    r = client.post("/api/auth/dev-login", json={"email": email})
    assert r.status_code == 200, r.text


def test_healthz_and_pwa_shell(tmp_path: Path) -> None:
    app = create_health_app(make_settings(tmp_path), runner=FakeRunner())
    client = TestClient(app)
    assert client.get("/healthz").json() == {"ok": True}
    assert client.get("/manifest.json").status_code == 200
    sw = client.get("/sw.js")
    assert sw.status_code == 200
    assert sw.headers.get("service-worker-allowed") == "/"
    assert client.get("/").status_code == 200


def test_per_user_isolation_and_live_allowlist(tmp_path: Path) -> None:
    allow_file = tmp_path / "allowlist.json"
    allow_file.write_text(
        json.dumps({"admins": ["admin@example.com"], "members": ["member@example.com"]}),
        encoding="utf-8",
    )
    app = create_health_app(make_settings(tmp_path, allowlist_path=allow_file), runner=FakeRunner())
    c_admin = TestClient(app)
    c_member = TestClient(app)

    _login(c_admin, "admin@example.com")
    _login(c_member, "member@example.com")

    created = c_admin.post("/api/entries", json={"entry_type": "meal", "title": "Admin French Dip"}).json()
    assert created["title"] == "Admin French Dip"

    # Member must not see or delete Admin's entry
    assert c_member.get("/api/entries").json()["entries"] == []
    assert c_member.delete(f"/api/entries/{created['id']}").status_code == 404

    # Remove member from live allowlist -> immediate 403
    allow_file.write_text(json.dumps({"admins": ["admin@example.com"], "members": []}), encoding="utf-8")
    assert c_member.get("/api/entries").status_code == 403


def test_omni_log_local_and_multimodal_screenshot_purge(tmp_path: Path) -> None:
    ai_out = {
        "entries": [
            {
                "entry_type": "activity",
                "title": "Peloton 30-min Ride",
                "tags": ["cycling", "cardio"],
                "metrics": {"duration_min": 30, "active_kcal": 310, "avg_hr": 146},
                "confidence": "high",
            }
        ],
        "vitals": [],
        "med_events": [],
        "labs": [],
        "summary": "Extracted 30-min Peloton ride from screenshot.",
    }
    runner = FakeRunner(parse_response=ai_out)
    settings = make_settings(tmp_path)
    app = create_health_app(settings, runner=runner)
    client = TestClient(app)
    _login(client)

    # 1. Local regex fast-path for pure vitals (no AI needed)
    r_local = client.post("/api/omni-log", data={"text": "BP 126/80 pulse 64, 184.4 lbs, slept 7.4h"})
    assert r_local.status_code == 200
    body = r_local.json()
    assert body["used_ai"] is False
    assert len(body["created"]["vitals"]) == 3

    # 2. Pasted workout screenshot -> uses multimodal worker & auto-purges raw screenshot
    fake_png = b"\x89PNG\r\n\x1a\nfakeimagebytes"
    r_img = client.post(
        "/api/omni-log",
        data={"text": "", "keep_lab_file": "false"},
        files={"file": ("workout.png", fake_png, "image/png")},
    )
    assert r_img.status_code == 200
    img_body = r_img.json()
    assert img_body["used_ai"] is True
    assert img_body["screenshot_purged"] is True
    assert img_body["created"]["entries"][0]["title"] == "Peloton 30-min Ride"

    # 3. Offline queue batch-sync with base64 screenshot
    b64 = base64.b64encode(fake_png).decode("ascii")
    r_sync = client.post(
        "/api/omni-log/batch-sync",
        json={
            "items": [
                {
                    "client_id": "q_1",
                    "text": "morning peloton",
                    "image_data_url": f"data:image/png;base64,{b64}",
                    "image_name": "peloton.png",
                }
            ]
        },
    )
    assert r_sync.status_code == 200
    assert r_sync.json()["results"][0]["ok"] is True


def test_sample_data_correlations_regression_watch_and_doctor_summary(tmp_path: Path) -> None:
    app = create_health_app(make_settings(tmp_path), runner=FakeRunner())
    client = TestClient(app)
    _login(client)

    seed = client.post("/api/sample/seed")
    assert seed.status_code == 200

    dash = client.get("/api/dashboard?days=30").json()
    assert dash["kpis"]["playbook_count"] == 1
    assert dash["kpis"]["testing_count"] == 1
    assert len(dash["correlations"]) >= 2
    # Sample data intentionally includes a slipping Playbook habit ("No caffeine after 1:00 PM")
    assert len(dash["regression_alerts"]) >= 1
    assert dash["regression_alerts"][0]["title"] == "No caffeine after 1:00 PM"

    # Graduate the active testing experiment ("30-min brisk walk after dinner") into Playbook
    testing_int = next(i for i in dash["interventions"] if i["status"] == "testing")
    grad = client.post(
        f"/api/interventions/{testing_int['id']}/graduate",
        json={"proven_effect_summary": "-4.8 mmHg next-morning systolic BP"},
    )
    assert grad.status_code == 200
    assert grad.json()["intervention"]["status"] == "playbook"

    # 1-tap check-in on graduated habit
    chk = client.post(
        f"/api/interventions/{testing_int['id']}/checkin",
        json={"status": "done"},
    )
    assert chk.status_code == 200

    # Urgent BP banner test
    client.post(
        "/api/vitals",
        json={"vital_type": "bp", "systolic": 184, "diastolic": 122, "pulse": 88},
    )
    dash2 = client.get("/api/dashboard?days=30").json()
    assert dash2["urgent_bp"] is not None
    assert dash2["urgent_bp"]["systolic"] == 184

    # 90-Day Doctor Summary
    doc = client.get("/api/doctor-summary?days=90").json()
    assert doc["blood_pressure"]["overall"]["count"] > 20
    assert doc["blood_pressure"]["urgent_ge_180_120_count"] == 1
    assert "Amlodipine" in doc["markdown"]
    assert "Questions for My Clinician" in doc["markdown"]


def test_advisor_streaming_and_one_click_proposal_apply(tmp_path: Path) -> None:
    advisor_reply = (
        "Based on your logs, cutting late dinners looks promising.\n\n"
        "```health-proposal\n"
        '{"action":"start_experiment","title":"Try finishing dinner before 7:30 PM",'
        '"summary":"14-day sleep experiment",'
        '"payload":{"title":"Dinner before 7:30 PM","rule_text":"Finish dinner by 7:30 PM",'
        '"target_metric":"sleep_hours","target_direction":"higher",'
        '"auto_detect_rule":"dinner_before_1930","duration_days":14}}\n'
        "```\n"
        "```health-proposal\n"
        '{"action":"add_doctor_question","title":"Ask about ApoB lab",'
        '"summary":"Follow up on LDL 128 mg/dL",'
        '"payload":{"question":"Should we check ApoB alongside my next lipid panel?"}}\n'
        "```"
    )
    runner = FakeRunner(advisor_text=advisor_reply)
    app = create_health_app(make_settings(tmp_path), runner=runner)
    client = TestClient(app)
    _login(client)

    th = client.post("/api/advisor/threads", json={"title": "Sleep chat"}).json()
    resp = client.post(f"/api/advisor/threads/{th['id']}/chat", json={"message": "How can I sleep better?"})
    assert resp.status_code == 200
    assert "data:" in resp.text

    detail = client.get(f"/api/advisor/threads/{th['id']}").json()
    assert len(detail["proposals"]) == 2
    assert "health-proposal" not in detail["messages"][-1]["content"]

    # Apply both 1-click proposals
    for p in detail["proposals"]:
        ap = client.post(f"/api/advisor/proposals/{p['id']}/apply")
        assert ap.status_code == 200
        assert ap.json()["proposal"]["status"] == "applied"

    # Verify both took effect
    ints = client.get("/api/interventions").json()["interventions"]
    assert any(i["title"] == "Dinner before 7:30 PM" for i in ints)
    prof = client.get("/api/profile").json()
    assert any("ApoB" in q for q in prof["doctor_questions"])


def test_weekly_med_weekday_checkin_upsert_and_no_autofill(tmp_path: Path) -> None:
    app = create_health_app(make_settings(tmp_path), runner=FakeRunner())
    client = TestClient(app)
    _login(client)

    # Weekly supplement on Friday (e.g. Vitamin D2)
    med = client.post(
        "/api/meds",
        json={
            "name": "Vitamin D2",
            "kind": "supplement",
            "dose": "50,000 IU",
            "schedule_slot": "weekly",
            "schedule_day": "friday",
        },
    ).json()
    assert med["schedule_slot"] == "weekly"
    assert med["schedule_day"] == "friday"

    dash = client.get("/api/dashboard?days=30").json()
    weekly_stacks = [s for s in dash["med_stacks"] if s["slot"] == "weekly"]
    assert len(weekly_stacks) == 1
    assert weekly_stacks[0]["schedule_day"] == "friday"
    assert weekly_stacks[0]["taken_count"] == 0

    log_res = client.post(
        "/api/meds/log-stack",
        json={"schedule_slot": "weekly", "schedule_day": "friday"},
    )
    assert log_res.status_code == 200
    assert len(log_res.json()["events"]) == 1

    doc = client.get("/api/doctor-summary?days=90").json()
    assert "Vitamin D2" in doc["markdown"]
    assert "weekly (Friday)" in doc["markdown"]

    # Daily check-in pills upsert cleanly into a single row per day
    client.post("/api/vitals", json={"vital_type": "checkin", "local_date": "2026-12-24", "energy": 4})
    client.post("/api/vitals", json={"vital_type": "checkin", "local_date": "2026-12-24", "stress": 2})
    checkins = client.get("/api/vitals?vital_type=checkin").json()["vitals"]
    assert len(checkins) == 1
    assert checkins[0]["energy"] == 4
    assert checkins[0]["stress"] == 2

    # Ensure index.html inputs/textareas disable autocomplete & 1Password
    html = client.get("/").text
    assert 'data-1p-ignore="true"' in html
    assert 'autocomplete="off"' in html
    assert 'id="vital-dialog"' not in html


def test_lab_prompt_sanitization_aliases_upsert_and_doctor_summary(tmp_path: Path) -> None:
    from app.parsers import sanitize_parsed_payload, scrub_lab_text
    from app.prompts import build_omni_parse_prompt

    raw_pdf_text = (
        "Name: Sample Patient | DOB: 04/12/1982\n"
        "BASIC METABOLIC PANEL\n"
        "Collected on May 10, 2025 8:15 AM\n"
        "Phone: 555-014-8920\n"
        "Sodium\nNormal range: 136 - 145 mmol/L\n136136 145145\n140\n"
    )
    scrubbed = scrub_lab_text(raw_pdf_text)
    assert "04/12/1982" not in scrubbed
    assert "555-014-8920" not in scrubbed
    assert "Collected on May 10, 2025" in scrubbed

    prompt = build_omni_parse_prompt(
        text="",
        default_date="2025-11-20",
        default_occurred_at="2025-11-20T18:30",
        timezone="America/Chicago",
        units="us",
        active_meds=[],
        has_image=False,
        has_lab_text=True,
        lab_text=scrubbed,
    )
    for key in ("test_date", "panel_name", "biomarker", "value_num", "value_text", "ref_low", "ref_high", "flag"):
        assert key in prompt
    assert "Collected on May 10, 2025" in prompt
    assert "NEVER use the browser/portal print date" in prompt

    # Verify drifted AI key names & formats still sanitize cleanly without dropping values or dates!
    drifted = {
        "entries": [],
        "vitals": [],
        "med_events": [],
        "labs": [
            {
                "name": "Sodium",
                "panel": "Basic Metabolic Panel",
                "date": "May 10, 2025 8:15 AM",
                "value": 140,
                "unit": "mmol/L",
                "reference_range": "136 - 145 mmol/L",
                "flag": "normal",
            },
            {
                "test_name": "Glucose",
                "panel_name": "Basic Metabolic Panel",
                "collection_date": "05/10/2025",
                "value": "104 mg/dL",
                "unit": "mg/dL",
                "reference_range": "70 - 99",
                "flag": "H",
                "notes": "Patient not fasting",
            },
            {
                "biomarker": "Direct Bilirubin",
                "panel_name": "Hepatic Panel",
                "test_date": "Aug 12, 2025",
                "value_text": "<0.2",
                "unit": "mg/dL",
                "reference_range": "0.0 - 0.3",
                "flag": "normal",
            },
            {
                "biomarker": "Total Bilirubin",
                "panel_name": "Hepatic Panel",
                "test_date": "2025-08-12",
                "value_text": "0.6",
                "unit": "mg/dL",
                "reference_range": "<1.1 mg/dL",
                "flag": "normal",
            },
            {
                "biomarker": "eGFR",
                "panel_name": "Basic Metabolic Panel",
                "test_date": "2025-05-10",
                "value_text": "92",
                "unit": "mL/min/1.73 m2",
                "reference_range": ">60",
                "flag": "normal",
            },
            {
                "name": "Rapid Antigen Test",
                "panel": "Diagnostic Assay",
                "date": "Aug 12, 2025",
                "result": "Neg",
                "unit": "",
                "flag": "negative",
            },
        ],
        "summary": "Extracted 6 lab results",
    }
    clean = sanitize_parsed_payload(
        drifted,
        default_date="2025-11-20",
        default_occurred_at="2025-11-20T18:30",
        default_source="ai_screenshot",
    )
    labs = {lb["biomarker"]: lb for lb in clean["labs"]}
    assert len(labs) == 6
    assert labs["Sodium"]["test_date"] == "2025-05-10"
    assert labs["Sodium"]["value_num"] == 140.0
    assert labs["Sodium"]["value_text"] == "140"
    assert labs["Sodium"]["ref_low"] == 136.0 and labs["Sodium"]["ref_high"] == 145.0

    assert labs["Glucose"]["test_date"] == "2025-05-10"
    assert labs["Glucose"]["value_num"] == 104.0
    assert labs["Glucose"]["value_text"] == "104"
    assert labs["Glucose"]["flag"] == "high"

    assert labs["Direct Bilirubin"]["test_date"] == "2025-08-12"
    assert labs["Direct Bilirubin"]["value_num"] is None
    assert labs["Direct Bilirubin"]["value_text"] == "<0.2"

    assert labs["Total Bilirubin"]["value_num"] == 0.6
    assert labs["Total Bilirubin"]["ref_low"] is None and labs["Total Bilirubin"]["ref_high"] == 1.1

    assert labs["eGFR"]["value_num"] == 92.0
    assert labs["eGFR"]["ref_low"] == 60.0 and labs["eGFR"]["ref_high"] is None

    assert labs["Rapid Antigen Test"]["test_date"] == "2025-08-12"
    assert labs["Rapid Antigen Test"]["value_num"] is None
    assert labs["Rapid Antigen Test"]["value_text"] == "Neg"
    assert labs["Rapid Antigen Test"]["flag"] == "normal"

    # End-to-end DB upsert, PATCH /api/labs, and Doctor Summary formatting
    runner = FakeRunner(parse_response=drifted)
    app = create_health_app(make_settings(tmp_path), runner=runner)
    client = TestClient(app)
    _login(client)

    fake_png = b"\x89PNG\r\n\x1a\nfake"
    r1 = client.post(
        "/api/omni-log",
        data={"text": "", "keep_lab_file": "true"},
        files={"file": ("labs.png", fake_png, "image/png")},
    )
    assert r1.status_code == 200
    assert len(r1.json()["created"]["labs"]) == 6

    # Re-uploading the exact same panel updates in place rather than duplicating rows
    r2 = client.post(
        "/api/omni-log",
        data={"text": "", "keep_lab_file": "true"},
        files={"file": ("labs.png", fake_png, "image/png")},
    )
    assert r2.status_code == 200
    all_labs = client.get("/api/labs").json()["labs"]
    assert len(all_labs) == 6

    # PATCH lab works
    glucose_id = next(lb["id"] for lb in all_labs if lb["biomarker"] == "Glucose")
    p_res = client.patch(f"/api/labs/{glucose_id}", json={"notes": "Non-fasting sample"})
    assert p_res.status_code == 200
    assert p_res.json()["notes"] == "Non-fasting sample"

    # Doctor Summary formats one-sided ranges cleanly
    doc = client.get("/api/doctor-summary?days=90").json()
    assert "(ref <1.1)" in doc["markdown"]
    assert "(ref >60)" in doc["markdown"]
    assert "Non-fasting sample" in doc["markdown"]
    assert "Rapid Antigen Test**: Neg" in doc["markdown"]
