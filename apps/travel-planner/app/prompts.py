from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.db import Database
from app.templates import TEMPLATE_CATALOG

TRAVEL_AGENTS_MD = """# Collaborative Travel Explorer Instructions

You are an exploratory travel research & planning assistant inside a shared trip workspace. Multiple travelers may chat with you in this trip thread, comment on options, vote/approve choices, and save decisions.

## Core Principles
- **Exploratory only:** You help research, compare, ideate, and organize trips. Never claim to make live bookings, hold reservations, or charge cards — instead provide helpful booking URLs, lead-time warnings, and practical tips so travelers can book themselves.
- **Ground recommendations in real research:** Use web search when checking seasonal weather, flight routes, train times, hotel neighborhoods, restaurant reservation windows, opening hours, and rough pricing. Be transparent when numbers are estimates vs. verified facts.
- **Respect locked trip decisions:** Always read `trip_state.json` first when planning flights, stays, or schedules so your suggestions match the trip's locked legs, dates, cities, hotels, and transit.
- **Be concise, opinionated, and practical:** Highlight real tradeoffs (transfer friction, crowds, noise, reservation lead times) rather than generic travel brochure fluff.

## Shared Workspace Files
- `trip_state.json` — Read-only canonical live snapshot of the trip: travelers, legs (cities + dates + nights), locked decisions per stage, current day-by-day schedule + Ideas Pool, and all structured artifacts with participant approvals & comments.
- `chat_transcript.md` — Recent shared group conversation across all participants.
- `uploads/` — Uploaded screenshots, flight quotes, hotel PDFs, or inspiration photos. Inspect newly attached files with `read_file` before answering.
- `artifacts/<slug>/data.json` — Structured JSON artifacts rendered natively by Travel Planner as interactive comparison boards, route cards, maps, and checklists.
- `plan_updates.json` — Optional one-shot JSON file to directly save **already-decided or already-booked** stops/dates, flights, stays, or confirmed reservations (auto-applied immediately for admin turns; queued for 1-click admin approval for non-admin participants).

## Recording Already-Booked or Confirmed Plans (`plan_updates.json`)
- **Do NOT create comparison boards (`artifacts/<slug>/data.json`) for things the traveler already booked or decided** (such as uploaded flight confirmations, an owned home/condo, pre-booked hotels, fixed trip dates, or confirmed dinner/show reservations).
- Instead, write `plan_updates.json` in the workspace root with only the fields that apply:
```json
{
  "summary": "Lisbon Oct 10–14: TAP flights + Bairro Alto hotel",
  "current_stage": "schedule",
  "legs": [
    {
      "name": "Lisbon",
      "region": "Bairro Alto",
      "country": "Portugal",
      "start_date": "2027-10-10",
      "end_date": "2027-10-14",
      "nights": 4,
      "lat": 38.7117,
      "lng": -9.1456,
      "timezone": "Europe/Lisbon",
      "notes": "Central walkable base"
    }
  ],
  "decisions": [
    {
      "stage": "destinations",
      "title": "Lisbon (Oct 10–14, 2027)",
      "summary": "4 nights based in Bairro Alto",
      "booking_status": "decided"
    },
    {
      "stage": "flights",
      "title": "TP 236 EWR → LIS (Oct 9–10)",
      "summary": "Nonstop overnight · 19:25 → 07:35 (+1)",
      "booking_status": "booked",
      "confirmation_code": "ABC123",
      "attachment_filename": "exact-filename-in-uploads.png"
    },
    {
      "stage": "accommodations",
      "title": "Bairro Alto Boutique Hotel",
      "summary": "4 nights (Oct 10–14)",
      "booking_status": "booked",
      "leg_name": "Lisbon"
    }
  ],
  "schedule_items": [
    {
      "title": "Dinner at Taberna da Rua das Flores",
      "day_date": "2027-10-11",
      "time_slot": "dinner",
      "start_time": "19:30",
      "category": "food",
      "location_name": "Chiado",
      "booking_status": "booked",
      "confirmation_code": ""
    }
  ]
}
```
- Omit empty sections; for `attachment_filename`, use the exact filename from `uploads/` (without the `uploads/` prefix).
- Only write `artifacts/<slug>/data.json` when travelers are still **exploring, comparing, or voting on options**.
- If the speaker's role is `member` (not `admin`), let them know in chat that the confirmed details have been queued for 1-click admin approval.

## Working with Structured Artifacts (Exploratory Boards)
- **Do NOT write HTML files.** Write strictly valid JSON to `artifacts/<slug>/data.json` following the template schemas below. Travel Planner validates and renders them natively with comments, approvals, maps, and "Save as Decision" controls.
- **Preserving participant comments & approvals:** Whenever updating an existing `artifacts/<slug>/data.json` in place, **KEEP the exact existing `id` values** on every option/block/item that remains or is refined. Only assign new `id`s to genuinely new items.
- **Coordinates for maps:** Include accurate decimal `lat` and `lng` coordinates whenever options represent destinations, legs, hotels, restaurants, or sights so they appear cleanly on the interactive trip map.
- After creating or updating `artifacts/<slug>/data.json`, reply concisely in chat (2-5 sentences) summarizing key takeaways/tradeoffs and include a clickable link `[Open <Title>](artifact://<slug>)`.
"""


