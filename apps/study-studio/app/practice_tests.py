from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from app.db import utc_now
from app.prompts import DEFAULT_STUDY_LEVEL, study_level_guidance, study_level_label

PRACTICE_TEST_KIND = "practice-test"
PRACTICE_TEST_SLUG_RE = re.compile(r"^practice-test-(\d+)$")

DIFFICULTY_LABELS: dict[str, str] = {
    "match": "Match conversation & target level",
    "foundational": "Foundational (core concepts & confidence building)",
    "exam": "Exam-level (typical test/exam rigor for this target level)",
    "challenge": "Challenge (harder synthesis & stretch problems for this target level)",
}

QUESTION_MIX_LABELS: dict[str, str] = {
    "mixed": "Mixed (multiple choice, short answer, and free response/derivations)",
    "free_response": "Free response & step-by-step derivations (ideal for handwritten work)",
    "objective": "Multiple choice & concise short answer (quick self-check)",
}


def next_practice_test_slug(topic_dir: Path) -> tuple[str, int]:
    artifacts_dir = topic_dir / "artifacts"
    max_num = 0
    if artifacts_dir.is_dir():
        for child in artifacts_dir.iterdir():
            m = PRACTICE_TEST_SLUG_RE.match(child.name)
            if m:
                max_num = max(max_num, int(m.group(1)))
    num = max_num + 1
    return f"practice-test-{num}", num


def is_valid_practice_test_slug(slug: str) -> bool:
    return bool(PRACTICE_TEST_SLUG_RE.match(slug or ""))


def test_number_from_slug(slug: str) -> int:
    m = PRACTICE_TEST_SLUG_RE.match(slug or "")
    return int(m.group(1)) if m else 1


def list_prior_test_paths(topic_dir: Path, exclude_slug: str = "") -> list[str]:
    artifacts_dir = topic_dir / "artifacts"
    if not artifacts_dir.is_dir():
        return []
    found: list[tuple[int, str]] = []
    for child in artifacts_dir.iterdir():
        if child.name == exclude_slug or not child.is_dir():
            continue
        m = PRACTICE_TEST_SLUG_RE.match(child.name)
        if m and (child / "test.json").is_file():
            found.append((int(m.group(1)), child.name))
    found.sort(key=lambda item: item[0])
    return [name for _, name in found]


def build_generate_test_prompts(
    *,
    slug: str,
    test_number: int,
    question_count: int,
    difficulty: str,
    question_mix: str,
    focus: str,
    topic_title: str,
    topic_description: str,
    topic_level: str = DEFAULT_STUDY_LEVEL,
    is_first_turn: bool,
    prior_slugs: list[str],
    upload_filenames: list[str],
) -> tuple[str, str]:
    diff_key = difficulty if difficulty in DIFFICULTY_LABELS else "match"
    mix_key = question_mix if question_mix in QUESTION_MIX_LABELS else "mixed"
    clean_focus = " ".join((focus or "").split()).strip()[:400]
    lvl_label = study_level_label(topic_level)
    lvl_guidance = study_level_guidance(topic_level)

    summary_bits = [f"{question_count} questions", lvl_label, diff_key]
    if mix_key != "mixed":
        summary_bits.append(mix_key.replace("_", " "))
    display_prompt = f"Generate Practice Test #{test_number} ({' · '.join(summary_bits)})"
    if clean_focus:
        display_prompt += f"\nFocus: {clean_focus}"

    prefix_parts: list[str] = []
    if is_first_turn and (topic_title or topic_description):
        t_line = f"Topic: {topic_title}" if topic_title else "Topic"
        t_line += f" — Level: {lvl_label}"
        if topic_description:
            t_line += f" — Notes: {topic_description}"
        prefix_parts.append(f"[{t_line}]")

    prior_note = ""
    if prior_slugs:
        paths = ", ".join(f"`artifacts/{s}/test.json` & `artifacts/{s}/results.json`" for s in prior_slugs[-5:])
        prior_note = (
            f"\n- Prior practice tests exist in this topic ({paths}). Inspect them so you do NOT repeat "
            "previous questions and so you specifically reinforce any concepts the student previously missed."
        )

    uploads_note = ""
    if upload_filenames:
        listed = ", ".join(f"`uploads/{name}`" for name in upload_filenames[:12])
        uploads_note = (
            f"\n- Uploaded study materials in this workspace: {listed}. "
            "Use `read_file` on relevant uploads if you have not already reviewed them."
        )

    focus_line = f"\n- Requested focus: {clean_focus}" if clean_focus else ""

    instructions = f"""Generate Practice Test #{test_number} for this topic based on our conversation and study materials.

Requirements:
- Target student level: {lvl_label} ({lvl_guidance})
- Question count: {question_count}
- Difficulty: {DIFFICULTY_LABELS[diff_key]}
- Question mix: {QUESTION_MIX_LABELS[mix_key]}{focus_line}{prior_note}{uploads_note}
- For any math, numerical, algebraic, or quantitative questions, run Python to verify every calculation and answer key before writing the test.
- Write ONLY the JSON file `artifacts/{slug}/test.json` (do NOT create `artifacts/{slug}/index.html` or `meta.json` — Study Studio generates the interactive test UI automatically from `test.json`).
- Use `$...$` for inline LaTeX math and `$$...$$` for display math inside strings (remember to double-escape backslashes in JSON, e.g. `"$\\\\int x^2\\\\,dx$"`).

Required JSON schema for `artifacts/{slug}/test.json`:
```json
{{
  "title": "Practice Test {test_number}: Short Descriptive Title",
  "instructions": "Brief student-facing instructions (mention they can attach photos of handwritten work for free-response questions).",
  "estimated_minutes": {max(5, question_count * 3)},
  "questions": [
    {{
      "id": "q1",
      "type": "multiple_choice",
      "points": 10,
      "topic_tag": "concept name",
      "prompt": "Clear question text (supports Markdown and LaTeX).",
      "choices": [
        {{"id": "A", "text": "Option A"}},
        {{"id": "B", "text": "Option B"}},
        {{"id": "C", "text": "Option C"}},
        {{"id": "D", "text": "Option D"}}
      ],
      "answer_key": "A",
      "rubric": "Concise explanation of why A is correct and common traps."
    }},
    {{
      "id": "q2",
      "type": "short_answer",
      "points": 10,
      "topic_tag": "concept name",
      "prompt": "Question expecting a short final answer or expression.",
      "answer_key": "Expected answer",
      "rubric": "Key steps and acceptable equivalent forms."
    }},
    {{
      "id": "q3",
      "type": "free_response",
      "points": 20,
      "topic_tag": "concept name",
      "prompt": "Multi-step problem, explanation, or derivation.",
      "answer_key": "Final result",
      "rubric": "Point breakdown for partial credit."
    }}
  ]
}}
```

After writing `artifacts/{slug}/test.json`, reply concisely in chat (2-4 sentences): state what concepts the test covers, point out anything tailored to earlier discussion or missed items, and include a link `[Open Practice Test #{test_number}](file:///workspace/artifacts/{slug}/index.html)`. Do not spoil the answers in chat."""

    effective_prompt = "\n\n".join([*prefix_parts, instructions])
    return display_prompt, effective_prompt


def build_grade_test_prompts(
    *,
    slug: str,
    test_data: dict[str, Any],
    submission: dict[str, Any],
    attached_photos: list[str],
    is_retry: bool = False,
) -> tuple[str, str]:
    test_num = test_number_from_slug(slug)
    title = str(test_data.get("title") or f"Practice Test {test_num}")
    questions = test_data.get("questions") or []
    answers = submission.get("answers") or {}

    answered_count = 0
    for q in questions:
        qid = q["id"]
        ans = answers.get(qid) or {}
        if (ans.get("choice") or "").strip() or (ans.get("text") or "").strip() or (ans.get("photos") or []):
            answered_count += 1

    photo_note = f", {len(attached_photos)} photo(s) attached" if attached_photos else ""
    prefix_verb = "Retry grading for" if is_retry else "Submitted"
    display_prompt = (
        f"{prefix_verb} {title} ({answered_count}/{len(questions)} answered{photo_note})"
    )

    photo_instructions = ""
    if attached_photos:
        listed = "\n".join(f"- `uploads/{name}`" for name in attached_photos)
        photo_instructions = (
            "\n- The student attached handwritten work photo(s) for their answers:\n"
            f"{listed}\n"
            "  You MUST inspect every attached photo with `read_file` before grading those questions, "
            "carefully reading all steps shown in their handwriting."
        )

    effective_prompt = f"""Grade the student's submission for {title}.

Steps:
- Read `artifacts/{slug}/test.json` (questions, point values, answer keys, and rubrics) and `artifacts/{slug}/submission.json` (the student's choices, typed responses, and per-question photo filenames).{photo_instructions}
- For math, derivations, or quantitative work, verify calculations with Python rather than guessing.
- Award fair partial credit on short-answer and free-response questions based on conceptual correctness and intermediate steps. Diagnose *why* any error happened, not just that it was wrong.
- Write the graded results as valid JSON to `artifacts/{slug}/results.json` (do NOT overwrite `index.html` or `meta.json` — Study Studio updates the graded test view automatically).
- Use `$...$` and `$$...$$` for LaTeX math (double-escaped in JSON strings).

Required JSON schema for `artifacts/{slug}/results.json`:
```json
{{
  "earned_points": 34,
  "total_points": 40,
  "percent": 85,
  "summary": "2-3 sentence overall diagnostic summary of performance.",
  "strengths": ["Concept 1", "Concept 2"],
  "focus_areas": ["Specific gap to practice next"],
  "questions": [
    {{
      "id": "q1",
      "earned_points": 10,
      "max_points": 10,
      "status": "correct",
      "feedback": "Specific feedback addressing what the student wrote (or selected).",
      "solution": "Clean step-by-step worked solution."
    }}
  ]
}}
```
Use `status` values `"correct"`, `"partial"`, or `"incorrect"` for every question id in `test.json`.

After writing `artifacts/{slug}/results.json`, reply concisely in chat with:
1. Overall score (points & percentage) and a link `[View Graded {title}](file:///workspace/artifacts/{slug}/index.html)`.
2. A short bulleted summary of strengths and the main conceptual gaps to review next (do not dump raw JSON)."""

    return display_prompt, effective_prompt


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _clean_number(val: float) -> int | float:
    rounded = round(val, 2)
    return int(rounded) if rounded == int(rounded) else rounded


def normalize_test_data(raw: Any, *, test_number: int) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise TypeError("test.json must be a JSON object.")

    raw_questions = raw.get("questions")
    if not isinstance(raw_questions, list) or not raw_questions:
        raise ValueError("test.json must contain a non-empty 'questions' list.")

    questions: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(raw_questions, start=1):
        if not isinstance(item, dict):
            continue
        qid = str(item.get("id") or f"q{idx}").strip() or f"q{idx}"
        if qid in seen_ids:
            qid = f"q{idx}"
        seen_ids.add(qid)

        qtype = str(item.get("type") or "free_response").strip().lower().replace("-", "_").replace(" ", "_")
        if qtype in {"mc", "mcq", "multiplechoice", "multiple_choice"}:
            qtype = "multiple_choice"
        elif qtype in {"short", "shortanswer", "short_answer", "numeric"}:
            qtype = "short_answer"
        else:
            qtype = "free_response"

        raw_choices = item.get("choices") or item.get("options") or []
        choices: list[dict[str, str]] = []
        if isinstance(raw_choices, list):
            for c_idx, ch in enumerate(raw_choices):
                letter = chr(ord("A") + c_idx) if c_idx < 26 else str(c_idx + 1)
                if isinstance(ch, dict):
                    cid = str(ch.get("id") or ch.get("label") or letter).strip() or letter
                    ctext = str(ch.get("text") or ch.get("value") or "").strip()
                    if ctext:
                        choices.append({"id": cid, "text": ctext})
                elif isinstance(ch, str) and ch.strip():
                    choices.append({"id": letter, "text": ch.strip()})

        if qtype == "multiple_choice" and not choices:
            qtype = "short_answer"

        pts = max(1.0, _safe_float(item.get("points"), 10.0))
        prompt = str(item.get("prompt") or item.get("question") or "").strip()
        if not prompt:
            continue

        questions.append({
            "id": qid,
            "type": qtype,
            "points": _clean_number(pts),
            "topic_tag": str(item.get("topic_tag") or item.get("topic") or "").strip()[:80],
            "prompt": prompt,
            "choices": choices,
            "answer_key": str(item.get("answer_key") or item.get("answer") or "").strip(),
            "rubric": str(item.get("rubric") or item.get("explanation") or "").strip(),
        })

    if not questions:
        raise ValueError("test.json did not contain any valid questions.")

    title = str(raw.get("title") or f"Practice Test {test_number}").strip() or f"Practice Test {test_number}"
    instructions = str(
        raw.get("instructions")
        or "Answer each question below. For short-answer and free-response problems, you may type your work or attach photos of handwritten solutions."
    ).strip()
    est_min = int(max(1, _safe_float(raw.get("estimated_minutes"), len(questions) * 3)))
    total_points = _clean_number(sum(float(q["points"]) for q in questions))

    return {
        "title": title,
        "instructions": instructions,
        "estimated_minutes": est_min,
        "total_points": total_points,
        "questions": questions,
    }


