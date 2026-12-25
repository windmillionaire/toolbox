from __future__ import annotations

import dataclasses
import json
import os
import re
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.auth import SESSION_COOKIE, TokenSigner
from app.config import Settings, derive_suite_app_url, get_suite_apps_for_user
from app.db import Database
from app.main import create_travel_app

CSRF_HEADERS = {"X-Requested-With": "TravelPlanner"}


class FakeRunner:
    """Deterministic in-memory runner for testing multi-speaker turns, artifacts, and dual billing."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self._running: dict[str, dict[str, Any]] = {}
        self.next_artifact_writes: dict[str, dict[str, Any]] = {}
        self.next_plan_update: dict[str, Any] | None = None
        self.next_usage: dict[str, int] = {
            "input_tokens": 500,
            "output_tokens": 200,
            "thinking_tokens": 50,
            "cache_read_tokens": 0,
        }

    def is_running(self, trip_id: str) -> bool:
        return trip_id in self._running

    def active_turn_info(self, trip_id: str) -> dict[str, Any] | None:
        return self._running.get(trip_id)

    async def cancel(self, trip_id: str) -> bool:
        return self._running.pop(trip_id, None) is not None

    def auth_mode_for_role(self, user_role: str) -> str:
        return "subscription" if user_role == "admin" else "api_key"

    async def run_turn(
        self,
        *,
        turn_id: str,
        user_id: str,
        user_email: str,
        user_name: str,
        user_role: str,
        trip_id: str,
        trip_dir: Path,
        prompt: str,
        conversation_id: str = "",
        model: str = "",
        effort: str = "high",
    ) -> AsyncIterator[dict[str, Any]]:
        self.calls.append({
            "turn_id": turn_id,
            "user_id": user_id,
            "user_email": user_email,
            "user_role": user_role,
            "trip_id": trip_id,
            "prompt": prompt,
            "conversation_id": conversation_id,
            "model": model,
            "effort": effort,
            "has_trip_state": (trip_dir / "trip_state.json").is_file(),
            "has_transcript": (trip_dir / "chat_transcript.md").is_file(),
        })
        conv_out = conversation_id or f"conv-{user_id}"
        yield {"type": "init", "conversation_id": conv_out, "model": model or "gemini-4-neon-high"}
        yield {"type": "step", "step": {"index": 0, "state": "DONE", "tool": "search_web", "detail": "japan autumn", "duration": 0.4, "has_error": False}}

        # Simulate agent writing structured JSON artifacts into /workspace/artifacts/<slug>/data.json
        for slug, payload in list(self.next_artifact_writes.items()):
            art_dir = trip_dir / "artifacts" / slug
            art_dir.mkdir(parents=True, exist_ok=True)
            data_file = art_dir / "data.json"
            data_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            # Bump mtime to guarantee change detection even within same millisecond
            st = data_file.stat()
            os.utime(data_file, ns=(st.st_atime_ns + 1_000_000, st.st_mtime_ns + 1_000_000))
        self.next_artifact_writes.clear()
        if self.next_plan_update is not None:
            (trip_dir / "plan_updates.json").write_text(
                json.dumps(self.next_plan_update, indent=2),
                encoding="utf-8",
            )
            self.next_plan_update = None

        reply = f"Researched for {user_name} ({self.auth_mode_for_role(user_role)})."
        yield {"type": "delta", "text": reply}
        yield {
            "type": "result",
            "conversation_id": conv_out,
            "status": "SUCCESS",
            "response": reply,
            "error": "",
            "usage": dict(self.next_usage),
            "usage_is_cumulative": False,
            "duration_seconds": 0.5,
        }


def _make_settings(tmp_path: Path, allowlist_path: Path | None = None, member_limit: int = 0) -> Settings:
    data_dir = tmp_path / "data"
    (data_dir / "users").mkdir(parents=True, exist_ok=True)
    (data_dir / "trips").mkdir(parents=True, exist_ok=True)
    return Settings(
        root_dir=tmp_path,
        data_dir=data_dir,
        travel_origin="http://127.0.0.1:8090",
        wake_origin="https://wake.example.com",
        google_oauth_client_id="fake-client-id",
        app_secret_key="test-secret-key-at-least-32-chars-long",
        admin_emails=frozenset({"admin@example.com"}),
        member_emails=frozenset({"alice@example.com", "bob@example.com"}),
        gemini_api_key="fake-gemini-key",
        member_default_model="gemini-4-neon-high",
        member_default_effort="high",
        admin_default_model="gemini-4-neon-high",
        admin_default_effort="high",
        member_monthly_token_limit=member_limit,
        admin_gemini_dir=tmp_path / "admin-gemini",
        agent_image="study-agent:latest",
        sandbox_network="study_sandbox_net",
        activity_touch_path=tmp_path / "last-active",
        dev_bypass_email="",
        allowlist_file=allowlist_path,
    )


def _sign_in_client(app: Any, settings: Settings, email: str, name: str, role: str) -> TestClient:
    db = Database(settings.db_path)
    user = db.upsert_user(email=email, name=name, role=role)
    signer = TokenSigner(settings.app_secret_key)
    token = signer.sign_session(user["id"], user["email"], user["role"])
    client = TestClient(app)
    client.cookies.set(SESSION_COOKIE, token)
    return client


def test_healthz_and_pwa_routes_and_runtime_guards(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    app = create_travel_app(cfg, runner=FakeRunner())
    client = TestClient(app)

    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.json() == {"ok": True}
    assert r.headers.get("access-control-allow-origin") == "https://wake.example.com"

    sw = client.get("/sw.js")
    assert sw.status_code == 200
    assert sw.headers.get("service-worker-allowed") == "/"

    plan_html = client.get("/plan")
    assert plan_html.status_code == 200
    assert "Pocket Itinerary" in plan_html.text

    # Runtime validation refuses HTTPS with weak secret
    bad_https = dataclasses.replace(cfg, travel_origin="https://travel.example.com", app_secret_key="replace-me")
    with pytest.raises(RuntimeError):
        bad_https.validate_runtime()

    bad_bypass = dataclasses.replace(cfg, travel_origin="https://travel.example.com", dev_bypass_email="admin@example.com")
    with pytest.raises(RuntimeError):
        bad_bypass.validate_runtime()


def test_live_allowlist_reload_and_revocation(tmp_path: Path) -> None:
    allow_file = tmp_path / "travel.json"
    allow_file.write_text(json.dumps({"admins": ["admin@example.com"], "members": ["alice@example.com"]}), encoding="utf-8")
    cfg = _make_settings(tmp_path, allowlist_path=allow_file)
    app = create_travel_app(cfg, runner=FakeRunner())

    alice = _sign_in_client(app, cfg, "alice@example.com", "Alice", "member")
    assert alice.get("/api/me").status_code == 200
    assert alice.get("/api/me").json()["user"]["role"] == "member"

    # Remove Alice from synced allowlist file -> immediately rejected
    allow_file.write_text(json.dumps({"admins": ["admin@example.com"], "members": ["bob@example.com"]}), encoding="utf-8")
    st = allow_file.stat()
    os.utime(allow_file, ns=(st.st_atime_ns + 5_000_000, st.st_mtime_ns + 5_000_000))

    assert alice.get("/api/me").status_code == 401


def test_per_trip_participant_access_and_csrf(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    app = create_travel_app(cfg, runner=FakeRunner())
    admin = _sign_in_client(app, cfg, "admin@example.com", "Chris", "admin")

    # CSRF blocks missing header
    assert admin.post("/api/trips", json={"title": "Blocked"}).status_code == 403

    # Admin sees all allowlisted emails including ones who haven't signed in yet
    allow = admin.get("/api/allowlist").json()["entries"]
    emails = {e["email"] for e in allow}
    assert emails == {"admin@example.com", "alice@example.com", "bob@example.com"}

    # Admin creates Trip A for Alice (before Alice ever signs in!) and Trip B for nobody else
    trip_a = admin.post(
        "/api/trips",
        headers=CSRF_HEADERS,
        json={"title": "Japan 2026", "home_origin": "NYC", "member_emails": ["alice@example.com"]},
    ).json()["trip"]
    trip_b = admin.post(
        "/api/trips",
        headers=CSRF_HEADERS,
        json={"title": "Secret Solo Trip", "member_emails": []},
    ).json()["trip"]

    alice = _sign_in_client(app, cfg, "alice@example.com", "Alice", "member")
    bob = _sign_in_client(app, cfg, "bob@example.com", "Bob", "member")

    # Alice sees ONLY Trip A; Bob sees neither
    assert [t["id"] for t in alice.get("/api/trips").json()["trips"]] == [trip_a["id"]]
    assert bob.get("/api/trips").json()["trips"] == []

    # Alice can access Trip A detail & plan, but gets 404 on Trip B
    assert alice.get(f"/api/trips/{trip_a['id']}").status_code == 200
    assert alice.get(f"/api/trips/{trip_a['id']}/plan").status_code == 200
    assert alice.get(f"/api/trips/{trip_b['id']}").status_code == 404
    assert alice.get(f"/api/trips/{trip_b['id']}/plan").status_code == 404

    # Non-admin cannot create trips, delete trips, or lock decisions
    assert alice.post("/api/trips", headers=CSRF_HEADERS, json={"title": "Nope"}).status_code == 403
    assert alice.post(
        f"/api/trips/{trip_a['id']}/decisions",
        headers=CSRF_HEADERS,
        json={"stage": "destinations", "title": "Japan"},
    ).status_code == 403


def test_shared_chat_dual_billing_artifacts_approvals_decisions_and_schedule(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path, member_limit=1000)
    runner = FakeRunner()
    app = create_travel_app(cfg, runner=runner)

    admin = _sign_in_client(app, cfg, "admin@example.com", "Chris", "admin")
    alice = _sign_in_client(app, cfg, "alice@example.com", "Alice", "member")

    trip = admin.post(
        "/api/trips",
        headers=CSRF_HEADERS,
        json={"title": "Japan Autumn", "home_origin": "JFK", "member_emails": ["alice@example.com"]},
    ).json()["trip"]
    tid = trip["id"]

    # 1. Admin generates a route_options board (billed to subscription)
    runner.next_artifact_writes["route-options"] = {
        "template_type": "route_options",
        "stage": "destinations",
        "title": "Japan Route Ideas",
        "summary": "Two pacing options",
        "options": [
            {
                "id": "route-classic",
                "title": "Tokyo + Kyoto Classic",
                "total_days": 7,
                "pacing": "Balanced",
                "summary": "4 nights Tokyo, 3 nights Kyoto",
                "pros": ["Direct Shinkansen"],
                "cons": ["Skips Osaka"],
                "legs": [
                    {"name": "Tokyo", "country": "Japan", "nights": 4, "lat": 35.6762, "lng": 139.6503},
                    {"name": "Kyoto", "country": "Japan", "nights": 3, "lat": 35.0116, "lng": 135.7681},
                ],
            },
            {
                "id": "route-fast",
                "title": "Tokyo + Hakone + Kyoto",
                "total_days": 7,
                "pacing": "Fast",
                "summary": "Includes hot springs",
                "legs": [
                    {"name": "Tokyo", "country": "Japan", "nights": 3},
                    {"name": "Hakone", "country": "Japan", "nights": 1},
                    {"name": "Kyoto", "country": "Japan", "nights": 3},
                ],
            },
        ],
    }
    resp1 = admin.post(
        f"/api/trips/{tid}/artifacts/generate",
        headers=CSRF_HEADERS,
        json={"template_type": "route_options", "stage": "destinations", "focus": "7 days in November"},
    )
    assert resp1.status_code == 200
    assert "event: done" in resp1.text
    assert runner.calls[-1]["user_role"] == "admin"
    assert runner.calls[-1]["has_trip_state"] is True

    detail = alice.get(f"/api/trips/{tid}").json()
    assert len(detail["artifacts"]) == 1
    art = detail["artifacts"][0]
    assert art["slug"] == "route-options"
    assert art["version"] == 1

    # 2. Alice votes Yes on route-classic, switches vote on route-fast (Maybe -> No -> toggle off), and comments
    ap = alice.post(
        f"/api/trips/{tid}/artifacts/{art['id']}/approvals/toggle",
        headers=CSRF_HEADERS,
        json={"option_id": "route-classic", "vote": "yes"},
    ).json()
    assert ap["approved"] is True
    assert ap["vote"] == "yes"
    assert len(ap["approvals"]) == 1

    ap_maybe = alice.post(
        f"/api/trips/{tid}/artifacts/{art['id']}/approvals/toggle",
        headers=CSRF_HEADERS,
        json={"option_id": "route-fast", "vote": "maybe"},
    ).json()
    assert ap_maybe["vote"] == "maybe"
    ap_no = alice.post(
        f"/api/trips/{tid}/artifacts/{art['id']}/approvals/toggle",
        headers=CSRF_HEADERS,
        json={"option_id": "route-fast", "vote": "no"},
    ).json()
    assert ap_no["vote"] == "no"
    ap_clear = alice.post(
        f"/api/trips/{tid}/artifacts/{art['id']}/approvals/toggle",
        headers=CSRF_HEADERS,
        json={"option_id": "route-fast", "vote": "no"},
    ).json()
    assert ap_clear["vote"] == ""
    assert ap_clear["approved"] is False

    cm = alice.post(
        f"/api/trips/{tid}/artifacts/{art['id']}/comments",
        headers=CSRF_HEADERS,
        json={"option_id": "route-classic", "body": "Love the 4+3 split!"},
    ).json()["comment"]
    assert cm["user_name"] == "Alice"

    # 3. Alice chats to refine the board IN PLACE (billed to API tokens; receives Admin's turn in catch-up!)
    runner.next_artifact_writes["route-options"] = {
        "template_type": "route_options",
        "stage": "destinations",
        "title": "Japan Route Ideas (Refined)",
        "summary": "Updated with food notes",
        "options": [
            {
                "id": "route-classic",
                "title": "Tokyo + Kyoto Classic (Foodie)",
                "total_days": 7,
                "pacing": "Balanced",
                "summary": "4 nights Tokyo, 3 nights Kyoto with ramen spots",
                "legs": [
                    {"name": "Tokyo", "country": "Japan", "nights": 4, "lat": 35.6762, "lng": 139.6503},
                    {"name": "Kyoto", "country": "Japan", "nights": 3, "lat": 35.0116, "lng": 135.7681},
                ],
            },
        ],
    }
    resp2 = alice.post(
        f"/api/trips/{tid}/artifacts/generate",
        headers=CSRF_HEADERS,
        json={"artifact_id": art["id"], "focus": "Focus on food and drop Hakone"},
    )
    assert resp2.status_code == 200
    assert "Shared trip messages since your last turn" in runner.calls[-1]["prompt"]
    assert runner.calls[-1]["user_role"] == "member"

    # Verify version incremented AND Alice's approval + comment survived intact on route-classic!
    updated_art = alice.get(f"/api/trips/{tid}").json()["artifacts"][0]
    assert updated_art["version"] == 2
    assert len(updated_art["approvals"]) == 1
    assert len(updated_art["comments"]) == 1
    assert updated_art["comments"][0]["body"] == "Love the 4+3 split!"

    # 4. Member monthly token quota (limit=1000; Alice used 700, 1 more turn pushes her to 1400 -> next turn blocked 429)
    assert alice.post(
        f"/api/trips/{tid}/turns",
        headers=CSRF_HEADERS,
        json={"prompt": "Second question from Alice"},
    ).status_code == 200
    assert alice.post(
        f"/api/trips/{tid}/turns",
        headers=CSRF_HEADERS,
        json={"prompt": "Over quota question"},
    ).status_code == 429

    # Admin usage summary bills API key turns for Alice and $0 API cost for Admin subscription turns
    usage_rows = {u["email"]: u for u in admin.get("/api/admin/usage").json()["users"]}
    assert usage_rows["admin@example.com"]["estimated_cost_usd"] == 0.0
    assert usage_rows["alice@example.com"]["turns"] == 2
    assert usage_rows["alice@example.com"]["input_tokens"] == 1000

    # 5. Admin locks route-classic with apply_legs=True & start date 2026-11-10 -> auto-populates Tokyo & Kyoto legs
    lock_res = admin.post(
        f"/api/trips/{tid}/decisions",
        headers=CSRF_HEADERS,
        json={
            "stage": "destinations",
            "artifact_id": updated_art["id"],
            "option_id": "route-classic",
            "apply_legs": True,
            "trip_start_date": "2026-11-10",
        },
    ).json()
    legs = lock_res["legs"]
    assert len(legs) == 2
    assert legs[0]["name"] == "Tokyo"
    assert legs[0]["start_date"] == "2026-11-10"
    assert legs[0]["end_date"] == "2026-11-14"
    assert legs[1]["name"] == "Kyoto"
    assert legs[1]["start_date"] == "2026-11-14"
    assert legs[1]["end_date"] == "2026-11-17"

    # Admin locks a Tokyo hotel + outbound flight
    admin.post(
        f"/api/trips/{tid}/decisions",
        headers=CSRF_HEADERS,
        json={
            "stage": "accommodations",
            "leg_id": legs[0]["id"],
            "title": "Hotel Aoyama",
            "booking_status": "booked",
            "confirmation_code": "HTL999",
            "estimated_cost": 1200,
            "details": {"address": "Minami-Aoyama, Tokyo", "lat": 35.665, "lng": 139.712},
        },
    )
    admin.post(
        f"/api/trips/{tid}/decisions",
        headers=CSRF_HEADERS,
        json={
            "stage": "flights",
            "title": "ANA JFK -> HND",
            "booking_status": "booked",
            "confirmation_code": "FLT123",
            "estimated_cost": 1100,
            "details": {"direction_or_leg": "Outbound", "date": "2026-11-10"},
        },
    )

    # 6. Schedule items: Alice adds a booked dinner on Day 1 + an unscheduled idea in Ideas Pool
    booked_item = alice.post(
        f"/api/trips/{tid}/schedule/items",
        headers=CSRF_HEADERS,
        json={
            "title": "Sushi Counter Dinner",
            "leg_id": legs[0]["id"],
            "day_date": "2026-11-10",
            "time_slot": "dinner",
            "start_time": "19:30",
            "booking_status": "booked",
            "confirmation_code": "SUSHI8",
            "estimated_cost": 180,
        },
    ).json()["item"]
    assert booked_item["booking_status"] == "booked"

    alice.post(
        f"/api/trips/{tid}/schedule/items",
        headers=CSRF_HEADERS,
        json={"title": "TeamLab Borderless", "notes": "Flexible afternoon idea"},
    )

    # Create a day_plan_proposal and apply with replace_unbooked=True -> preserves booked Sushi Dinner!
    prop = alice.post(
        f"/api/trips/{tid}/artifacts",
        headers=CSRF_HEADERS,
        json={
            "template_type": "day_plan_proposal",
            "stage": "schedule",
            "title": "Day 1 Draft",
            "data": {
                "days": [{
                    "id": "day-1",
                    "day_date": "2026-11-10",
                    "day_index": 1,
                    "leg_name": "Tokyo",
                    "blocks": [{"id": "b1", "time_slot": "afternoon", "title": "Shinjuku Walk", "category": "sight"}],
                }],
            },
        },
    ).json()["artifact"]
    applied = alice.post(
        f"/api/trips/{tid}/schedule/apply-proposal",
        headers=CSRF_HEADERS,
        json={"artifact_id": prop["id"], "replace_unbooked": True},
    ).json()
    assert applied["added_count"] == 1

    # 7. Upload a confirmation PDF (automatically flagged offline_include=True)
    up_res = alice.post(
        f"/api/trips/{tid}/uploads",
        headers=CSRF_HEADERS,
        files={"files": ("hotel-conf.pdf", b"%PDF-1.4 sample", "application/pdf")},
    )
    assert up_res.status_code == 200
    uploaded = up_res.json()["uploads"][0]
    assert uploaded["offline_include"] is True

    # 8. Verify Offline /plan JSON dossier & .ics export
    plan = alice.get(f"/api/trips/{tid}/plan").json()
    assert plan["trip"]["title"] == "Japan Autumn"
    assert len(plan["days"]) == 8  # Nov 10..17 inclusive
    day1 = plan["days"][0]
    assert day1["day_date"] == "2026-11-10"
    assert day1["leg_name"] == "Tokyo"
    assert day1["stays"][0]["title"] == "Hotel Aoyama"
    assert day1["transit"][0]["title"] == "ANA JFK -> HND"
    titles_d1 = {it["title"] for it in day1["items"]}
    assert {"Sushi Counter Dinner", "Shinjuku Walk"} <= titles_d1
    assert len(plan["ideas_pool"]) == 1
    assert plan["cost_rollup"]["USD"]["total"] == 2480.0
    assert any(u["filename"] == uploaded["filename"] for u in plan["offline_uploads"])

    ics = alice.get(f"/api/trips/{tid}/export.ics")
    assert ics.status_code == 200
    assert "BEGIN:VCALENDAR" in ics.text
    assert "Sushi Counter Dinner" in ics.text
    assert "Stay: Hotel Aoyama" in ics.text


def test_all_seven_templates_manual_edits_and_schedule_interactions(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    app = create_travel_app(cfg, runner=FakeRunner())
    admin = _sign_in_client(app, cfg, "admin@example.com", "Chris", "admin")
    alice = _sign_in_client(app, cfg, "alice@example.com", "Alice", "member")

    trip = admin.post(
        "/api/trips",
        headers=CSRF_HEADERS,
        json={"title": "Portugal Explorer", "member_emails": ["alice@example.com"]},
    ).json()["trip"]
    tid = trip["id"]

    # Create boards across multiple templates manually
    dest_art = alice.post(
        f"/api/trips/{tid}/artifacts",
        headers=CSRF_HEADERS,
        json={
            "template_type": "destination_comparison",
            "title": "Iberia Ideas",
            "data": {"options": [{"id": "opt-lisbon", "name": "Lisbon", "country": "Portugal", "suggested_days": 5, "lat": 38.72, "lng": -9.14}]},
        },
    ).json()["artifact"]
    assert dest_art["data"]["options"][0]["id"] == "opt-lisbon"

    flight_art = alice.post(
        f"/api/trips/{tid}/artifacts",
        headers=CSRF_HEADERS,
        json={
            "template_type": "flight_transit_matrix",
            "title": "Transatlantic Flights",
            "data": {"options": [{"id": "flt-1", "route_label": "EWR -> LIS", "carrier": "TAP", "estimated_price": 720}]},
        },
    ).json()["artifact"]
    assert flight_art["stage"] == "flights"

    stay_art = alice.post(
        f"/api/trips/{tid}/artifacts",
        headers=CSRF_HEADERS,
        json={
            "template_type": "stay_comparison",
            "title": "Lisbon Boutique Stays",
            "data": {"options": [{"id": "stay-1", "name": "AlmaLusa", "neighborhood": "Baixa", "nightly_rate": 290}]},
        },
    ).json()["artifact"]
    assert stay_art["stage"] == "accommodations"

    act_art = alice.post(
        f"/api/trips/{tid}/artifacts",
        headers=CSRF_HEADERS,
        json={
            "template_type": "activity_food_shortlist",
            "title": "Lisbon Food",
            "data": {"options": [{"id": "food-1", "name": "Cervejaria Ramiro", "category": "food", "reservation_needed": True}]},
        },
    ).json()["artifact"]
    assert act_art["stage"] == "schedule"

    chk_art = alice.post(
        f"/api/trips/{tid}/artifacts",
        headers=CSRF_HEADERS,
        json={
            "template_type": "prep_checklist",
            "title": "Packing & Prep",
            "data": {"groups": [{"id": "g1", "name": "Documents", "items": [{"id": "c1", "text": "Passport check", "checked": False}]}]},
        },
    ).json()["artifact"]
    # Toggle checklist item via PATCH
    chk_data = chk_art["data"]
    chk_data["groups"][0]["items"][0]["checked"] = True
    patched = alice.patch(
        f"/api/trips/{tid}/artifacts/{chk_art['id']}",
        headers=CSRF_HEADERS,
        json={"data": chk_data},
    ).json()["artifact"]
    assert patched["data"]["groups"][0]["items"][0]["checked"] is True

    # Board-level approval & comment
    alice.post(
        f"/api/trips/{tid}/artifacts/{dest_art['id']}/approvals/toggle",
        headers=CSRF_HEADERS,
        json={"option_id": ""},
    )
    c_res = alice.post(
        f"/api/trips/{tid}/artifacts/{dest_art['id']}/comments",
        headers=CSRF_HEADERS,
        json={"option_id": "", "body": "October looks ideal!"},
    ).json()["comment"]
    assert alice.delete(
        f"/api/trips/{tid}/artifacts/{dest_art['id']}/comments/{c_res['id']}",
        headers=CSRF_HEADERS,
    ).status_code == 200

    # Schedule item comments, approvals, and move back to Ideas Pool
    item = alice.post(
        f"/api/trips/{tid}/schedule/items",
        headers=CSRF_HEADERS,
        json={"title": "Ramiro Seafood", "day_date": "2026-10-12", "time_slot": "dinner"},
    ).json()["item"]
    assert alice.post(
        f"/api/trips/{tid}/schedule/items/{item['id']}/approvals/toggle",
        headers=CSRF_HEADERS,
    ).json()["approved"] is True
    alice.post(
        f"/api/trips/{tid}/schedule/items/{item['id']}/comments",
        headers=CSRF_HEADERS,
        json={"body": "Get the garlic shrimp!"},
    )
    moved = alice.patch(
        f"/api/trips/{tid}/schedule/items/{item['id']}",
        headers=CSRF_HEADERS,
        json={"clear_day": True},
    ).json()
    assert len(moved["ideas_pool"]) == 1
    assert len(moved["ideas_pool"][0]["comments"]) == 1


def test_auto_workflow_models_and_live_wake_hub_usd_limits(tmp_path: Path) -> None:
    allow_file = tmp_path / "travel.json"
    allow_file.write_text(
        json.dumps({
            "admins": ["admin@example.com"],
            "members": ["alice@example.com", "bob@example.com"],
            "limits": {"member_monthly_usd_limit": 0.02, "app_monthly_usd_limit": 0.05},
            "model_defaults": {"member_chat": "gemini-helium-medium"},
        }),
        encoding="utf-8",
    )
    cfg = _make_settings(tmp_path, allowlist_path=allow_file)
    runner = FakeRunner()
    runner.next_usage = {"input_tokens": 5000, "output_tokens": 3000, "thinking_tokens": 0, "cache_read_tokens": 0}
    app = create_travel_app(cfg, runner=runner)

    admin = _sign_in_client(app, cfg, "admin@example.com", "Chris", "admin")
    alice = _sign_in_client(app, cfg, "alice@example.com", "Alice", "member")
    trip = admin.post(
        "/api/trips",
        headers=CSRF_HEADERS,
        json={"title": "Auto Routing Test", "member_emails": ["alice@example.com", "bob@example.com"]},
    ).json()["trip"]
    tid = trip["id"]

    # Admin Auto chat -> gemini-4-neon-medium; Admin Auto day_plan -> gemini-4-neon-xhigh
    assert admin.post(f"/api/trips/{tid}/turns", headers=CSRF_HEADERS, json={"prompt": "Quick question"}).status_code == 200
    assert runner.calls[-1]["model"] == "gemini-4-neon-medium"

    assert admin.post(
        f"/api/trips/{tid}/artifacts/generate",
        headers=CSRF_HEADERS,
        json={"template_type": "day_plan_proposal"},
    ).status_code == 200
    assert runner.calls[-1]["model"] == "gemini-4-neon-xhigh"

    # Explicit manual override still wins
    assert admin.post(
        f"/api/trips/{tid}/turns",
        headers=CSRF_HEADERS,
        json={"prompt": "Explicit model", "model": "gemini-helium-xhigh"},
    ).status_code == 200
    assert runner.calls[-1]["model"] == "gemini-helium-xhigh"

    # Member Auto chat picks live Wake Hub override (gemini-helium-medium)
    assert alice.post(f"/api/trips/{tid}/turns", headers=CSRF_HEADERS, json={"prompt": "Hi"}).status_code == 200
    assert runner.calls[-1]["model"] == "gemini-helium-medium"

    # Alice's turn cost 5k*1.5/1M + 3k*7.5/1M = $0.03 >= $0.02 member_monthly_usd_limit -> blocked 429!
    blocked = alice.post(f"/api/trips/{tid}/turns", headers=CSRF_HEADERS, json={"prompt": "Over budget"})
    assert blocked.status_code == 429
    assert "budget" in blocked.json()["detail"].lower()

    # Raising limit in synced allowlist file immediately unblocks Alice with zero restart!
    allow_file.write_text(
        json.dumps({
            "admins": ["admin@example.com"],
            "members": ["alice@example.com", "bob@example.com"],
            "limits": {"member_monthly_usd_limit": 5.0, "app_monthly_usd_limit": 20.0},
        }),
        encoding="utf-8",
    )
    st = allow_file.stat()
    os.utime(allow_file, ns=(st.st_atime_ns + 5_000_000, st.st_mtime_ns + 5_000_000))
    assert alice.post(f"/api/trips/{tid}/turns", headers=CSRF_HEADERS, json={"prompt": "Unblocked"}).status_code == 200
    # Default built-in member_chat is gemini-helium-high when override cleared
    assert runner.calls[-1]["model"] == "gemini-helium-high"


def test_plan_updates_admin_auto_apply_and_member_approval(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    runner = FakeRunner()
    app = create_travel_app(cfg, runner=runner)

    admin = _sign_in_client(app, cfg, "admin@example.com", "Alex", "admin")
    alice = _sign_in_client(app, cfg, "alice@example.com", "Alice", "member")

    trip = admin.post(
        "/api/trips",
        headers=CSRF_HEADERS,
        json={"title": "Lisbon Autumn 2027", "member_emails": ["alice@example.com"]},
    ).json()["trip"]
    tid = trip["id"]

    # Upload a flight confirmation image so attachment resolution is exercised
    import base64

    tiny_png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    )
    up = admin.post(
        f"/api/trips/{tid}/uploads",
        headers=CSRF_HEADERS,
        files=[("files", ("flight_receipt.png", tiny_png, "image/png"))],
    )
    assert up.status_code == 200
    uploaded_name = up.json()["uploads"][0]["filename"]

    # 1. Admin turn writes plan_updates.json -> auto-applies immediately with zero boards needed
    runner.next_plan_update = {
        "summary": "Lisbon Oct 10–14: TAP flights + Bairro Alto hotel",
        "current_stage": "schedule",
        "legs": [
            {
                "name": "Lisbon",
                "region": "Bairro Alto",
                "country": "Portugal",
                "start_date": "2027-10-10",
                "end_date": "2027-10-14",
                "lat": 38.7117,
                "lng": -9.1456,
                "notes": "Walkable center",
            }
        ],
        "decisions": [
            {"stage": "destinations", "title": "Lisbon (Oct 10–14, 2027)", "summary": "4 nights in Bairro Alto"},
            {
                "stage": "flights",
                "title": "TP 236 EWR → LIS",
                "summary": "Nonstop 19:25 → 07:35",
                "booking_status": "booked",
                "confirmation_code": "CONF123",
                "attachment_filename": f"uploads/{uploaded_name}",
            },
            {
                "stage": "flights",
                "title": "TP 235 LIS → EWR",
                "summary": "Nonstop 11:30 → 14:40",
                "booking_status": "booked",
                "confirmation_code": "CONF123",
            },
            {
                "stage": "accommodations",
                "title": "Bairro Alto Boutique Hotel",
                "summary": "Central Lisbon stay",
                "booking_status": "booked",
            },
        ],
        "schedule_items": [
            {
                "title": "Dinner at Taberna da Rua das Flores",
                "day_date": "2027-10-11",
                "time_slot": "dinner",
                "start_time": "19:30",
                "category": "food",
                "booking_status": "booked",
            }
        ],
    }
    resp = admin.post(
        f"/api/trips/{tid}/turns",
        headers=CSRF_HEADERS,
        json={"prompt": "Set up our booked Lisbon flights and hotel", "attachments": [uploaded_name]},
    )
    assert resp.status_code == 200
    assert not (cfg.trips_dir / tid / "plan_updates.json").exists()

    detail = admin.get(f"/api/trips/{tid}").json()
    assert detail["trip"]["current_stage"] == "schedule"
    assert detail["artifacts"] == []
    assert len(detail["legs"]) == 1
    assert detail["legs"][0]["nights"] == 4
    assert len(detail["decisions"]) == 4
    flight_dec = next(d for d in detail["decisions"] if d["title"] == "TP 236 EWR → LIS")
    assert flight_dec["booking_status"] == "booked"
    assert flight_dec["confirmation_code"] == "CONF123"
    assert flight_dec["attachment_filename"] == uploaded_name
    stay_dec = next(d for d in detail["decisions"] if d["stage"] == "accommodations")
    assert stay_dec["leg_id"] == detail["legs"][0]["id"]
    assert len(detail["schedule_items"]) == 1
    assert detail["schedule_items"][0]["leg_id"] == detail["legs"][0]["id"]
    assert detail["pending_plan_updates"] == []

    # Re-running the same flight update updates in place rather than duplicating
    runner.next_plan_update = {
        "decisions": [
            {
                "stage": "flights",
                "title": "TP 236 EWR → LIS",
                "summary": "Updated seat 12A",
                "booking_status": "booked",
                "confirmation_code": "CONF123",
            }
        ]
    }
    assert admin.post(f"/api/trips/{tid}/turns", headers=CSRF_HEADERS, json={"prompt": "Update seat"}).status_code == 200
    detail2 = admin.get(f"/api/trips/{tid}").json()
    assert len(detail2["decisions"]) == 4
    assert next(d for d in detail2["decisions"] if d["title"] == "TP 236 EWR → LIS")["summary"] == "Updated seat 12A"

    # 2. Member turn writes plan_updates.json -> queued for admin approval, not auto-applied
    runner.next_plan_update = {
        "summary": "Alice's booked flight + Fado show",
        "decisions": [
            {
                "stage": "flights",
                "title": "DL 412 BOS → LIS",
                "summary": "Alice outbound",
                "booking_status": "booked",
                "confirmation_code": "DL777",
            }
        ],
        "schedule_items": [
            {
                "title": "Evening Fado Show",
                "day_date": "2027-10-12",
                "time_slot": "evening",
                "start_time": "20:00",
                "category": "experience",
                "booking_status": "booked",
            }
        ],
    }
    m_resp = alice.post(f"/api/trips/{tid}/turns", headers=CSRF_HEADERS, json={"prompt": "Add my Delta flight"})
    assert m_resp.status_code == 200
    assert not (cfg.trips_dir / tid / "plan_updates.json").exists()

    detail3 = alice.get(f"/api/trips/{tid}").json()
    assert len(detail3["decisions"]) == 4  # Not applied yet
    assert len(detail3["pending_plan_updates"]) == 1
    pending_id = detail3["pending_plan_updates"][0]["id"]

    # Member cannot self-approve or dismiss
    assert alice.post(f"/api/trips/{tid}/pending-updates/{pending_id}/approve", headers=CSRF_HEADERS).status_code == 403
    assert alice.post(f"/api/trips/{tid}/pending-updates/{pending_id}/dismiss", headers=CSRF_HEADERS).status_code == 403

    # Admin approves -> applied to decisions & schedule and cleared from pending queue
    appr = admin.post(f"/api/trips/{tid}/pending-updates/{pending_id}/approve", headers=CSRF_HEADERS)
    assert appr.status_code == 200
    appr_data = appr.json()
    assert appr_data["pending_plan_updates"] == []
    assert any(d["title"] == "DL 412 BOS → LIS" for d in appr_data["decisions"])
    assert any(it["title"] == "Evening Fado Show" for it in appr_data["schedule_items"])

    # Admin can also dismiss a member proposal without applying it
    runner.next_plan_update = {
        "decisions": [{"stage": "flights", "title": "Wrong Flight", "booking_status": "booked"}]
    }
    assert alice.post(f"/api/trips/{tid}/turns", headers=CSRF_HEADERS, json={"prompt": "Wrong one"}).status_code == 200
    pid2 = admin.get(f"/api/trips/{tid}").json()["pending_plan_updates"][0]["id"]
    dism = admin.post(f"/api/trips/{tid}/pending-updates/{pid2}/dismiss", headers=CSRF_HEADERS)
    assert dism.status_code == 200
    assert dism.json()["pending_plan_updates"] == []
    final_detail = admin.get(f"/api/trips/{tid}").json()
    assert not any(d["title"] == "Wrong Flight" for d in final_detail["decisions"])


class FakeExtractor:
    """Deterministic in-memory booking screenshot extractor for testing."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.next_result: dict[str, Any] = {}

    def extract(
        self,
        *,
        raw_bytes: bytes = b"",
        mime_type: str = "",
        snippet_text: str = "",
        target: str = "schedule",
        trip_context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        from app.extractor import (
            normalize_extracted_decision,
            normalize_extracted_option,
            normalize_extracted_schedule,
        )

        self.calls.append({
            "size": len(raw_bytes),
            "mime_type": mime_type,
            "snippet_text": snippet_text,
            "target": target,
            "trip_context": trip_context or {},
        })
        raw = dict(self.next_result)
        if target == "decision":
            normalized = normalize_extracted_decision(raw)
        elif target == "option":
            normalized = normalize_extracted_option(raw)
        else:
            normalized = normalize_extracted_schedule(raw)
        return {
            "extracted": normalized,
            "model": "gemini-helium",
            "usage": {"input_tokens": 1200, "output_tokens": 180, "thinking_tokens": 0},
        }


    def prefill_decision(
        self,
        *,
        stage: str,
        option: dict[str, Any] | None = None,
        artifact: dict[str, Any] | None = None,
        trip_context: dict[str, Any] | None = None,
        title_hint: str = "",
        summary_hint: str = "",
    ) -> dict[str, Any]:
        from app.extractor import normalize_prefilled_decision

        ctx = trip_context or {}
        self.calls.append({
            "kind": "prefill_decision",
            "stage": stage,
            "option": option,
            "artifact_id": artifact.get("id") if isinstance(artifact, dict) else "",
            "title_hint": title_hint,
            "summary_hint": summary_hint,
            "trip_context": ctx,
        })
        valid_uploads = {
            str(u.get("filename"))
            for u in (ctx.get("uploads") or [])
            if isinstance(u, dict) and u.get("filename")
        }
        normalized = normalize_prefilled_decision(
            dict(self.next_result),
            legs=ctx.get("legs") or [],
            valid_uploads=valid_uploads,
        )
        return {
            "prefill": normalized,
            "model": "gemini-helium",
            "usage": {"input_tokens": 900, "output_tokens": 140, "thinking_tokens": 0},
        }


def test_screenshot_booking_extraction_and_pool_promotion(tmp_path: Path) -> None:
    import base64

    from app.extractor import normalize_extracted_decision, normalize_extracted_schedule

    # Unit-test normalization helpers (12h/24h times, slot inference, invalid dates, URL filtering)
    norm_sched = normalize_extracted_schedule({
        "title": "Dune: Part Three IMAX",
        "day_date": "2027-01-07",
        "start_time": "7:15 PM",
        "end_time": "10:05 pm",
        "time_slot": "anytime",
        "category": "experience",
        "booking_status": "booked",
        "confirmation_code": "AMC-9988",
        "estimated_cost": "$56.48",
        "currency": "usd",
        "booking_url": "javascript:alert(1)",
        "notes": "Row H, Seats 14-15",
    })
    assert norm_sched["start_time"] == "19:15"
    assert norm_sched["end_time"] == "22:05"
    assert norm_sched["time_slot"] == "evening"
    assert norm_sched["estimated_cost"] == 56.48
    assert norm_sched["currency"] == "USD"
    assert norm_sched["booking_url"] == ""

    bad_date_sched = normalize_extracted_schedule({
        "title": "Dinner",
        "day_date": "not-a-date",
        "start_time": "19:30",
        "time_slot": "anytime",
        "category": "food",
        "booking_status": "unknown",
        "confirmation_code": "RES42",
    })
    assert bad_date_sched["day_date"] == ""
    assert bad_date_sched["time_slot"] == "dinner"
    assert bad_date_sched["booking_status"] == "booked"

    norm_dec = normalize_extracted_decision({
        "title": "UA 649 SFO -> EWR",
        "summary": "Nonstop 21:55 -> 06:22",
        "booking_status": "booked",
        "confirmation_code": "UA777",
        "estimated_cost": 420.5,
        "date": "2027-01-04",
    })
    assert norm_dec["confirmation_code"] == "UA777"
    assert norm_dec["date"] == "2027-01-04"

    # Integration test: screenshot upload + Helium extraction + pool promotion
    cfg = _make_settings(tmp_path)
    runner = FakeRunner()
    extractor = FakeExtractor()
    app = create_travel_app(cfg, runner=runner, extractor=extractor)

    admin = _sign_in_client(app, cfg, "admin@example.com", "Caleb", "admin")
    alice = _sign_in_client(app, cfg, "alice@example.com", "Alice", "member")
    bob = _sign_in_client(app, cfg, "bob@example.com", "Bob", "member")

    trip = admin.post(
        "/api/trips",
        headers=CSRF_HEADERS,
        json={
            "title": "NYC 2027",
            "current_stage": "schedule",
            "member_emails": ["alice@example.com"],
            "legs": [{"name": "New York City", "start_date": "2027-01-05", "end_date": "2027-01-09", "nights": 4}],
        },
    ).json()["trip"]
    tid = trip["id"]

    tiny_png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    )

    # Bob (not invited to trip) gets 404
    assert bob.post(
        f"/api/trips/{tid}/extract-booking",
        headers=CSRF_HEADERS,
        files={"file": ("ticket.png", tiny_png, "image/png")},
        data={"target": "schedule"},
    ).status_code == 404

    # Alice pastes a screenshot into the Schedule Item form
    extractor.next_result = {
        "title": "The Frick Collection",
        "day_date": "2027-01-06",
        "start_time": "10:30",
        "end_time": "12:00",
        "time_slot": "morning",
        "category": "sight",
        "booking_status": "booked",
        "location_name": "The Frick Collection",
        "address": "1 E 70th St, New York, NY 10021",
        "confirmation_code": "102869303",
        "estimated_cost": 60,
        "currency": "USD",
        "notes": "2 Adults timed entry",
    }
    ext_resp = alice.post(
        f"/api/trips/{tid}/extract-booking",
        headers=CSRF_HEADERS,
        files={"file": ("frick-conf.png", tiny_png, "image/png")},
        data={"target": "schedule", "existing_title": "The Frick Collection"},
    )
    assert ext_resp.status_code == 200
    ext_data = ext_resp.json()
    assert ext_data["model"] == "gemini-helium"
    assert ext_data["extracted"]["confirmation_code"] == "102869303"
    assert ext_data["extracted"]["day_date"] == "2027-01-06"
    assert ext_data["upload"]["offline_include"] is True
    saved_filename = ext_data["upload"]["filename"]
    assert any(u["filename"] == saved_filename for u in ext_data["uploads"])
    assert extractor.calls[-1]["trip_context"]["trip_title"] == "NYC 2027"
    assert len(extractor.calls[-1]["trip_context"]["days"]) == 5

    # Re-extracting from existing_filename for a decision works and blocks path traversal
    extractor.next_result = {
        "title": "The Beekman",
        "summary": "King Room Jan 5-9",
        "booking_status": "booked",
        "confirmation_code": "BK555",
    }
    ext_existing = admin.post(
        f"/api/trips/{tid}/extract-booking",
        headers=CSRF_HEADERS,
        data={"existing_filename": saved_filename, "target": "decision", "stage": "accommodations"},
    )
    assert ext_existing.status_code == 200
    assert ext_existing.json()["extracted"]["confirmation_code"] == "BK555"

    bad_path = admin.post(
        f"/api/trips/{tid}/extract-booking",
        headers=CSRF_HEADERS,
        data={"existing_filename": "../travel.db", "target": "schedule"},
    )
    assert bad_path.status_code == 400

    # Pool promotion via POST /schedule/items when same shortlist option was sitting in Ideas Pool
    pool_item = admin.post(
        f"/api/trips/{tid}/schedule/items",
        headers=CSRF_HEADERS,
        json={
            "title": "The Frick Collection",
            "source_artifact_id": "art-nyc",
            "source_option_id": "act-frick",
            "booking_status": "to_book",
        },
    ).json()
    assert len(pool_item["ideas_pool"]) == 1

    promoted = admin.post(
        f"/api/trips/{tid}/schedule/items",
        headers=CSRF_HEADERS,
        json={
            "title": "The Frick Collection",
            "day_date": "2027-01-06",
            "start_time": "10:30",
            "end_time": "12:00",
            "time_slot": "morning",
            "booking_status": "booked",
            "confirmation_code": "102869303",
            "attachment_filename": saved_filename,
            "source_artifact_id": "art-nyc",
            "source_option_id": "act-frick",
        },
    ).json()
    assert promoted["ideas_pool"] == []
    assert len(promoted["schedule_items"]) == 1
    assert promoted["schedule_items"][0]["confirmation_code"] == "102869303"
    assert promoted["schedule_items"][0]["end_time"] == "12:00"

    # Pool promotion via plan_updates.json promotes matching Ideas Pool item instead of duplicating
    admin.post(
        f"/api/trips/{tid}/schedule/items",
        headers=CSRF_HEADERS,
        json={"title": "Dune 3 IMAX", "booking_status": "idea"},
    )
    assert len(admin.get(f"/api/trips/{tid}").json()["ideas_pool"]) == 1

    runner.next_plan_update = {
        "schedule_items": [
            {
                "title": "Dune 3 IMAX",
                "day_date": "2027-01-07",
                "start_time": "19:15",
                "time_slot": "evening",
                "booking_status": "booked",
                "confirmation_code": "AMC42",
            }
        ]
    }
    assert admin.post(f"/api/trips/{tid}/turns", headers=CSRF_HEADERS, json={"prompt": "Booked Dune 3"}).status_code == 200
    after = admin.get(f"/api/trips/{tid}").json()
    assert after["ideas_pool"] == []
    dune_items = [it for it in after["schedule_items"] if it["title"] == "Dune 3 IMAX"]
    assert len(dune_items) == 1
    assert dune_items[0]["day_date"] == "2027-01-07"
    assert dune_items[0]["booking_status"] == "booked"