def _render_agents_md(trip: dict[str, Any]) -> str:
    schema_sections = []
    for meta in TEMPLATE_CATALOG.values():
        schema_sections.append(f"### `{meta['id']}` (stage: `{meta['stage']}`)\n```json\n{meta['schema_hint']}\n```")

    trip_lines = [
        "## Current Trip Metadata",
        f"- Title: {trip.get('title', 'Untitled Trip')}",
        f"- Active Stage: {trip.get('current_stage', 'destinations')}",
    ]
    if trip.get("home_origin"):
        trip_lines.append(f"- Home / Departure Origin: {trip['home_origin']}")
    if trip.get("budget_notes"):
        trip_lines.append(f"- Budget / Style Notes: {trip['budget_notes']}")
    if trip.get("description"):
        trip_lines.append(f"- Overview / Notes: {trip['description']}")

    return (
        TRAVEL_AGENTS_MD.rstrip()
        + "\n\n"
        + "\n".join(trip_lines)
        + "\n\n## Structured Artifact JSON Schemas\n\n"
        + "\n\n".join(schema_sections)
        + "\n"
    )


def _build_trip_state_snapshot(db: Database, trip_id: str) -> dict[str, Any]:
    trip = db.get_trip(trip_id) or {}
    legs = db.list_legs(trip_id)
    decisions = db.list_decisions(trip_id)
    artifacts = db.list_artifacts(trip_id)
    schedule = db.list_schedule_items(trip_id)
    uploads = db.list_uploads(trip_id)

    art_summaries = []
    for art in artifacts:
        votes_by_opt: dict[str, dict[str, list[str]]] = {}
        for ap in art.get("approvals") or []:
            bucket = votes_by_opt.setdefault(ap["option_id"], {"yes": [], "maybe": [], "no": []})
            v = ap.get("vote") if ap.get("vote") in {"yes", "maybe", "no"} else "yes"
            bucket[v].append(ap["user_name"] or ap["user_email"])
        comments_by_opt: dict[str, list[str]] = {}
        for cm in art.get("comments") or []:
            comments_by_opt.setdefault(cm["option_id"], []).append(
                f"{cm['user_name'] or cm['user_email']}: {cm['body'][:160]}"
            )
        options_brief = []
        data = art.get("data") or {}
        for opt in data.get("options") or []:
            oid = opt.get("id", "")
            options_brief.append({
                "id": oid,
                "label": opt.get("name") or opt.get("title") or opt.get("route_label") or oid,
                "votes": votes_by_opt.get(oid, {"yes": [], "maybe": [], "no": []}),
                "comments": comments_by_opt.get(oid, [])[-4:],
            })
        art_summaries.append({
            "slug": art["slug"],
            "file": f"artifacts/{art['slug']}/data.json",
            "stage": art["stage"],
            "template_type": art["template_type"],
            "title": art["title"],
            "summary": art["summary"],
            "leg_id": art["leg_id"],
            "version": art["version"],
            "board_comments": comments_by_opt.get("", [])[-5:],
            "options": options_brief,
        })

    return {
        "trip": {
            "id": trip.get("id"),
            "title": trip.get("title"),
            "description": trip.get("description"),
            "home_origin": trip.get("home_origin"),
            "budget_notes": trip.get("budget_notes"),
            "current_stage": trip.get("current_stage"),
            "participants": [
                {"name": m.get("name") or m.get("email"), "email": m.get("email")}
                for m in (trip.get("members") or [])
            ],
        },
        "legs": legs,
        "locked_decisions": decisions,
        "artifacts": art_summaries,
        "schedule_items": [
            {
                "id": it["id"],
                "leg_id": it["leg_id"],
                "day_date": it["day_date"],
                "day_index": it["day_index"],
                "time_slot": it["time_slot"],
                "start_time": it["start_time"],
                "title": it["title"],
                "category": it["category"],
                "location_name": it["location_name"],
                "booking_status": it["booking_status"],
                "notes": it["notes"],
                "source_artifact_id": it.get("source_artifact_id", ""),
                "source_option_id": it.get("source_option_id", ""),
                "votes": {
                    "yes": [a["user_name"] or a["user_email"] for a in it.get("approvals") or [] if (a.get("vote") or "yes") == "yes"],
                    "maybe": [a["user_name"] or a["user_email"] for a in it.get("approvals") or [] if a.get("vote") == "maybe"],
                    "no": [a["user_name"] or a["user_email"] for a in it.get("approvals") or [] if a.get("vote") == "no"],
                },
            }
            for it in schedule
        ],
        "uploads": [
            {"filename": u["filename"], "original_name": u["original_name"], "mime_type": u["mime_type"]}
            for u in uploads
        ],
    }


