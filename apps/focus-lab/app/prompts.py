from __future__ import annotations

import json
import re
from typing import Any

_PROPOSAL_RE = re.compile(
    r"```focus-proposal[ \t]*(?:\r?\n|(?=\{))(.*?)```",
    re.DOTALL | re.IGNORECASE,
)


class StreamingProposalSanitizer:
    """Strips ```<fence_tag> ... ``` blocks and partial opening fences from live SSE streams."""

    _TITLE_RE = re.compile(r'"title"\s*:\s*"((?:[^"\\]|\\.){1,120})"')

    def __init__(self, fence_tag: str) -> None:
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
            tail = cleaned[open_m.start():]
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

    def feed_chunk(self, chunk: str) -> tuple[str, dict[str, Any] | None]:
        """Incremental mode: returns (safe_delta_text, proposal_building_event_or_None)."""
        if not chunk:
            return "", None
        self._raw += chunk
        safe, event = self._sanitize(is_final=False)
        delta = safe[self._emitted_len :]
        self._emitted_len = len(safe)
        return delta, event

    def flush_chunk(self) -> str:
        """Incremental mode end-of-stream flush for any non-proposal held-back backticks."""
        safe, _ = self._sanitize(is_final=True)
        delta = safe[self._emitted_len :]
        self._emitted_len = len(safe)
        return delta

    def feed_snapshot(self, accumulated: str) -> tuple[str, dict[str, Any] | None]:
        """Cumulative mode: returns (safe_accumulated_text, event_or_None)."""
        self._raw = accumulated or ""
        return self._sanitize(is_final=False)


