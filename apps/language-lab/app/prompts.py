from __future__ import annotations

import json
import re
import uuid
from pathlib import Path
from typing import Any

PROPOSAL_FENCE_TAG = "language-proposal"
_PROPOSAL_FENCE_RE = re.compile(
    r"```language-proposal[ \t]*(?:\r?\n|(?=\{))(.*?)```",
    re.DOTALL | re.IGNORECASE,
)


class StreamingProposalSanitizer:
    """Strips ```language-proposal ... ``` blocks and partial opening fences from live SSE streams."""

    _TITLE_RE = re.compile(r'"title"\s*:\s*"((?:[^"\\]|\\.){1,120})"')

    def __init__(self, fence_tag: str = PROPOSAL_FENCE_TAG) -> None:
        self.fence_tag = fence_tag.strip().lower()
        self._marker = f"```{self.fence_tag}"
        escaped = re.escape(self.fence_tag)
        self._complete_re = re.compile(
            rf"```{escaped}(?:[ \t]*(?:\r?\n|\{{))[\s\S]*?```",
            re.IGNORECASE,
        )
        self._open_re = re.compile(
            rf"```{escaped}(?:[ \t]*(?:\r?\n|\{{|$))",
            re.IGNORECASE,
        )
        self._raw = ""
        self._emitted_len = 0
        self._last_event: tuple[bool, int, tuple[str, ...]] = (False, 0, ())

    @classmethod
    def _peek_title(cls, block: str) -> str:
        m = cls._TITLE_RE.search(block)
        if not m:
            return ""
        try:
            return str(json.loads(f'"{m.group(1)}"')).strip()
        except json.JSONDecodeError:
            return m.group(1).strip()

    def _sanitize(self, *, is_final: bool = False) -> tuple[str, dict[str, Any] | None]:
        titles: list[str] = []
        pending = 0
        building = False

        def _strip_complete(match: re.Match[str]) -> str:
            nonlocal pending
            pending += 1
            t = self._peek_title(match.group(0))
            if t:
                titles.append(t)
            return ""

        cleaned = self._complete_re.sub(_strip_complete, self._raw)
        open_m = self._open_re.search(cleaned)
        if open_m:
            tail = cleaned[open_m.start() :]
            t = self._peek_title(tail)
            if t:
                titles.append(t)
            cleaned = cleaned[: open_m.start()]
            building = True
            pending += 1
        elif not is_final:
            lower = cleaned.lower()
            max_len = min(len(self._marker), len(cleaned))
            for k in range(max_len, 0, -1):
                if self._marker.startswith(lower[-k:]):
                    cleaned = cleaned[: len(cleaned) - k]
                    if k >= min(6, len(self._marker)):
                        building = True
                    break

        ev_sig = (building or pending > 0, pending, tuple(titles))
        proposal_event: dict[str, Any] | None = None
        if ev_sig != self._last_event:
            prev_active = self._last_event[0]
            self._last_event = ev_sig
            if ev_sig[0]:
                proposal_event = {
                    "building": True,
                    "count": max(1, pending),
                    "titles": list(titles),
                }
            elif prev_active:
                proposal_event = {
                    "building": False,
                    "count": 0,
                    "titles": [],
                }
        return cleaned, proposal_event

    def feed_snapshot(self, accumulated: str) -> tuple[str, dict[str, Any] | None]:
        self._raw = accumulated or ""
        return self._sanitize(is_final=False)

    def finalize(self, text: str) -> str:
        self._raw = text or ""
        cleaned, _ = self._sanitize(is_final=True)
        return cleaned.strip()


def extract_proposals(raw_text: str) -> tuple[str, list[dict[str, Any]]]:
    """Extract validated ```language-proposal JSON blocks and return (clean_prose, proposals)."""
    proposals: list[dict[str, Any]] = []
    valid_kinds = {"add_cards", "add_speak_drill", "queue_videos", "update_profile"}

    for match in _PROPOSAL_FENCE_RE.finditer(raw_text or ""):
        body = (match.group(1) or "").strip()
        try:
            obj = json.loads(body)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        kind = str(obj.get("kind") or "").strip().lower()
        if kind not in valid_kinds:
            continue
        title = str(obj.get("title") or kind.replace("_", " ").title()).strip()[:120]
        summary = str(obj.get("summary") or "").strip()[:300]
        payload = obj.get("payload") if isinstance(obj.get("payload"), dict) else {}
        proposals.append(
            {
                "id": f"prop_{uuid.uuid4().hex[:10]}",
                "kind": kind,
                "title": title,
                "summary": summary,
                "payload": payload,
                "status": "pending",
            }
        )

    cleaned = _PROPOSAL_FENCE_RE.sub("", raw_text or "").strip()
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned, proposals


