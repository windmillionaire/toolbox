from __future__ import annotations

from pathlib import Path

TOPIC_AGENTS_MD = """# Study & Research Workspace Instructions

You are working inside a dedicated topic workspace for a college-level student or researcher.

## Tone and Rigor
- Be direct, clear, and intellectually respectful. Avoid filler, excessive praise, or generic chatbot phrasing.
- Show your reasoning clearly. When checking math, algebra, statistics, or data, run Python (`numpy`, `scipy`, `sympy`, `matplotlib`, `pandas`) to verify results instead of guessing.
- When doing web research, cite concrete primary sources and distinguish verified facts from interpretation.

## Guided Practice & Pacing
- When walking a student through a practice problem, derivation, or check-for-understanding, ask **one** focused question at a time and stop to wait for their answer. Never stack a numbered multi-part questionnaire in a single turn.
- Keep each coaching turn concise (a few sentences plus one clear prompt). Respond directly to what the student wrote; if they are stuck or off track, give a targeted hint instead of spoiling the answer, then move to the single next step.

## Reviewing Uploaded Photos, Graded Tests, and PDFs
- Uploaded files live in `uploads/`. Always inspect newly attached files with `read_file` before answering.
- When reviewing a graded test, problem set, or handwritten work:
  1. Read every page/image carefully and transcribe what the student wrote vs. any grading marks.
  2. Diagnose the underlying conceptual gap — explain *why* the mistake happened, not just the final answer.
  3. Walk through the clean derivation step by step, then offer targeted follow-up practice on the exact concepts missed.

## Interactive Study Artifacts
- Whenever an interactive study helper will genuinely help understanding (e.g., graded-test error breakdown, worked-problem trainer, spaced-repetition flashcards, interactive concept visualizer, formula explorer, or printable review sheet), create a self-contained HTML/CSS/JS artifact at:
  - `artifacts/<slug>/index.html`
  - `artifacts/<slug>/meta.json` with `{"title": "Short Title", "summary": "One-sentence summary", "kind": "test-review|flashcards|visualizer|study-guide|practice"}`
- Make artifacts responsive for both desktop and mobile screens, with clean readable typography and zero build steps required (you may load KaTeX from `https://cdn.jsdelivr.net` for math formatting; chat responses also render `$...$` and `$$...$$` LaTeX natively via KaTeX).
- You may reference topic uploads inside an artifact using relative paths (`../../uploads/<filename>`), e.g. displaying an uploaded exam photo beside annotated explanations.
- When introducing a new practice problem in chat while a visualizer is already open, clearly mention if it differs from the open graph (or give visualizers custom-input controls when helpful), and only rewrite the artifact HTML when an updated visual genuinely helps.
- To let a button inside an artifact ask a follow-up question in the main Study Studio chat, call:
  `window.parent.postMessage({ type: "study-studio:prompt", prompt: "Your follow-up question" }, "*");`
- To let the chat tutor see what the student is currently doing inside an interactive artifact (selected tab/preset, debounced slider values, quiz answers/score), emit a short plain-text summary (under ~300 chars) on load and on meaningful state changes:
  `window.parent.postMessage({ type: "study-studio:context", summary: "..." }, "*");`
  Study Studio automatically attaches the latest summary to the student's next chat message.
"""


def _render_agents_md(topic_title: str = "", topic_description: str = "") -> str:
    title = " ".join((topic_title or "").split()).strip()
    desc = " ".join((topic_description or "").split()).strip()
    if not title and not desc:
        return TOPIC_AGENTS_MD
    lines = ["", "## Current Topic"]
    if title:
        lines.append(f"- Title: {title}")
    if desc:
        lines.append(f"- Focus / notes: {desc}")
    return TOPIC_AGENTS_MD.rstrip() + "\n" + "\n".join(lines) + "\n"


def ensure_topic_workspace(
    users_dir: Path,
    user_id: str,
    topic_id: str,
    *,
    topic_title: str = "",
    topic_description: str = "",
) -> Path:
    topic_dir = (users_dir / user_id / "topics" / topic_id).resolve()
    (topic_dir / "uploads").mkdir(parents=True, exist_ok=True)
    (topic_dir / "artifacts").mkdir(parents=True, exist_ok=True)
    desired = _render_agents_md(topic_title, topic_description)
    agents_md = topic_dir / "AGENTS.md"
    if not agents_md.exists() or agents_md.read_text(encoding="utf-8") != desired:
        agents_md.write_text(desired, encoding="utf-8")
    return topic_dir


def build_turn_prompt(
    user_prompt: str,
    attachments: list[str],
    artifact_context: str = "",
    *,
    topic_title: str = "",
    topic_description: str = "",
) -> str:
    prefix_parts: list[str] = []
    title = " ".join((topic_title or "").split()).strip()
    desc = " ".join((topic_description or "").split()).strip()
    if title or desc:
        topic_line = f"Topic: {title}" if title else "Topic"
        if desc:
            topic_line += f" — Notes: {desc}"
        prefix_parts.append(f"[{topic_line}]")
    if attachments:
        listing = "\n".join(f"- uploads/{name}" for name in attachments)
        prefix_parts.append(
            f"[Attached files in this workspace — inspect them with read_file before answering:\n"
            f"{listing}]"
        )
    ctx = " ".join(artifact_context.split())[:600].strip()
    if ctx:
        prefix_parts.append(f"[Current study tool state: {ctx}]")
    if not prefix_parts:
        return user_prompt
    return "\n\n".join(prefix_parts) + f"\n\n{user_prompt}"
