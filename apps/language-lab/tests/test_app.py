from __future__ import annotations

import json
import struct
import wave
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.audio_coach import AudioCoachError, GeminiAudioCoach, GeminiTTSClient, _wrap_pcm_as_wav
from app.config import Settings
from app.fsrs import preview_intervals, schedule_review
from app.main import create_language_app
from app.prompts import StreamingProposalSanitizer, extract_proposals
from app.youtube import YouTubeCurator, extract_youtube_id, parse_iso8601_duration


def _make_settings(tmp_path: Path, *, youtube_api_key: str = "") -> Settings:
    allowlist_dir = tmp_path / "allowlists"
    allowlist_dir.mkdir(parents=True, exist_ok=True)
    for app_key in ("language", "study", "travel"):
        (allowlist_dir / f"{app_key}.json").write_text(
            json.dumps({"admins": ["learner@example.com"], "members": ["member@example.com"]}),
            encoding="utf-8",
        )
    return Settings(
        root_dir=tmp_path,
        data_dir=tmp_path / "data",
        language_origin="http://127.0.0.1:8140",
        wake_origin="https://wake.example.com",
        google_oauth_client_id="",
        app_secret_key="test-secret-key-0123456789abcdef0123456789",
        admin_emails=frozenset({"learner@example.com"}),
        member_emails=frozenset({"member@example.com"}),
        gemini_api_key="fake-gemini-key",
        youtube_api_key=youtube_api_key,
        member_default_model="gemini-helium-high",
        member_default_effort="high",
        admin_default_model="gemini-4-neon-medium",
        admin_default_effort="medium",
        member_monthly_token_limit=0,
        admin_gemini_dir=tmp_path / "gemini-admin",
        agent_image="study-agent:latest",
        sandbox_network="study_sandbox_net",
        activity_touch_path=tmp_path / "last-active",
        dev_bypass_email="learner@example.com",
        allowlist_file=allowlist_dir / "language.json",
    )


class _FakeAudioCoach(GeminiAudioCoach):
    def __init__(self, settings: Settings) -> None:
        super().__init__(settings)
        self.calls: list[dict[str, Any]] = []

    def evaluate_speech(
        self,
        *,
        raw_bytes: bytes,
        mime_type: str,
        profile: dict[str, Any],
        prompt_text: str = "",
        target_text: str = "",
        mode: str = "neon",
        duration_sec: float = 0.0,
    ) -> dict[str, Any]:
        self.calls.append({"mime_type": mime_type, "mode": mode, "target": target_text})
        return {
            "intelligibility": "understood_with_accent",
            "headline": "A local in Barcelona will understand you right away.",
            "blind_heard": "Me pones un café con hielo pala llevar",
            "fixes": [
                {
                    "sound": "Single-tap r in 'para'",
                    "what_happened": "Sounded close to 'pala'",
                    "how_to_fix": "Tap the tongue tip once lightly behind your upper teeth.",
                }
            ],
            "natural_alt": "Bon dia! ¿Me pones un café con hielo para llevar?",
            "trouble_tags": [
                {
                    "tag": "single_tap_r",
                    "label": "Single-tap R clarity",
                    "category": "accent",
                    "tip": "Tap the tongue tip once cleanly behind upper teeth.",
                }
            ],
            "suggested_fsrs_grade": 3,
            "model_used": "gemini-helium" if mode == "fast" else "gemini-4-neon",
            "eval_mode": "fast" if mode == "fast" else "neon",
            "passes": 1 if mode == "fast" else 2,
            "usage": {"input_tokens": 420, "output_tokens": 180, "cached_tokens": 0},
        }

    def evaluate_placement(
        self,
        *,
        profile: dict[str, Any],
        responses: list[dict[str, Any]],
    ) -> dict[str, Any]:
        return {
            "cefr_level": "B1",
            "summary": "Solid California Spanish foundation — ready for Barcelona listening speed.",
            "strengths": ["Clear everyday vocabulary", "Comfortable present tense"],
            "focus_areas": ["Spain vosotros listening", "Single-tap R clarity"],
            "recommended_daily_new": 14,
            "model_used": "gemini-4-neon",
            "usage": {"input_tokens": 300, "output_tokens": 120, "cached_tokens": 0},
        }