def test_derive_suite_app_url_and_get_suite_apps_for_user(tmp_path: Path) -> None:
    assert derive_suite_app_url("https://wake.example.com", "travel") == "https://travel.example.com"
    assert derive_suite_app_url("https://wake.example.com/", "focus") == "https://focus.example.com"
    assert derive_suite_app_url("http://wake.example.com:8443", "study") == "http://study.example.com:8443"
    assert derive_suite_app_url("https://app.example.com", "travel") == ""
    assert derive_suite_app_url("", "travel") == ""
    assert derive_suite_app_url("https://wake.example.com", "../bad") == ""

    allow_dir = tmp_path / "allowlists"
    allow_dir.mkdir()
    (allow_dir / "travel.json").write_text(
        json.dumps({"admins": ["admin@example.com"], "members": ["alice@example.com"]}),
        encoding="utf-8",
    )
    (allow_dir / "study.json").write_text(
        json.dumps({"admins": ["admin@example.com"], "members": ["alice@example.com"]}),
        encoding="utf-8",
    )
    (allow_dir / "focus.json").write_text(
        json.dumps({"admins": ["admin@example.com"], "members": ["bob@example.com"]}),
        encoding="utf-8",
    )
    (allow_dir / ".hidden.json").write_text(
        json.dumps({"admins": ["alice@example.com"], "members": []}),
        encoding="utf-8",
    )
    (allow_dir / "broken.json").write_text("{not-valid-json", encoding="utf-8")

    # Member Alice sees only study & travel (not focus, not hidden, not broken)
    alice_suite = get_suite_apps_for_user(
        email="Alice@Example.com",
        allowlist_file=allow_dir / "travel.json",
        wake_origin="https://wake.example.com",
        current_app_key="travel",
    )
    assert alice_suite["wake_origin"] == "https://wake.example.com"
    assert alice_suite["is_admin"] is False
    assert [a["key"] for a in alice_suite["suite_apps"]] == ["study", "travel"]
    assert alice_suite["suite_apps"][0]["url"] == "https://study.example.com"
    assert alice_suite["suite_apps"][0]["current"] is False
    assert alice_suite["suite_apps"][1]["current"] is True
    assert alice_suite["suite_apps"][1]["color_light"] == "#a84624"
    assert alice_suite["suite_apps"][1]["color_dark"] == "#f09471"

    # Admin sees focus, study, travel in canonical order
    admin_suite = get_suite_apps_for_user(
        email="admin@example.com",
        allowlist_file=allow_dir / "travel.json",
        wake_origin="https://wake.example.com",
        current_app_key="travel",
    )
    assert admin_suite["is_admin"] is True
    assert [a["key"] for a in admin_suite["suite_apps"]] == ["focus", "study", "travel"]

    # Missing allowlist file returns clean empty suite
    empty_suite = get_suite_apps_for_user(
        email="alice@example.com",
        allowlist_file=None,
        wake_origin="https://wake.example.com",
        current_app_key="travel",
    )
    assert empty_suite == {"suite_apps": [], "wake_origin": "https://wake.example.com", "is_admin": False}

    # Authenticated /api/me exposes allowlist-filtered suite; unauthenticated returns 401
    cfg = _make_settings(tmp_path, allowlist_path=allow_dir / "travel.json")
    app = create_travel_app(cfg, runner=FakeRunner())
    anon = TestClient(app)
    assert anon.get("/api/me").status_code == 401

    alice_client = _sign_in_client(app, cfg, "alice@example.com", "Alice", "member")
    me_alice = alice_client.get("/api/me").json()
    assert [a["key"] for a in me_alice["suite"]["suite_apps"]] == ["study", "travel"]
    assert me_alice["suite"]["is_admin"] is False
    assert me_alice["suite"]["wake_origin"] == "https://wake.example.com"

    admin_client = _sign_in_client(app, cfg, "admin@example.com", "Admin", "admin")
    me_admin = admin_client.get("/api/me").json()
    assert [a["key"] for a in me_admin["suite"]["suite_apps"]] == ["focus", "study", "travel"]
    assert me_admin["suite"]["is_admin"] is True


