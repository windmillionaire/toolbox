from __future__ import annotations

import dataclasses
import json
import os
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.auth import SESSION_COOKIE, TokenSigner
from app.config import Settings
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