class _FakeTTS(GeminiTTSClient):
    def __init__(self, settings: Settings) -> None:
        super().__init__(settings)
        self.synth_count = 0

    def synthesize_or_get_cached(
        self,
        *,
        user_id: str,
        text: str,
        voice_dialect: str = "es-MX",
        speed: str = "normal",
    ) -> tuple[Path, bool, dict[str, int]]:
        path = self.cache_path(user_id, text, voice_dialect, speed)
        if path.is_file():
            return path, True, {}
        self.synth_count += 1
        pcm = struct.pack("<200h", *([0] * 200))
        path.write_bytes(_wrap_pcm_as_wav(pcm))
        return path, False, {"input_tokens": 25, "output_tokens": 120}


class _FakeYouTube(YouTubeCurator):
    def fetch_video_metadata(self, youtube_id: str) -> dict[str, Any]:
        return {
            "youtube_id": youtube_id,
            "title": "Cómo pedir tapas en El Born (Barcelona)",
            "channel": "Barcelona Real Spanish",
            "thumbnail_url": f"https://i.ytimg.com/vi/{youtube_id}/hqdefault.jpg",
            "duration_sec": 345,
        }

    def search_curated_videos(self, **kwargs: Any) -> list[dict[str, Any]]:
        if not self.settings.youtube_api_key:
            raise AudioCoachError("Missing YT key", status_code=503)
        return [
            {
                "youtube_id": "dQw4w9WgXcQ",
                "title": "Un día comiendo tapas en Gràcia",
                "channel": "Español en España",
                "duration_sec": 410,
                "thumbnail_url": "https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg",
                "has_captions": True,
                "view_count": 42000,
            }
        ]

    def analyze_video_with_gemini(
        self,
        *,
        youtube_id: str,
        profile: dict[str, Any],
        already_analyzed_sec_today: int = 0,
        video_duration_sec: int = 0,
    ) -> dict[str, Any]:
        return {
            "breakdown": {
                "summary": "Natural walkthrough of ordering coffee and tapas in Gràcia.",
                "speech_pace": "moderate",
                "dialect_tag": "Spain (Barcelona)",
                "cefr_estimate": "B1",
                "dialect_notes": ["Uses '¿Me pones...?' and 'vale' constantly."],
                "key_phrases": [
                    {
                        "id": "kp_1",
                        "start_sec": 42,
                        "end_sec": 47,
                        "timestamp": "0:42",
                        "phrase": "Ponme una caña y unas bravas, por favor.",
                        "meaning": "Get me a draft beer and patatas bravas, please.",
                        "note": "Casual Spain ordering verb 'poner'.",
                        "card_type": "speak",
                    }
                ],
                "comprehension_checks": [
                    {"question": "What does the host order first?", "answer": "A caña and patatas bravas."}
                ],
                "model_used": "gemini-4-neon",
            },
            "usage": {"input_tokens": 1800, "output_tokens": 450, "cached_tokens": 0},
            "model_used": "gemini-4-neon",
        }


class _FakeRunner:
    async def cancel(self, scope_key: str) -> bool:
        return True

    async def run_turn(self, **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        chunk1 = "Great progress on your Barcelona deck! Here are two new cards:\n\n```language-pro"
        chunk2 = (
            chunk1
            + 'posal\n{"kind":"add_cards","title":"Add 2 Bakery Cards","summary":"Fresh Gràcia bakery phrases.",'
            + '"payload":{"cards":[{"deck":"Ordering & Tapas","card_type":"speak",'
            + '"front":"Ask for a croissant","back":"¿Me pones un croissant?","voice_dialect":"es-MX"}]}}\n```'
        )
        yield {"type": "delta", "content": chunk1}
        yield {"type": "delta", "content": chunk2}
        yield {
            "type": "done",
            "content": chunk2,
            "conversation_id": "conv-fake-1",
            "usage": {"input_tokens": 500, "output_tokens": 220, "cached_tokens": 0},
            "steps": [],
            "model": "gemini-4-neon-medium",
            "auth_mode": "api_key",
            "duration_seconds": 1.4,
        }


def _signed_in_client(tmp_path: Path, *, youtube_api_key: str = "yt-test-key") -> tuple[TestClient, _FakeAudioCoach, _FakeTTS]:
    settings = _make_settings(tmp_path, youtube_api_key=youtube_api_key)
    coach = _FakeAudioCoach(settings)
    tts = _FakeTTS(settings)
    yt = _FakeYouTube(settings)
    app = create_language_app(
        settings,
        audio_coach=coach,
        tts_client=tts,
        youtube_curator=yt,
        runner=_FakeRunner(),  # type: ignore[arg-type]
    )
    client = TestClient(app)
    resp = client.post("/api/auth/dev")
    assert resp.status_code == 200
    return client, coach, tts


# ── Pure Unit Tests ──

def test_fsrs_progression_and_lapse() -> None:
    t0 = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)
    previews = preview_intervals(None, now=t0)
    assert set(previews.keys()) == {"1", "2", "3", "4"}
    assert previews["1"] == "10m"

    r1 = schedule_review(None, 3, now=t0)
    assert r1["state"] == "review"
    assert r1["reps"] == 1
    assert r1["interval_days"] >= 1.0

    r2 = schedule_review(r1, 4, now=t0 + timedelta(days=r1["interval_days"]))
    assert r2["reps"] == 2
    assert r2["interval_days"] > r1["interval_days"]

    lapse = schedule_review(r2, 1, now=t0 + timedelta(days=r1["interval_days"] + 5))
    assert lapse["state"] == "relearning"
    assert lapse["lapses"] == 1
    assert lapse["interval_label"] == "10m"