def test_stage2_reorders_date_shift_checklist_sync_and_comment_delete(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    app = create_travel_app(cfg, runner=FakeRunner())
    admin = _sign_in_client(app, cfg, "admin@example.com", "Chris", "admin")
    alice = _sign_in_client(app, cfg, "alice@example.com", "Alice", "member")
    bob = _sign_in_client(app, cfg, "bob@example.com", "Bob", "member")

    trip = admin.post(
        "/api/trips",
        headers=CSRF_HEADERS,
        json={"title": "Alpine Loop", "member_emails": ["alice@example.com", "bob@example.com"]},
    ).json()["trip"]
    tid = trip["id"]

    # 1. Create two legs & test leg reorder (admin-only)
    leg1 = admin.post(
        f"/api/trips/{tid}/legs",
        headers=CSRF_HEADERS,
        json={"name": "Zurich", "country": "Switzerland", "start_date": "2026-09-01", "end_date": "2026-09-03", "nights": 2},
    ).json()["legs"][0]
    leg2 = admin.post(
        f"/api/trips/{tid}/legs",
        headers=CSRF_HEADERS,
        json={"name": "Lucerne", "country": "Switzerland", "start_date": "2026-09-03", "end_date": "2026-09-06", "nights": 3},
    ).json()["legs"][1]

    assert alice.post(
        f"/api/trips/{tid}/legs/reorder",
        headers=CSRF_HEADERS,
        json={"leg_ids": [leg2["id"], leg1["id"]]},
    ).status_code == 403

    reordered = admin.post(
        f"/api/trips/{tid}/legs/reorder",
        headers=CSRF_HEADERS,
        json={"leg_ids": [leg2["id"], leg1["id"]]},
    )
    assert reordered.status_code == 200
    assert [leg["name"] for leg in reordered.json()["legs"]] == ["Lucerne", "Zurich"]

    # Restore original order Zurich -> Lucerne for date shift test
    admin.post(
        f"/api/trips/{tid}/legs/reorder",
        headers=CSRF_HEADERS,
        json={"leg_ids": [leg1["id"], leg2["id"]]},
    )

    # 2. Schedule items + non-USD currency + manual reorder across time slots
    it_morning = alice.post(
        f"/api/trips/{tid}/schedule/items",
        headers=CSRF_HEADERS,
        json={
            "title": "Old Town Walk",
            "day_date": "2026-09-01",
            "time_slot": "morning",
            "start_time": "09:30",
            "estimated_cost": 40,
            "currency": "CHF",
        },
    ).json()["item"]
    it_dinner = alice.post(
        f"/api/trips/{tid}/schedule/items",
        headers=CSRF_HEADERS,
        json={
            "title": "Fondue Dinner",
            "day_date": "2026-09-01",
            "time_slot": "dinner",
            "start_time": "19:30",
            "estimated_cost": 120,
            "currency": "CHF",
        },
    ).json()["item"]
    it_pool = alice.post(
        f"/api/trips/{tid}/schedule/items",
        headers=CSRF_HEADERS,
        json={"title": "Lake Boat Idea", "notes": "Flexible"},
    ).json()["item"]

    # Default chronological order puts morning before dinner
    day1_before = [it["id"] for it in alice.get(f"/api/trips/{tid}").json()["days"][0]["items"]]
    assert day1_before == [it_morning["id"], it_dinner["id"]]

    # Manual reorder puts dinner before morning and persists
    reord_sched = alice.post(
        f"/api/trips/{tid}/schedule/reorder",
        headers=CSRF_HEADERS,
        json={"item_ids": [it_dinner["id"], it_morning["id"]]},
    )
    assert reord_sched.status_code == 200
    day1_after = [it["id"] for it in reord_sched.json()["days"][0]["items"]]
    assert day1_after == [it_dinner["id"], it_morning["id"]]

    # 3. Shift trip start date: first without shifting items, then with shift_schedule_items=True
    shift_only_legs = admin.post(
        f"/api/trips/{tid}/legs/shift-dates",
        headers=CSRF_HEADERS,
        json={"start_date": "2026-09-03", "shift_schedule_items": False},
    ).json()
    assert shift_only_legs["shifted_items_count"] == 0
    assert shift_only_legs["legs"][0]["start_date"] == "2026-09-03"
    by_id = {it["id"]: it for it in shift_only_legs["schedule_items"]}
    assert by_id[it_morning["id"]]["day_date"] == "2026-09-01"

    # Now shift +2 more days (2026-09-03 -> 2026-09-05) WITH shift_schedule_items=True
    shift_with_items = admin.post(
        f"/api/trips/{tid}/legs/shift-dates",
        headers=CSRF_HEADERS,
        json={"start_date": "2026-09-05", "shift_schedule_items": True},
    ).json()
    assert shift_with_items["shifted_items_count"] == 2
    assert shift_with_items["legs"][0]["start_date"] == "2026-09-05"
    by_id2 = {it["id"]: it for it in shift_with_items["schedule_items"]}
    assert by_id2[it_morning["id"]]["day_date"] == "2026-09-03"
    assert by_id2[it_dinner["id"]]["day_date"] == "2026-09-03"
    assert by_id2[it_pool["id"]]["day_date"] == ""

    # 4. Schedule comment delete permissions (author, other member 404, admin)
    cm_alice = alice.post(
        f"/api/trips/{tid}/schedule/items/{it_dinner['id']}/comments",
        headers=CSRF_HEADERS,
        json={"body": "Reserve window table"},
    ).json()["comment"]
    cm_bob = bob.post(
        f"/api/trips/{tid}/schedule/items/{it_dinner['id']}/comments",
        headers=CSRF_HEADERS,
        json={"body": "I am in!"},
    ).json()["comment"]

    # Bob cannot delete Alice's comment
    assert bob.delete(
        f"/api/trips/{tid}/schedule/items/{it_dinner['id']}/comments/{cm_alice['id']}",
        headers=CSRF_HEADERS,
    ).status_code == 404
    # Alice deletes her own comment
    del_own = alice.delete(
        f"/api/trips/{tid}/schedule/items/{it_dinner['id']}/comments/{cm_alice['id']}",
        headers=CSRF_HEADERS,
    )
    assert del_own.status_code == 200
    # Admin deletes Bob's comment
    del_admin = admin.delete(
        f"/api/trips/{tid}/schedule/items/{it_dinner['id']}/comments/{cm_bob['id']}",
        headers=CSRF_HEADERS,
    )
    assert del_admin.status_code == 200
    dinner_item = next(it for it in del_admin.json()["schedule_items"] if it["id"] == it_dinner["id"])
    assert dinner_item["comments"] == []

    # 5. Atomic checklist item toggle (for live /plan sync + Stage 4 checklist)
    chk = alice.post(
        f"/api/trips/{tid}/artifacts",
        headers=CSRF_HEADERS,
        json={
            "template_type": "prep_checklist",
            "title": "Packing List",
            "data": {
                "groups": [
                    {
                        "id": "g-pack",
                        "name": "Gear",
                        "items": [
                            {"id": "i-1", "text": "Rain jacket", "checked": False},
                            {"id": "i-2", "text": "Adapter", "checked": False},
                        ],
                    }
                ]
            },
        },
    ).json()["artifact"]

    toggled = alice.patch(
        f"/api/trips/{tid}/artifacts/{chk['id']}/checklist-item",
        headers=CSRF_HEADERS,
        json={"group_id": "g-pack", "item_id": "i-1", "checked": True},
    )
    assert toggled.status_code == 200
    items_after = toggled.json()["artifact"]["data"]["groups"][0]["items"]
    assert items_after[0]["checked"] is True
    assert items_after[1]["checked"] is False

    # Missing item_id returns 404
    assert alice.patch(
        f"/api/trips/{tid}/artifacts/{chk['id']}/checklist-item",
        headers=CSRF_HEADERS,
        json={"group_id": "g-pack", "item_id": "missing", "checked": True},
    ).status_code == 404

    # Verify /plan reflects toggled checklist item & CHF currency rollup
    plan = alice.get(f"/api/trips/{tid}/plan").json()
    assert plan["cost_rollup"]["CHF"]["activities"] == 160.0
    assert plan["checklists"][0]["id"] == chk["id"]
    assert plan["checklists"][0]["groups"][0]["items"][0]["checked"] is True


def test_stage3_option_extraction_screenshot_and_text_snippet(tmp_path: Path) -> None:
    import base64

    from app.extractor import normalize_extracted_option

    norm_opt = normalize_extracted_option({
        "title": "Hoshinoya Kyoto",
        "subtitle": "",
        "location": "Arashiyama, Kyoto",
        "estimated_cost": "€480.50",
        "currency": "eur",
        "booking_url": "https://hoshinoya.example.com/kyoto",
        "notes": "Riverside ryokan accessible by boat",
    })
    assert norm_opt["title"] == "Hoshinoya Kyoto"
    assert norm_opt["subtitle"] == "Arashiyama, Kyoto"
    assert norm_opt["estimated_cost"] == 480.5
    assert norm_opt["currency"] == "EUR"
    assert norm_opt["booking_url"] == "https://hoshinoya.example.com/kyoto"

    # Reject javascript: URL
    bad_url_opt = normalize_extracted_option({"title": "Test", "booking_url": "javascript:alert(1)"})
    assert bad_url_opt["booking_url"] == ""

    cfg = _make_settings(tmp_path)
    extractor = FakeExtractor()
    app = create_travel_app(cfg, runner=FakeRunner(), extractor=extractor)
    admin = _sign_in_client(app, cfg, "admin@example.com", "Chris", "admin")
    alice = _sign_in_client(app, cfg, "alice@example.com", "Alice", "member")

    trip = admin.post(
        "/api/trips",
        headers=CSRF_HEADERS,
        json={"title": "Kyoto Fall", "member_emails": ["alice@example.com"]},
    ).json()["trip"]
    tid = trip["id"]

    # 1. Text snippet extraction for target=option (no file upload required)
    extractor.next_result = {
        "title": "Hotel The Mitsui Kyoto",
        "subtitle": "Nakagyo Ward",
        "location": "Nijo Castle front, Kyoto",
        "estimated_cost": 520,
        "currency": "USD",
        "booking_url": "https://mitsui.example.com",
        "notes": "Thermal spring spa, free cancellation",
    }
    res_txt = alice.post(
        f"/api/trips/{tid}/extract-booking",
        headers=CSRF_HEADERS,
        data={
            "target": "option",
            "stage": "accommodations",
            "template_type": "stay_comparison",
            "snippet_text": "Hotel The Mitsui Kyoto — Nakagyo Ward, $520/night, thermal spring spa",
        },
    )
    assert res_txt.status_code == 200
    data_txt = res_txt.json()
    assert data_txt["upload"] is None
    assert data_txt["extracted"]["title"] == "Hotel The Mitsui Kyoto"
    assert data_txt["extracted"]["estimated_cost"] == 520.0
    assert extractor.calls[-1]["target"] == "option"
    assert extractor.calls[-1]["trip_context"]["template_type"] == "stay_comparison"
    assert "Mitsui" in extractor.calls[-1]["snippet_text"]

    # 2. Screenshot extraction for target=option saves upload and extracts fields
    tiny_png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    )
    extractor.next_result = {
        "title": "Osteria Mozza",
        "subtitle": "Highland Ave",
        "estimated_cost": 120,
        "currency": "USD",
        "notes": "Tasting menu reservation recommended",
    }
    res_img = alice.post(
        f"/api/trips/{tid}/extract-booking",
        headers=CSRF_HEADERS,
        files={"file": ("osteria.png", tiny_png, "image/png")},
        data={"target": "option", "stage": "schedule", "template_type": "activity_food_shortlist"},
    )
    assert res_img.status_code == 200
    assert res_img.json()["upload"] is not None
    assert res_img.json()["extracted"]["title"] == "Osteria Mozza"

    # 3. Empty request (no file, existing_filename, or snippet_text) returns 400
    res_empty = alice.post(
        f"/api/trips/{tid}/extract-booking",
        headers=CSRF_HEADERS,
        data={"target": "option"},
    )
    assert res_empty.status_code == 400