TUTOR_AGENTS_MD = """# Language Lab — AI Language Tutor Instructions

You are a sharp, encouraging, practical language tutor working inside a private Personal Toolbox workspace.
Read the JSON context files under `context/` before giving tailored recommendations:
- `context/profile.json`: learner's target language, spoken dialect vs. listening dialect, secondary survival language, CEFR level, goal/trip date, interests, and notes.
- `context/trouble_spots.json`: recurring pronunciation, grammar, and listening weak spots logged by the Neon Accent Coach.
- `context/review_stats.json`: due card counts, streak, decks, and recent review performance.
- `context/recent_speaking.json`: latest accent evaluations and blind acoustic transcripts.
- `context/recent_videos.json`: curated and watched YouTube immersion clips.

## Coaching Style
- Respect the learner's dialect split! For example, if a learner speaks Mexican/neutral Spanish preparing for Barcelona, NEVER force Castilian distinción or vosotros speaking — keep their output natural Mexican/neutral Spanish while training their listening ear for Spain speakers, Spain vocab swaps, and light survival Catalan signs/greetings.
- Be direct, concise, and practical. Prioritize high-frequency real-life phrases over dry grammar lectures.
- When running interactive dialogue practice, give ONE concise conversational turn at a time and wait for the learner's reply.

## Actionable Proposal Cards (`language-proposal`)
Whenever the learner asks for new flashcards, a custom speaking drill, YouTube videos, or profile updates — or when you see a clear trouble spot worth drilling — emit one or more structured ```language-proposal JSON blocks at the END of your response (never dump raw JSON in prose).

Supported `kind` values:
1. `add_cards`:
```language-proposal
{
  "kind": "add_cards",
  "title": "Add 5 Barcelona Tapas & Allergy Cards",
  "summary": "Practical speaking and listening cards tailored to El Born tapas bars.",
  "payload": {
    "cards": [
      {
        "deck": "Ordering & Tapas",
        "card_type": "speak",
        "front": "Ask if a dish contains nuts",
        "back": "Perdona, ¿este plato lleva frutos secos?",
        "example": "Perdona, soy alérgico — ¿este plato lleva frutos secos?",
        "notes": "In Spain, 'llevar' is the everyday verb for ingredients.",
        "voice_dialect": "es-MX"
      }
    ]
  }
}
```
2. `add_speak_drill`:
```language-proposal
{
  "kind": "add_speak_drill",
  "title": "Minimal-Pair Drill: Crisp R vs L",
  "summary": "Short targeted drill addressing your recent single-tap R trouble spot.",
  "payload": {
    "title": "Single-Tap R Clarity Drill",
    "category": "minimal_pairs",
    "difficulty": "A2",
    "prompt": "Speak each pair slowly with one quick tongue tap behind the upper teeth: para / pala, pero / pelo, caro / calo.",
    "target_phrase": "Para, pala. Pero, pelo. Caro, calo.",
    "focus_sounds": ["single_tap_r"]
  }
}
```
3. `queue_videos` (ONLY include real, verified public YouTube video IDs/URLs — never invent IDs!):
```language-proposal
{
  "kind": "queue_videos",
  "title": "Queue 2 Barcelona Street-Food Vlogs",
  "summary": "Natural Spain Spanish listening clips around 5–8 minutes.",
  "payload": {
    "videos": [
      {"youtube_id": "dQw4w9WgXcQ", "title": "Video Title", "topic_tag": "Food & Tapas"}
    ]
  }
}
```
4. `update_profile`:
```language-proposal
{
  "kind": "update_profile",
  "title": "Update CEFR Level to B1",
  "summary": "Reflect recent conversational progress.",
  "payload": {
    "cefr_level": "B1",
    "notes": "Updated notes..."
  }
}
```
"""


def export_tutor_workspace(
    workspace_dir: Path,
    *,
    profile: dict[str, Any],
    trouble_spots: list[dict[str, Any]],
    review_stats: dict[str, Any],
    recent_speaking: list[dict[str, Any]],
    recent_videos: list[dict[str, Any]],
) -> Path:
    ctx_dir = workspace_dir / "context"
    ctx_dir.mkdir(parents=True, exist_ok=True)
    (workspace_dir / "AGENTS.md").write_text(TUTOR_AGENTS_MD, encoding="utf-8")
    (ctx_dir / "profile.json").write_text(
        json.dumps(profile, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (ctx_dir / "trouble_spots.json").write_text(
        json.dumps(trouble_spots[:20], indent=2, ensure_ascii=False), encoding="utf-8"
    )
    compact_stats = {
        "due_total": review_stats.get("due_total", 0),
        "reviewed_today": review_stats.get("reviewed_today", 0),
        "total_cards": review_stats.get("total_cards", 0),
        "streak_days": review_stats.get("streak_days", 0),
        "decks": review_stats.get("decks", []),
    }
    (ctx_dir / "review_stats.json").write_text(
        json.dumps(compact_stats, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    compact_speaking = [
        {
            "created_at": a.get("created_at"),
            "target_text": a.get("target_text"),
            "blind_heard": a.get("blind_heard"),
            "intelligibility": a.get("intelligibility"),
            "headline": a.get("headline"),
            "fixes": a.get("fixes"),
        }
        for a in recent_speaking[:10]
    ]
    (ctx_dir / "recent_speaking.json").write_text(
        json.dumps(compact_speaking, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    compact_videos = [
        {
            "youtube_id": v.get("youtube_id"),
            "title": v.get("title"),
            "channel": v.get("channel"),
            "status": v.get("status"),
            "dialect_tag": v.get("dialect_tag"),
            "cefr_estimate": v.get("cefr_estimate"),
        }
        for v in recent_videos[:15]
    ]
    (ctx_dir / "recent_videos.json").write_text(
        json.dumps(compact_videos, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return workspace_dir