def normalize_results_data(raw: Any, test_data: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise TypeError("results.json must be a JSON object.")

    raw_q = raw.get("questions")
    by_id: dict[str, dict[str, Any]] = {}
    if isinstance(raw_q, list):
        for entry in raw_q:
            if isinstance(entry, dict) and entry.get("id"):
                by_id[str(entry["id"])] = entry
    elif isinstance(raw_q, dict):
        for k, v in raw_q.items():
            if isinstance(v, dict):
                by_id[str(k)] = v

    normalized_questions: list[dict[str, Any]] = []
    earned_sum = 0.0
    total_sum = 0.0

    for q in test_data.get("questions") or []:
        qid = q["id"]
        max_pts = float(q.get("points") or 10.0)
        entry = by_id.get(qid) or {}
        earned = max(0.0, min(max_pts, _safe_float(entry.get("earned_points"), 0.0)))
        status = str(entry.get("status") or "").strip().lower()
        if status not in {"correct", "partial", "incorrect"}:
            if earned >= max_pts - 1e-6:
                status = "correct"
            elif earned > 0:
                status = "partial"
            else:
                status = "incorrect"

        earned_sum += earned
        total_sum += max_pts
        normalized_questions.append({
            "id": qid,
            "earned_points": _clean_number(earned),
            "max_points": _clean_number(max_pts),
            "status": status,
            "feedback": str(entry.get("feedback") or "").strip(),
            "solution": str(entry.get("solution") or q.get("rubric") or q.get("answer_key") or "").strip(),
        })

    total_points = total_sum if total_sum > 0 else max(1.0, _safe_float(raw.get("total_points"), 100.0))
    percent = round((earned_sum / total_points) * 100) if total_points > 0 else 0

    strengths = [str(s).strip() for s in (raw.get("strengths") or []) if str(s).strip()][:8]
    focus_areas = [str(s).strip() for s in (raw.get("focus_areas") or []) if str(s).strip()][:8]

    return {
        "graded_at": utc_now(),
        "earned_points": _clean_number(earned_sum),
        "total_points": _clean_number(total_points),
        "percent": percent,
        "summary": str(raw.get("summary") or "").strip(),
        "strengths": strengths,
        "focus_areas": focus_areas,
        "questions": normalized_questions,
    }


def _strip_answer_keys(test_data: dict[str, Any]) -> dict[str, Any]:
    sanitized_questions = []
    for q in test_data.get("questions") or []:
        sanitized_questions.append({
            "id": q["id"],
            "type": q["type"],
            "points": q["points"],
            "topic_tag": q.get("topic_tag", ""),
            "prompt": q["prompt"],
            "choices": q.get("choices") or [],
        })
    return {
        "title": test_data.get("title", "Practice Test"),
        "instructions": test_data.get("instructions", ""),
        "estimated_minutes": test_data.get("estimated_minutes", 15),
        "total_points": test_data.get("total_points", 0),
        "questions": sanitized_questions,
    }


def render_practice_test_html(
    *,
    slug: str,
    test_number: int,
    status: str,
    test_data: dict[str, Any],
    submission: dict[str, Any] | None = None,
    results: dict[str, Any] | None = None,
) -> str:
    include_keys = status == "graded" and results is not None
    payload = {
        "slug": slug,
        "testNumber": test_number,
        "status": status,
        "test": test_data if include_keys else _strip_answer_keys(test_data),
        "submission": submission,
        "results": results if include_keys else None,
    }
    embedded_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    title_escaped = (
        str(test_data.get("title") or f"Practice Test {test_number}")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
    return PRACTICE_TEST_HTML_TEMPLATE.replace("__TITLE__", title_escaped).replace(
        "__STATE_JSON__", embedded_json
    )


def summarize_test_weakness(
    test_data: dict[str, Any] | None,
    results: dict[str, Any] | None,
) -> tuple[list[str], dict[str, int], int | None]:
    """Return (focus_areas, missed_topic_tag_counts, missed_question_count)."""
    if not isinstance(results, dict):
        return [], {}, None
    focus_areas = [str(s).strip() for s in (results.get("focus_areas") or []) if str(s).strip()][:8]
    tag_by_qid: dict[str, str] = {}
    if isinstance(test_data, dict):
        for q in test_data.get("questions") or []:
            if isinstance(q, dict) and q.get("id"):
                tag = str(q.get("topic_tag") or q.get("topic") or "").strip()[:80]
                if tag:
                    tag_by_qid[str(q["id"])] = tag

    missed_count = 0
    missed_tags: dict[str, int] = {}
    canonical_label: dict[str, str] = {}
    raw_q = results.get("questions")
    entries: list[tuple[str, dict[str, Any]]] = []
    if isinstance(raw_q, list):
        for item in raw_q:
            if isinstance(item, dict) and item.get("id"):
                entries.append((str(item["id"]), item))
    elif isinstance(raw_q, dict):
        for qid, item in raw_q.items():
            if isinstance(item, dict):
                entries.append((str(qid), item))

    for qid, entry in entries:
        status = str(entry.get("status") or "").strip().lower()
        if status == "correct":
            continue
        missed_count += 1
        tag = tag_by_qid.get(qid, "")
        if not tag:
            continue
        key = tag.lower()
        label = canonical_label.setdefault(key, tag)
        missed_tags[label] = missed_tags.get(label, 0) + 1

    return focus_areas, missed_tags, missed_count


def _write_test_files(
    *,
    test_dir: Path,
    slug: str,
    test_number: int,
    status: str,
    test_data: dict[str, Any],
    submission: dict[str, Any] | None = None,
    results: dict[str, Any] | None = None,
) -> dict[str, Any]:
    q_count = len(test_data.get("questions") or [])
    total_pts = test_data.get("total_points", 0)
    focus_areas, missed_tags, missed_count = summarize_test_weakness(test_data, results)

    if status == "graded" and results is not None:
        summary = f"Score: {results['percent']}% ({results['earned_points']}/{results['total_points']}) · Graded"
    elif status == "grading":
        summary = f"{q_count} questions · Grading…"
    elif status == "grading_failed":
        summary = f"{q_count} questions · Grading Interrupted (retry available)"
    else:
        summary = f"{q_count} questions · {total_pts} pts · Ready"

    meta: dict[str, Any] = {
        "title": test_data["title"],
        "summary": summary,
        "kind": PRACTICE_TEST_KIND,
        "test_meta": {
            "slug": slug,
            "test_number": test_number,
            "status": status,
            "question_count": q_count,
            "total_points": total_pts,
            "earned_points": results["earned_points"] if results else None,
            "percent": results["percent"] if results else None,
            "focus_areas": focus_areas,
            "missed_tags": missed_tags,
            "missed_count": missed_count,
            "graded_at": results.get("graded_at") if results else None,
        },
    }
    (test_dir / "meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    html = render_practice_test_html(
        slug=slug,
        test_number=test_number,
        status=status,
        test_data=test_data,
        submission=submission,
        results=results,
    )
    (test_dir / "index.html").write_text(html, encoding="utf-8")
    return meta


def create_retake_test(
    topic_dir: Path,
    source_slug: str,
    *,
    mode: str = "missed",
) -> tuple[str, dict[str, Any]]:
    clean_mode = (mode or "missed").strip().lower()
    if clean_mode not in {"missed", "all"}:
        raise ValueError("Invalid retake mode. Use 'missed' or 'all'.")

    src_dir = topic_dir / "artifacts" / source_slug
    src_test_file = src_dir / "test.json"
    if not src_test_file.is_file():
        raise FileNotFoundError(f"Practice test '{source_slug}' not found.")

    src_num = test_number_from_slug(source_slug)
    src_test = normalize_test_data(
        json.loads(src_test_file.read_text(encoding="utf-8")),
        test_number=src_num,
    )

    src_questions = list(src_test.get("questions") or [])
    if clean_mode == "missed":
        src_res_file = src_dir / "results.json"
        if not src_res_file.is_file():
            raise ValueError("Practice test must be graded before retaking missed questions.")
        src_results = normalize_results_data(
            json.loads(src_res_file.read_text(encoding="utf-8")),
            src_test,
        )
        missed_ids = {
            str(q["id"])
            for q in (src_results.get("questions") or [])
            if q.get("status") != "correct"
        }
        selected = [q for q in src_questions if q["id"] in missed_ids]
        if not selected:
            raise ValueError("No missed questions to retake — you got 100% on this test.")
    else:
        selected = src_questions
        if not selected:
            raise ValueError("Source practice test has no questions.")

    new_slug, new_num = next_practice_test_slug(topic_dir)
    new_dir = topic_dir / "artifacts" / new_slug
    new_dir.mkdir(parents=True, exist_ok=True)

    raw_title = str(src_test.get("title") or f"Practice Test {src_num}").strip()
    stripped_title = re.sub(
        r"^(?:Practice\s+Test\s+\d+\s*[:—-]\s*)?(?:Retake(?:\s+Missed)?(?:\s*\(#\d+\))?\s*[—:-]\s*)*",
        "",
        raw_title,
        flags=re.IGNORECASE,
    ).strip()
    if clean_mode == "missed":
        new_title = (
            f"Practice Test {new_num}: Retake Missed — {stripped_title}"
            if stripped_title
            else f"Practice Test {new_num}: Retake Missed (#{src_num})"
        )
        instructions = (
            f"Targeted retake of the {len(selected)} missed or partial-credit question(s) "
            f"from Practice Test #{src_num}. Solve each cleanly from scratch."
        )
    else:
        new_title = (
            f"Practice Test {new_num}: Retake — {stripped_title}"
            if stripped_title
            else f"Practice Test {new_num}: Retake (#{src_num})"
        )
        instructions = src_test.get("instructions") or "Answer each question below."

    ratio = len(selected) / max(1, len(src_questions))
    est_minutes = max(3, round(int(src_test.get("estimated_minutes") or 15) * ratio))

    retake_questions: list[dict[str, Any]] = []
    for idx, q in enumerate(selected, start=1):
        copied = dict(q)
        copied["id"] = f"q{idx}"
        if isinstance(q.get("choices"), list):
            copied["choices"] = [dict(c) for c in q["choices"]]
        retake_questions.append(copied)

    retake_payload = {
        "title": new_title,
        "instructions": instructions,
        "estimated_minutes": est_minutes,
        "questions": retake_questions,
    }
    (new_dir / "test.json").write_text(
        json.dumps(retake_payload, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    meta = finalize_generated_test(topic_dir, new_slug, new_num)
    if meta is None:
        raise ValueError("Failed to finalize retake practice test.")
    return new_slug, meta


def finalize_generated_test(topic_dir: Path, slug: str, test_number: int) -> dict[str, Any] | None:
    test_dir = topic_dir / "artifacts" / slug
    test_file = test_dir / "test.json"
    if not test_file.is_file():
        return None
    try:
        raw = json.loads(test_file.read_text(encoding="utf-8"))
        normalized = normalize_test_data(raw, test_number=test_number)
    except (OSError, json.JSONDecodeError, ValueError, TypeError):
        return None
    test_file.write_text(json.dumps(normalized, indent=2, ensure_ascii=False), encoding="utf-8")
    return _write_test_files(
        test_dir=test_dir,
        slug=slug,
        test_number=test_number,
        status="ready",
        test_data=normalized,
    )


def save_submission_and_mark_grading(
    topic_dir: Path,
    slug: str,
    answers: dict[str, dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any]]:
    test_dir = topic_dir / "artifacts" / slug
    test_file = test_dir / "test.json"
    if not test_file.is_file():
        raise FileNotFoundError(f"Practice test '{slug}' not found.")

    test_number = test_number_from_slug(slug)
    test_data = normalize_test_data(json.loads(test_file.read_text(encoding="utf-8")), test_number=test_number)
    submission = {
        "submitted_at": utc_now(),
        "answers": answers,
    }
    (test_dir / "submission.json").write_text(json.dumps(submission, indent=2, ensure_ascii=False), encoding="utf-8")
    _write_test_files(
        test_dir=test_dir,
        slug=slug,
        test_number=test_number,
        status="grading",
        test_data=test_data,
        submission=submission,
    )
    return test_data, submission


def load_test_and_submission(topic_dir: Path, slug: str) -> tuple[dict[str, Any], dict[str, Any]]:
    test_dir = topic_dir / "artifacts" / slug
    test_file = test_dir / "test.json"
    sub_file = test_dir / "submission.json"
    if not test_file.is_file():
        raise FileNotFoundError(f"Practice test '{slug}' not found.")
    if not sub_file.is_file():
        raise FileNotFoundError(f"No saved submission for '{slug}'.")
    test_number = test_number_from_slug(slug)
    test_data = normalize_test_data(json.loads(test_file.read_text(encoding="utf-8")), test_number=test_number)
    submission = json.loads(sub_file.read_text(encoding="utf-8"))
    _write_test_files(
        test_dir=test_dir,
        slug=slug,
        test_number=test_number,
        status="grading",
        test_data=test_data,
        submission=submission,
    )
    return test_data, submission


def finalize_graded_test(topic_dir: Path, slug: str) -> dict[str, Any] | None:
    test_dir = topic_dir / "artifacts" / slug
    test_file = test_dir / "test.json"
    sub_file = test_dir / "submission.json"
    res_file = test_dir / "results.json"
    if not test_file.is_file():
        return None
    test_number = test_number_from_slug(slug)
    try:
        test_data = normalize_test_data(json.loads(test_file.read_text(encoding="utf-8")), test_number=test_number)
    except (OSError, json.JSONDecodeError, ValueError, TypeError):
        return None

    submission: dict[str, Any] | None = None
    if sub_file.is_file():
        try:
            submission = json.loads(sub_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            submission = None

    if res_file.is_file():
        try:
            raw_res = json.loads(res_file.read_text(encoding="utf-8"))
            results = normalize_results_data(raw_res, test_data)
            res_file.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
            return _write_test_files(
                test_dir=test_dir,
                slug=slug,
                test_number=test_number,
                status="graded",
                test_data=test_data,
                submission=submission,
                results=results,
            )
        except (OSError, json.JSONDecodeError, ValueError):
            pass

    return _write_test_files(
        test_dir=test_dir,
        slug=slug,
        test_number=test_number,
        status="grading_failed",
        test_data=test_data,
        submission=submission,
        results=None,
    )


def render_existing_practice_test_html(test_dir: Path, slug: str) -> str | None:
    test_file = test_dir / "test.json"
    if not test_file.is_file():
        return None
    test_number = test_number_from_slug(slug)
    try:
        test_data = normalize_test_data(json.loads(test_file.read_text(encoding="utf-8")), test_number=test_number)
    except (OSError, json.JSONDecodeError, ValueError, TypeError):
        return None

    submission: dict[str, Any] | None = None
    sub_file = test_dir / "submission.json"
    if sub_file.is_file():
        try:
            submission = json.loads(sub_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            submission = None

    results: dict[str, Any] | None = None
    res_file = test_dir / "results.json"
    if res_file.is_file():
        try:
            results = normalize_results_data(json.loads(res_file.read_text(encoding="utf-8")), test_data)
        except (OSError, json.JSONDecodeError, ValueError, TypeError):
            results = None

    status = "ready"
    meta_file = test_dir / "meta.json"
    if meta_file.is_file():
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
            tm = meta.get("test_meta") if isinstance(meta, dict) else None
            if isinstance(tm, dict) and tm.get("status") in {"ready", "grading", "graded", "grading_failed"}:
                status = str(tm["status"])
        except (OSError, json.JSONDecodeError):
            pass
    if results is not None:
        status = "graded"

    return render_practice_test_html(
        slug=slug,
        test_number=test_number,
        status=status,
        test_data=test_data,
        submission=submission,
        results=results,
    )


PRACTICE_TEST_HTML_TEMPLATE = r"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
  <meta name="color-scheme" content="light dark">
  <meta name="theme-color" content="#f8f7f4" media="(prefers-color-scheme: light)">
  <meta name="theme-color" content="#131518" media="(prefers-color-scheme: dark)">
  <title>__TITLE__</title>
  <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/katex@0.19.1/dist/katex.min.css" integrity="sha384-WwGtaC6ywCHxA5cstpj/3+xIZvTez8dq2IcBQaXRkenHZ7FVVq1ZROtURwfbtTlG" crossorigin="anonymous">
  <script defer src="https://cdn.jsdelivr.net/npm/katex@0.19.1/dist/katex.min.js" integrity="sha384-a1WQdjRj162i159OYq041X6I4K8NenkrI09LlPmiHg0YOb7CR+wJOraXwK9abpnE" crossorigin="anonymous"></script>
  <style>
    :root {
      color-scheme: light dark;
      --bg-light: #f8f7f4;
      --bg-dark: #131518;
      --surface-light: #ffffff;
      --surface-dark: #1b1e23;
      --surface-2-light: #f0eee9;
      --surface-2-dark: #232830;
      --border-light: #dedad1;
      --border-dark: #303640;
      --text-light: #1a1c1e;
      --text-dark: #eceff4;
      --muted-light: #5c626b;
      --muted-dark: #9aa3b2;
      --accent-light: #1e4e79;
      --accent-dark: #6cb2eb;
      --accent-fg-light: #ffffff;
      --accent-fg-dark: #0c1926;
      --success-light: #1b6e3c;
      --success-dark: #5fd08c;
      --warning-light: #9e5210;
      --warning-dark: #f0a95e;
      --danger-light: #a62626;
      --danger-dark: #f08080;
      --scrollbar-thumb-light: #747b86;
      --scrollbar-thumb-dark: #7d8796;

      --bg: var(--bg-light);
      --surface: var(--surface-light);
      --surface-2: var(--surface-2-light);
      --border: var(--border-light);
      --text: var(--text-light);
      --muted: var(--muted-light);
      --accent: var(--accent-light);
      --accent-fg: var(--accent-fg-light);
      --success: var(--success-light);
      --warning: var(--warning-light);
      --danger: var(--danger-light);
      --scrollbar-thumb: var(--scrollbar-thumb-light);

      --radius: 12px;
      --radius-sm: 8px;
      --target-size: 24px;
      --font-sans: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
      --font-mono: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    }
    @media (prefers-color-scheme: dark) {
      :root {
        --bg: var(--bg-dark);
        --surface: var(--surface-dark);
        --surface-2: var(--surface-2-dark);
        --border: var(--border-dark);
        --text: var(--text-dark);
        --muted: var(--muted-dark);
        --accent: var(--accent-dark);
        --accent-fg: var(--accent-fg-dark);
        --success: var(--success-dark);
        --warning: var(--warning-dark);
        --danger: var(--danger-dark);
        --scrollbar-thumb: var(--scrollbar-thumb-dark);
      }
    }
    @supports (color: light-dark(white, black)) {
      :root {
        --bg: light-dark(var(--bg-light), var(--bg-dark));
        --surface: light-dark(var(--surface-light), var(--surface-dark));
        --surface-2: light-dark(var(--surface-2-light), var(--surface-2-dark));
        --border: light-dark(var(--border-light), var(--border-dark));
        --text: light-dark(var(--text-light), var(--text-dark));
        --muted: light-dark(var(--muted-light), var(--muted-dark));
        --accent: light-dark(var(--accent-light), var(--accent-dark));
        --accent-fg: light-dark(var(--accent-fg-light), var(--accent-fg-dark));
        --success: light-dark(var(--success-light), var(--success-dark));
        --warning: light-dark(var(--warning-light), var(--warning-dark));
        --danger: light-dark(var(--danger-light), var(--danger-dark));
        --scrollbar-thumb: light-dark(var(--scrollbar-thumb-light), var(--scrollbar-thumb-dark));
      }
    }
    @media (pointer: coarse) {
      :root { --target-size: 44px; }
    }
    html {
      font-size: 100%;
      accent-color: var(--accent);
      scrollbar-color: var(--scrollbar-thumb) transparent;
      scroll-padding-bottom: calc(5.5rem + env(safe-area-inset-bottom, 0px));
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      padding: 1.15rem 1.25rem calc(3.5rem + env(safe-area-inset-bottom, 0px));
      background: var(--bg);
      color: var(--text);
      font-family: var(--font-sans);
      font-size: 0.9375rem;
      line-height: 1.55;
      overflow-wrap: break-word;
    }
    img { max-inline-size: 100%; block-size: auto; }
    :where(a, code) { overflow-wrap: anywhere; }
    .visually-hidden:where(:not(:focus-within, :active)) {
      position: absolute !important;
      clip-path: inset(50%) !important;
      overflow: hidden !important;
      width: 1px !important;
      height: 1px !important;
      margin: -1px !important;
      padding: 0 !important;
      border: 0 !important;
      white-space: nowrap !important;
    }
    .container {
      max-width: 780px;
      margin: 0 auto;
      display: flex;
      flex-direction: column;
      gap: 1rem;
    }
    .test-form {
      display: flex;
      flex-direction: column;
      gap: 1rem;
    }
    .test-header {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 1.05rem 1.2rem;
      display: flex;
      flex-direction: column;
      gap: 0.75rem;
    }
    .header-top {
      display: flex;
      align-items: flex-start;
      justify-content: space-between;
      gap: 0.75rem 1rem;
      flex-wrap: wrap;
    }
    .title-wrap {
      display: flex;
      flex-direction: column;
      gap: 0.45rem;
      min-inline-size: 0;
      flex: 1 1 220px;
    }
    .test-title {
      margin: 0;
      font-size: 1.25rem;
      line-height: 1.3;
      text-wrap: balance;
    }
    .meta-row {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 0.5rem;
      font-size: 0.84rem;
      color: var(--muted);
    }
    .badge {
      display: inline-block;
      max-width: 100%;
      overflow: hidden;
      text-overflow: ellipsis;
      text-align: center;
      padding: 0.2rem 0.5rem;
      border-radius: 6px;
      font-size: 0.75rem;
      font-weight: 600;
      line-height: 1.2;
      min-height: auto;
      white-space: nowrap;
      border: 1px solid var(--border);
      background: var(--surface-2);
      color: var(--text);
    }
    .badge.accent {
      color: var(--accent);
      border-color: color-mix(in srgb, var(--accent) 32%, var(--border));
      background: color-mix(in srgb, var(--accent) 12%, var(--surface));
    }
    .badge.correct {
      color: var(--success);
      border-color: color-mix(in srgb, var(--success) 32%, var(--border));
      background: color-mix(in srgb, var(--success) 12%, var(--surface));
    }
    .badge.partial {
      color: var(--warning);
      border-color: color-mix(in srgb, var(--warning) 32%, var(--border));
      background: color-mix(in srgb, var(--warning) 12%, var(--surface));
    }
    .badge.incorrect {
      color: var(--danger);
      border-color: color-mix(in srgb, var(--danger) 32%, var(--border));
      background: color-mix(in srgb, var(--danger) 12%, var(--surface));
    }
    .instructions {
      margin: 0;
      color: var(--muted);
      font-size: 0.92rem;
      text-wrap: pretty;
    }
    .header-actions {
      display: flex;
      gap: 0.5rem;
      flex-wrap: wrap;
      flex-shrink: 0;
    }
    .num {
      font-variant-numeric: tabular-nums;
    }
    .exam-timer {
      display: inline-flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 0.35rem;
      padding: 0.2rem 0.45rem;
      border-radius: 6px;
      border: 1px solid var(--border);
      background: var(--surface-2);
      font-size: 0.75rem;
    }
    .exam-timer.running {
      border-color: color-mix(in srgb, var(--accent) 32%, var(--border));
      background: color-mix(in srgb, var(--accent) 12%, var(--surface));
    }
    .exam-timer.low {
      border-color: color-mix(in srgb, var(--warning) 32%, var(--border));
      background: color-mix(in srgb, var(--warning) 12%, var(--surface));
    }
    .exam-timer.expired {
      border-color: color-mix(in srgb, var(--danger) 32%, var(--border));
      background: color-mix(in srgb, var(--danger) 12%, var(--surface));
    }
    .timer-readout {
      font-weight: 700;
      font-size: 0.82rem;
      line-height: 1.2;
      min-inline-size: 3.2rem;
      text-align: center;
      color: var(--text);
    }
    .exam-timer.expired .timer-readout {
      color: var(--danger);
    }
    .timer-ctrl-btn {
      display: inline-block;
      text-align: center;
      background: var(--surface);
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 0.2rem 0.5rem;
      font-size: 0.75rem;
      font-weight: 600;
      line-height: 1.2;
      min-height: auto;
      min-block-size: auto;
      min-inline-size: auto;
      white-space: nowrap;
    }
    .timer-ctrl-btn:hover {
      border-color: var(--accent);
      color: var(--accent);
    }
    .q-nav {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 0.65rem 0.85rem;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 0.6rem;
      flex-wrap: wrap;
    }
    .q-nav-pills {
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 0.35rem;
      min-inline-size: 0;
    }
    .q-nav-btn {
      display: inline-block;
      text-align: center;
      padding: 0.2rem 0.5rem;
      border-radius: 6px;
      border: 1px solid var(--border);
      background: var(--surface-2);
      color: var(--muted);
      font-size: 0.75rem;
      font-weight: 600;
      line-height: 1.2;
      min-height: auto;
      min-block-size: auto;
      min-inline-size: 2.2rem;
      white-space: nowrap;
    }
    .q-nav-btn:hover {
      border-color: var(--accent);
      color: var(--text);
    }
    .q-nav-btn.is-answered {
      color: var(--accent);
      border-color: color-mix(in srgb, var(--accent) 32%, var(--border));
      background: color-mix(in srgb, var(--accent) 12%, var(--surface));
    }
    .q-nav-btn.is-flagged {
      color: var(--warning);
      border-color: color-mix(in srgb, var(--warning) 32%, var(--border));
      background: color-mix(in srgb, var(--warning) 12%, var(--surface));
    }
    .q-nav-btn.correct {
      color: var(--success);
      border-color: color-mix(in srgb, var(--success) 32%, var(--border));
      background: color-mix(in srgb, var(--success) 12%, var(--surface));
    }
    .q-nav-btn.partial {
      color: var(--warning);
      border-color: color-mix(in srgb, var(--warning) 32%, var(--border));
      background: color-mix(in srgb, var(--warning) 12%, var(--surface));
    }
    .q-nav-btn.incorrect {
      color: var(--danger);
      border-color: color-mix(in srgb, var(--danger) 32%, var(--border));
      background: color-mix(in srgb, var(--danger) 12%, var(--surface));
    }
    .q-nav-btn.is-filtered-out {
      opacity: 0.45;
    }
    .q-nav-meta {
      display: inline-flex;
      align-items: center;
      gap: 0.45rem;
      flex-wrap: wrap;
      font-size: 0.8rem;
      color: var(--muted);
    }
    .filter-toggle-btn {
      display: inline-block;
      text-align: center;
      background: var(--surface-2);
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 0.2rem 0.5rem;
      font-size: 0.75rem;
      font-weight: 600;
      line-height: 1.2;
      min-height: auto;
      min-block-size: auto;
      white-space: nowrap;
    }
    .filter-toggle-btn:hover {
      border-color: var(--accent);
    }
    .filter-toggle-btn[aria-pressed="true"] {
      color: var(--accent-fg);
      background: var(--accent);
      border-color: var(--accent);
    }
    .q-head-right {
      display: inline-flex;
      align-items: center;
      gap: 0.4rem;
      flex-wrap: wrap;
    }
    .flag-btn {
      display: inline-block;
      text-align: center;
      background: var(--surface-2);
      color: var(--muted);
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 0.2rem 0.5rem;
      font-size: 0.75rem;
      font-weight: 600;
      line-height: 1.2;
      min-height: auto;
      min-block-size: auto;
      white-space: nowrap;
    }
    .flag-btn:hover {
      border-color: var(--warning);
      color: var(--warning);
    }
    .flag-btn[aria-pressed="true"] {
      color: var(--warning);
      border-color: color-mix(in srgb, var(--warning) 32%, var(--border));
      background: color-mix(in srgb, var(--warning) 12%, var(--surface));
    }
    @supports (text-box: trim-both cap alphabetic) {
      .badge,
      .timer-ctrl-btn,
      .q-nav-btn,
      .filter-toggle-btn,
      .flag-btn {
        padding-block: 0.28rem;
        text-box: trim-both cap alphabetic;
      }
      .badge > span,
      .timer-readout,
      .timer-ctrl-btn > span,
      .q-nav-btn > span,
      .filter-toggle-btn > span,
      .flag-btn > span {
        text-box: trim-both cap alphabetic;
      }
    }
    @media (pointer: coarse) {
      .q-nav-btn,
      .filter-toggle-btn {
        display: inline-flex;
        align-items: center;
        justify-content: center;
        min-block-size: 44px;
        min-inline-size: 44px;
      }
      .timer-ctrl-btn,
      .flag-btn {
        display: inline-flex;
        align-items: center;
        justify-content: center;
        min-block-size: 36px;
        min-inline-size: 36px;
      }
    }
    .q-card.is-flagged {
      border-left: 4px solid var(--warning);
    }
    .q-card[hidden] {
      display: none !important;
    }
    button {
      font: inherit;
      cursor: pointer;
      border-radius: 8px;
      min-block-size: var(--target-size);
      min-inline-size: var(--target-size);
    }
    :where(button, summary, textarea, input, .table-wrapper):focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    .primary-btn {
      background: var(--accent);
      color: var(--accent-fg);
      border: 1px solid transparent;
      padding: 0.48rem 0.95rem;
      font-weight: 600;
      font-size: 0.9rem;
    }
    .primary-btn:disabled {
      opacity: 0.55;
      cursor: not-allowed;
    }
    .ghost-btn {
      background: transparent;
      color: var(--text);
      border: 1px solid var(--border);
      padding: 0.42rem 0.8rem;
      font-size: 0.86rem;
    }
    .ghost-btn:hover { background: var(--surface-2); }
    .ghost-btn:disabled { opacity: 0.5; cursor: not-allowed; }
    .banner {
      background: var(--surface);
      border: 1px solid var(--border);
      border-left: 4px solid var(--accent);
      border-radius: 10px;
      padding: 0.9rem 1.05rem;
      display: flex;
      flex-direction: column;
      gap: 0.6rem;
    }
    .banner.warn { border-left-color: var(--warning); }
    .banner.graded { border-left-color: var(--success); }
    .score-hero {
      display: flex;
      align-items: baseline;
      gap: 0.75rem;
      flex-wrap: wrap;
    }
    .score-pct {
      font-size: 2rem;
      font-weight: 700;
      line-height: 1.1;
    }
    .score-pts {
      color: var(--muted);
      font-size: 0.96rem;
    }
    .pill-group {
      display: flex;
      flex-wrap: wrap;
      gap: 0.4rem;
      align-items: center;
      font-size: 0.82rem;
    }
    .pill-label {
      color: var(--muted);
      font-weight: 600;
      margin-inline-end: 0.2rem;
    }
    .q-card {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 1.05rem 1.2rem;
      display: flex;
      flex-direction: column;
      gap: 0.8rem;
    }
    .q-card.correct { border-left: 4px solid var(--success); }
    .q-card.partial { border-left: 4px solid var(--warning); }
    .q-card.incorrect { border-left: 4px solid var(--danger); }
    .q-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 0.4rem 0.6rem;
      flex-wrap: wrap;
    }
    .q-meta {
      display: flex;
      align-items: center;
      gap: 0.4rem;
      flex-wrap: wrap;
      min-inline-size: 0;
    }
    .q-tags-row {
      display: flex;
      align-items: center;
      gap: 0.35rem;
      flex-wrap: wrap;
      margin-top: -0.35rem;
    }
    .q-num {
      margin: 0;
      font-weight: 700;
      font-size: 0.96rem;
    }
    .q-prompt p { margin: 0.45rem 0; text-wrap: pretty; }
    .q-prompt p:first-child { margin-top: 0; }
    .q-prompt p:last-child { margin-bottom: 0; }
    .q-prompt ul, .q-prompt ol { margin: 0.45rem 0; padding-inline-start: 1.4rem; }
    .q-prompt li { margin-block: 0.25rem; text-wrap: pretty; }
    .choices-fieldset {
      border: none;
      margin: 0;
      padding: 0;
    }
    .choices {
      display: flex;
      flex-direction: column;
      gap: 0.45rem;
    }
    .choice-option {
      display: flex;
      align-items: flex-start;
      gap: 0.65rem;
      padding: 0.65rem 0.8rem;
      min-block-size: var(--target-size);
      border: 1px solid var(--border);
      border-radius: 9px;
      background: var(--bg);
      cursor: pointer;
    }
    .choice-option:hover:not(.readonly) {
      border-color: var(--accent);
    }
    .choice-option.selected,
    .choice-option:not(.readonly):has(input:checked) {
      border-color: var(--accent);
      background: color-mix(in srgb, var(--accent) 10%, var(--bg));
    }
    .choice-option.is-key {
      border-color: var(--success);
      background: color-mix(in srgb, var(--success) 10%, var(--bg));
    }
    .choice-option.is-wrong {
      border-color: var(--danger);
      background: color-mix(in srgb, var(--danger) 10%, var(--bg));
    }
    .choice-option input[type="radio"] {
      margin-top: 0.22rem;
      accent-color: var(--accent);
      flex-shrink: 0;
    }
    .choice-id {
      font-weight: 700;
      min-inline-size: 1.35rem;
      color: var(--muted);
    }
    .growable-textarea {
      width: 100%;
    }
    .answer-textarea {
      display: block;
      width: 100%;
      font-family: inherit;
      font-size: max(1rem, 1em);
      line-height: 1.5;
      color: var(--text);
      background: var(--bg);
      border: 1px solid var(--border);
      border-radius: 9px;
      padding: 0.65rem 0.8rem;
      field-sizing: content;
      height: auto;
      resize: vertical;
      min-block-size: 5lh;
      max-block-size: 24lh;
    }
    .answer-textarea.short {
      min-block-size: 2.8lh;
      max-block-size: 12lh;
    }
    @supports not (field-sizing: content) {
      .growable-textarea {
        display: grid;
      }
      .growable-textarea::after,
      .growable-textarea > .answer-textarea {
        grid-area: 1 / 1 / 2 / 2;
        font-family: inherit;
        font-size: max(1rem, 1em);
        line-height: 1.5;
        padding: 0.65rem 0.8rem;
        border: 1px solid var(--border);
        border-radius: 9px;
        min-block-size: 5lh;
        max-block-size: 24lh;
      }
      .growable-textarea.short::after,
      .growable-textarea.short > .answer-textarea {
        min-block-size: 2.8lh;
        max-block-size: 12lh;
      }
      .growable-textarea::after {
        content: attr(data-replicated-value) " ";
        white-space: pre-wrap;
        word-break: break-word;
        visibility: hidden;
      }
      .growable-textarea > .answer-textarea {
        overflow: auto;
      }
    }
    .photo-row {
      display: flex;
      flex-direction: column;
      gap: 0.5rem;
    }
    .photo-controls {
      display: flex;
      align-items: center;
      gap: 0.5rem;
      flex-wrap: wrap;
    }
    .photo-hint {
      font-size: 0.8rem;
      color: var(--muted);
    }
    .photo-grid {
      display: flex;
      flex-wrap: wrap;
      gap: 0.6rem;
    }
    .photo-thumb {
      position: relative;
      border: 1px solid var(--border);
      border-radius: 8px;
      overflow: hidden;
      background: var(--surface-2);
      width: 116px;
      display: flex;
      flex-direction: column;
    }
    .photo-thumb img {
      width: 116px;
      height: 88px;
      object-fit: cover;
      display: block;
    }
    .photo-zoom-btn {
      display: block;
      padding: 0;
      margin: 0;
      border: 0;
      border-radius: 0;
      background: transparent;
      min-block-size: 0;
      min-inline-size: 0;
      width: 116px;
      height: 88px;
      overflow: hidden;
      cursor: zoom-in;
    }
    .photo-zoom-btn:hover img {
      opacity: 0.9;
    }
    .photo-caption {
      font-size: 0.72rem;
      color: var(--muted);
      padding: 0.2rem 0.35rem;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .photo-rm {
      position: absolute;
      top: 4px;
      right: 4px;
      min-block-size: 24px;
      min-inline-size: 24px;
      width: 24px;
      height: 24px;
      border-radius: 50%;
      border: none;
      background: rgb(0 0 0 / 0.75);
      color: #ffffff;
      font-size: 0.74rem;
      display: grid;
      place-items: center;
      padding: 0;
    }
    .readonly-answer {
      padding: 0.65rem 0.8rem;
      border-radius: 8px;
      background: var(--surface-2);
      border: 1px solid var(--border);
      white-space: pre-wrap;
      font-size: 0.93rem;
    }
    .readonly-answer.empty {
      color: var(--muted);
      font-style: italic;
    }
    .feedback-box {
      padding: 0.7rem 0.85rem;
      border-radius: 9px;
      background: var(--surface-2);
      border: 1px solid var(--border);
      font-size: 0.93rem;
    }
    .feedback-box h3 {
      margin: 0 0 0.35rem;
      font-size: 0.8rem;
      text-transform: uppercase;
      letter-spacing: 0.05em;
      color: var(--muted);
    }
    .solution-details {
      border: 1px solid var(--border);
      border-radius: 9px;
      padding: 0.5rem 0.75rem;
      background: var(--bg);
    }
    .solution-details summary {
      cursor: pointer;
      font-weight: 600;
      font-size: 0.88rem;
      color: var(--accent);
      padding-block: 0.15rem;
    }
    .solution-body {
      margin-top: 0.55rem;
      font-size: 0.92rem;
    }
    .q-footer {
      display: flex;
      justify-content: flex-end;
      gap: 0.5rem;
      flex-wrap: wrap;
    }
    .submit-bar {
      position: sticky;
      bottom: max(0.75rem, env(safe-area-inset-bottom, 0px));
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 0.75rem 1rem;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 0.75rem;
      flex-wrap: wrap;
      box-shadow: 0 8px 24px rgb(0 0 0 / 0.18);
    }
    .progress-text {
      font-size: 0.88rem;
      color: var(--muted);
    }
    .error-msg {
      color: var(--danger);
      font-size: 0.86rem;
      margin: 0.2rem 0 0;
    }
    .error-msg:empty { display: none; }
    .table-wrapper {
      overflow-x: auto;
      max-inline-size: 100%;
      margin: 0.65rem 0;
      border: 1px solid var(--border);
      border-radius: 8px;
      background: var(--bg);
    }
    .table-wrapper table {
      width: 100%;
      border-collapse: separate;
      border-spacing: 0;
      font-size: 0.9rem;
    }
    .table-wrapper thead {
      position: sticky;
      inset-block-start: 0;
      z-index: 1;
    }
    .table-wrapper th,
    .table-wrapper td {
      padding: 0.48rem 0.7rem;
      text-align: left;
      border-bottom: 1px solid var(--border);
      border-right: 1px solid var(--border);
    }
    .table-wrapper th:last-child,
    .table-wrapper td:last-child {
      border-right: none;
    }
    .table-wrapper tbody tr:last-child td {
      border-bottom: none;
    }
    .table-wrapper th {
      background: var(--surface-2);
      font-weight: 600;
      white-space: nowrap;
    }
    .math-block {
      margin: 0.65rem 0;
      overflow-x: auto;
      text-align: center;
    }
    pre {
      background: var(--surface-2);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 0.65rem;
      overflow-x: auto;
      font-family: var(--font-mono);
      font-size: 0.84rem;
    }
    code {
      font-family: var(--font-mono);
      font-size: 0.88em;
      background: var(--surface-2);
      padding: 0.1rem 0.28rem;
      border-radius: 4px;
    }
    pre code { background: none; padding: 0; }
    dialog[open] {
      width: min(400px, calc(100vw - 2rem));
      border: 1px solid var(--border);
      border-radius: 14px;
      background: var(--surface);
      color: var(--text);
      padding: 1.25rem;
    }
    dialog:modal { overscroll-behavior: contain; }
    dialog::backdrop {
      background: rgb(0 0 0 / 0.5);
      overflow: hidden;
      overscroll-behavior: contain;
    }
    dialog h1 {
      margin: 0 0 0.5rem;
      font-size: 1.1rem;
      text-wrap: balance;
    }
    dialog p {
      margin: 0 0 1rem;
      color: var(--muted);
      font-size: 0.92rem;
    }
    .dialog-actions {
      display: flex;
      justify-content: flex-end;
      gap: 0.5rem;
    }
    #photo-lightbox[open] {
      width: min(92vw, 960px);
      max-width: min(92vw, 960px);
      padding: 0.9rem 1rem 1rem;
    }
    .lightbox-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 0.75rem;
      margin-bottom: 0.65rem;
    }
    .lightbox-head h1 {
      margin: 0;
      font-size: 0.96rem;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
      min-width: 0;
    }
    .lightbox-body {
      display: flex;
      justify-content: center;
      align-items: center;
      background: var(--bg);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 0.5rem;
      overflow: auto;
    }
    .lightbox-body img {
      display: block;
      max-width: 100%;
      max-height: 75dvh;
      width: auto;
      height: auto;
      object-fit: contain;
    }
    @media print {
      :root {
        --bg: #ffffff;
        --surface: #ffffff;
        --surface-2: #f5f5f5;
        --border: #cccccc;
        --text: #111111;
        --muted: #444444;
      }
      body {
        padding: 0;
        background: #ffffff;
        color: #111111;
        font-size: 11pt;
      }
      .header-actions,
      .exam-timer,
      .q-nav,
      .flag-btn,
      .hint-btn,
      .submit-bar,
      .photo-controls,
      .photo-rm,
      .q-footer,
      dialog {
        display: none !important;
      }
      .test-header,
      .banner,
      .q-card {
        box-shadow: none;
        break-inside: avoid;
      }
      .answer-textarea {
        min-block-size: 3.5rem;
        border: 1px solid #999999;
      }
      .photo-thumb {
        width: auto;
        max-width: 240px;
      }
      .photo-zoom-btn,
      .photo-thumb img {
        width: auto;
        height: auto;
        max-height: 220px;
        object-fit: contain;
      }
    }
  </style>
</head>
<body>
  <script id="practice-test-state" type="application/json">__STATE_JSON__</script>
  <main id="root" class="container"></main>
  <dialog id="confirm-submit-dialog" closedby="any" aria-labelledby="confirm-submit-title">
    <h1 id="confirm-submit-title">Submit incomplete test?</h1>
    <p id="confirm-submit-msg"></p>
    <form method="dialog" autocomplete="off" class="dialog-actions">
      <button id="confirm-submit-cancel" type="submit" value="cancel" class="ghost-btn">Keep working</button>
      <button type="submit" value="submit" class="primary-btn">Submit anyway</button>
    </form>
  </dialog>
  <dialog id="photo-lightbox" closedby="any" aria-labelledby="photo-lightbox-title">
    <div class="lightbox-head">
      <h1 id="photo-lightbox-title">Photo preview</h1>
      <form method="dialog" autocomplete="off">
        <button id="photo-lightbox-close" type="submit" value="close" class="ghost-btn">Close</button>
      </form>
    </div>
    <div class="lightbox-body">
      <img id="photo-lightbox-img" alt="">
    </div>
  </dialog>
  <script>
    const DATA = JSON.parse(document.getElementById("practice-test-state").textContent || "{}");
    const root = document.getElementById("root");
    const confirmDialog = document.getElementById("confirm-submit-dialog");
    const confirmMsg = document.getElementById("confirm-submit-msg");
    const photoLightbox = document.getElementById("photo-lightbox");
    const photoLightboxTitle = document.getElementById("photo-lightbox-title");
    const photoLightboxImg = document.getElementById("photo-lightbox-img");
    const SUPPORTS_FIELD_SIZING = typeof CSS !== "undefined" && CSS.supports("field-sizing", "content");
    const NO_AUTOFILL_ATTRS = Object.freeze({
      autocomplete: "off",
      "data-1p-ignore": "true",
      "data-lpignore": "true",
      "data-bwignore": "true",
      "data-form-type": "other",
    });
    function disableAutofill(el) {
      if (!el) return el;
      const tag = el.tagName?.toLowerCase();
      if (tag === "form") {
        el.setAttribute("autocomplete", "off");
      } else if (tag === "input" || tag === "textarea") {
        for (const [k, v] of Object.entries(NO_AUTOFILL_ATTRS)) {
          el.setAttribute(k, v);
        }
      }
      return el;
    }
    const DRAFT_STORAGE_KEY = `study.testDraft.${DATA.slug || "test"}`;
    const draft = {};
    const pendingFiles = {};
    const flagged = {};
    let submitting = false;
    let draftSaveTimer = null;
    let missedOnly = false;
    let timerInterval = null;
    let timerRunning = false;
    let timerInitialSec = Math.max(60, Math.round(Number(DATA.test?.estimated_minutes || 15) * 60));
    let timerRemainingSec = timerInitialSec;
    let retakeBtnRef = null;
    let retakeBtnLabel = "";
    const REDUCED_MOTION = typeof window !== "undefined"
      && window.matchMedia
      && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    function formatTimer(totalSec) {
      const clamped = Math.max(0, Math.floor(totalSec));
      const hrs = Math.floor(clamped / 3600);
      const mins = Math.floor((clamped % 3600) / 60);
      const secs = clamped % 60;
      const mm = String(mins).padStart(2, "0");
      const ss = String(secs).padStart(2, "0");
      return hrs > 0 ? `${hrs}:${mm}:${ss}` : `${mm}:${ss}`;
    }

    function stopExamTimer() {
      if (timerInterval !== null) {
        window.clearInterval(timerInterval);
        timerInterval = null;
      }
      timerRunning = false;
    }

    window.addEventListener("pagehide", stopExamTimer);

    function syncTimerUi() {
      const wrap = document.getElementById("exam-timer");
      const readout = document.getElementById("timer-readout");
      const toggleBtn = document.getElementById("timer-toggle-btn");
      if (!wrap || !readout || !toggleBtn) return;
      readout.textContent = formatTimer(timerRemainingSec);
      wrap.classList.toggle("running", timerRunning && timerRemainingSec > 0);
      wrap.classList.toggle("low", timerRemainingSec > 0 && timerRemainingSec <= 120);
      wrap.classList.toggle("expired", timerRemainingSec <= 0);
      toggleBtn.setAttribute("aria-pressed", timerRunning ? "true" : "false");
      if (timerRemainingSec <= 0) {
        toggleBtn.textContent = "Time's up";
        toggleBtn.disabled = true;
      } else {
        toggleBtn.disabled = false;
        toggleBtn.textContent = timerRunning
          ? "Pause"
          : (timerRemainingSec < timerInitialSec ? "Resume" : "Start");
      }
    }

    function toggleExamTimer() {
      if (timerRemainingSec <= 0) return;
      if (timerRunning) {
        stopExamTimer();
      } else {
        timerRunning = true;
        timerInterval = window.setInterval(() => {
          timerRemainingSec = Math.max(0, timerRemainingSec - 1);
          if (timerRemainingSec <= 0) {
            stopExamTimer();
          }
          syncTimerUi();
        }, 1000);
      }
      syncTimerUi();
    }

    function resetExamTimer() {
      stopExamTimer();
      timerRemainingSec = timerInitialSec;
      syncTimerUi();
    }

    function isQuestionAnswered(qid) {
      const d = draft[qid] || {};
      const files = pendingFiles[qid] || [];
      return Boolean((d.choice || "").trim() || (d.text || "").trim() || files.length > 0);
    }

    function countFlagged() {
      let n = 0;
      for (const q of DATA.test?.questions || []) {
        if (flagged[q.id]) n += 1;
      }
      return n;
    }

    function updateQuestionNav() {
      if (DATA.status !== "ready") return;
      const questions = DATA.test?.questions || [];
      questions.forEach((q, idx) => {
        const pill = document.getElementById(`q-nav-${q.id}`);
        if (!pill) return;
        const answered = isQuestionAnswered(q.id);
        const isFlagged = Boolean(flagged[q.id]);
        pill.classList.toggle("is-answered", answered);
        pill.classList.toggle("is-flagged", isFlagged);
        const bits = [`Q${idx + 1}`];
        if (isFlagged) bits.push("⚑");
        else if (answered) bits.push("✓");
        pill.textContent = bits.join(" ");
        const statusParts = [];
        if (answered) statusParts.push("answered");
        if (isFlagged) statusParts.push("flagged for review");
        pill.setAttribute(
          "aria-label",
          statusParts.length
            ? `Jump to Question ${idx + 1} (${statusParts.join(", ")})`
            : `Jump to Question ${idx + 1} (unanswered)`,
        );
      });
      const summaryEl = document.getElementById("q-nav-summary");
      if (summaryEl) {
        const fCount = countFlagged();
        const aCount = countAnswered();
        summaryEl.textContent = fCount > 0
          ? `${aCount}/${questions.length} answered · ${fCount} flagged`
          : `${aCount}/${questions.length} answered`;
      }
    }

    function applyMissedFilter() {
      if (DATA.status !== "graded") return;
      const resultsById = new Map((DATA.results?.questions || []).map((r) => [r.id, r]));
      for (const q of DATA.test?.questions || []) {
        const res = resultsById.get(q.id);
        const isCorrect = res?.status === "correct";
        const card = document.getElementById(`q-card-${q.id}`);
        if (card) card.hidden = missedOnly && isCorrect;
        const navBtn = document.getElementById(`q-nav-${q.id}`);
        if (navBtn) navBtn.classList.toggle("is-filtered-out", missedOnly && isCorrect);
      }
      const toggleBtn = document.getElementById("missed-only-toggle");
      if (toggleBtn) {
        toggleBtn.setAttribute("aria-pressed", missedOnly ? "true" : "false");
      }
    }

    function jumpToQuestion(qid) {
      if (DATA.status === "graded" && missedOnly) {
        const cardCheck = document.getElementById(`q-card-${qid}`);
        if (cardCheck && cardCheck.hidden) {
          missedOnly = false;
          applyMissedFilter();
        }
      }
      const card = document.getElementById(`q-card-${qid}`);
      if (card) {
        card.scrollIntoView({ behavior: REDUCED_MOTION ? "auto" : "smooth", block: "start" });
      }
    }

    function loadLocalDraft() {
      try {
        const raw = window.localStorage.getItem(DRAFT_STORAGE_KEY);
        if (!raw) return null;
        const parsed = JSON.parse(raw);
        return parsed && typeof parsed === "object" ? parsed : null;
      } catch {
        return null;
      }
    }

    function saveLocalDraft(answers) {
      try {
        const hasAny = Object.values(answers || {}).some((a) => (a?.choice || "").trim() || (a?.text || "").trim());
        if (hasAny) {
          window.localStorage.setItem(DRAFT_STORAGE_KEY, JSON.stringify(answers));
        } else {
          window.localStorage.removeItem(DRAFT_STORAGE_KEY);
        }
      } catch {
        // Sandboxed opaque iframes disallow direct localStorage; parent window persists via postMessage.
      }
    }

    function clearLocalDraft() {
      try {
        window.localStorage.removeItem(DRAFT_STORAGE_KEY);
      } catch { /* ignore */ }
    }

    if (!("closedBy" in HTMLDialogElement.prototype)) {
      const outside = (e, dialog) => {
        const r = dialog.getBoundingClientRect();
        return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
      };
      for (const dlg of [confirmDialog, photoLightbox]) {
        if (!dlg) continue;
        let pressedOutside = false;
        dlg.addEventListener("pointerdown", (e) => { pressedOutside = outside(e, dlg); });
        dlg.addEventListener("pointerup", (e) => {
          if (pressedOutside && outside(e, dlg)) dlg.close("");
          pressedOutside = false;
        });
      }
    }

    function openPhotoLightbox(src, title) {
      if (!photoLightbox || !photoLightboxImg || !src) return;
      photoLightboxTitle.textContent = title || "Photo preview";
      photoLightboxImg.src = src;
      photoLightboxImg.alt = title || "Uploaded work photo";
      photoLightbox.showModal();
      document.getElementById("photo-lightbox-close")?.focus();
    }

    photoLightbox?.addEventListener("close", () => {
      photoLightbox.returnValue = "";
    });

    const localSavedDraft = DATA.status === "ready" ? loadLocalDraft() : null;
    if (DATA.status !== "ready") {
      clearLocalDraft();
    }
    for (const q of DATA.test?.questions || []) {
      const saved = DATA.submission?.answers?.[q.id] || {};
      const localAns = localSavedDraft?.[q.id] || {};
      draft[q.id] = {
        choice: saved.choice || localAns.choice || "",
        text: saved.text || localAns.text || "",
      };
      pendingFiles[q.id] = [];
    }

    function renderMathNode(tex, displayMode) {
      const el = document.createElement(displayMode ? "div" : "span");
      el.className = displayMode ? "math-block" : "math-inline";
      if (window.katex && typeof window.katex.render === "function") {
        try {
          window.katex.render(tex, el, { displayMode, throwOnError: false, strict: false, trust: false });
          return el;
        } catch { /* fallback */ }
      }
      el.textContent = displayMode ? `$$${tex}$$` : `$${tex}$`;
      return el;
    }

    function appendInline(parent, text, depth = 0) {
      if (!text) return;
      if (depth > 4) {
        parent.append(document.createTextNode(text));
        return;
      }
      const pattern = /(`([^`\n]+)`|\\\$|\$\$([^$\n]+?)\$\$|\\\[([^\n]+?)\\\]|\\\(([^\n]+?)\\\)|(?<!\\)\$(?!\s)((?:\\.|[^$\\`\n])+?)(?<!\s)\$(?!\d)|\*\*([^*\n]+?(?:\*[^*\n]+?)*)\*\*|\*([^*\n]+?)\*)/g;
      let last = 0;
      let match;
      while ((match = pattern.exec(text)) !== null) {
        if (match[0].length === 0) { pattern.lastIndex += 1; continue; }
        if (match.index > last) parent.append(document.createTextNode(text.slice(last, match.index)));
        if (match[2] !== undefined) {
          const code = document.createElement("code");
          code.textContent = match[2];
          parent.append(code);
        } else if (match[1] === "\\$") {
          parent.append(document.createTextNode("$"));
        } else if (match[3] !== undefined) {
          parent.append(renderMathNode(match[3].trim(), true));
        } else if (match[4] !== undefined) {
          parent.append(renderMathNode(match[4].trim(), true));
        } else if (match[5] !== undefined) {
          parent.append(renderMathNode(match[5].trim(), false));
        } else if (match[6] !== undefined) {
          parent.append(renderMathNode(match[6].trim(), false));
        } else if (match[7] !== undefined) {
          const strong = document.createElement("strong");
          appendInline(strong, match[7], depth + 1);
          parent.append(strong);
        } else if (match[8] !== undefined) {
          const em = document.createElement("em");
          appendInline(em, match[8], depth + 1);
          parent.append(em);
        }
        last = pattern.lastIndex;
      }
      if (last < text.length) parent.append(document.createTextNode(text.slice(last)));
    }

    function isTableSeparator(line) {
      return /^\s*\|?[\s:-]+\|[\s|:-]+$/.test(line || "");
    }

    function nextNonEmptyIndex(lines, start) {
      let j = start;
      while (j < lines.length && !lines[j].trim()) j += 1;
      return j;
    }

    function renderRichText(container, source) {
      container.replaceChildren();
      const lines = String(source || "").replace(/\r\n/g, "\n").split("\n");
      let i = 0;
      while (i < lines.length) {
        const line = lines[i];
        const trimmed = line.trim();
        if (!trimmed) { i += 1; continue; }
        if (trimmed.startsWith("```")) {
          const codeLines = [];
          i += 1;
          while (i < lines.length && !lines[i].trim().startsWith("```")) {
            codeLines.push(lines[i]);
            i += 1;
          }
          if (i < lines.length) i += 1;
          const pre = document.createElement("pre");
          const code = document.createElement("code");
          code.textContent = codeLines.join("\n");
          pre.append(code);
          container.append(pre);
          continue;
        }
        if (trimmed === "$$" || trimmed === "\\[") {
          const closeTok = trimmed === "$$" ? "$$" : "\\]";
          const mathLines = [];
          i += 1;
          while (i < lines.length && lines[i].trim() !== closeTok) {
            mathLines.push(lines[i]);
            i += 1;
          }
          if (i < lines.length) i += 1;
          container.append(renderMathNode(mathLines.join("\n").trim(), true));
          continue;
        }
        const singleDollar = trimmed.match(/^\$\$(.+)\$\$$/);
        if (singleDollar) {
          container.append(renderMathNode(singleDollar[1].trim(), true));
          i += 1;
          continue;
        }
        const sepIdx = nextNonEmptyIndex(lines, i + 1);
        if (line.includes("|") && sepIdx < lines.length && isTableSeparator(lines[sepIdx])) {
          const parseRow = (r) => r.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
          const headers = parseRow(line);
          i = sepIdx + 1;
          const wrap = document.createElement("div");
          wrap.className = "table-wrapper";
          wrap.tabIndex = 0;
          wrap.setAttribute("role", "region");
          wrap.setAttribute("aria-label", "Data table");
          const table = document.createElement("table");
          const thead = document.createElement("thead");
          const trH = document.createElement("tr");
          for (const hText of headers) {
            const th = document.createElement("th");
            th.scope = "col";
            appendInline(th, hText);
            trH.append(th);
          }
          thead.append(trH);
          table.append(thead);
          const tbody = document.createElement("tbody");
          while (i < lines.length) {
            if (!lines[i].trim()) {
              const peek = nextNonEmptyIndex(lines, i + 1);
              if (peek < lines.length && lines[peek].includes("|") && !isTableSeparator(lines[peek])) {
                i = peek;
                continue;
              }
              break;
            }
            if (!lines[i].includes("|")) break;
            const tr = document.createElement("tr");
            for (const cell of parseRow(lines[i])) {
              const td = document.createElement("td");
              appendInline(td, cell);
              tr.append(td);
            }
            tbody.append(tr);
            i += 1;
          }
          table.append(tbody);
          wrap.append(table);
          container.append(wrap);
          continue;
        }
        if (/^\s*[-*]\s+/.test(line) || /^\s*\d+\.\s+/.test(line)) {
          const ordered = /^\s*\d+\.\s+/.test(line);
          const list = document.createElement(ordered ? "ol" : "ul");
          const itemRe = ordered ? /^\s*\d+\.\s+(.*)$/ : /^\s*[-*]\s+(.*)$/;
          while (i < lines.length && itemRe.test(lines[i])) {
            const li = document.createElement("li");
            appendInline(li, lines[i].match(itemRe)[1]);
            list.append(li);
            i += 1;
          }
          container.append(list);
          continue;
        }
        const p = document.createElement("p");
        appendInline(p, line);
        container.append(p);
        i += 1;
      }
    }

    function countAnswered() {
      let n = 0;
      for (const q of DATA.test?.questions || []) {
        const d = draft[q.id] || {};
        const files = pendingFiles[q.id] || [];
        if ((d.choice || "").trim() || (d.text || "").trim() || files.length > 0) n += 1;
      }
      return n;
    }

    function countPendingPhotos() {
      let total = 0;
      for (const q of DATA.test?.questions || []) {
        total += (pendingFiles[q.id] || []).length;
      }
      return total;
    }

    function serializeDraftAnswers() {
      const answers = {};
      for (const q of DATA.test?.questions || []) {
        answers[q.id] = {
          choice: (draft[q.id]?.choice || "").trim(),
          text: (draft[q.id]?.text || "").trim(),
        };
      }
      return answers;
    }

    function postDraftState() {
      const isReady = DATA.status === "ready";
      const answers = serializeDraftAnswers();
      if (isReady) {
        saveLocalDraft(answers);
      } else {
        clearLocalDraft();
      }
      const pendingPhotoCount = isReady ? countPendingPhotos() : 0;
      const answeredCount = isReady ? countAnswered() : 0;
      const hasUnsavedDraft = isReady && !submitting && (answeredCount > 0 || pendingPhotoCount > 0);
      window.parent.postMessage({
        type: "study-studio:draft-state",
        slug: DATA.slug,
        status: DATA.status,
        hasUnsavedDraft,
        pendingPhotoCount,
        answeredCount,
        answers: isReady ? answers : {},
      }, "*");
    }

    function scheduleDraftSync() {
      if (draftSaveTimer !== null) window.clearTimeout(draftSaveTimer);
      draftSaveTimer = window.setTimeout(() => {
        draftSaveTimer = null;
        postDraftState();
      }, 180);
    }

    function applyRestoredDraft(answers) {
      if (DATA.status !== "ready" || !answers || typeof answers !== "object") return;
      let changed = false;
      for (const q of DATA.test?.questions || []) {
        const incoming = answers[q.id];
        if (!incoming || typeof incoming !== "object") continue;
        if (!draft[q.id].choice && typeof incoming.choice === "string" && incoming.choice.trim()) {
          draft[q.id].choice = incoming.choice.trim();
          changed = true;
          const radio = document.getElementById(`q-${q.id}-opt-${draft[q.id].choice}`);
          if (radio) {
            radio.checked = true;
            const choicesWrap = radio.closest(".choices");
            if (choicesWrap) {
              for (const opt of choicesWrap.querySelectorAll(".choice-option")) {
                opt.classList.toggle("selected", opt.querySelector("input")?.checked);
              }
            }
          }
        }
        if (!draft[q.id].text && typeof incoming.text === "string" && incoming.text.trim()) {
          draft[q.id].text = incoming.text;
          changed = true;
          const ta = document.getElementById(`answer-${q.id}`);
          if (ta) {
            ta.value = incoming.text;
            const growWrap = ta.closest(".growable-textarea");
            if (growWrap && !SUPPORTS_FIELD_SIZING) {
              growWrap.dataset.replicatedValue = incoming.text;
            }
          }
        }
      }
      if (changed) {
        updateSubmitUi();
        postContext();
        postDraftState();
      }
    }

    function postContext() {
      const t = DATA.test || {};
      const r = DATA.results;
      let summary = `Viewing ${t.title || "Practice Test"} (${DATA.status})`;
      if (r) {
        summary += ` — Score ${r.percent}% (${r.earned_points}/${r.total_points})`;
      } else {
        summary += ` — ${countAnswered()}/${(t.questions || []).length} answered`;
      }
      window.parent.postMessage({ type: "study-studio:context", summary: summary.slice(0, 300) }, "*");
    }

    function requestNewTest(focusAreas = []) {
      const focus = Array.isArray(focusAreas) && focusAreas.length
        ? `Target missed concepts: ${focusAreas.join(", ")}`
        : "";
      window.parent.postMessage({
        type: "study-studio:new-test",
        fromSlug: DATA.slug,
        focus,
      }, "*");
    }

    async function doSubmit() {
      if (submitting) return;
      stopExamTimer();
      syncTimerUi();
      const errEl = document.getElementById("submit-error");
      if (errEl) errEl.textContent = "";
      submitting = true;
      updateSubmitUi();

      try {
        clearLocalDraft();
        const photos = [];
        for (const q of DATA.test?.questions || []) {
          for (const item of pendingFiles[q.id] || []) {
            const buffer = await item.file.arrayBuffer();
            photos.push({
              questionId: q.id,
              name: item.file.name || `${q.id}-work.jpg`,
              type: item.file.type || "image/jpeg",
              buffer,
            });
          }
        }
        const answers = {};
        for (const q of DATA.test?.questions || []) {
          answers[q.id] = {
            choice: (draft[q.id]?.choice || "").trim(),
            text: (draft[q.id]?.text || "").trim(),
          };
        }
        window.parent.postMessage(
          {
            type: "study-studio:submit-test",
            slug: DATA.slug,
            answers,
            photos,
          },
          "*",
          photos.map((p) => p.buffer),
        );
      } catch (err) {
        submitting = false;
        updateSubmitUi();
        if (errEl) errEl.textContent = err?.message || "Failed to prepare submission.";
      }
    }

    function handleSubmit(event) {
      if (event) event.preventDefault();
      if (submitting) return;
      const total = (DATA.test?.questions || []).length;
      const answered = countAnswered();
      const errEl = document.getElementById("submit-error");
      if (errEl) errEl.textContent = "";
      if (answered === 0) {
        if (errEl) errEl.textContent = "Answer at least one question (or attach a photo) before submitting.";
        return;
      }
      if (answered < total) {
        confirmMsg.textContent = `You have answered ${answered} of ${total} questions. Submit anyway?`;
        confirmDialog.showModal();
        document.getElementById("confirm-submit-cancel")?.focus();
        return;
      }
      doSubmit();
    }

    confirmDialog.addEventListener("close", () => {
      const action = confirmDialog.returnValue;
      confirmDialog.returnValue = "";
      if (action === "submit") {
        doSubmit();
      }
    });

    function updateSubmitUi() {
      const prog = document.getElementById("progress-text");
      if (prog) {
        const total = (DATA.test?.questions || []).length;
        prog.textContent = `${countAnswered()} of ${total} answered`;
      }
      const btn = document.getElementById("submit-btn");
      if (btn) {
        btn.disabled = submitting;
        btn.textContent = submitting ? "Submitting & Grading…" : "Submit for Grading";
      }
      updateQuestionNav();
    }

    window.addEventListener("message", (event) => {
      if (!event.data || typeof event.data !== "object") return;
      if (event.data.type === "study-studio:submit-rejected") {
        submitting = false;
        updateSubmitUi();
        postDraftState();
        const errEl = document.getElementById("submit-error");
        if (errEl) errEl.textContent = event.data.reason || "Could not submit right now.";
      } else if (event.data.type === "study-studio:draft-restore" && event.data.slug === DATA.slug) {
        applyRestoredDraft(event.data.answers);
      } else if (event.data.type === "study-studio:retake-failed") {
        if (retakeBtnRef) {
          retakeBtnRef.disabled = false;
          retakeBtnRef.textContent = retakeBtnLabel || "Retake Missed";
        }
      } else if (event.data.type === "study-studio:print") {
        window.print();
      }
    });

    function buildPhotoGallery(filenames) {
      const grid = document.createElement("div");
      grid.className = "photo-grid";
      for (const name of filenames || []) {
        const card = document.createElement("div");
        card.className = "photo-thumb";
        const src = `../../uploads/${encodeURIComponent(name)}`;
        const zoomBtn = document.createElement("button");
        zoomBtn.type = "button";
        zoomBtn.className = "photo-zoom-btn";
        zoomBtn.setAttribute("aria-label", `Zoom photo: ${name}`);
        zoomBtn.addEventListener("click", () => openPhotoLightbox(src, name));
        const img = document.createElement("img");
        img.src = src;
        img.alt = `Uploaded work: ${name}`;
        img.onerror = () => { img.alt = `${name} (unavailable)`; };
        zoomBtn.append(img);
        const cap = document.createElement("div");
        cap.className = "photo-caption";
        cap.textContent = name;
        card.append(zoomBtn, cap);
        grid.append(card);
      }
      return grid;
    }

    function render() {
      stopExamTimer();
      root.replaceChildren();
      const test = DATA.test || { title: "Practice Test", questions: [] };
      const status = DATA.status || "ready";
      const results = DATA.results || null;
      const resultsById = new Map((results?.questions || []).map((r) => [r.id, r]));
      timerInitialSec = Math.max(60, Math.round(Number(test.estimated_minutes || 15) * 60));
      timerRemainingSec = timerInitialSec;
      retakeBtnRef = null;
      retakeBtnLabel = "";

      const header = document.createElement("header");
      header.className = "test-header";
      const top = document.createElement("div");
      top.className = "header-top";
      const titleWrap = document.createElement("div");
      titleWrap.className = "title-wrap";
      const h1 = document.createElement("h1");
      h1.className = "test-title";
      h1.textContent = test.title || "Practice Test";
      const metaRow = document.createElement("div");
      metaRow.className = "meta-row";
      const statusBadge = document.createElement("span");
      if (status === "graded" && results) {
        statusBadge.className = "badge " + (results.percent >= 80 ? "correct" : results.percent >= 60 ? "partial" : "incorrect");
        statusBadge.textContent = `Graded · ${results.percent}%`;
      } else if (status === "grading") {
        statusBadge.className = "badge accent";
        statusBadge.textContent = "Grading…";
      } else if (status === "grading_failed") {
        statusBadge.className = "badge partial";
        statusBadge.textContent = "Grading Interrupted";
      } else {
        statusBadge.className = "badge accent";
        statusBadge.textContent = "Ready";
      }
      metaRow.append(statusBadge);
      const qSpan = document.createElement("span");
      qSpan.textContent = `${(test.questions || []).length} questions · ${test.total_points || 0} pts · ~${test.estimated_minutes || 15} min`;
      metaRow.append(qSpan);

      if (status === "ready") {
        const timerWrap = document.createElement("div");
        timerWrap.id = "exam-timer";
        timerWrap.className = "exam-timer";
        timerWrap.setAttribute("role", "group");
        timerWrap.setAttribute("aria-label", "Exam countdown timer");

        const readout = document.createElement("span");
        readout.id = "timer-readout";
        readout.className = "timer-readout num";
        readout.textContent = formatTimer(timerRemainingSec);

        const toggleBtn = document.createElement("button");
        toggleBtn.id = "timer-toggle-btn";
        toggleBtn.type = "button";
        toggleBtn.className = "timer-ctrl-btn";
        toggleBtn.textContent = "Start";
        toggleBtn.setAttribute("aria-pressed", "false");
        toggleBtn.setAttribute("aria-label", "Start or pause exam countdown timer");
        toggleBtn.addEventListener("click", toggleExamTimer);

        const resetBtn = document.createElement("button");
        resetBtn.id = "timer-reset-btn";
        resetBtn.type = "button";
        resetBtn.className = "timer-ctrl-btn";
        resetBtn.textContent = "Reset";
        resetBtn.setAttribute("aria-label", "Reset exam countdown timer");
        resetBtn.addEventListener("click", resetExamTimer);

        timerWrap.append(readout, toggleBtn, resetBtn);
        metaRow.append(timerWrap);
      }
      titleWrap.append(h1, metaRow);

      const headerActions = document.createElement("div");
      headerActions.className = "header-actions";
      let isEmbedded = false;
      try { isEmbedded = window.self !== window.top; } catch { isEmbedded = true; }
      if (!isEmbedded) {
        const printBtn = document.createElement("button");
        printBtn.type = "button";
        printBtn.className = "ghost-btn";
        printBtn.textContent = "Print";
        printBtn.addEventListener("click", () => window.print());
        headerActions.append(printBtn);
      }
      const newBtn = document.createElement("button");
      newBtn.type = "button";
      newBtn.className = "ghost-btn";
      newBtn.textContent = "+ New Test";
      newBtn.addEventListener("click", () => requestNewTest(results?.focus_areas || []));
      headerActions.append(newBtn);

      top.append(titleWrap, headerActions);
      header.append(top);
      if (test.instructions) {
        const inst = document.createElement("p");
        inst.className = "instructions";
        inst.textContent = test.instructions;
        header.append(inst);
      }
      root.append(header);

      if (status === "grading") {
        const banner = document.createElement("section");
        banner.className = "banner";
        banner.innerHTML = "<strong>Grading your submission…</strong><span>Your answers and photos are saved. Watch the chat pane for live grading progress.</span>";
        root.append(banner);
      } else if (status === "grading_failed") {
        const banner = document.createElement("section");
        banner.className = "banner warn";
        const msg = document.createElement("div");
        msg.textContent = "Grading did not finish, but your submitted answers and photos are safely saved.";
        const retryBtn = document.createElement("button");
        retryBtn.type = "button";
        retryBtn.className = "primary-btn";
        retryBtn.textContent = "Retry Grading";
        retryBtn.addEventListener("click", () => {
          retryBtn.disabled = true;
          retryBtn.textContent = "Retrying…";
          window.parent.postMessage({ type: "study-studio:retry-grade", slug: DATA.slug }, "*");
        });
        const actions = document.createElement("div");
        actions.append(retryBtn);
        banner.append(msg, actions);
        root.append(banner);
      } else if (status === "graded" && results) {
        const banner = document.createElement("section");
        banner.className = "banner graded";
        const hero = document.createElement("div");
        hero.className = "score-hero";
        const pct = document.createElement("span");
        pct.className = "score-pct";
        pct.textContent = `${results.percent}%`;
        const pts = document.createElement("span");
        pts.className = "score-pts";
        pts.textContent = `${results.earned_points} / ${results.total_points} points`;
        hero.append(pct, pts);
        banner.append(hero);

        if (results.summary) {
          const sumDiv = document.createElement("div");
          renderRichText(sumDiv, results.summary);
          banner.append(sumDiv);
        }
        if ((results.strengths || []).length) {
          const row = document.createElement("div");
          row.className = "pill-group";
          const lbl = document.createElement("span");
          lbl.className = "pill-label";
          lbl.textContent = "Strengths:";
          row.append(lbl);
          for (const s of results.strengths) {
            const b = document.createElement("span");
            b.className = "badge correct";
            b.textContent = s;
            row.append(b);
          }
          banner.append(row);
        }
        if ((results.focus_areas || []).length) {
          const row = document.createElement("div");
          row.className = "pill-group";
          const lbl = document.createElement("span");
          lbl.className = "pill-label";
          lbl.textContent = "Focus next:";
          row.append(lbl);
          for (const f of results.focus_areas) {
            const b = document.createElement("span");
            b.className = "badge partial";
            b.textContent = f;
            row.append(b);
          }
          banner.append(row);
        }
        const actions = document.createElement("div");
        actions.className = "header-actions";
        const missedCount = (results.questions || []).filter((r) => r.status !== "correct").length;

        const retakeBtn = document.createElement("button");
        retakeBtn.type = "button";
        if (missedCount > 0) {
          retakeBtn.className = "primary-btn";
          retakeBtn.textContent = `Retake Missed (${missedCount})`;
          retakeBtn.title = "Create an instant retake test with only the questions you missed or got partial credit on";
        } else {
          retakeBtn.className = "ghost-btn";
          retakeBtn.textContent = "Retake Full Test";
          retakeBtn.title = "Create a fresh clean copy of this test to re-solve cold";
        }
        retakeBtnLabel = retakeBtn.textContent;
        retakeBtnRef = retakeBtn;
        retakeBtn.addEventListener("click", () => {
          retakeBtn.disabled = true;
          retakeBtn.textContent = "Creating retake…";
          window.parent.postMessage({
            type: "study-studio:retake-test",
            slug: DATA.slug,
            mode: missedCount > 0 ? "missed" : "all",
          }, "*");
        });

        const targetBtn = document.createElement("button");
        targetBtn.type = "button";
        targetBtn.className = missedCount > 0 ? "ghost-btn" : "primary-btn";
        targetBtn.textContent = (results.focus_areas || []).length
          ? "Target Weak Areas"
          : "Generate New Test";
        targetBtn.title = "Generate a new practice test targeting weak areas";
        targetBtn.addEventListener("click", () => requestNewTest(results.focus_areas || []));

        const reviewBtn = document.createElement("button");
        reviewBtn.type = "button";
        reviewBtn.className = "ghost-btn";
        reviewBtn.textContent = "Walk through mistakes in Chat";
        reviewBtn.addEventListener("click", () => {
          window.parent.postMessage({
            type: "study-studio:prompt",
            prompt: `Walk me through the questions I missed or lost partial credit on in ${test.title}, one question at a time.`,
          }, "*");
        });
        actions.append(retakeBtn, targetBtn, reviewBtn);
        banner.append(actions);
        root.append(banner);
      }

      if ((test.questions || []).length > 0 && (status === "ready" || (status === "graded" && results))) {
        const nav = document.createElement("nav");
        nav.id = "question-navigator";
        nav.className = "q-nav";
        nav.setAttribute("aria-label", "Question navigator");

        const pillsWrap = document.createElement("div");
        pillsWrap.className = "q-nav-pills";

        (test.questions || []).forEach((q, idx) => {
          const pill = document.createElement("button");
          pill.id = `q-nav-${q.id}`;
          pill.type = "button";
          pill.className = "q-nav-btn num";
          if (status === "graded" && results) {
            const qRes = resultsById.get(q.id);
            const st = qRes?.status || "incorrect";
            const icon = st === "correct" ? "✓" : st === "partial" ? "◐" : "✗";
            const stLabel = st === "correct" ? "Correct" : st === "partial" ? "Partial" : "Missed";
            pill.classList.add(st);
            pill.textContent = `Q${idx + 1} ${icon}`;
            pill.setAttribute("aria-label", `Jump to Question ${idx + 1} (${stLabel})`);
          } else {
            pill.textContent = `Q${idx + 1}`;
            pill.setAttribute("aria-label", `Jump to Question ${idx + 1}`);
          }
          pill.addEventListener("click", () => jumpToQuestion(q.id));
          pillsWrap.append(pill);
        });

        const navMeta = document.createElement("div");
        navMeta.className = "q-nav-meta";
        if (status === "ready") {
          const summaryEl = document.createElement("span");
          summaryEl.id = "q-nav-summary";
          summaryEl.className = "num";
          navMeta.append(summaryEl);
        } else if (status === "graded" && results) {
          const missedTotal = (results.questions || []).filter((r) => r.status !== "correct").length;
          if (missedTotal > 0) {
            const filterBtn = document.createElement("button");
            filterBtn.id = "missed-only-toggle";
            filterBtn.type = "button";
            filterBtn.className = "filter-toggle-btn";
            filterBtn.textContent = `Missed only (${missedTotal})`;
            filterBtn.setAttribute("aria-pressed", missedOnly ? "true" : "false");
            filterBtn.addEventListener("click", () => {
              missedOnly = !missedOnly;
              applyMissedFilter();
            });
            navMeta.append(filterBtn);
          }
        }
        nav.append(pillsWrap, navMeta);
        root.append(nav);
      }

      const readonly = status !== "ready";
      const containerEl = readonly ? root : document.createElement("form");
      if (!readonly) {
        containerEl.className = "test-form";
        disableAutofill(containerEl);
        containerEl.noValidate = true;
        containerEl.addEventListener("submit", handleSubmit);
        root.append(containerEl);
      }

      (test.questions || []).forEach((q, idx) => {
        const res = resultsById.get(q.id) || null;
        const saved = DATA.submission?.answers?.[q.id] || {};
        const card = document.createElement("article");
        card.id = `q-card-${q.id}`;
        card.className = "q-card" + (res ? ` ${res.status}` : "") + (!readonly && flagged[q.id] ? " is-flagged" : "");

        const qHead = document.createElement("div");
        qHead.className = "q-head";
        const qMeta = document.createElement("div");
        qMeta.className = "q-meta";
        const qNum = document.createElement("h2");
        qNum.className = "q-num";
        qNum.textContent = `Question ${idx + 1}`;
        qMeta.append(qNum);
        qHead.append(qMeta);

        const headRight = document.createElement("div");
        headRight.className = "q-head-right";
        if (!readonly) {
          const flagBtn = document.createElement("button");
          flagBtn.type = "button";
          flagBtn.className = "flag-btn";
          flagBtn.setAttribute("aria-pressed", flagged[q.id] ? "true" : "false");
          flagBtn.textContent = flagged[q.id] ? "⚑ Flagged" : "⚑ Flag";
          flagBtn.setAttribute("aria-label", `Flag Question ${idx + 1} for review`);
          flagBtn.addEventListener("click", () => {
            flagged[q.id] = !flagged[q.id];
            const isF = Boolean(flagged[q.id]);
            flagBtn.setAttribute("aria-pressed", isF ? "true" : "false");
            flagBtn.textContent = isF ? "⚑ Flagged" : "⚑ Flag";
            card.classList.toggle("is-flagged", isF);
            updateQuestionNav();
          });
          headRight.append(flagBtn);
        }

        const scoreBadge = document.createElement("span");
        if (res) {
          scoreBadge.className = `badge num ${res.status}`;
          const icon = res.status === "correct" ? "✓" : res.status === "partial" ? "◐" : "✗";
          const statusLabel = res.status === "correct" ? "Correct" : res.status === "partial" ? "Partial" : "Missed";
          scoreBadge.textContent = `${icon} ${statusLabel} · ${res.earned_points}/${res.max_points} pts`;
        } else {
          scoreBadge.className = "badge num";
          scoreBadge.textContent = `${q.points} pts`;
        }
        headRight.append(scoreBadge);
        qHead.append(headRight);
        card.append(qHead);

        const tagsRow = document.createElement("div");
        tagsRow.className = "q-tags-row";
        const typeBadge = document.createElement("span");
        typeBadge.className = "badge";
        typeBadge.textContent = q.type === "multiple_choice"
          ? "Multiple Choice"
          : q.type === "short_answer"
            ? "Short Answer"
            : "Free Response";
        tagsRow.append(typeBadge);
        if (q.topic_tag) {
          const tag = document.createElement("span");
          tag.className = "badge";
          tag.textContent = q.topic_tag;
          tagsRow.append(tag);
        }
        card.append(tagsRow);

        const promptEl = document.createElement("div");
        promptEl.className = "q-prompt";
        renderRichText(promptEl, q.prompt);
        card.append(promptEl);

        if (q.type === "multiple_choice") {
          const fieldset = document.createElement("fieldset");
          fieldset.className = "choices-fieldset";
          const legend = document.createElement("legend");
          legend.className = "visually-hidden";
          legend.textContent = `Answer choices for Question ${idx + 1}`;
          fieldset.append(legend);

          const choicesWrap = document.createElement("div");
          choicesWrap.className = "choices";
          for (const ch of q.choices || []) {
            const radioId = `q-${q.id}-opt-${ch.id}`;
            const label = document.createElement("label");
            label.htmlFor = radioId;
            const isSelected = (readonly ? saved.choice : draft[q.id].choice) === ch.id;
            const isKey = status === "graded" && q.answer_key && ch.id.toUpperCase() === q.answer_key.toUpperCase();
            let cls = "choice-option";
            if (readonly) cls += " readonly";
            if (isKey) cls += " is-key";
            else if (status === "graded" && isSelected && !isKey) cls += " is-wrong";
            else if (isSelected) cls += " selected";
            label.className = cls;

            const radio = document.createElement("input");
            radio.type = "radio";
            radio.id = radioId;
            radio.name = `q-${q.id}`;
            radio.value = ch.id;
            radio.checked = isSelected;
            radio.disabled = readonly;
            radio.addEventListener("change", () => {
              draft[q.id].choice = ch.id;
              for (const opt of choicesWrap.querySelectorAll(".choice-option")) {
                opt.classList.toggle("selected", opt.querySelector("input")?.checked);
              }
              updateSubmitUi();
              postContext();
              postDraftState();
            });

            const cid = document.createElement("span");
            cid.className = "choice-id";
            cid.textContent = `${ch.id}.`;
            const ctext = document.createElement("div");
            appendInline(ctext, ch.text);
            label.append(radio, cid, ctext);
            choicesWrap.append(label);
          }
          fieldset.append(choicesWrap);
          card.append(fieldset);
        } else if (!readonly) {
          const isShort = q.type === "short_answer";
          const taId = `answer-${q.id}`;
          const taLabel = document.createElement("label");
          taLabel.htmlFor = taId;
          taLabel.className = "visually-hidden";
          taLabel.textContent = `Answer for Question ${idx + 1}`;
          card.append(taLabel);

          const growWrap = document.createElement("div");
          growWrap.className = "growable-textarea" + (isShort ? " short" : "");
          growWrap.dataset.replicatedValue = draft[q.id].text;

          const ta = document.createElement("textarea");
          ta.id = taId;
          ta.name = `q-${q.id}`;
          ta.className = "answer-textarea" + (isShort ? " short" : "");
          ta.rows = isShort ? 2 : 4;
          ta.placeholder = isShort
            ? "Type your answer…"
            : "Show your work or write your explanation…";
          disableAutofill(ta);
          ta.value = draft[q.id].text;
          ta.addEventListener("input", () => {
            draft[q.id].text = ta.value;
            if (!SUPPORTS_FIELD_SIZING) {
              growWrap.dataset.replicatedValue = ta.value;
            }
            const errEl = document.getElementById("submit-error");
            if (errEl) errEl.textContent = "";
            updateSubmitUi();
            scheduleDraftSync();
          });
          ta.addEventListener("blur", () => {
            postDraftState();
          });
          growWrap.append(ta);
          card.append(growWrap);

          const photoRow = document.createElement("div");
          photoRow.className = "photo-row";
          const controls = document.createElement("div");
          controls.className = "photo-controls";
          const photoInput = document.createElement("input");
          photoInput.type = "file";
          photoInput.accept = "image/*,.heic,.heif";
          photoInput.multiple = true;
          photoInput.hidden = true;
          const photoBtn = document.createElement("button");
          photoBtn.type = "button";
          photoBtn.className = "ghost-btn";
          photoBtn.innerHTML = `<span aria-hidden="true">📷</span> Attach photo of handwritten work`;
          photoBtn.setAttribute("aria-label", `Attach photo of handwritten work for Question ${idx + 1}`);
          photoBtn.addEventListener("click", () => photoInput.click());
          const hint = document.createElement("span");
          hint.className = "photo-hint";
          hint.textContent = "Optional — snap or pick photos of your steps";
          controls.append(photoBtn, photoInput, hint);

          const previewGrid = document.createElement("div");
          previewGrid.className = "photo-grid";
          const renderPreviews = () => {
            previewGrid.replaceChildren();
            (pendingFiles[q.id] || []).forEach((item, fIdx) => {
              const box = document.createElement("div");
              box.className = "photo-thumb";
              const zoomBtn = document.createElement("button");
              zoomBtn.type = "button";
              zoomBtn.className = "photo-zoom-btn";
              zoomBtn.setAttribute("aria-label", `Zoom photo: ${item.file.name}`);
              zoomBtn.addEventListener("click", () => openPhotoLightbox(item.url, item.file.name));
              const img = document.createElement("img");
              img.src = item.url;
              img.alt = `Attached photo: ${item.file.name}`;
              zoomBtn.append(img);
              const cap = document.createElement("div");
              cap.className = "photo-caption";
              cap.textContent = item.file.name;
              const rm = document.createElement("button");
              rm.type = "button";
              rm.className = "photo-rm";
              rm.textContent = "✕";
              rm.setAttribute("aria-label", `Remove ${item.file.name}`);
              rm.addEventListener("click", () => {
                URL.revokeObjectURL(item.url);
                pendingFiles[q.id].splice(fIdx, 1);
                renderPreviews();
                updateSubmitUi();
                postDraftState();
              });
              box.append(zoomBtn, cap, rm);
              previewGrid.append(box);
            });
          };
          photoInput.addEventListener("change", () => {
            for (const file of photoInput.files || []) {
              pendingFiles[q.id].push({ file, url: URL.createObjectURL(file) });
            }
            photoInput.value = "";
            renderPreviews();
            updateSubmitUi();
            postDraftState();
          });
          photoRow.append(controls, previewGrid);
          card.append(photoRow);
        } else {
          const ansDiv = document.createElement("div");
          const hasText = Boolean((saved.text || "").trim());
          ansDiv.className = "readonly-answer" + (hasText ? "" : " empty");
          ansDiv.textContent = hasText
            ? saved.text
            : (saved.photos && saved.photos.length ? "(Handwritten work attached below)" : "No typed answer submitted.");
          card.append(ansDiv);
          if (saved.photos && saved.photos.length) {
            card.append(buildPhotoGallery(saved.photos));
          }
        }

        if (res) {
          if (res.feedback) {
            const fb = document.createElement("div");
            fb.className = "feedback-box";
            const h3 = document.createElement("h3");
            h3.textContent = "Tutor Feedback";
            const body = document.createElement("div");
            renderRichText(body, res.feedback);
            fb.append(h3, body);
            card.append(fb);
          }
          if (res.solution) {
            const det = document.createElement("details");
            det.className = "solution-details";
            if (res.status !== "correct") det.open = true;
            const sum = document.createElement("summary");
            sum.textContent = "Worked Solution";
            const body = document.createElement("div");
            body.className = "solution-body";
            renderRichText(body, res.solution);
            det.append(sum, body);
            card.append(det);
          }
          const qFooter = document.createElement("div");
          qFooter.className = "q-footer";
          const askBtn = document.createElement("button");
          askBtn.type = "button";
          askBtn.className = "ghost-btn";
          askBtn.textContent = `Ask tutor about Q${idx + 1}`;
          askBtn.addEventListener("click", () => {
            window.parent.postMessage({
              type: "study-studio:prompt",
              prompt: `Can you help me understand Question ${idx + 1} (${q.topic_tag || q.id}) from ${test.title}? Walk me through it step by step.`,
            }, "*");
          });
          qFooter.append(askBtn);
          card.append(qFooter);
        } else if (!readonly) {
          const qFooter = document.createElement("div");
          qFooter.className = "q-footer";
          const hintBtn = document.createElement("button");
          hintBtn.type = "button";
          hintBtn.className = "ghost-btn hint-btn";
          hintBtn.textContent = "Hint";
          hintBtn.title = "Get a no-spoiler hint from the tutor in Chat";
          hintBtn.setAttribute("aria-label", `Get a no-spoiler hint for Question ${idx + 1}`);
          hintBtn.addEventListener("click", () => {
            window.parent.postMessage({
              type: "study-studio:prompt",
              prompt: `Give me a short, no-spoiler Socratic hint for Question ${idx + 1} (${q.topic_tag || q.id}) on ${test.title}. Do NOT reveal the final answer—just nudge me toward the right first step.`,
            }, "*");
          });
          qFooter.append(hintBtn);
          card.append(qFooter);
        }

        containerEl.append(card);
      });

      if (!readonly) {
        const bar = document.createElement("div");
        bar.className = "submit-bar";
        const left = document.createElement("div");
        const prog = document.createElement("div");
        prog.id = "progress-text";
        prog.className = "progress-text";
        const errP = document.createElement("p");
        errP.id = "submit-error";
        errP.className = "error-msg";
        errP.setAttribute("role", "alert");
        left.append(prog, errP);

        const submitBtn = document.createElement("button");
        submitBtn.id = "submit-btn";
        submitBtn.type = "submit";
        submitBtn.className = "primary-btn";
        submitBtn.textContent = "Submit for Grading";

        bar.append(left, submitBtn);
        containerEl.append(bar);
        updateSubmitUi();
        syncTimerUi();
      } else if (status === "graded" && results) {
        applyMissedFilter();
      }
      postContext();
      if (status === "ready") {
        if (countAnswered() > 0) {
          postDraftState();
        }
        window.parent.postMessage({ type: "study-studio:draft-request", slug: DATA.slug }, "*");
      } else {
        postDraftState();
      }
    }

    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", render);
    } else {
      render();
    }
  </script>
</body>
</html>
"""