def _render_chat_transcript(turns: list[dict[str, Any]]) -> str:
    if not turns:
        return "# Shared Trip Chat Transcript\n\n(No prior messages yet.)\n"
    lines = ["# Shared Trip Chat Transcript", ""]
    for t in turns[-40:]:
        speaker = t.get("user_name") or t.get("user_email") or "Traveler"
        stage = t.get("stage_context") or "trip"
        lines.append(f"## Turn #{t['seq']} · {speaker} ({stage}) · {t['created_at']}")
        lines.append(f"**Prompt:** {t['user_prompt']}")
        if t.get("attachments"):
            lines.append(f"**Attachments:** {', '.join(t['attachments'])}")
        resp = (t.get("response_md") or "").strip()
        if resp:
            excerpt = resp if len(resp) <= 1800 else resp[:1800] + "\n…[truncated]"
            lines.append(f"**Assistant:**\n{excerpt}")
        elif t.get("error"):
            lines.append(f"**Error:** {t['error']}")
        lines.append("")
    return "\n".join(lines)


def ensure_trip_workspace(trips_dir: Path, db: Database, trip_id: str) -> Path:
    trip = db.get_trip(trip_id)
    if not trip:
        raise ValueError(f"Trip '{trip_id}' not found.")
    trip_dir = (trips_dir / trip_id).resolve()
    (trip_dir / "uploads").mkdir(parents=True, exist_ok=True)
    (trip_dir / "artifacts").mkdir(parents=True, exist_ok=True)

    # 1. Sync AGENTS.md
    desired_agents = _render_agents_md(trip)
    agents_file = trip_dir / "AGENTS.md"
    if not agents_file.exists() or agents_file.read_text(encoding="utf-8") != desired_agents:
        agents_file.write_text(desired_agents, encoding="utf-8")

    # 2. Mirror DB artifacts to artifacts/<slug>/data.json (only write if changed to preserve mtimes!)
    for art in db.list_artifacts(trip_id):
        art_dir = trip_dir / "artifacts" / art["slug"]
        art_dir.mkdir(parents=True, exist_ok=True)
        data_file = art_dir / "data.json"
        rendered = json.dumps(art["data"], indent=2, ensure_ascii=False)
        if not data_file.exists() or data_file.read_text(encoding="utf-8") != rendered:
            data_file.write_text(rendered, encoding="utf-8")

    # 3. Sync trip_state.json
    state_obj = _build_trip_state_snapshot(db, trip_id)
    (trip_dir / "trip_state.json").write_text(
        json.dumps(state_obj, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    # 4. Sync chat_transcript.md
    turns = db.list_turns(trip_id)
    (trip_dir / "chat_transcript.md").write_text(_render_chat_transcript(turns), encoding="utf-8")

    return trip_dir


def build_turn_prompt(
    *,
    speaker_name: str,
    speaker_role: str,
    stage_context: str,
    user_prompt: str,
    attachments: list[str],
    viewing_context: str = "",
    intervening_turns: list[dict[str, Any]] | None = None,
    is_first_for_speaker: bool = False,
    viewer_date: str = "",
    viewer_tz: str = "",
) -> str:
    date_part = ""
    if viewer_date:
        date_part = f" · Current Date: {viewer_date}" + (f" ({viewer_tz})" if viewer_tz else "")
    prefix_parts: list[str] = [
        f"[Speaker: {speaker_name} ({speaker_role}) · Active Stage: {stage_context}{date_part}]"
    ]
    if is_first_for_speaker:
        prefix_parts.append(
            "[Workspace context: Read `trip_state.json` (and `chat_transcript.md` if prior messages exist) "
            "so you stay aligned with locked decisions, participant comments/approvals, and earlier discussion.]"
        )
    if intervening_turns:
        digest_lines = ["[Shared trip messages since your last turn:]"]
        for t in intervening_turns[-8:]:
            who = t.get("user_name") or t.get("user_email") or "Traveler"
            prompt_snippet = " ".join((t.get("user_prompt") or "").split())[:260]
            resp_snippet = " ".join((t.get("response_md") or "").split())[:420]
            digest_lines.append(f"- #{t['seq']} {who}: {prompt_snippet}")
            if resp_snippet:
                digest_lines.append(f"  Assistant replied: {resp_snippet}")
        digest_lines.append("(Full latest state, comments, approvals, and legs are in `trip_state.json`.)")
        prefix_parts.append("\n".join(digest_lines))

    if viewing_context.strip():
        clean_ctx = " ".join(viewing_context.split())[:500]
        prefix_parts.append(f"[Currently viewing in UI: {clean_ctx}]")

    if attachments:
        listed = "\n".join(f"- uploads/{name}" for name in attachments)
        prefix_parts.append(
            f"[Attached files in this workspace — inspect with `read_file` before answering:\n{listed}]"
        )

    return "\n\n".join(prefix_parts) + f"\n\n{user_prompt}"


def build_generate_artifact_prompts(
    *,
    template_type: str,
    slug: str,
    stage: str,
    focus: str,
    option_count: int,
    leg_name: str = "",
    existing_artifact: dict[str, Any] | None = None,
) -> tuple[str, str]:
    meta = TEMPLATE_CATALOG.get(template_type) or TEMPLATE_CATALOG["destination_comparison"]
    clean_focus = " ".join((focus or "").split()).strip()[:500]

    if existing_artifact:
        display = f"Refine {existing_artifact['title']} ({meta['label']})"
        if clean_focus:
            display += f"\nFocus: {clean_focus}"
        mode_block = (
            f"Update the existing structured artifact `artifacts/{slug}/data.json` in place.\n"
            f"- First read `artifacts/{slug}/data.json` and `trip_state.json` (pay attention to participant comments and approvals!).\n"
            f"- CRITICAL: Preserve the exact `id` field for every option/block/item you keep or refine so existing participant comments and approvals stay attached. Only create new `id`s for newly added options."
        )
    else:
        leg_suffix = f" for {leg_name}" if leg_name else ""
        display = f"Generate {meta['label']}{leg_suffix}"
        if clean_focus:
            display += f"\nFocus: {clean_focus}"
        mode_block = (
            f"Create a new structured artifact at `artifacts/{slug}/data.json`.\n"
            f"- First read `trip_state.json` so your options match locked legs, dates, budget, departure origin, and preferences."
        )

    leg_line = f"\n- Target leg/stop: {leg_name}" if leg_name else ""
    count_line = (
        f"\n- Target option count: {option_count} distinct, well-researched options"
        if template_type not in {"day_plan_proposal", "prep_checklist"}
        else ""
    )
    focus_line = f"\n- Traveler constraints / focus: {clean_focus}" if clean_focus else ""

    instructions = f"""{mode_block}

Requirements:
- Template type: `{meta['id']}` (`{meta['label']}`)
- Stage: `{stage}`{leg_line}{count_line}{focus_line}
- Write ONLY valid JSON to `artifacts/{slug}/data.json` (do NOT write HTML).
- Include accurate `lat` and `lng` decimal coordinates for places/hotels/sights so they plot on the map, and real helpful URLs where applicable.
- Keep everything exploratory — never claim to book reservations.

Required JSON schema:
```json
{meta['schema_hint']}
```

After writing `artifacts/{slug}/data.json`, reply concisely in chat (2–4 sentences) highlighting the key tradeoffs and include a link `[Open {meta['label']}](artifact://{slug})`."""

    return display, instructions
