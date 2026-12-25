"""YouTube Data API v3 read-only curation, oEmbed zero-key fallback, and Gemini native video breakdown."""

from __future__ import annotations

import logging
import re
from typing import Any
from urllib.parse import parse_qs, urlsplit

import requests

from app.audio_coach import GEMINI_API_BASE, _dialect_label, _extract_json_text, _extract_usage
from app.config import Settings

logger = logging.getLogger("language_lab.youtube")

YOUTUBE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
ISO_DURATION_RE = re.compile(r"^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$")
DAILY_YOUTUBE_ANALYSIS_CAP_SEC = 6 * 3600  # stay safely under Gemini API's 8h/day YouTube quota

_BREAKDOWN_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "summary": {"type": "STRING", "description": "2–3 concise sentences on what happens and why it's useful."},
        "speech_pace": {"type": "STRING", "enum": ["slow", "moderate", "fast"]},
        "dialect_tag": {"type": "STRING", "description": "e.g. Spain (Barcelona), Spain (Madrid), Mexico."},
        "cefr_estimate": {"type": "STRING", "enum": ["A1", "A2", "B1", "B2", "C1"]},
        "dialect_notes": {
            "type": "ARRAY",
            "items": {"type": "STRING"},
            "description": "1–3 practical listening notes (vosotros, slang, Spain vs Mexico words, Catalan).",
        },
        "key_phrases": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "start_sec": {"type": "INTEGER"},
                    "end_sec": {"type": "INTEGER"},
                    "phrase": {"type": "STRING"},
                    "meaning": {"type": "STRING"},
                    "note": {"type": "STRING"},
                    "card_type": {"type": "STRING", "enum": ["speak", "listen", "recall", "cloze"]},
                },
                "required": ["start_sec", "end_sec", "phrase", "meaning", "note", "card_type"],
            },
            "description": "5–8 timestamped everyday expressions worth shadowing or turning into flashcards.",
        },
        "comprehension_checks": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "question": {"type": "STRING"},
                    "answer": {"type": "STRING"},
                },
                "required": ["question", "answer"],
            },
        },
    },
    "required": [
        "summary",
        "speech_pace",
        "dialect_tag",
        "cefr_estimate",
        "dialect_notes",
        "key_phrases",
        "comprehension_checks",
    ],
}


