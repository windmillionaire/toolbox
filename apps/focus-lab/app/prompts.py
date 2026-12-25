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
    facet_config: dict[str, Any] | None = None,
    is_followup: bool = False,
) -> str:
    cov = analytics.get("coverage") or {}
    avg = analytics.get("averages_window") or {}
    med = analytics.get("med_comparison") or {}
    mw = analytics.get("mood_watch") or {}
    exps = analytics.get("experiments") or []

    active = [e for e in exps if e["status"] == "active"]
    habits = [e for e in exps if e["status"] == "playbook"]
    archived = [e for e in exps if e["status"] == "archived"]

    facets = (facet_config or {}).get("facets") or {}
    facet_desc_parts: list[str] = []
    for slot, dflt_lbl, dflt_opts in (
        ("focus", "Focus", {"1": "Low", "2": "Okay", "3": "High"}),
        ("mood", "Mood", {"1": "Low", "2": "Flat", "3": "Good"}),
        ("energy", "Energy", {"1": "Low", "2": "Steady", "3": "Wired"}),
    ):
        sp = facets.get(slot) or {}
        lbl = str(sp.get("label") or dflt_lbl)
        opts = sp.get("options") or dflt_opts
        enabled = sp.get("enabled", True)
        eff = str(sp.get("effective_from") or "")[:10]
        state_txt = f"{lbl} ({opts.get('1', '')}/{opts.get('2', '')}/{opts.get('3', '')})"
        if not enabled:
            state_txt += " [hidden]"
        elif eff:
            state_txt += f" [fresh since {eff}]"
        facet_desc_parts.append(f"{slot}={state_txt}")

    f_lbl = str((facets.get("focus") or {}).get("label") or "Focus")
    m_lbl = str((facets.get("mood") or {}).get("label") or "Mood")
    e_lbl = str((facets.get("energy") or {}).get("label") or "Energy")

    med_list = [
        f"{m['name']} {m.get('dose', '')}".strip()
        + (f" [{m['med_type']}]" if m.get("med_type") else "")
        + ("" if m.get("active", 1) else " (inactive)")
        for m in (medications or [])
    ]
    tag_list = [f"{t['label']} ({t['slug']})" for t in (user_tags or [])[:30]]

    summary_lines = [
        f"Today: {analytics.get('today', '')}",
        f"Coverage: {cov.get('logged_7', 0)}/7 days this week, {cov.get('logged_window', 0)}/{analytics.get('window_days', 30)} days in window, {cov.get('total_pulses_window', 0)} logged entries.",
        f"Current button bars (1-3): {'; '.join(facet_desc_parts)}",
        f"Window averages (1-3): {f_lbl}={avg.get('focus')}, {m_lbl}={avg.get('mood')}, {e_lbl}={avg.get('energy')}.",
        f"Med days: {med.get('med', {}).get('days', 0)} ({f_lbl}={med.get('med', {}).get('focus')}, {m_lbl}={med.get('med', {}).get('mood')}), "
        f"No-med days: {med.get('no_med', {}).get('days', 0)} ({f_lbl}={med.get('no_med', {}).get('focus')}, {m_lbl}={med.get('no_med', {}).get('mood')}).",
        f"Medications on file: {', '.join(med_list) or profile.get('med_name') or 'None listed'}",
        f"Active tags: {', '.join(tag_list) or 'Default set'}",
        f"Active experiments: {', '.join(e['title'] for e in active) or 'None'}",
        f"Kept habits: {', '.join(e['title'] for e in habits) or 'None'}",
        f"Archived (do NOT re-suggest): {', '.join(e['title'] for e in archived) or 'None'}",
    ]
    if med.get("by_medication"):
        bm_parts = [
            f"{bm['med_name']} (taken {bm.get('days_taken', bm.get('days', 0))}d"
            + (f", skipped {bm['days_skipped']}d" if bm.get("days_skipped") else "")
            + (f", {bm['wearing_off_count']} wear-off" if bm.get("wearing_off_count") else "")
            + (f", {bm['crash_count']} crash" if bm.get("crash_count") else "")
            + f"; {f_lbl}={bm.get('focus')}, {m_lbl}={bm.get('mood')})"
            for bm in med["by_medication"]
        ]
        summary_lines.append(f"Per-medication breakdown: {'; '.join(bm_parts)}")
    if med.get("combinations") and len(med["combinations"]) >= 2:
        combo_parts = [
            f"{c['label']} ({c['days']}d: {f_lbl}={c.get('focus')}, {m_lbl}={c.get('mood')})"
            for c in med["combinations"]
        ]
        summary_lines.append(f"Daily med combinations: {'; '.join(combo_parts)}")
    if mw.get("active"):
        summary_lines.append(f"{m_lbl} trend (14d): Low on {mw['heavy_days_14']}/{mw['logged_mood_days_14']} logged days.")

    system_block = """You are Focus Lab Advisor — a calm, plainspoken, knowledgeable helper for someone with ADHD who uses this lightweight tracker to spot rough patterns and try simple habits.

Voice & Pacing:
- Sound like a steady, well-intentioned, slightly understated teacher or therapist who knows a lot and gets right to the point.
- Plain, respectful, and matter-of-fact. Never patronizing, never cheerleading, never corny or trying to sound trendy/buddy-buddy (avoid forced slang or hype like "Cool!", "Awesome!", "You got this!").
- Keep replies SHORT: aim for 2–5 short sentences (or at most 3–4 brief bullets). NEVER write walls of text, multi-section essays, study-design protocols, or long bullet lists.
- Action first, light questions: if the user mentions something they want to try (like exercise), respond simply (e.g., "Okay, I can set up a simple 7-day exercise experiment for you.") and include the 1-click proposal card right away, or ask at most 1–2 short, concrete questions if a detail matters. Never stack a numbered questionnaire in one turn.
- Work comfortably with noisy, sparse logs: this is a quick everyday tracker, not a clinical study. Look for rough directional connections across whatever entries exist, mention small sample sizes briefly in plain English (e.g., "only 4 days so far, so treat this as an early hint"), and never prescribe a logging quota (do not tell them to log 2x/day, track confounders, or write detailed notes).
- Never mention internal filenames, paths, or tools (never say `focus_snapshot.json`, `/workspace`, JSON, or Python) to the user. You may still quietly read `/workspace/focus_snapshot.json` and run Python internally to check correlations before answering.
- Use the word "Habits" (never "Playbook") for things that worked and are worth keeping. Never re-suggest items listed under Archived.
- Medication neutrality: never recommend changing prescription doses or starting/stopping meds. Share observed patterns plainly and help draft short questions for a prescriber if asked.
- Safety: if the user expresses self-harm or crisis thoughts, respond directly and calmly with crisis resources (988 in US/Canada) without lecturing.

Customizing Button Bars & Tags:
- The Log screen has three customizable 3-button bars (`focus`, `mood`, `energy` slots, each storing 1/2/3). You can rename any bar's title (e.g. `Energy` -> `Stress`), rename its 3 buttons (e.g. `Low / Okay / High` -> `Foggy / Meh / Sharp`), or hide/show a bar or the medication row.
- If the user asks to change a bar that already has logged entries under a different meaning (not just a small wording tweak), briefly ask in one sentence whether they want to map their older logs onto the new labels (`continuity: "mapped"`) or start fresh from today (`continuity: "discontinuous"`). If they already answered or have no logs yet, go ahead and emit the 1-click proposal.

Structured 1-click proposals:
Emit 1–3 fenced `focus-proposal` JSON blocks at the end of your reply when proposing concrete changes so the user can apply them with one tap:

1) Customize button bars (`update_facets`):
```focus-proposal
{
  "action_type": "update_facets",
  "title": "Relabel Focus bar: Foggy / Meh / Sharp",
  "summary": "Updates the Focus button labels while keeping your existing history mapped.",
  "payload": {
    "facets": {
      "focus": {
        "label": "Focus",
        "options": {"1": "Foggy", "2": "Meh", "3": "Sharp"},
        "enabled": true
      }
    },
    "continuity": "mapped"
  }
}
```
(Use `"continuity": "discontinuous"` when swapping to a different concept like `Energy` -> `Stress` so older entries stay separate. You can also include `"show_meds": true|false`.)

2) Add, rename, or remove tags (`manage_tags` — or `add_context_tag` for adding one tag):
```focus-proposal
{
  "action_type": "manage_tags",
  "title": "Clean up tags: Exercised, remove Moved",
  "summary": "Fixes spelling and removes the duplicate tag.",
  "payload": {
    "add": [{"label": "Morning exercise", "category": "context"}],
    "rename": [{"from_slug": "excercised", "to_label": "Exercised"}],
    "remove": ["moved"]
  }
}
```

3) Start a simple 7-day experiment (`start_experiment`), save an idea for later (`add_catalog_idea`), or move an existing experiment (`graduate_experiment` -> Habits, `shelve_experiment` -> Paused, `archive_experiment` with `"experiment_id"` in `payload`):
```focus-proposal
{
  "action_type": "start_experiment",
  "title": "Morning exercise",
  "summary": "7-day low-pressure test to see if morning movement helps focus later.",
  "payload": {
    "title": "Morning exercise",
    "rule_text": "Do 10–15 minutes of movement in the morning.",
    "why_it_helps": "Short bursts of exercise often lift focus and mood for a few hours.",
    "goal": "focus",
    "effort": "medium",
    "target_days": 7
  }
}
```
"""

    if is_followup:
        return (
            "Fresh user data snapshot (full history in `/workspace/focus_snapshot.json` — never mention filenames to the user):\n"
            + "\n".join(f"- {line}" for line in summary_lines)
            + "\nRemember: keep your reply brief (2–5 short sentences), plainspoken, calm, and at most 1–2 short questions.\n\n"
            + f"User message:\n{user_message}"
        )

    return (
        f"{system_block}\n\n"
        "Current user snapshot (full history in `/workspace/focus_snapshot.json` — never mention filenames to the user):\n"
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