def test_t7_ics_export_includes_locked_flights_and_transit(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    app = create_travel_app(cfg, runner=FakeRunner())
    admin = _sign_in_client(app, cfg, "admin@example.com", "Chris", "admin")
    alice = _sign_in_client(app, cfg, "alice@example.com", "Alice", "member")

    trip = admin.post(
        "/api/trips",
        headers=CSRF_HEADERS,
        json={
            "title": "Japan Express",
            "member_emails": ["alice@example.com"],
            "legs": [
                {"name": "Tokyo", "country": "Japan", "start_date": "2026-11-10", "end_date": "2026-11-13", "nights": 3},
                {"name": "Kyoto", "country": "Japan", "start_date": "2026-11-13", "end_date": "2026-11-15", "nights": 2},
            ],
        },
    ).json()["trip"]
    tid = trip["id"]
    legs = admin.get(f"/api/trips/{tid}").json()["legs"]
    tokyo_id, kyoto_id = legs[0]["id"], legs[1]["id"]

    # 1. Overnight outbound flight with (+1) arrival on Day 1
    out_dec = admin.post(
        f"/api/trips/{tid}/decisions",
        headers=CSRF_HEADERS,
        json={
            "stage": "flights",
            "title": "ANA NH 109 JFK -> HND",
            "summary": "Window seats 14A/14B",
            "booking_status": "booked",
            "confirmation_code": "ANA99X",
            "booking_url": "https://ana.example.com/booking",
            "replace_existing": False,
            "details": {
                "mode": "flight",
                "direction_or_leg": "Outbound NYC -> Tokyo",
                "carrier": "ANA",
                "route_label": "JFK -> HND",
                "date": "2026-11-10",
                "depart_time": "11:45",
                "arrive_time": "15:10 (+1)",
                "duration": "14h 25m",
                "stops": "Nonstop",
            },
        },
    ).json()["decision"]

    # 2. Inter-city train on transition day (same-day depart -> arrive)
    train_dec = admin.post(
        f"/api/trips/{tid}/decisions",
        headers=CSRF_HEADERS,
        json={
            "stage": "flights",
            "leg_id": kyoto_id,
            "title": "Nozomi Shinkansen Tokyo -> Kyoto",
            "booking_status": "booked",
            "confirmation_code": "JR-772",
            "replace_existing": False,
            "details": {
                "mode": "train",
                "direction_or_leg": "Tokyo -> Kyoto",
                "carrier": "JR Central",
                "route_label": "Tokyo Station -> Kyoto Station",
                "date": "2026-11-13",
                "depart_time": "09:30",
                "arrive_time": "11:45",
            },
        },
    ).json()["decision"]

    # 3. Return flight without explicit depart_time -> all-day event on final day
    ret_dec = admin.post(
        f"/api/trips/{tid}/decisions",
        headers=CSRF_HEADERS,
        json={
            "stage": "flights",
            "title": "Return HND -> JFK",
            "booking_status": "to_book",
            "replace_existing": False,
            "details": {
                "direction_or_leg": "Return home",
                "route_label": "HND -> JFK",
            },
        },
    ).json()["decision"]

    # 4. Pre-trip red-eye explicitly dated 1 day BEFORE Day 1 (not in leg dates)
    redeye_dec = admin.post(
        f"/api/trips/{tid}/decisions",
        headers=CSRF_HEADERS,
        json={
            "stage": "flights",
            "title": "Positioning BOS -> JFK",
            "booking_status": "booked",
            "confirmation_code": "POS42",
            "replace_existing": False,
            "details": {
                "mode": "flight",
                "date": "2026-11-09",
                "depart_time": "22:30",
                "arrive_time": "00:15",
                "route_label": "BOS -> JFK",
            },
        },
    ).json()["decision"]

    # 5. Connecting flight where both depart_time (+1) and arrive_time (+2) carry day offsets
    conn_dec = admin.post(
        f"/api/trips/{tid}/decisions",
        headers=CSRF_HEADERS,
        json={
            "stage": "flights",
            "title": "Late Connection HND -> KIX",
            "booking_status": "booked",
            "confirmation_code": "CONN9",
            "replace_existing": False,
            "details": {
                "mode": "flight",
                "date": "2026-11-10",
                "depart_time": "23:15 (+1)",
                "arrive_time": "01:40 (+2)",
                "route_label": "HND -> KIX",
            },
        },
    ).json()["decision"]

    # Stay & schedule item to ensure existing exports stay intact
    admin.post(
        f"/api/trips/{tid}/decisions",
        headers=CSRF_HEADERS,
        json={
            "stage": "accommodations",
            "leg_id": tokyo_id,
            "title": "Hotel Aoyama",
            "booking_status": "booked",
            "confirmation_code": "STAY88",
            "details": {"address": "3-1-1 Minami-Aoyama, Tokyo"},
        },
    )
    alice.post(
        f"/api/trips/{tid}/schedule/items",
        headers=CSRF_HEADERS,
        json={"title": "Ramen Lunch", "day_date": "2026-11-11", "start_time": "12:30", "end_time": "13:30"},
    )

    ics_resp = alice.get(f"/api/trips/{tid}/export.ics")
    assert ics_resp.status_code == 200
    body = ics_resp.text

    # Outbound flight exported with (+1) next-day DTEND and confirmation code
    assert f"UID:transit-{out_dec['id']}@travel-planner" in body
    assert "DTSTART:20261110T114500" in body
    assert "DTEND:20261111T151000" in body
    assert "SUMMARY:Flight: ANA NH 109 JFK -> HND" in body
    assert "Confirmation: ANA99X" in body
    assert "https://ana.example.com/booking" in body

    # Train exported with mode-aware Train: summary and destination TZID times (Asia/Tokyo)
    assert f"UID:transit-{train_dec['id']}@travel-planner" in body
    assert "DTSTART;TZID=Asia/Tokyo:20261113T093000" in body
    assert "DTEND;TZID=Asia/Tokyo:20261113T114500" in body
    assert "SUMMARY:Train: Nozomi Shinkansen Tokyo -> Kyoto" in body
    assert "LOCATION:Tokyo Station -> Kyoto Station" in body
    assert "Confirmation: JR-772" in body

    # Undated return flight falls back to final day all-day event
    assert f"UID:transit-{ret_dec['id']}@travel-planner" in body
    assert "DTSTART;VALUE=DATE:20261115" in body
    assert "DTEND;VALUE=DATE:20261116" in body
    assert "SUMMARY:Flight: Return HND -> JFK" in body

    # Explicitly dated pre-trip red-eye crosses midnight cleanly and is emitted exactly once
    assert body.count(f"UID:transit-{redeye_dec['id']}@travel-planner") == 1
    assert "DTSTART:20261109T223000" in body
    assert "DTEND:20261110T001500" in body
    assert "Confirmation: POS42" in body

    # Both depart (+1) and arrive (+2) anchored to ev_date without double-applying d_off
    assert f"UID:transit-{conn_dec['id']}@travel-planner" in body
    assert "DTSTART:20261111T231500" in body
    assert "DTEND:20261112T014000" in body
    assert "Confirmation: CONN9" in body

    # Existing stay and schedule item still present
    assert "SUMMARY:Stay: Hotel Aoyama" in body
    assert "SUMMARY:Ramen Lunch" in body


def test_t6_manual_starter_prep_checklist_creation_and_offline_plan(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    app = create_travel_app(cfg, runner=FakeRunner())
    admin = _sign_in_client(app, cfg, "admin@example.com", "Chris", "admin")
    alice = _sign_in_client(app, cfg, "alice@example.com", "Alice", "member")

    trip = admin.post(
        "/api/trips",
        headers=CSRF_HEADERS,
        json={"title": "Lisbon Long Weekend", "member_emails": ["alice@example.com"]},
    ).json()["trip"]
    tid = trip["id"]

    # Member creates two starter checklists manually (zero AI turns spent)
    c1_resp = alice.post(
        f"/api/trips/{tid}/artifacts",
        headers=CSRF_HEADERS,
        json={
            "template_type": "prep_checklist",
            "stage": "schedule",
            "title": "International Flight Prep & Packing",
            "summary": "Passport, eSIM, and carry-on essentials.",
            "data": {
                "groups": [
                    {
                        "id": "grp-docs",
                        "name": "Documents & Entry",
                        "items": [
                            {"id": "if-1", "text": "Check passport validity", "due_timing": "30+ days before", "checked": False},
                            {"id": "if-2", "text": "Install international eSIM", "due_timing": "2 days before", "checked": False},
                        ],
                    },
                    {
                        "id": "grp-tech",
                        "name": "Tech & Connectivity",
                        "items": [
                            {"id": "if-3", "text": "Universal travel adapter", "due_timing": "Packing", "checked": False},
                        ],
                    },
                ]
            },
        },
    )
    assert c1_resp.status_code == 200
    c1 = c1_resp.json()["artifact"]
    assert c1["template_type"] == "prep_checklist"
    assert c1["stage"] == "schedule"
    assert len(c1["data"]["groups"]) == 2
    assert len(c1["data"]["groups"][0]["items"]) == 2

    c2_resp = alice.post(
        f"/api/trips/{tid}/artifacts",
        headers=CSRF_HEADERS,
        json={
            "template_type": "prep_checklist",
            "stage": "schedule",
            "title": "City Weekend Packing & Prep",
            "summary": "Walking shoes and dining reservations.",
            "data": {
                "groups": [
                    {
                        "id": "grp-walk",
                        "name": "Walking Gear",
                        "items": [
                            {"id": "cw-1", "text": "Comfortable walking shoes", "due_timing": "Packing", "checked": False},
                        ],
                    }
                ]
            },
        },
    )
    assert c2_resp.status_code == 200
    c2 = c2_resp.json()["artifact"]
    assert c2["id"] != c1["id"]
    assert c2["slug"] != c1["slug"]

    # Toggle one item checked and verify persisted in trip detail, workspace disk JSON, and /plan payload
    patch_resp = alice.patch(
        f"/api/trips/{tid}/artifacts/{c1['id']}/checklist-item",
        headers=CSRF_HEADERS,
        json={"group_id": "grp-docs", "item_id": "if-1", "checked": True},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["artifact"]["data"]["groups"][0]["items"][0]["checked"] is True

    plan = alice.get(f"/api/trips/{tid}/plan").json()
    assert len(plan["checklists"]) == 2
    c1_in_plan = next(cl for cl in plan["checklists"] if cl["id"] == c1["id"])
    assert c1_in_plan["groups"][0]["items"][0]["checked"] is True
    assert c1_in_plan["groups"][0]["items"][1]["checked"] is False

    # Verify static cache-busters & sw.js v13
    sw_text = alice.get("/sw.js").text
    assert "travel-plan-shell-v13" in sw_text
    assert "/static/travel_utils.js?v=13" in sw_text
    assert not re.search(r"\?v=(?:[1-9]|1[0-2])\b", sw_text)
    index_html = alice.get("/").text
    assert "/static/styles.css?v=13" in index_html
    assert "/static/app.js?v=13" in index_html
    assert not re.search(r"\?v=(?:[1-9]|1[0-2])\b", index_html)
    plan_html = alice.get("/plan").text
    assert "/static/plan.css?v=13" in plan_html
    assert "/static/plan.js?v=13" in plan_html
    assert not re.search(r"\?v=(?:[1-9]|1[0-2])\b", plan_html)


def test_decision_dialog_progressive_disclosure_css_and_cache_busters() -> None:
    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    index_html = (static_dir / "index.html").read_text(encoding="utf-8")
    styles_css = (static_dir / "styles.css").read_text(encoding="utf-8")
    app_js = (static_dir / "app.js").read_text(encoding="utf-8")

    # 1. Decision dialog DOM structure & progressive disclosure elements
    dec_dialog_match = re.search(
        r'<dialog id="decision-dialog"[^>]*>(.*?)</dialog>',
        index_html,
        flags=re.DOTALL,
    )
    assert dec_dialog_match, "#decision-dialog missing from index.html"
    dec_dialog_html = dec_dialog_match.group(1)

    for required_id in (
        'id="dec-prefill-bar"',
        'id="dec-prefill-dot"',
        'id="dec-prefill-status"',
        'id="dec-prefill-btn"',
        'id="dec-title-input"',
        'id="dec-summary-input"',
        'id="dec-apply-legs-box"',
        'id="dec-apply-legs-check"',
        'id="dec-start-date-wrap"',
        'id="dec-start-date-input"',
        'id="dec-meta-row"',
        'id="dec-booking-details"',
    ):
        assert required_id in dec_dialog_html, f"{required_id} missing from #decision-dialog"

    details_match = re.search(
        r'<details id="dec-booking-details"[^>]*class="decision-booking-details"[^>]*>(.*?)</details>',
        dec_dialog_html,
        flags=re.DOTALL,
    )
    assert details_match, '<details id="dec-booking-details" class="decision-booking-details"> missing'
    details_html = details_match.group(1)
    assert "<summary>Booking &amp; confirmation details (optional)</summary>" in details_html
    for nested_id in (
        'id="dec-extract-zone"',
        'id="dec-conf-input"',
        'id="dec-cost-input"',
        'id="dec-currency-select"',
        'id="dec-url-input"',
        'id="dec-attach-select"',
    ):
        assert nested_id in details_html, f"{nested_id} must live inside #dec-booking-details"

    # Non-auth autofill suppression on #decision-form & its text/number/url/date inputs
    assert '<form id="decision-form" method="dialog" autocomplete="off">' in dec_dialog_html
    for inp_id in (
        "dec-title-input",
        "dec-summary-input",
        "dec-start-date-input",
        "dec-conf-input",
        "dec-cost-input",
        "dec-url-input",
    ):
        tag_m = re.search(rf'<input[^>]*id="{inp_id}"[^>]*>', dec_dialog_html)
        assert tag_m, f"input #{inp_id} not found"
        tag = tag_m.group(0)
        for attr in (
            'autocomplete="off"',
            'data-1p-ignore="true"',
            'data-lpignore="true"',
            'data-bwignore="true"',
            'data-form-type="other"',
        ):
            assert attr in tag, f"input #{inp_id} missing {attr}"

    # 2. CSS overflow prevention & .decision-booking-details styling
    assert re.search(
        r"\.field-row\s*\{[^}]*grid-template-columns:\s*minmax\(0,\s*1fr\)\s+minmax\(0,\s*1fr\);",
        styles_css,
        flags=re.DOTALL,
    ), ".field-row must use minmax(0, 1fr) minmax(0, 1fr)"
    assert re.search(
        r"\.field-row\.three\s*\{[^}]*grid-template-columns:\s*repeat\(3,\s*minmax\(0,\s*1fr\)\);",
        styles_css,
        flags=re.DOTALL,
    ), ".field-row.three must use repeat(3, minmax(0, 1fr))"
    assert re.search(
        r"\.field\s*\{[^}]*min-width:\s*0;",
        styles_css,
        flags=re.DOTALL,
    ), ".field must set min-width: 0"
    assert re.search(
        r"\.cost-currency-row\s*\{[^}]*min-width:\s*0;",
        styles_css,
        flags=re.DOTALL,
    ), ".cost-currency-row must set min-width: 0"
    assert re.search(
        r"\.field input,\s*\.field select,\s*\.field textarea\s*\{[^}]*min-width:\s*0;[^}]*max-width:\s*100%;",
        styles_css,
        flags=re.DOTALL,
    ), ".field inputs/selects/textareas must set min-width: 0 and max-width: 100%"
    assert re.search(
        r"dialog\s*\{[^}]*overflow-x:\s*hidden;",
        styles_css,
        flags=re.DOTALL,
    ), "dialog must prevent horizontal overflow"
    assert ".decision-booking-details {" in styles_css

    # 3. JS progressive disclosure & extractor guards in openDecisionDialog / decisionDialog
    assert 'resolvedStage === "destinations"' in app_js
    assert "decMetaRow.hidden = isDestinationStage" in app_js
    assert "decBookingDetails.hidden = isDestinationStage" in app_js
    assert "decBookingDetails.open = Boolean(decision) || !option" in app_js
    assert 'decStatusSelect.value === "booked"' in app_js
    assert "decStartDateWrap.hidden = !decApplyLegsCheck.checked" in app_js
    assert 'zone.closest("[hidden]")' in app_js
    assert 'zone?.closest("details")' in app_js

    # 4. Zero stale cache-busters (?v=1..11) across all static HTML/JS files
    for static_file in sorted(static_dir.iterdir()):
        if static_file.suffix not in {".html", ".js"}:
            continue
        text = static_file.read_text(encoding="utf-8")
        stale = re.findall(r"\?v=(?:[1-9]|1[0-2])\b", text)
        assert not stale, f"Stale cache-buster(s) {stale} in {static_file.name}"
    assert "travel-plan-shell-v13" in (static_dir / "sw.js").read_text(encoding="utf-8")


def test_helium_decision_prefill_endpoint_and_normalization(tmp_path: Path) -> None:
    import base64

    from app.extractor import normalize_prefilled_decision

    # Unit-test leg_id resolution via leg_name fallback, upload allowlist guard, and date/URL cleaning
    sample_legs = [
        {"id": "leg-bcn", "name": "Barcelona", "country": "Spain", "nights": 4},
        {"id": "leg-mad", "name": "Madrid", "country": "Spain", "nights": 3},
    ]
    norm = normalize_prefilled_decision(
        {
            "title": "H10 Casa Mimosa",
            "summary": "4 nights (May 10–14) · Eixample · Boutique stay with rooftop terrace",
            "leg_id": "nonexistent-id",
            "leg_name": "Barcelona",
            "booking_status": "to_book",
            "estimated_cost": "1320.00",
            "currency": "eur",
            "booking_url": "https://h10hotels.example.com/casa-mimosa",
            "attachment_filename": "fake-hallucinated.pdf",
            "trip_start_date": "2027-05-10",
            "date": "2027-05-10",
            "address": "Carrer de Pau Claris, 179, 08037 Barcelona, Spain",
        },
        legs=sample_legs,
        valid_uploads={"real-conf.pdf"},
    )
    assert norm["leg_id"] == "leg-bcn"
    assert norm["leg_name"] == "Barcelona"
    assert norm["booking_status"] == "to_book"
    assert norm["estimated_cost"] == 1320.0
    assert norm["currency"] == "EUR"
    assert norm["attachment_filename"] == ""
    assert norm["trip_start_date"] == "2027-05-10"

    # Integration test: POST /api/trips/{trip_id}/decisions/prefill
    cfg = _make_settings(tmp_path)
    extractor = FakeExtractor()
    app = create_travel_app(cfg, runner=FakeRunner(), extractor=extractor)
    admin = _sign_in_client(app, cfg, "admin@example.com", "Alex", "admin")
    alice = _sign_in_client(app, cfg, "alice@example.com", "Alice", "member")

    trip = admin.post(
        "/api/trips",
        headers=CSRF_HEADERS,
        json={
            "title": "Spain Spring",
            "member_emails": ["alice@example.com"],
            "legs": [
                {"name": "Barcelona", "country": "Spain", "start_date": "2027-05-10", "end_date": "2027-05-14", "nights": 4},
                {"name": "Madrid", "country": "Spain", "start_date": "2027-05-14", "end_date": "2027-05-17", "nights": 3},
            ],
        },
    ).json()["trip"]
    tid = trip["id"]
    legs = admin.get(f"/api/trips/{tid}").json()["legs"]
    bcn_leg_id = legs[0]["id"]

    # Create a stay comparison board WITHOUT leg_id set on the artifact (reproducing Trip-wide default bug)
    stay_art = admin.post(
        f"/api/trips/{tid}/artifacts",
        headers=CSRF_HEADERS,
        json={
            "template_type": "stay_comparison",
            "stage": "accommodations",
            "title": "Barcelona Stays",
            "data": {
                "options": [
                    {
                        "id": "stay-mimosa",
                        "name": "H10 Casa Mimosa",
                        "neighborhood": "Eixample (Dreta de l'Eixample)",
                        "address": "Carrer de Pau Claris, 179, 08037 Barcelona, Spain",
                        "nightly_rate": 330,
                        "currency": "EUR",
                        "booking_url": "https://h10hotels.example.com/casa-mimosa",
                    }
                ]
            },
        },
    ).json()["artifact"]
    admin.post(
        f"/api/trips/{tid}/artifacts/{stay_art['id']}/comments",
        headers=CSRF_HEADERS,
        json={"option_id": "stay-mimosa", "body": "Let's book this one for Barcelona!"},
    )
    tiny_png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    )
    up_name = admin.post(
        f"/api/trips/{tid}/uploads",
        headers=CSRF_HEADERS,
        files={"files": ("mimosa-quote.png", tiny_png, "image/png")},
    ).json()["uploads"][0]["filename"]

    # Non-admin member cannot call decision prefill
    assert alice.post(
        f"/api/trips/{tid}/decisions/prefill",
        headers=CSRF_HEADERS,
        json={"stage": "accommodations", "artifact_id": stay_art["id"], "option_id": "stay-mimosa"},
    ).status_code == 403

    extractor.next_result = {
        "title": "H10 Casa Mimosa",
        "summary": "4 nights (May 10–14) · Eixample · Quiet boutique hotel with terrace",
        "leg_id": bcn_leg_id,
        "leg_name": "Barcelona",
        "booking_status": "to_book",
        "estimated_cost": 1320,
        "currency": "EUR",
        "booking_url": "https://h10hotels.example.com/casa-mimosa",
        "attachment_filename": up_name,
        "address": "Carrer de Pau Claris, 179, 08037 Barcelona, Spain",
    }
    resp = admin.post(
        f"/api/trips/{tid}/decisions/prefill",
        headers=CSRF_HEADERS,
        json={"stage": "accommodations", "artifact_id": stay_art["id"], "option_id": "stay-mimosa"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["model"] == "gemini-helium"
    assert data["prefill"]["leg_id"] == bcn_leg_id
    assert data["prefill"]["estimated_cost"] == 1320.0
    assert data["prefill"]["currency"] == "EUR"
    assert data["prefill"]["attachment_filename"] == up_name
    last_call = extractor.calls[-1]
    assert last_call["kind"] == "prefill_decision"
    assert last_call["option"]["id"] == "stay-mimosa"
    assert last_call["artifact_id"] == stay_art["id"]
    assert len(last_call["trip_context"]["legs"]) == 2


def test_badge_optical_centering_and_google_maps_default_links() -> None:
    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    styles_css = (static_dir / "styles.css").read_text(encoding="utf-8")
    plan_css = (static_dir / "plan.css").read_text(encoding="utf-8")
    boards_js = (static_dir / "boards.js").read_text(encoding="utf-8")
    schedule_js = (static_dir / "schedule.js").read_text(encoding="utf-8")
    map_view_js = (static_dir / "map_view.js").read_text(encoding="utf-8")
    plan_js = (static_dir / "plan.js").read_text(encoding="utf-8")
    travel_utils_js = (static_dir / "travel_utils.js").read_text(encoding="utf-8")

    # 1. Text-only Editorial Badges render as inline-block under @supports (text-box) so cap/alphabetic trim applies
    assert ".tag-chip:not(:has(*))" in styles_css
    assert ".meta-row .tag-chip" in styles_css
    assert ".chip:not(:has(*))" in plan_css
    assert ".meta-chips .chip" in plan_css
    assert "padding-block: 0.3125rem;" in styles_css
    assert "padding-block: 0.3125rem;" in plan_css

    # 2. Planning boards, schedule cards, and map popups default to Google Maps place view (no Directions from home / Apple Maps)
    assert '"Google Maps ↗"' in boards_js
    assert '"Directions ↗"' not in boards_js
    assert '"Apple Maps ↗"' not in boards_js
    assert '"Google Maps ↗"' in schedule_js
    assert '"Directions ↗"' not in schedule_js
    assert '"Apple Maps ↗"' not in schedule_js
    assert '"Google Maps ↗"' in map_view_js
    assert '"Directions ↗"' not in map_view_js
    assert '"Apple Maps ↗"' not in map_view_js

    # 3. Pocket /plan defaults to Google Maps place view and restricts Directions to active today items
    assert '"Google Maps ↗"' in plan_js
    assert '"Apple Maps ↗"' not in plan_js
    assert "includeDirections: isToday" in plan_js
    assert "if (cleanAddr)" in travel_utils_js


def test_destination_timezones_ics_tzid_and_viewer_prompt(tmp_path: Path, monkeypatch) -> None:
    """Leg destination timezone auto-inference, .ics TZID & dual-TZID flight blocks, and viewer date in chat."""
    from datetime import UTC, datetime
    from zoneinfo import ZoneInfo

    import app.tz as tz_mod

    fixed_utc = datetime(2026, 12, 25, 1, 30, 0, tzinfo=UTC)
    monkeypatch.setattr(
        tz_mod,
        "now_in_tz",
        lambda tz_name: fixed_utc.astimezone(ZoneInfo(tz_mod.validate_tz(tz_name) or "UTC")),
    )

    cfg = _make_settings(tmp_path)
    runner = FakeRunner()
    app = create_travel_app(cfg, runner=runner)
    admin = _sign_in_client(app, cfg, "admin@example.com", "Chris", "admin")

    trip = admin.post(
        "/api/trips",
        headers=CSRF_HEADERS,
        json={"title": "Barcelona 2027", "home_origin": "SFO"},
    ).json()["trip"]
    tid = trip["id"]

    # Creating a Barcelona leg auto-infers Europe/Madrid; invalid IANA timezone is rejected with 400
    bad_leg = admin.post(
        f"/api/trips/{tid}/legs",
        headers=CSRF_HEADERS,
        json={"name": "Barcelona", "country": "Spain", "timezone": "Not/A_Zone"},
    )
    assert bad_leg.status_code == 400

    leg_res = admin.post(
        f"/api/trips/{tid}/legs",
        headers=CSRF_HEADERS,
        json={
            "name": "Barcelona",
            "country": "Spain",
            "start_date": "2027-07-10",
            "end_date": "2027-07-12",
            "nights": 2,
        },
    )
    assert leg_res.status_code == 200
    leg = leg_res.json()["leg"]
    assert leg["timezone"] == "Europe/Madrid"

    # Add a timed dinner in Barcelona and a cross-timezone flight SFO -> BCN
    item_res = admin.post(
        f"/api/trips/{tid}/schedule/items",
        headers=CSRF_HEADERS,
        json={
            "title": "Dinner at El Nacional",
            "day_date": "2027-07-11",
            "time_slot": "dinner",
            "start_time": "20:00",
            "end_time": "22:00",
            "leg_id": leg["id"],
        },
    )
    assert item_res.status_code == 200

    flt_res = admin.post(
        f"/api/trips/{tid}/decisions",
        headers=CSRF_HEADERS,
        json={
            "stage": "flights",
            "title": "IB 2622 SFO → BCN",
            "summary": "Nonstop overnight",
            "booking_status": "booked",
            "details": {
                "mode": "flight",
                "date": "2027-07-09",
                "depart_time": "17:00",
                "arrive_time": "13:15 (+1)",
                "depart_tz": "America/Los_Angeles",
                "arrive_tz": "Europe/Madrid",
                "duration": "11h 15m",
            },
        },
    )
    assert flt_res.status_code == 200

    # Plan payload includes leg_timezone on expanded days
    plan = admin.get(f"/api/trips/{tid}/plan").json()
    day2 = next(d for d in plan["days"] if d["day_date"] == "2027-07-11")
    assert day2["leg_timezone"] == "Europe/Madrid"

    # .ics export emits TZID=Europe/Madrid for destination dinner AND dual-TZID for SFO -> BCN flight
    ics_resp = admin.get(f"/api/trips/{tid}/export.ics")
    assert ics_resp.status_code == 200
    ics_text = ics_resp.text
    assert "DTSTART;TZID=Europe/Madrid:20270711T200000" in ics_text
    assert "DTEND;TZID=Europe/Madrid:20270711T220000" in ics_text
    assert "DTSTART;TZID=America/Los_Angeles:20270709T170000" in ics_text
    assert "DTEND;TZID=Europe/Madrid:20270710T131500" in ics_text

    # Chat turn carries viewer's local date (Dec 24 PST, not Dec 25 UTC) into AI prompt
    turn_resp = admin.post(
        f"/api/trips/{tid}/turns",
        headers={**CSRF_HEADERS, "X-Timezone": "America/Los_Angeles"},
        json={"prompt": "When should we book Sagrada Familia tickets?"},
    )
    assert turn_resp.status_code == 200
    assert "Current Date: 2026-12-24 (America/Los_Angeles)" in runner.calls[-1]["prompt"]