def test_youtube_url_and_duration_parsing() -> None:
    assert extract_youtube_id("https://www.youtube.com/watch?v=dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert extract_youtube_id("https://youtu.be/dQw4w9WgXcQ?t=12") == "dQw4w9WgXcQ"
    assert extract_youtube_id("https://m.youtube.com/shorts/dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert parse_iso8601_duration("PT7M42S") == 462
    assert parse_iso8601_duration("PT1H2M5S") == 3725


def test_pcm_wav_wrapping_creates_valid_riff() -> None:
    pcm = struct.pack("<100h", *([0] * 100))
    wav_bytes = _wrap_pcm_as_wav(pcm, sample_rate=24000)
    assert wav_bytes[:4] == b"RIFF"
    with wave.open(BytesIO(wav_bytes), "rb") as wf:
        assert wf.getframerate() == 24000
        assert wf.getnchannels() == 1


def test_streaming_proposal_sanitizer_zero_leak() -> None:
    san = StreamingProposalSanitizer()
    s1, ev1 = san.feed_snapshot("Hello!\n```language-pro")
    assert "```" not in s1
    assert ev1 is not None and ev1["building"] is True

    full = (
        'Hello!\n```language-proposal\n{"kind":"add_cards","title":"Tapas","payload":{"cards":[]}}\n```\nDone!'
    )
    s2, _ = san.feed_snapshot(full)
    assert "language-proposal" not in s2
    prose, props = extract_proposals(full)
    assert prose == "Hello!\n\nDone!"
    assert len(props) == 1
    assert props[0]["kind"] == "add_cards"


# ── End-to-End FastAPI Integration Tests ──

def test_auth_suite_switcher_and_barcelona_starter_seeding(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    anon = TestClient(create_language_app(settings))
    anon_me = anon.get("/api/auth/me").json()
    assert anon_me["authenticated"] is False
    assert "suite" not in anon_me

    client, _, _ = _signed_in_client(tmp_path)
    assert client.get("/healthz").json()["ok"] is True

    me = client.get("/api/auth/me").json()
    assert me["authenticated"] is True
    assert me["profile"]["preset_key"] == "barcelona_from_mx"
    assert me["profile"]["spoken_dialect"] == "es-MX"
    assert me["profile"]["listening_dialect"] == "es-ES"
    assert me["profile"]["secondary_lang"] == "ca"

    suite_keys = [a["key"] for a in me["suite"]["suite_apps"]]
    assert "language" in suite_keys
    assert "study" in suite_keys

    q = client.get("/api/review/queue").json()
    assert q["total_cards"] >= 30
    deck_names = {d["deck"] for d in q["decks"]}
    assert {"Ordering & Tapas", "Spain Ear & Vocab Swaps", "Catalan Signs & Greetings"}.issubset(deck_names)


def test_fsrs_review_and_offline_sync_dedup(tmp_path: Path) -> None:
    client, _, _ = _signed_in_client(tmp_path)
    queue = client.get("/api/review/queue").json()
    card = queue["cards"][0]

    r = client.post(
        "/api/review/grade",
        json={"card_id": card["id"], "grade": 3, "elapsed_ms": 2200, "client_review_id": "cli-1"},
    )
    assert r.status_code == 200
    assert r.json()["card"]["reps"] == 1

    # Offline batch sync deduplicates cli-1 and applies a second card review
    card2 = queue["cards"][1]
    sync = client.post(
        "/api/review/sync",
        json={
            "reviews": [
                {"card_id": card["id"], "grade": 3, "client_review_id": "cli-1"},
                {"card_id": card2["id"], "grade": 4, "client_review_id": "cli-2"},
            ]
        },
    ).json()
    assert sync["deduped"] == 1
    assert sync["synced"] == 1


def test_two_pass_neon_and_fast_helium_accent_evaluation_and_trouble_log(tmp_path: Path) -> None:
    client, coach, tts = _signed_in_client(tmp_path)
    card = client.get("/api/review/queue").json()["cards"][0]

    # Test iOS audio/mp4 upload in Neon 2-Pass mode
    res = client.post(
        "/api/speak/evaluate",
        files={"audio": ("speech.m4a", b"fake-mp4-audio-bytes", "audio/mp4")},
        data={"card_id": card["id"], "target_text": card["back"], "duration_sec": "3.4"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["attempt"]["intelligibility"] == "understood_with_accent"
    assert body["passes"] == 2
    assert body["audio_url"].startswith("/api/speak/recording/")
    assert client.get(body["audio_url"]).status_code == 200

    # Trouble spot logged automatically
    drills = client.get("/api/speak/drills").json()
    assert any(ts["tag"] == "single_tap_r" for ts in drills["trouble_spots"])

    # Switch preference to Fast Helium mode
    pref = client.patch("/api/preferences", json={"accent_mode": "fast"}).json()
    assert pref["accent_mode"] == "fast"
    res_fast = client.post(
        "/api/speak/evaluate",
        files={"audio": ("speech.webm", b"fake-webm-bytes", "audio/webm;codecs=opus")},
        data={"target_text": card["back"], "duration_sec": "2.1"},
    )
    assert res_fast.status_code == 200
    assert res_fast.json()["attempt"]["eval_mode"] == "fast"
    assert len(coach.calls) == 2

    # Cached TTS hits disk on second fetch
    t1 = client.get(f"/api/tts/card/{card['id']}?speed=normal")
    assert t1.status_code == 200
    assert t1.headers.get("x-tts-cached") == "0"
    t2 = client.get(f"/api/tts/card/{card['id']}?speed=normal")
    assert t2.status_code == 200
    assert t2.headers.get("x-tts-cached") == "1"
    assert tts.synth_count == 1


def test_youtube_curate_paste_analyze_and_mine_to_flashcards(tmp_path: Path) -> None:
    client, _, _ = _signed_in_client(tmp_path, youtube_api_key="yt-key-123")

    cur = client.post("/api/videos/curate", json={"query": "Barcelona tapas", "topic_tag": "Food"}).json()
    assert cur["added_count"] == 1
    vid_id = cur["videos"][0]["id"]

    analyzed = client.post(f"/api/videos/{vid_id}/analyze").json()["video"]
    assert analyzed["breakdown"]["dialect_tag"] == "Spain (Barcelona)"
    kp = analyzed["breakdown"]["key_phrases"][0]

    mined = client.post(
        f"/api/videos/{vid_id}/mine",
        json={
            "phrase": kp["phrase"],
            "meaning": kp["meaning"],
            "note": kp["note"],
            "card_type": "speak",
            "start_sec": kp["start_sec"],
            "end_sec": kp["end_sec"],
        },
    ).json()
    assert mined["card"]["deck"] == "YouTube Immersion"
    assert mined["card"]["source"] == "youtube"

    # Paste URL works too
    pasted = client.post("/api/videos/add", json={"url": "https://youtu.be/abcDEF12345"}).json()
    assert pasted["video"]["youtube_id"] == "abcDEF12345"


def test_tutor_streaming_zero_leak_and_proposal_apply_plus_placement_and_export(tmp_path: Path) -> None:
    client, _, _ = _signed_in_client(tmp_path)
    threads = client.get("/api/tutor/threads").json()["threads"]
    tid = threads[0]["id"]

    with client.stream("POST", f"/api/tutor/threads/{tid}/stream", json={"message": "Add bakery cards"}) as resp:
        assert resp.status_code == 200
        raw_sse = "".join(resp.iter_text())

    # Zero-leak: raw proposal JSON fence never appears in delta events
    for line in raw_sse.splitlines():
        if line.startswith("data:"):
            ev = json.loads(line[5:].strip())
            if ev["type"] == "delta":
                assert "```language-proposal" not in ev["content"]

    msgs = client.get(f"/api/tutor/threads/{tid}/messages").json()["messages"]
    assistant = next(m for m in msgs if m["role"] == "assistant")
    assert len(assistant["proposals"]) == 1
    prop = assistant["proposals"][0]

    applied = client.post(
        "/api/tutor/proposals/apply",
        json={"message_id": assistant["id"], "proposal_id": prop["id"]},
    ).json()
    assert applied["ok"] is True
    assert "Added 1 flashcard" in applied["summary"]

    # Placement calibration updates profile CEFR
    pl = client.post(
        "/api/placement/evaluate",
        json={"responses": [{"id": "p1", "prompt": "Say hi", "answer": "Hola, una mesa para dos."}]},
    ).json()
    assert pl["profile"]["cefr_level"] == "B1"

    # Export JSON & CSV + Admin usage
    assert client.get("/api/export?format=json").status_code == 200
    assert "deck,card_type,front" in client.get("/api/export?format=csv").text
    usage = client.get("/api/admin/usage").json()
    assert usage["calls"] >= 2


def test_timezone_local_midnight_review_cap_and_streak(tmp_path: Path, monkeypatch) -> None:
    """At 01:30 UTC (5:30 PM PST Dec 24), reviews logged at 01:15 UTC count toward Pacific today and streak."""
    from zoneinfo import ZoneInfo

    import app.db as db_mod
    import app.tz as tz_mod

    fixed_utc = datetime(2026, 12, 25, 1, 30, 0, tzinfo=UTC)
    monkeypatch.setattr(db_mod, "utc_now_dt", lambda: fixed_utc)
    monkeypatch.setattr(
        tz_mod,
        "now_in_tz",
        lambda tz_name: fixed_utc.astimezone(ZoneInfo(tz_mod.validate_tz(tz_name) or "UTC")),
    )

    client, _, _ = _signed_in_client(tmp_path)

    # Grab a starter card and record two reviews:
    # 1) Dec 23 20:00 PST (= Dec 24 04:00 UTC)
    # 2) Dec 24 17:15 PST (= Dec 25 01:15 UTC)
    q0 = client.get("/api/review/queue", headers={"X-Timezone": "America/Los_Angeles"}).json()
    card_id = q0["cards"][0]["id"]
    card_id_2 = q0["cards"][1]["id"]

    r1 = client.post(
        "/api/review/grade",
        json={"card_id": card_id, "grade": 3, "reviewed_at": "2026-12-24T04:00:00Z"},
    )
    assert r1.status_code == 200
    r2 = client.post(
        "/api/review/grade",
        json={"card_id": card_id_2, "grade": 3, "reviewed_at": "2026-12-25T01:15:00Z"},
    )
    assert r2.status_code == 200

    # In America/Los_Angeles (Dec 24 17:30 PST):
    # - r1 was Dec 23 20:00 PST (yesterday)
    # - r2 was Dec 24 17:15 PST (today)
    # So reviewed_today == 1 AND streak_days == 2!
    q_la = client.get("/api/review/queue", headers={"X-Timezone": "America/Los_Angeles"}).json()
    assert q_la["effective_timezone"] == "America/Los_Angeles"
    assert q_la["reviewed_today"] == 1
    assert q_la["streak_days"] == 2

    # In UTC (Dec 25 01:30 UTC), both timestamps land on separate UTC days (Dec 24 & Dec 25),
    # while a review at Dec 24 16:30 PST (= Dec 25 00:30 UTC) stays in Dec 24 PST (NOT reset at 4 PM PST!)
    r3 = client.post(
        "/api/review/grade",
        json={"card_id": q0["cards"][2]["id"], "grade": 3, "reviewed_at": "2026-12-24T22:00:00Z"},
    )
    assert r3.status_code == 200
    # Dec 24 22:00Z = Dec 24 14:00 PST (same Pacific day as r2!), whereas in UTC it's yesterday!
    q_la_after = client.get("/api/review/queue", headers={"X-Timezone": "America/Los_Angeles"}).json()
    q_utc_after = client.get("/api/review/queue", headers={"X-Timezone": "UTC"}).json()
    assert q_la_after["reviewed_today"] == 2  # both 14:00 PST and 17:15 PST are Dec 24 PST
    assert q_utc_after["reviewed_today"] == 1  # only 01:15 UTC is Dec 25 UTC

    # Export filename honors toolbox_tz cookie
    client.cookies.set("toolbox_tz", "America/Los_Angeles")
    exp = client.get("/api/export?format=json")
    assert exp.status_code == 200
    assert "language-lab-export-2026-12-24.json" in exp.headers.get("Content-Disposition", "")

