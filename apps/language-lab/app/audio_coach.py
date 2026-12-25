"""Direct Gemini API native-audio accent coach, placement evaluator, and cached TTS."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import logging
import re
import wave
from pathlib import Path
from typing import Any

import requests

from app.config import Settings

logger = logging.getLogger("language_lab.audio_coach")

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
MAX_AUDIO_BYTES = 6 * 1024 * 1024  # 6 MiB (~60s mobile recording)

SUPPORTED_AUDIO_MIMES: frozenset[str] = frozenset(
    {
        "audio/mp4",
        "audio/m4a",
        "audio/x-m4a",
        "audio/aac",
        "audio/webm",
        "audio/ogg",
        "audio/opus",
        "audio/wav",
        "audio/x-wav",
        "audio/mpeg",
        "audio/mp3",
        "audio/flac",
    }
)

MIME_TO_EXT: dict[str, str] = {
    "audio/mp4": ".m4a",
    "audio/m4a": ".m4a",
    "audio/x-m4a": ".m4a",
    "audio/aac": ".aac",
    "audio/webm": ".webm",
    "audio/ogg": ".ogg",
    "audio/opus": ".opus",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/flac": ".flac",
}

VALID_INTELLIGIBILITY: tuple[str, ...] = (
    "clear_natural",
    "understood_with_accent",
    "needs_effort",
    "likely_misheard",
)

DIALECT_LABELS: dict[str, str] = {
    "es-MX": "Mexican / neutral Latin American Spanish",
    "es-ES": "Spain (Barcelona / Castilian) Spanish",
    "es-419": "Latin American Spanish",
    "ca": "Catalan (Barcelona)",
    "fr-FR": "Metropolitan French (Paris)",
    "ja-JP": "Standard Tokyo Japanese",
    "it-IT": "Standard Italian",
    "de-DE": "Standard German",
    "pt-BR": "Brazilian Portuguese",
}

_BLIND_LISTEN_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "heard_verbatim": {
            "type": "STRING",
            "description": (
                "Strict acoustic transcription of what the speaker actually sounded like they said, "
                "without autocorrecting mispronounced words into guessed intended words."
            ),
        },
        "first_listen_clarity": {
            "type": "STRING",
            "enum": ["immediate", "minor_effort", "hard", "unintelligible"],
        },
        "ambiguous_spans": {
            "type": "ARRAY",
            "items": {"type": "STRING"},
            "description": "Up to 3 short spans that sounded blurry or like a different word.",
        },
        "acoustic_notes": {
            "type": "STRING",
            "description": "Brief objective acoustic observations (vowels, consonants, rhythm, stress).",
        },
    },
    "required": ["heard_verbatim", "first_listen_clarity", "ambiguous_spans", "acoustic_notes"],
}

_COACH_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "intelligibility": {
            "type": "STRING",
            "enum": list(VALID_INTELLIGIBILITY),
        },
        "headline": {
            "type": "STRING",
            "description": "One crisp mobile-friendly sentence summarizing how understandable this was.",
        },
        "blind_heard": {
            "type": "STRING",
            "description": "What a native listener actually heard acoustically.",
        },
        "fixes": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "sound": {"type": "STRING", "description": "Short label of the sound or stress target."},
                    "what_happened": {"type": "STRING", "description": "What the audio sounded like."},
                    "how_to_fix": {"type": "STRING", "description": "Concrete mouth/tongue/airflow/stress cue."},
                },
                "required": ["sound", "what_happened", "how_to_fix"],
            },
            "description": "At most 2 highest-impact pronunciation or stress fixes (0 if already clear & natural).",
        },
        "natural_alt": {
            "type": "STRING",
            "description": "Optional 1-line tip for how a local at the destination would phrase it naturally, or empty string.",
        },
        "trouble_tags": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "tag": {"type": "STRING", "description": "Short snake_case key e.g. single_tap_r, pure_vowels, word_stress."},
                    "label": {"type": "STRING", "description": "Readable short name e.g. Single-tap R vs L."},
                    "category": {"type": "STRING", "enum": ["accent", "grammar", "listening"]},
                    "tip": {"type": "STRING", "description": "One-sentence reminder for future drills."},
                },
                "required": ["tag", "label", "category", "tip"],
            },
        },
    },
    "required": ["intelligibility", "headline", "blind_heard", "fixes", "natural_alt", "trouble_tags"],
}

_PLACEMENT_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "cefr_level": {"type": "STRING", "enum": ["A1", "A2", "B1", "B2", "C1"]},
        "summary": {"type": "STRING"},
        "strengths": {"type": "ARRAY", "items": {"type": "STRING"}},
        "focus_areas": {"type": "ARRAY", "items": {"type": "STRING"}},
        "recommended_daily_new": {"type": "INTEGER"},
    },
    "required": ["cefr_level", "summary", "strengths", "focus_areas", "recommended_daily_new"],
}


class AudioCoachError(Exception):
    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def normalize_audio_mime(raw_mime: str | None) -> str:
    base = (raw_mime or "").split(";", 1)[0].strip().lower()
    if base == "audio/x-m4a" or base == "audio/m4a":
        return "audio/mp4"
    if base == "audio/x-wav":
        return "audio/wav"
    if base == "audio/mp3":
        return "audio/mpeg"
    return base


def _extract_usage(resp_json: dict[str, Any]) -> dict[str, int]:
    meta = resp_json.get("usageMetadata") or {}
    return {
        "input_tokens": int(meta.get("promptTokenCount") or 0),
        "output_tokens": int(meta.get("candidatesTokenCount") or 0)
        + int(meta.get("thoughtsTokenCount") or 0),
        "cached_tokens": int(meta.get("cachedContentTokenCount") or 0),
    }


def _sum_usage(a: dict[str, int], b: dict[str, int]) -> dict[str, int]:
    return {
        "input_tokens": a.get("input_tokens", 0) + b.get("input_tokens", 0),
        "output_tokens": a.get("output_tokens", 0) + b.get("output_tokens", 0),
        "cached_tokens": a.get("cached_tokens", 0) + b.get("cached_tokens", 0),
    }


def _extract_json_text(resp_json: dict[str, Any]) -> dict[str, Any]:
    candidates = resp_json.get("candidates") or []
    if not candidates:
        raise AudioCoachError("Model returned no candidates.", status_code=502)
    parts = ((candidates[0] or {}).get("content") or {}).get("parts") or []
    text = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict) and not p.get("thought"))
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise AudioCoachError("Model returned malformed JSON.", status_code=502) from exc
    if not isinstance(parsed, dict):
        raise AudioCoachError("Model returned non-object JSON.", status_code=502)
    return parsed


def _suggested_grade(intelligibility: str) -> int:
    return {
        "clear_natural": 4,
        "understood_with_accent": 3,
        "needs_effort": 2,
        "likely_misheard": 1,
    }.get(intelligibility, 3)


def _dialect_label(code: str) -> str:
    return DIALECT_LABELS.get(code, code or "the target language")


def _normalize_coach_payload(raw: dict[str, Any], *, fallback_blind: str = "") -> dict[str, Any]:
    intel = str(raw.get("intelligibility") or "understood_with_accent").strip().lower()
    if intel not in VALID_INTELLIGIBILITY:
        intel = "understood_with_accent"

    fixes_out: list[dict[str, str]] = []
    for item in (raw.get("fixes") or [])[:2]:
        if not isinstance(item, dict):
            continue
        sound = str(item.get("sound") or "").strip()[:80]
        what = str(item.get("what_happened") or "").strip()[:220]
        how = str(item.get("how_to_fix") or "").strip()[:260]
        if sound or how:
            fixes_out.append({"sound": sound, "what_happened": what, "how_to_fix": how})

    tags_out: list[dict[str, str]] = []
    for item in (raw.get("trouble_tags") or [])[:3]:
        if not isinstance(item, dict):
            continue
        tag = re.sub(r"[^a-z0-9_]+", "_", str(item.get("tag") or "").strip().lower()).strip("_")[:50]
        if not tag:
            continue
        cat = str(item.get("category") or "accent").strip().lower()
        if cat not in {"accent", "grammar", "listening"}:
            cat = "accent"
        tags_out.append(
            {
                "tag": tag,
                "label": str(item.get("label") or tag.replace("_", " ").title()).strip()[:90],
                "category": cat,
                "tip": str(item.get("tip") or "").strip()[:240],
            }
        )

    return {
        "intelligibility": intel,
        "headline": str(raw.get("headline") or "").strip()[:280]
        or "Understandable overall — see the notes below.",
        "blind_heard": str(raw.get("blind_heard") or fallback_blind or "").strip()[:500],
        "fixes": fixes_out,
        "natural_alt": str(raw.get("natural_alt") or "").strip()[:360],
        "trouble_tags": tags_out,
        "suggested_fsrs_grade": _suggested_grade(intel),
    }


class GeminiAudioCoach:
    """Direct Gemini API client for two-pass Neon accent evaluation, fast checks, and placement."""

    def __init__(self, settings: Settings, *, timeout_seconds: float = 45.0) -> None:
        self.settings = settings
        self.timeout_seconds = timeout_seconds
        self._session = requests.Session()

    def _post_gemini(
        self,
        *,
        model: str,
        parts: list[dict[str, Any]],
        response_schema: dict[str, Any] | None = None,
        thinking_level: str = "",
        extra_gen_cfg: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        api_key = self.settings.gemini_api_key.strip()
        if not api_key:
            raise AudioCoachError(
                "Accent evaluation requires GEMINI_API_KEY in apps/language-lab/.env.",
                status_code=503,
            )

        gen_cfg: dict[str, Any] = {"temperature": 0.2}
        if response_schema is not None:
            gen_cfg["responseMimeType"] = "application/json"
            gen_cfg["responseSchema"] = response_schema
        if thinking_level:
            gen_cfg["thinkingConfig"] = {"thinkingLevel": thinking_level.upper()}
        if extra_gen_cfg:
            gen_cfg.update(extra_gen_cfg)

        url = f"{GEMINI_API_BASE}/{model}:generateContent"
        try:
            resp = self._session.post(
                url,
                headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                json={"contents": [{"role": "user", "parts": parts}], "generationConfig": gen_cfg},
                timeout=self.timeout_seconds,
            )
        except requests.RequestException as exc:
            raise AudioCoachError(f"Could not reach Gemini API: {exc}", status_code=502) from exc

        if resp.status_code >= 400:
            detail = resp.text[:260].strip()
            raise AudioCoachError(
                f"Gemini API error ({resp.status_code}): {detail or 'request rejected'}",
                status_code=502,
            )
        try:
            return resp.json()
        except ValueError as exc:
            raise AudioCoachError("Invalid JSON response from Gemini API.", status_code=502) from exc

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
        if not raw_bytes:
            raise AudioCoachError("Recording is empty. Hold or tap Record and speak clearly.", status_code=400)
        if len(raw_bytes) > MAX_AUDIO_BYTES:
            raise AudioCoachError("Recording exceeds 6 MiB limit (keep clips under ~60 seconds).", status_code=400)

        clean_mime = normalize_audio_mime(mime_type)
        if clean_mime not in SUPPORTED_AUDIO_MIMES:
            raise AudioCoachError(
                f"Unsupported audio format '{mime_type or 'unknown'}'.",
                status_code=400,
            )

        encoded_audio = base64.b64encode(raw_bytes).decode("ascii")
        audio_part = {"inline_data": {"mime_type": clean_mime, "data": encoded_audio}}

        spoken_dialect = _dialect_label(str(profile.get("spoken_dialect") or "es-MX"))
        listening_dialect = _dialect_label(str(profile.get("listening_dialect") or "es-ES"))
        secondary_lang = str(profile.get("secondary_lang") or "").strip()
        goal_title = str(profile.get("goal_title") or "").strip()
        profile_notes = str(profile.get("notes") or "").strip()

        dialect_guardrail = ""
        if str(profile.get("spoken_dialect") or "").startswith("es-MX") and str(
            profile.get("listening_dialect") or ""
        ).startswith("es-ES"):
            dialect_guardrail = (
                "- CRITICAL DIALECT RULE: This learner speaks Mexican/neutral Latin American Spanish while "
                "visiting Spain/Barcelona. NEVER penalize seseo (pronouncing c/z as /s/) or ustedes. "
                "Evaluate whether a local in Barcelona would comfortably understand them, and focus strictly "
                "on clarity, English accent bleed-through (diphthongized vowels, aspirated p/t/k, tapped r vs l/d, "
                "rolled rr, word stress), and natural phrasing.\n"
            )

        secondary_hint = (
            f" (may include brief {_dialect_label(secondary_lang)} greetings)"
            if secondary_lang
            else ""
        )

        clean_mode = "fast" if mode == "fast" else "neon"
        if clean_mode == "fast":
            model = self.settings.fast_accent_model
            fast_prompt = (
                f"You are an honest, practical pronunciation & intelligibility coach for {spoken_dialect}{secondary_hint}.\n"
                f"Goal context: {goal_title or listening_dialect}.\n"
                f"Prompt given to learner: {prompt_text or '(free practice)'}\n"
                f"Target phrase (if any): {target_text or '(open response)'}\n"
                f"{dialect_guardrail}"
                "Rules:\n"
                "- First listen strictly acoustically and report what you actually heard in `blind_heard` "
                "(do NOT autocorrect blurry words).\n"
                "- Grade real-world intelligibility honestly: `clear_natural`, `understood_with_accent`, "
                "`needs_effort`, or `likely_misheard`.\n"
                "- Give at most 2 concrete, actionable mouth/tongue/stress fixes (0 if already clear).\n"
                "- If phrasing could sound more natural locally, add a 1-line `natural_alt`.\n"
                "- Emit 0–2 normalized `trouble_tags` only for genuine issues observed in this clip."
            )
            resp_json = self._post_gemini(
                model=model,
                parts=[audio_part, {"text": fast_prompt}],
                response_schema=_COACH_SCHEMA,
                thinking_level="LOW",
            )
            parsed = _extract_json_text(resp_json)
            result = _normalize_coach_payload(parsed)
            return {
                **result,
                "model_used": model,
                "eval_mode": "fast",
                "passes": 1,
                "usage": _extract_usage(resp_json),
            }

        # ── Two-Pass Evaluation (Fast Blind Ear -> Gemini Neon Dialect Coach) ──
        blind_model = self.settings.fast_accent_model or self.settings.accent_model
        coach_model = self.settings.accent_model

        # Pass 1: Strict Blind Acoustic Listen (NO target phrase or prompt sent!)
        blind_prompt = (
            f"You are a blind acoustic transcriber for {spoken_dialect}{secondary_hint}.\n"
            "You have NOT been told what the speaker tried to say.\n"
            "Rules:\n"
            "- Transcribe strictly what you actually hear acoustically in `heard_verbatim`.\n"
            "- If a word sounded like a different word or was blurry, write what it actually sounded like — "
            "do NOT silently autocorrect it.\n"
            "- List up to 3 `ambiguous_spans` where a native listener might hesitate or mishear.\n"
            "- Rate `first_listen_clarity` honestly (`immediate`, `minor_effort`, `hard`, `unintelligible`).\n"
            "- Briefly note objective vowel, consonant, rhythm, or stress observations in `acoustic_notes`."
        )
        p1_resp = self._post_gemini(
            model=blind_model,
            parts=[audio_part, {"text": blind_prompt}],
            response_schema=_BLIND_LISTEN_SCHEMA,
            thinking_level="LOW",
        )
        p1_data = _extract_json_text(p1_resp)
        usage_p1 = _extract_usage(p1_resp)

        # Pass 2: Dialect-Aware Coaching comparing Blind Hearing vs Target
        coach_thinking = "MEDIUM" if duration_sec >= 15.0 else "LOW"
        coach_prompt = (
            f"You are a warm, direct, expert pronunciation & intelligibility coach for {spoken_dialect}.\n"
            f"Destination / listening environment: {listening_dialect}. Goal: {goal_title or 'travel fluency'}.\n"
            f"Learner notes: {profile_notes or 'None'}\n\n"
            f"## Pass 1 — Blind Native-Ear Hearing (captured WITHOUT knowing the intended phrase)\n"
            f"- Heard verbatim: {p1_data.get('heard_verbatim', '')}\n"
            f"- First-listen clarity: {p1_data.get('first_listen_clarity', '')}\n"
            f"- Ambiguous spans: {json.dumps(p1_data.get('ambiguous_spans') or [], ensure_ascii=False)}\n"
            f"- Acoustic notes: {p1_data.get('acoustic_notes', '')}\n\n"
            f"## Intended Task\n"
            f"- Prompt: {prompt_text or '(free speaking practice)'}\n"
            f"- Reference phrase (if any): {target_text or '(open-ended response)'}\n\n"
            "## Coaching Rubric\n"
            f"{dialect_guardrail}"
            "- Be honest, never sycophantic: if Pass 1 misheard a key word or needed effort, reflect that "
            "honestly in `intelligibility`.\n"
            "- `clear_natural`: Easily understood on first try with clean vowels/stress and natural rhythm.\n"
            "- `understood_with_accent`: A local understands immediately on first try; noticeable foreign accent "
            "or minor vowel/consonant drift that does not block meaning.\n"
            "- `needs_effort`: Understandable with context, but a listener in a noisy café might pause or ask to repeat.\n"
            "- `likely_misheard`: Key word sounded like another word or broke intelligibility.\n"
            "- Echo the Pass 1 acoustic transcript in `blind_heard`.\n"
            "- Give AT MOST 2 highest-impact fixes (`fixes`) with concrete mouth/tongue/stress instructions.\n"
            "- Add `natural_alt` if a local at the destination would phrase it more idiomatically (else empty string).\n"
            "- Emit 0–3 normalized `trouble_tags` (e.g. `pure_vowels`, `single_tap_r`, `rolled_rr`, `word_stress`, "
            "`aspirated_stops`, `spain_vocab`) only for genuine patterns heard in this recording."
        )
        p2_resp = self._post_gemini(
            model=coach_model,
            parts=[audio_part, {"text": coach_prompt}],
            response_schema=_COACH_SCHEMA,
            thinking_level=coach_thinking,
        )
        p2_data = _extract_json_text(p2_resp)
        usage_p2 = _extract_usage(p2_resp)

        result = _normalize_coach_payload(
            p2_data,
            fallback_blind=str(p1_data.get("heard_verbatim") or ""),
        )
        return {
            **result,
            "first_listen_clarity": str(p1_data.get("first_listen_clarity") or ""),
            "ambiguous_spans": list(p1_data.get("ambiguous_spans") or [])[:3],
            "model_used": coach_model,
            "eval_mode": "neon",
            "passes": 2,
            "usage": _sum_usage(usage_p1, usage_p2),
        }

    def evaluate_placement(
        self,
        *,
        profile: dict[str, Any],
        responses: list[dict[str, Any]],
    ) -> dict[str, Any]:
        model = self.settings.accent_model
        prompt = (
            "Evaluate this brief language placement diagnostic and estimate the learner's active CEFR level.\n"
            f"Profile: target={profile.get('target_lang')}, spoken={profile.get('spoken_dialect')}, "
            f"listening={profile.get('listening_dialect')}, goal={profile.get('goal_title')}\n"
            f"Responses:\n{json.dumps(responses, ensure_ascii=False, indent=2)}\n\n"
            "Rules:\n"
            "- Calibrate realistically for a false beginner (don't drop them to A1 if they already handle everyday phrases).\n"
            "- Return `cefr_level` (A1–C1), a 2-sentence `summary`, 2–3 `strengths`, 2–3 `focus_areas`, "
            "and `recommended_daily_new` (between 8 and 18)."
        )
        resp_json = self._post_gemini(
            model=model,
            parts=[{"text": prompt}],
            response_schema=_PLACEMENT_SCHEMA,
            thinking_level="LOW",
        )
        parsed = _extract_json_text(resp_json)
        return {
            "cefr_level": str(parsed.get("cefr_level") or "A2").upper(),
            "summary": str(parsed.get("summary") or "").strip()[:500],
            "strengths": [str(x).strip()[:120] for x in (parsed.get("strengths") or []) if str(x).strip()][:4],
            "focus_areas": [str(x).strip()[:120] for x in (parsed.get("focus_areas") or []) if str(x).strip()][:4],
            "recommended_daily_new": max(5, min(25, int(parsed.get("recommended_daily_new") or 12))),
            "model_used": model,
            "usage": _extract_usage(resp_json),
        }


def _wrap_pcm_as_wav(pcm_bytes: bytes, *, sample_rate: int = 24000, channels: int = 1, sample_width: int = 2) -> bytes:
    if pcm_bytes[:4] == b"RIFF":
        return pcm_bytes
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(sample_width)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


class GeminiTTSClient:
    """On-demand cached native TTS using Gemini Flash TTS models."""

    VOICE_BY_DIALECT: dict[str, str] = {
        "es-ES": "Kore",
        "es-MX": "Aoede",
        "ca": "Leda",
        "fr-FR": "Aoede",
        "ja-JP": "Kore",
    }

    def __init__(self, settings: Settings, *, timeout_seconds: float = 35.0) -> None:
        self.settings = settings
        self.timeout_seconds = timeout_seconds
        self._session = requests.Session()

    def cache_path(self, user_id: str, text: str, voice_dialect: str, speed: str) -> Path:
        key = hashlib.sha256(
            f"{self.settings.tts_model}|{voice_dialect}|{speed}|{text.strip()}".encode()
        ).hexdigest()[:24]
        return self.settings.user_tts_dir(user_id) / f"{key}.wav"

    def synthesize_or_get_cached(
        self,
        *,
        user_id: str,
        text: str,
        voice_dialect: str = "es-MX",
        speed: str = "normal",
    ) -> tuple[Path, bool, dict[str, int]]:
        clean_text = text.strip()[:450]
        if not clean_text:
            raise AudioCoachError("Nothing to speak for this card.", status_code=400)
        clean_speed = "slow" if speed == "slow" else "normal"
        target_path = self.cache_path(user_id, clean_text, voice_dialect, clean_speed)
        if target_path.is_file() and target_path.stat().st_size > 100:
            return target_path, True, {}

        api_key = self.settings.gemini_api_key.strip()
        if not api_key:
            raise AudioCoachError(
                "Native TTS requires GEMINI_API_KEY in apps/language-lab/.env.",
                status_code=503,
            )

        dialect_desc = _dialect_label(voice_dialect)
        pace_desc = (
            "slow, clear, learner-friendly articulation with clean syllables"
            if clean_speed == "slow"
            else "natural everyday conversational native speed"
        )
        voice_name = self.VOICE_BY_DIALECT.get(voice_dialect, "Aoede")
        prompt = (
            f"Read ONLY the exact text below aloud in {dialect_desc} at {pace_desc}. "
            "Do not add any commentary, translation, or extra words.\n\n"
            f"{clean_text}"
        )

        url = f"{GEMINI_API_BASE}/{self.settings.tts_model}:generateContent"
        payload = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "voiceConfig": {
                        "prebuiltVoiceConfig": {"voiceName": voice_name},
                    }
                },
            },
        }
        try:
            resp = self._session.post(
                url,
                headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                json=payload,
                timeout=self.timeout_seconds,
            )
        except requests.RequestException as exc:
            raise AudioCoachError(f"Could not reach Gemini TTS API: {exc}", status_code=502) from exc

        if resp.status_code >= 400:
            raise AudioCoachError(
                f"Gemini TTS error ({resp.status_code}): {resp.text[:220].strip()}",
                status_code=502,
            )

        data = resp.json()
        candidates = data.get("candidates") or []
        audio_b64 = ""
        mime = ""
        for cand in candidates:
            for part in ((cand or {}).get("content") or {}).get("parts") or []:
                inline = part.get("inlineData") or part.get("inline_data")
                if isinstance(inline, dict) and inline.get("data"):
                    audio_b64 = str(inline["data"])
                    mime = str(inline.get("mimeType") or inline.get("mime_type") or "")
                    break
            if audio_b64:
                break

        if not audio_b64:
            raise AudioCoachError("TTS model did not return audio data.", status_code=502)

        raw = base64.b64decode(audio_b64)
        sample_rate = 24000
        m = re.search(r"rate=(\d+)", mime)
        if m:
            sample_rate = max(8000, min(48000, int(m.group(1))))
        wav_bytes = _wrap_pcm_as_wav(raw, sample_rate=sample_rate)

        tmp_path = target_path.with_suffix(".tmp")
        tmp_path.write_bytes(wav_bytes)
        tmp_path.replace(target_path)
        return target_path, False, _extract_usage(data)