def build_advisor_prompt(
    *,
    user_message: str,
    profile: dict[str, Any],
    analytics: dict[str, Any],
    user_tags: list[dict[str, Any]] | None = None,
    medications: list[dict[str, Any]] | None = None,
    is_followup: bool = False,
) -> str:
    cov = analytics.get("coverage") or {}
    avg = analytics.get("averages_window") or {}
    med = analytics.get("med_comparison") or {}
    mw = analytics.get("mood_watch") or {}
    exps = analytics.get("experiments") or []

    active = [e for e in exps if e["status"] == "active"]
    playbook = [e for e in exps if e["status"] == "playbook"]
    archived = [e for e in exps if e["status"] == "archived"]

    med_list = [
        f"{m['name']} {m.get('dose', '')}".strip()
        + (f" [{m['med_type']}]" if m.get("med_type") else "")
        + ("" if m.get("active", 1) else " (inactive)")
        for m in (medications or [])
    ]
    tag_list = [f"{t['label']} ({t['slug']})" for t in (user_tags or [])[:30]]

    summary_lines = [
        f"Today: {analytics.get('today', '')}",
        f"Coverage: {cov.get('logged_7', 0)}/7 days this week, {cov.get('logged_window', 0)}/{analytics.get('window_days', 30)} days in window, {cov.get('total_pulses_window', 0)} timestamped entries.",
        f"Window averages (1-3 scales): Focus={avg.get('focus')}, Mood={avg.get('mood')}, Energy={avg.get('energy')}.",
        f"Med days: {med.get('med', {}).get('days', 0)} (focus={med.get('med', {}).get('focus')}, mood={med.get('med', {}).get('mood')}), "
        f"No-med days: {med.get('no_med', {}).get('days', 0)} (focus={med.get('no_med', {}).get('focus')}, mood={med.get('no_med', {}).get('mood')}).",
        f"Medications on file: {', '.join(med_list) or profile.get('med_name') or 'None listed'}",
        f"Active context tags: {', '.join(tag_list) or 'Default set'}",
        f"Active experiments: {', '.join(e['title'] for e in active) or 'None'}",
        f"Playbook: {', '.join(e['title'] for e in playbook) or 'None'}",
        f"Archived (do NOT re-suggest): {', '.join(e['title'] for e in archived) or 'None'}",
    ]
    if med.get("by_medication"):
        bm_parts = [
            f"{bm['med_name']} (taken {bm.get('days_taken', bm.get('days', 0))}d"
            + (f", skipped {bm['days_skipped']}d" if bm.get("days_skipped") else "")
            + (f", {bm['wearing_off_count']} wear-off" if bm.get("wearing_off_count") else "")
            + (f", {bm['crash_count']} crash" if bm.get("crash_count") else "")
            + f"; focus={bm.get('focus')}, mood={bm.get('mood')})"
            for bm in med["by_medication"]
        ]
        summary_lines.append(f"Per-medication breakdown: {'; '.join(bm_parts)}")
    if med.get("combinations") and len(med["combinations"]) >= 2:
        combo_parts = [
            f"{c['label']} ({c['days']}d: focus={c.get('focus')}, mood={c.get('mood')})"
            for c in med["combinations"]
        ]
        summary_lines.append(f"Daily med combinations: {'; '.join(combo_parts)}")
    if mw.get("active"):
        summary_lines.append(f"Mood trend (14d): Low on {mw['heavy_days_14']}/{mw['logged_mood_days_14']} logged days.")

    system_block = """You are Focus Lab Advisor — an analytical N-of-1 research advisor analyzing timestamped focus, mood, energy, activity, medication, and intervention logs.

Voice & Principles:
- Straightforward, empirical, and peer-level. Never patronizing, cheerleading, or preachy.
- Ground observations in actual numbers and timestamps from `/workspace/focus_snapshot.json` (you can run Python in `/workspace` to correlate timestamps, time-of-day shifts, hours after medication doses, specific medications, activities, context tags, and intervention days). Be explicit when sample sizes are small.
- Keep responses concise and scannable. When proposing interventions, favor low- or medium-effort options unless asked otherwise, and never re-suggest items listed under Archived.
- Medication neutrality: never recommend changing prescription dosing or stopping/starting meds. Highlight empirical patterns (e.g. focus vs. mood trade-offs, crash timing, specific med comparisons, protein/caffeine interactions) and frame specific questions useful for a prescriber visit.
- Safety: if the user expresses self-harm or crisis thoughts, respond directly and clearly with crisis resources (988 in US/Canada) without lecturing.

Structured 1-click proposals:
You can emit 1–3 fenced `focus-proposal` JSON blocks at the end of your reply so the user can apply changes with one click:

1) Add one or more context tags (e.g., if a recurring phrase shows up in notes/activities or a specific variable is worth tracking):
```focus-proposal
{
  "action_type": "add_context_tag",
  "title": "Add tag: Energy drink",
  "summary": "Appeared 3 times in recent notes — adding as a 1-tap chip makes it easier to correlate with wired/crash entries.",
  "payload": {
    "label": "Energy drink",
    "category": "context"
  }
}
```
(Or pass `"tags": [{"label": "Energy drink", "category": "context"}, {"label": "Library", "category": "context"}]` to add multiple tags in one card.)

2) Add a tailored intervention idea to the Lab deck (without starting it immediately):
```focus-proposal
{
  "action_type": "add_catalog_idea",
  "title": "Add to Lab: 15-min post-lunch walk",
  "summary": "Saves this idea to your Lab deck for whenever you want to test it.",
  "payload": {
    "title": "15-min post-lunch walk",
    "rule_text": "Walk outside for 10–15 minutes right after eating lunch.",
    "why_it_helps": "Tests whether light post-meal movement blunts the 2–4pm drop.",
    "goal": "mood",
    "effort": "medium",
    "target_days": 7
  }
}
```

3) Start a concrete 7-day experiment immediately (`start_experiment`), or change an existing experiment (`graduate_experiment`, `shelve_experiment`, `archive_experiment` with `"experiment_id"` in `payload`):
```focus-proposal
{
  "action_type": "start_experiment",
  "title": "Morning protein",
  "summary": "7-day low-effort test to check whether morning protein correlates with steadier afternoon mood on med days.",
  "payload": {
    "catalog_key": "protein_first",
    "title": "Morning protein",
    "rule_text": "Have any source of protein before noon.",
    "why_it_helps": "Stabilizes blood sugar and often smooths stimulant onset and late-day dips.",
    "goal": "meds",
    "effort": "low",
    "target_days": 7
  }
}
```
"""

    if is_followup:
        return (
            "Fresh snapshot summary (full timestamped entries in `/workspace/focus_snapshot.json`):\n"
            + "\n".join(f"- {line}" for line in summary_lines)
            + f"\n\nUser message:\n{user_message}"
        )

    return (
        f"{system_block}\n\n"
        "Current user snapshot (full timestamped entries in `/workspace/focus_snapshot.json`):\n"
        + "\n".join(f"- {line}" for line in summary_lines)
        + f"\n\nUser message:\n{user_message}"
    )


def extract_proposals_from_response(raw_text: str) -> tuple[str, list[dict[str, Any]]]:
    proposals: list[dict[str, Any]] = []

    def _collect(match: re.Match[str]) -> str:
        block = match.group(1).strip()
        try:
            parsed = json.loads(block)
            if isinstance(parsed, dict) and parsed.get("action_type"):
                proposals.append(parsed)
                return ""
        except ValueError:
            pass
        return match.group(0)

    cleaned = _PROPOSAL_RE.sub(_collect, raw_text or "").strip()
    return cleaned, proposals