class YouTubeError(Exception):
    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def extract_youtube_id(raw: str) -> str:
    text = (raw or "").strip()
    if not text:
        raise YouTubeError("Enter a YouTube URL or 11-character video ID.", status_code=400)
    if YOUTUBE_ID_RE.match(text):
        return text
    if not text.startswith(("http://", "https://")):
        text = "https://" + text
    parsed = urlsplit(text)
    host = (parsed.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if host.startswith("m."):
        host = host[2:]

    vid = ""
    if host == "youtu.be":
        vid = parsed.path.strip("/").split("/", 1)[0]
    elif host in {"youtube.com", "youtube-nocookie.com"}:
        if parsed.path == "/watch":
            vid = (parse_qs(parsed.query).get("v") or [""])[0]
        else:
            parts = [p for p in parsed.path.split("/") if p]
            if len(parts) >= 2 and parts[0] in {"embed", "shorts", "live", "v"}:
                vid = parts[1]

    if not YOUTUBE_ID_RE.match(vid):
        raise YouTubeError("Could not recognize a valid YouTube video URL or ID.", status_code=400)
    return vid


def parse_iso8601_duration(raw: str | None) -> int:
    m = ISO_DURATION_RE.match((raw or "").strip().upper())
    if not m:
        return 0
    hrs = int(m.group(1) or 0)
    mins = int(m.group(2) or 0)
    secs = int(m.group(3) or 0)
    return hrs * 3600 + mins * 60 + secs


def format_timestamp(sec: int) -> str:
    s = max(0, int(sec or 0))
    m, r = divmod(s, 60)
    h, m = divmod(m, 60)
    if h:
        return f"{h}:{m:02d}:{r:02d}"
    return f"{m}:{r:02d}"


def fetch_youtube_oembed(youtube_id: str, *, timeout: float = 10.0) -> dict[str, Any]:
    """Zero-key public YouTube oEmbed lookup to validate video existence and fetch title/channel."""
    watch_url = f"https://www.youtube.com/watch?v={youtube_id}"
    try:
        resp = requests.get(
            "https://www.youtube.com/oembed",
            params={"url": watch_url, "format": "json"},
            timeout=timeout,
        )
    except requests.RequestException as exc:
        raise YouTubeError(f"Could not reach YouTube oEmbed: {exc}", status_code=502) from exc

    if resp.status_code in {401, 403, 404}:
        raise YouTubeError(
            "That YouTube video appears private, unavailable, or non-embeddable.",
            status_code=404,
        )
    if resp.status_code >= 400:
        raise YouTubeError(f"YouTube oEmbed returned HTTP {resp.status_code}.", status_code=502)

    data = resp.json()
    return {
        "youtube_id": youtube_id,
        "title": str(data.get("title") or f"YouTube Video ({youtube_id})").strip()[:200],
        "channel": str(data.get("author_name") or "").strip()[:120],
        "thumbnail_url": str(
            data.get("thumbnail_url") or f"https://i.ytimg.com/vi/{youtube_id}/hqdefault.jpg"
        ).strip()[:300],
        "duration_sec": 0,
    }


class YouTubeCurator:
    def __init__(self, settings: Settings, *, timeout_seconds: float = 60.0) -> None:
        self.settings = settings
        self.timeout_seconds = timeout_seconds

    def fetch_video_metadata(self, youtube_id: str) -> dict[str, Any]:
        """Fetch verified metadata via YouTube Data API v3 when available, else zero-key oEmbed."""
        yt_key = self.settings.youtube_api_key.strip()
        if not yt_key:
            return fetch_youtube_oembed(youtube_id)

        try:
            resp = requests.get(
                "https://www.googleapis.com/youtube/v3/videos",
                params={
                    "part": "snippet,contentDetails,status",
                    "id": youtube_id,
                    "key": yt_key,
                },
                timeout=12.0,
            )
            if resp.status_code == 200:
                items = (resp.json() or {}).get("items") or []
                if not items:
                    raise YouTubeError("YouTube video not found or private.", status_code=404)
                item = items[0]
                status = item.get("status") or {}
                if status.get("privacyStatus") not in {None, "public"}:
                    raise YouTubeError("Only public YouTube videos can be analyzed.", status_code=400)
                if status.get("embeddable") is False:
                    raise YouTubeError("This video disables embedding.", status_code=400)
                snip = item.get("snippet") or {}
                thumbs = snip.get("thumbnails") or {}
                thumb = (
                    (thumbs.get("high") or thumbs.get("medium") or thumbs.get("default") or {}).get("url")
                    or f"https://i.ytimg.com/vi/{youtube_id}/hqdefault.jpg"
                )
                return {
                    "youtube_id": youtube_id,
                    "title": str(snip.get("title") or "").strip()[:200],
                    "channel": str(snip.get("channelTitle") or "").strip()[:120],
                    "thumbnail_url": str(thumb)[:300],
                    "duration_sec": parse_iso8601_duration((item.get("contentDetails") or {}).get("duration")),
                }
        except YouTubeError:
            raise
        except requests.RequestException:
            pass
        return fetch_youtube_oembed(youtube_id)

    def search_curated_videos(
        self,
        *,
        query: str,
        relevance_language: str = "es",
        region_code: str = "ES",
        duration_bucket: str = "medium",
        max_results: int = 12,
        min_sec: int = 90,
        max_sec: int = 1080,
    ) -> list[dict[str, Any]]:
        """Read-only YouTube Data API v3 search (~101 quota units total) filtered for study-friendly clips."""
        yt_key = self.settings.youtube_api_key.strip()
        if not yt_key:
            raise YouTubeError(
                "Curated YouTube search requires YOUTUBE_API_KEY in .env (you can still paste any YouTube URL below!).",
                status_code=503,
            )

        clean_query = query.strip()[:160]
        if not clean_query:
            raise YouTubeError("Provide a search topic or query.", status_code=400)

        dur = duration_bucket if duration_bucket in {"short", "medium", "any"} else "medium"
        params: dict[str, Any] = {
            "part": "snippet",
            "type": "video",
            "videoEmbeddable": "true",
            "safeSearch": "moderate",
            "maxResults": max(3, min(20, int(max_results))),
            "q": clean_query,
            "key": yt_key,
        }
        if dur != "any":
            params["videoDuration"] = dur
        if relevance_language:
            params["relevanceLanguage"] = relevance_language.strip().lower()[:5]
        if region_code:
            params["regionCode"] = region_code.strip().upper()[:2]

        try:
            s_resp = requests.get(
                "https://www.googleapis.com/youtube/v3/search",
                params=params,
                timeout=15.0,
            )
        except requests.RequestException as exc:
            raise YouTubeError(f"YouTube search request failed: {exc}", status_code=502) from exc

        if s_resp.status_code >= 400:
            detail = s_resp.text[:240].strip()
            raise YouTubeError(f"YouTube API error ({s_resp.status_code}): {detail}", status_code=502)

        s_items = (s_resp.json() or {}).get("items") or []
        ids = [
            str((it.get("id") or {}).get("videoId") or "").strip()
            for it in s_items
            if isinstance(it, dict)
        ]
        ids = [i for i in ids if YOUTUBE_ID_RE.match(i)]
        if not ids:
            return []

        # Single batched videos.list call (1 quota unit for up to 50 IDs!)
        try:
            v_resp = requests.get(
                "https://www.googleapis.com/youtube/v3/videos",
                params={
                    "part": "snippet,contentDetails,status,statistics",
                    "id": ",".join(ids),
                    "key": yt_key,
                },
                timeout=15.0,
            )
        except requests.RequestException as exc:
            raise YouTubeError(f"YouTube metadata fetch failed: {exc}", status_code=502) from exc

        if v_resp.status_code >= 400:
            raise YouTubeError(f"YouTube metadata error ({v_resp.status_code}).", status_code=502)

        results: list[dict[str, Any]] = []
        for item in (v_resp.json() or {}).get("items") or []:
            yt_id = str(item.get("id") or "")
            status = item.get("status") or {}
            if status.get("privacyStatus") not in {None, "public"}:
                continue
            if status.get("embeddable") is False:
                continue
            dur_sec = parse_iso8601_duration((item.get("contentDetails") or {}).get("duration"))
            if dur_sec and (dur_sec < min_sec or dur_sec > max_sec):
                continue
            snip = item.get("snippet") or {}
            thumbs = snip.get("thumbnails") or {}
            thumb = (
                (thumbs.get("high") or thumbs.get("medium") or thumbs.get("default") or {}).get("url")
                or f"https://i.ytimg.com/vi/{yt_id}/hqdefault.jpg"
            )
            stats = item.get("statistics") or {}
            results.append(
                {
                    "youtube_id": yt_id,
                    "title": str(snip.get("title") or "").strip()[:200],
                    "channel": str(snip.get("channelTitle") or "").strip()[:120],
                    "duration_sec": dur_sec,
                    "thumbnail_url": str(thumb)[:300],
                    "has_captions": (item.get("contentDetails") or {}).get("caption") == "true",
                    "view_count": int(stats.get("viewCount") or 0),
                }
            )
        return results

    def analyze_video_with_gemini(
        self,
        *,
        youtube_id: str,
        profile: dict[str, Any],
        already_analyzed_sec_today: int = 0,
        video_duration_sec: int = 0,
    ) -> dict[str, Any]:
        """Pass a public YouTube URL natively to Gemini for timestamped study phrases & dialect notes."""
        api_key = self.settings.gemini_api_key.strip()
        if not api_key:
            raise YouTubeError(
                "Video study breakdown requires GEMINI_API_KEY in apps/language-lab/.env.",
                status_code=503,
            )

        est_sec = video_duration_sec if video_duration_sec > 0 else 360
        if already_analyzed_sec_today + est_sec > DAILY_YOUTUBE_ANALYSIS_CAP_SEC:
            raise YouTubeError(
                "Daily YouTube video analysis safety cap reached (staying safely under Gemini API's 8h/day limit). Try again tomorrow!",
                status_code=429,
            )

        spoken = _dialect_label(str(profile.get("spoken_dialect") or "es-MX"))
        listening = _dialect_label(str(profile.get("listening_dialect") or "es-ES"))
        secondary = str(profile.get("secondary_lang") or "").strip()
        cefr = str(profile.get("cefr_level") or "A2")
        goal = str(profile.get("goal_title") or "travel fluency")

        extra_note = ""
        if str(profile.get("spoken_dialect") or "").startswith("es-MX") and str(
            profile.get("listening_dialect") or ""
        ).startswith("es-ES"):
            extra_note = (
                "- Highlight any Spain vs. Mexican Spanish vocabulary differences, vosotros forms, "
                "casual Spain fillers (vale/venga/pues nada), and any Catalan signs/words seen or heard.\n"
            )

        prompt = (
            f"Analyze this YouTube video as a practical study lesson for a {cefr} learner.\n"
            f"- Learner's spoken dialect: {spoken}\n"
            f"- Listening target: {listening}\n"
            f"- Secondary survival language: {secondary or 'none'}\n"
            f"- Goal: {goal}\n\n"
            "Instructions:\n"
            "- Listen directly to the spoken audio stream (do not rely solely on captions).\n"
            "- Extract 5 to 8 high-value, natural everyday phrases spoken in the video with accurate "
            "`start_sec` and `end_sec` timestamps (each clip 2–8 seconds long so the learner can A-B loop shadow it).\n"
            f"{extra_note}"
            "- Provide 2 short listening comprehension questions with answers."
        )

        model = self.settings.youtube_breakdown_model
        video_part: dict[str, Any] = {
            "file_data": {"file_uri": f"https://www.youtube.com/watch?v={youtube_id}"}
        }
        # Cap analysis window at first 10 min for very long videos to protect token budget
        if video_duration_sec > 660:
            video_part["video_metadata"] = {"start_offset": "0s", "end_offset": "600s"}

        url = f"{GEMINI_API_BASE}/{model}:generateContent"
        try:
            resp = requests.post(
                url,
                headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                json={
                    "contents": [{"role": "user", "parts": [video_part, {"text": prompt}]}],
                    "generationConfig": {
                        "temperature": 0.25,
                        "responseMimeType": "application/json",
                        "responseSchema": _BREAKDOWN_SCHEMA,
                        "thinkingConfig": {"thinkingLevel": "LOW"},
                    },
                },
                timeout=self.timeout_seconds,
            )
        except requests.RequestException as exc:
            raise YouTubeError(f"Gemini video breakdown request failed: {exc}", status_code=502) from exc

        if resp.status_code >= 400:
            detail = resp.text[:260].strip()
            raise YouTubeError(f"Gemini video breakdown error ({resp.status_code}): {detail}", status_code=502)

        resp_json = resp.json()
        parsed = _extract_json_text(resp_json)

        phrases: list[dict[str, Any]] = []
        for idx, item in enumerate((parsed.get("key_phrases") or [])[:10], start=1):
            if not isinstance(item, dict):
                continue
            phrase = str(item.get("phrase") or "").strip()[:280]
            meaning = str(item.get("meaning") or "").strip()[:280]
            if not phrase or not meaning:
                continue
            start_s = max(0, int(item.get("start_sec") or 0))
            end_s = max(start_s + 2, int(item.get("end_sec") or (start_s + 5)))
            ctype = str(item.get("card_type") or "speak").strip().lower()
            if ctype not in {"speak", "listen", "recall", "cloze"}:
                ctype = "speak"
            phrases.append(
                {
                    "id": f"kp_{idx}",
                    "start_sec": start_s,
                    "end_sec": end_s,
                    "timestamp": format_timestamp(start_s),
                    "phrase": phrase,
                    "meaning": meaning,
                    "note": str(item.get("note") or "").strip()[:300],
                    "card_type": ctype,
                }
            )

        checks: list[dict[str, str]] = []
        for item in (parsed.get("comprehension_checks") or [])[:4]:
            if isinstance(item, dict) and item.get("question") and item.get("answer"):
                checks.append(
                    {
                        "question": str(item["question"]).strip()[:240],
                        "answer": str(item["answer"]).strip()[:280],
                    }
                )

        pace = str(parsed.get("speech_pace") or "moderate").strip().lower()
        if pace not in {"slow", "moderate", "fast"}:
            pace = "moderate"
        cefr_est = str(parsed.get("cefr_estimate") or "B1").strip().upper()
        if cefr_est not in {"A1", "A2", "B1", "B2", "C1"}:
            cefr_est = "B1"

        breakdown = {
            "summary": str(parsed.get("summary") or "").strip()[:600],
            "speech_pace": pace,
            "dialect_tag": str(parsed.get("dialect_tag") or "").strip()[:40],
            "cefr_estimate": cefr_est,
            "dialect_notes": [str(n).strip()[:240] for n in (parsed.get("dialect_notes") or []) if str(n).strip()][:4],
            "key_phrases": phrases,
            "comprehension_checks": checks,
            "model_used": model,
        }
        return {
            "breakdown": breakdown,
            "usage": _extract_usage(resp_json),
            "model_used": model,
        }
