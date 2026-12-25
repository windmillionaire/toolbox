from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from app.db import STAGES, Database

SLUG_RE = re.compile(r"[^a-z0-9-]+")

TEMPLATE_CATALOG: dict[str, dict[str, Any]] = {
    "destination_comparison": {
        "id": "destination_comparison",
        "label": "Destination Shortlist",
        "stage": "destinations",
        "description": "Compare candidate destinations side by side with weather, flight time, budget, pros/cons, and map coordinates.",
        "schema_hint": """{
  "template_type": "destination_comparison",
  "stage": "destinations",
  "title": "Shortlist Title",
  "summary": "1-2 sentence overview of the shortlist",
  "options": [
    {
      "id": "opt-lisbon",
      "name": "Lisbon, Portugal",
      "country": "Portugal",
      "tagline": "Sunlit coastal capital with great food and walkable hills",
      "best_for": ["Food", "Walkability", "Coastal day trips"],
      "weather_summary": "Warm & dry, 22-26°C",
      "estimated_flight_time": "7h nonstop from NYC",
      "estimated_budget_pp": "$2,400–$3,100",
      "suggested_days": 7,
      "pros": ["Easy nonstop flights", "Great dining value"],
      "cons": ["Hilly streets", "Popular neighborhoods can feel busy"],
      "lat": 38.7223,
      "lng": -9.1393,
      "links": [{"label": "Visit Lisboa", "url": "https://www.visitlisboa.com"}]
    }
  ]
}""",
    },
    "route_options": {
        "id": "route_options",
        "label": "Multi-Leg Route Options",
        "stage": "destinations",
        "description": "Compare complete multi-city itineraries with ordered stops, nights per stop, transit links, and map coordinates.",
        "schema_hint": """{
  "template_type": "route_options",
  "stage": "destinations",
  "title": "Multi-City Route Options",
  "summary": "Comparing 2-3 pacing options",
  "options": [
    {
      "id": "route-classic",
      "title": "Classic Tokyo + Hakone + Kyoto",
      "total_days": 10,
      "pacing": "Balanced",
      "summary": "Big city energy, 2 nights in a hot-spring town, and historic temples.",
      "pros": ["Minimal backtracking", "Shinkansen rail throughout"],
      "cons": ["Two hotel changes"],
      "legs": [
        {
          "name": "Tokyo",
          "region": "Kanto",
          "country": "Japan",
          "nights": 4,
          "highlights": ["Shibuya", "Yanaka", "Tsukiji"],
          "transit_from_prev": "Arrive HND/NRT",
          "lat": 35.6762,
          "lng": 139.6503,
          "timezone": "Asia/Tokyo"
        },
        {
          "name": "Kyoto",
          "region": "Kansai",
          "country": "Japan",
          "nights": 4,
          "highlights": ["Arashiyama", "Gion", "Fushimi Inari"],
          "transit_from_prev": "Shinkansen ~2h15m",
          "lat": 35.0116,
          "lng": 135.7681
        }
      ]
    }
  ]
}""",
    },
    "flight_transit_matrix": {
        "id": "flight_transit_matrix",
        "label": "Flights & Transit Matrix",
        "stage": "flights",
        "description": "Compare outbound, return, and between-leg flights, trains, ferries, or car rentals with times, stops, and prices.",
        "schema_hint": """{
  "template_type": "flight_transit_matrix",
  "stage": "flights",
  "title": "Flights & Inter-City Transit",
  "summary": "Key flight and rail candidates for the trip",
  "options": [
    {
      "id": "flt-outbound-1",
      "direction_or_leg": "Outbound (NYC → Tokyo)",
      "mode": "flight",
      "carrier": "ANA / United",
      "route_label": "JFK → HND",
      "depart_time": "11:45",
      "arrive_time": "15:10 (+1)",
      "depart_tz": "America/New_York",
      "arrive_tz": "Asia/Tokyo",
      "duration": "14h 25m",
      "stops": "Nonstop",
      "estimated_price": 1150,
      "currency": "USD",
      "pros": ["Haneda is 30 min from central Tokyo", "Afternoon arrival helps jet lag"],
      "cons": ["Higher fare than 1-stop options"],
      "booking_url": "https://www.google.com/travel/flights",
      "notes": "Verify baggage allowance on Basic Economy vs Main Cabin."
    }
  ]
}""",
    },
    "stay_comparison": {
        "id": "stay_comparison",
        "label": "Stay & Neighborhood Board",
        "stage": "accommodations",
        "description": "Compare hotels, ryokans, or apartments for a leg with neighborhood context, nightly rates, cancellation terms, and map pins.",
        "schema_hint": """{
  "template_type": "stay_comparison",
  "stage": "accommodations",
  "title": "Tokyo Stays Shortlist",
  "summary": "Comparing 3 neighborhoods and hotel styles",
  "leg_name": "Tokyo",
  "options": [
    {
      "id": "stay-aoyama",
      "name": "Hotel Example Aoyama",
      "stay_type": "Boutique Hotel",
      "neighborhood": "Aoyama / Omotesando",
      "address": "3-1-1 Minami-Aoyama, Minato-ku, Tokyo",
      "nightly_rate": 320,
      "total_estimate": 1280,
      "currency": "USD",
      "cancellation_policy": "Free cancellation until 48h prior",
      "highlights": ["Quiet leafy streets", "5 min to Ginza Line"],
      "tradeoffs": ["Compact standard rooms"],
      "lat": 35.6654,
      "lng": 139.7124,
      "booking_url": "https://example.com",
      "notes": "Ask for a high-floor room."
    }
  ]
}""",
    },
    "activity_food_shortlist": {
        "id": "activity_food_shortlist",
        "label": "Activities & Food Shortlist",
        "stage": "schedule",
        "description": "Curated restaurants, sights, cafes, day trips, and experiences that can be approved and added straight to a day or Ideas Pool.",
        "schema_hint": """{
  "template_type": "activity_food_shortlist",
  "stage": "schedule",
  "title": "Kyoto Food & Sights Shortlist",
  "summary": "Mix of must-book dinners and flexible neighborhood walks",
  "leg_name": "Kyoto",
  "options": [
    {
      "id": "act-nishiki",
      "name": "Nishiki Market & Teramachi Walk",
      "category": "food",
      "neighborhood": "Central Kyoto",
      "best_time": "morning",
      "duration_hours": 2,
      "reservation_needed": false,
      "estimated_cost": 35,
      "currency": "USD",
      "address": "609 Nishidaimonjicho, Nakagyo Ward, Kyoto",
      "lat": 35.005,
      "lng": 135.7649,
      "booking_url": "",
      "why_go": "Historic covered food market great for grazing before noon.",
      "tips": "Go before 11am to beat peak crowds."
    }
  ]
}""",
    },
    "day_plan_proposal": {
        "id": "day_plan_proposal",
        "label": "Day-by-Day Plan Proposal",
        "stage": "schedule",
        "description": "Proposed structured schedule across one or more days that can be reviewed and applied onto the trip calendar.",
        "schema_hint": """{
  "template_type": "day_plan_proposal",
  "stage": "schedule",
  "title": "Draft Days 1-3 Tokyo Plan",
  "summary": "Jet-lag friendly pacing grouped by neighborhood",
  "days": [
    {
      "id": "day-1",
      "day_date": "2026-11-10",
      "day_index": 1,
      "day_label": "Day 1 · Arrival & Shinjuku",
      "leg_name": "Tokyo",
      "theme": "Easy walk & early ramen",
      "blocks": [
        {
          "id": "blk-d1-1",
          "time_slot": "afternoon",
          "start_time": "16:30",
          "title": "Check in & Shinjuku Gyoen stroll",
          "category": "sight",
          "location_name": "Shinjuku Gyoen",
          "address": "11 Naitomachi, Shinjuku City, Tokyo",
          "lat": 35.6852,
          "lng": 139.71,
          "notes": "Keep moving in daylight to adjust to local time.",
          "reservation_needed": false,
          "booking_url": "",
          "estimated_cost": 5,
          "currency": "USD"
        }
      ]
    }
  ]
}""",
    },
    "prep_checklist": {
        "id": "prep_checklist",
        "label": "Prep & Packing Checklist",
        "stage": "schedule",
        "description": "Visas, eSIM, transit cards, reservation lead times, and packing checklist saved offline in /plan.",
        "schema_hint": """{
  "template_type": "prep_checklist",
  "stage": "schedule",
  "title": "Pre-Trip Checklist",
  "summary": "Key bookings, documents, and packing reminders",
  "groups": [
    {
      "id": "grp-bookings",
      "name": "Advance Bookings (30-60 days out)",
      "items": [
        {
          "id": "chk-1",
          "text": "Reserve Ghibli Museum or TeamLab tickets when window opens",
          "due_timing": "30 days before",
          "checked": false,
          "notes": "Tickets release on the 10th of the prior month.",
          "link": ""
        }
      ]
    }
  ]
}""",
    },
}


def list_templates_metadata() -> list[dict[str, str]]:
    return [
        {
            "id": meta["id"],
            "label": meta["label"],
            "stage": meta["stage"],
            "description": meta["description"],
        }
        for meta in TEMPLATE_CATALOG.values()
    ]


def slugify(raw: str, fallback: str = "board") -> str:
    cleaned = SLUG_RE.sub("-", (raw or "").strip().lower()).strip("-")[:56]
    return cleaned or fallback


def next_artifact_slug(existing_slugs: set[str], template_type: str, title_hint: str = "") -> str:
    base = slugify(title_hint or template_type.replace("_", "-"), fallback=template_type.replace("_", "-"))
    if base not in existing_slugs:
        return base
    counter = 2
    while f"{base}-{counter}" in existing_slugs:
        counter += 1
    return f"{base}-{counter}"


def _clean_str_list(val: Any, limit: int = 12) -> list[str]:
    if not isinstance(val, list):
        return []
    out = [str(item).strip() for item in val if str(item).strip()]
    return out[:limit]


def _clean_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _clean_int(val: Any, default: int = 0) -> int:
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return default


def _clean_links(val: Any) -> list[dict[str, str]]:
    if not isinstance(val, list):
        return []
    out: list[dict[str, str]] = []
    for item in val[:8]:
        if isinstance(item, dict):
            url = str(item.get("url") or "").strip()
            label = str(item.get("label") or url).strip()
            if url.startswith(("https://", "http://")):
                out.append({"label": label[:80], "url": url})
        elif isinstance(item, str) and item.strip().startswith(("https://", "http://")):
            out.append({"label": item.strip()[:80], "url": item.strip()})
    return out


def _clean_url(val: Any) -> str:
    s = str(val or "").strip()
    return s if s.startswith(("https://", "http://")) else ""


def _unique_id(raw_id: Any, prefix: str, idx: int, seen: set[str]) -> str:
    candidate = slugify(str(raw_id or ""), fallback=f"{prefix}-{idx}")
    if candidate in seen:
        n = 2
        while f"{candidate}-{n}" in seen:
            n += 1
        candidate = f"{candidate}-{n}"
    seen.add(candidate)
    return candidate


def normalize_artifact_payload(
    raw: Any,
    *,
    default_template: str = "destination_comparison",
    default_stage: str = "",
    fallback_title: str = "Travel Board",
) -> tuple[str, str, str, str, dict[str, Any]]:
    """Validate & normalize structured artifact JSON.

    Returns (template_type, stage, title, summary, normalized_data).
    """
    if not isinstance(raw, dict):
        raise TypeError("Artifact JSON must be an object.")

    tpl = str(raw.get("template_type") or default_template).strip().lower()
    if tpl not in TEMPLATE_CATALOG:
        tpl = default_template if default_template in TEMPLATE_CATALOG else "destination_comparison"

    meta = TEMPLATE_CATALOG[tpl]
    stage = str(raw.get("stage") or default_stage or meta["stage"]).strip().lower()
    if stage not in STAGES:
        stage = meta["stage"]

    title = str(raw.get("title") or fallback_title).strip()[:140] or fallback_title
    summary = str(raw.get("summary") or "").strip()[:400]
    leg_name = str(raw.get("leg_name") or "").strip()[:100]

    normalized: dict[str, Any] = {
        "template_type": tpl,
        "stage": stage,
        "title": title,
        "summary": summary,
    }
    if leg_name:
        normalized["leg_name"] = leg_name

    seen_ids: set[str] = set()

    if tpl == "destination_comparison":
        opts = []
        for idx, item in enumerate(raw.get("options") or [], start=1):
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or item.get("title") or "").strip()
            if not name:
                continue
            opts.append({
                "id": _unique_id(item.get("id"), "dest", idx, seen_ids),
                "name": name[:120],
                "country": str(item.get("country") or "").strip()[:80],
                "tagline": str(item.get("tagline") or item.get("summary") or "").strip()[:240],
                "best_for": _clean_str_list(item.get("best_for"), 8),
                "weather_summary": str(item.get("weather_summary") or "").strip()[:140],
                "estimated_flight_time": str(item.get("estimated_flight_time") or "").strip()[:100],
                "estimated_budget_pp": str(item.get("estimated_budget_pp") or "").strip()[:100],
                "suggested_days": max(0, _clean_int(item.get("suggested_days"), 0)),
                "pros": _clean_str_list(item.get("pros"), 8),
                "cons": _clean_str_list(item.get("cons"), 8),
                "lat": _clean_float(item.get("lat")),
                "lng": _clean_float(item.get("lng")),
                "links": _clean_links(item.get("links")),
            })
        normalized["options"] = opts

    elif tpl == "route_options":
        opts = []
        for idx, item in enumerate(raw.get("options") or [], start=1):
            if not isinstance(item, dict):
                continue
            rtitle = str(item.get("title") or item.get("name") or "").strip()
            if not rtitle:
                continue
            legs_out = []
            for leg in item.get("legs") or []:
                if not isinstance(leg, dict):
                    continue
                lname = str(leg.get("name") or "").strip()
                if not lname:
                    continue
                legs_out.append({
                    "name": lname[:100],
                    "region": str(leg.get("region") or "").strip()[:80],
                    "country": str(leg.get("country") or "").strip()[:80],
                    "nights": max(0, _clean_int(leg.get("nights"), 1)),
                    "highlights": _clean_str_list(leg.get("highlights"), 8),
                    "transit_from_prev": str(leg.get("transit_from_prev") or "").strip()[:140],
                    "lat": _clean_float(leg.get("lat")),
                    "lng": _clean_float(leg.get("lng")),
                })
            total_days = max(
                0,
                _clean_int(item.get("total_days"), sum(leg["nights"] for leg in legs_out)),
            )
            opts.append({
                "id": _unique_id(item.get("id"), "route", idx, seen_ids),
                "title": rtitle[:140],
                "total_days": total_days,
                "pacing": str(item.get("pacing") or "").strip()[:60],
                "summary": str(item.get("summary") or "").strip()[:300],
                "pros": _clean_str_list(item.get("pros"), 8),
                "cons": _clean_str_list(item.get("cons"), 8),
                "legs": legs_out,
            })
        normalized["options"] = opts

    elif tpl == "flight_transit_matrix":
        opts = []
        for idx, item in enumerate(raw.get("options") or [], start=1):
            if not isinstance(item, dict):
                continue
            route_label = str(item.get("route_label") or item.get("title") or item.get("name") or "").strip()
            if not route_label:
                continue
            mode = str(item.get("mode") or "flight").strip().lower()
            if mode not in {"flight", "train", "ferry", "car", "bus", "transfer"}:
                mode = "flight"
            opts.append({
                "id": _unique_id(item.get("id"), "transit", idx, seen_ids),
                "direction_or_leg": str(item.get("direction_or_leg") or "").strip()[:100],
                "mode": mode,
                "carrier": str(item.get("carrier") or "").strip()[:100],
                "route_label": route_label[:140],
                "depart_time": str(item.get("depart_time") or "").strip()[:60],
                "arrive_time": str(item.get("arrive_time") or "").strip()[:60],
                "duration": str(item.get("duration") or "").strip()[:60],
                "stops": str(item.get("stops") or "").strip()[:60],
                "estimated_price": _clean_float(item.get("estimated_price")),
                "currency": (str(item.get("currency") or "USD").strip().upper()[:8] or "USD"),
                "pros": _clean_str_list(item.get("pros"), 6),
                "cons": _clean_str_list(item.get("cons"), 6),
                "booking_url": _clean_url(item.get("booking_url")),
                "notes": str(item.get("notes") or "").strip()[:300],
            })
        normalized["options"] = opts

    elif tpl == "stay_comparison":
        opts = []
        for idx, item in enumerate(raw.get("options") or [], start=1):
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or item.get("title") or "").strip()
            if not name:
                continue
            opts.append({
                "id": _unique_id(item.get("id"), "stay", idx, seen_ids),
                "name": name[:140],
                "stay_type": str(item.get("stay_type") or "Hotel").strip()[:60],
                "neighborhood": str(item.get("neighborhood") or "").strip()[:100],
                "address": str(item.get("address") or "").strip()[:220],
                "nightly_rate": _clean_float(item.get("nightly_rate")),
                "total_estimate": _clean_float(item.get("total_estimate")),
                "currency": (str(item.get("currency") or "USD").strip().upper()[:8] or "USD"),
                "cancellation_policy": str(item.get("cancellation_policy") or "").strip()[:140],
                "highlights": _clean_str_list(item.get("highlights"), 8),
                "tradeoffs": _clean_str_list(item.get("tradeoffs") or item.get("cons"), 8),
                "lat": _clean_float(item.get("lat")),
                "lng": _clean_float(item.get("lng")),
                "booking_url": _clean_url(item.get("booking_url")),
                "notes": str(item.get("notes") or "").strip()[:300],
            })
        normalized["options"] = opts

    elif tpl == "activity_food_shortlist":
        opts = []
        for idx, item in enumerate(raw.get("options") or [], start=1):
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or item.get("title") or "").strip()
            if not name:
                continue
            cat = str(item.get("category") or "sight").strip().lower()
            if cat not in {"sight", "food", "coffee", "experience", "day_trip", "nightlife", "shopping", "transit"}:
                cat = "sight"
            best_time = str(item.get("best_time") or "anytime").strip().lower()
            if best_time not in {"morning", "afternoon", "evening", "dinner", "anytime"}:
                best_time = "anytime"
            opts.append({
                "id": _unique_id(item.get("id"), "act", idx, seen_ids),
                "name": name[:140],
                "category": cat,
                "neighborhood": str(item.get("neighborhood") or "").strip()[:100],
                "best_time": best_time,
                "duration_hours": _clean_float(item.get("duration_hours")),
                "reservation_needed": bool(item.get("reservation_needed")),
                "estimated_cost": _clean_float(item.get("estimated_cost")),
                "currency": (str(item.get("currency") or "USD").strip().upper()[:8] or "USD"),
                "address": str(item.get("address") or "").strip()[:220],
                "lat": _clean_float(item.get("lat")),
                "lng": _clean_float(item.get("lng")),
                "booking_url": _clean_url(item.get("booking_url")),
                "why_go": str(item.get("why_go") or item.get("summary") or "").strip()[:280],
                "tips": str(item.get("tips") or item.get("notes") or "").strip()[:240],
            })
        normalized["options"] = opts

    elif tpl == "day_plan_proposal":
        days_out = []
        day_seen: set[str] = set()
        for d_idx, day in enumerate(raw.get("days") or [], start=1):
            if not isinstance(day, dict):
                continue
            blocks_out = []
            for b_idx, blk in enumerate(day.get("blocks") or [], start=1):
                if not isinstance(blk, dict):
                    continue
                btitle = str(blk.get("title") or blk.get("name") or "").strip()
                if not btitle:
                    continue
                slot = str(blk.get("time_slot") or "anytime").strip().lower()
                if slot not in {"morning", "afternoon", "evening", "dinner", "anytime"}:
                    slot = "anytime"
                blocks_out.append({
                    "id": _unique_id(blk.get("id"), f"blk-d{d_idx}", b_idx, seen_ids),
                    "time_slot": slot,
                    "start_time": str(blk.get("start_time") or "").strip()[:20],
                    "title": btitle[:140],
                    "category": str(blk.get("category") or "sight").strip().lower()[:30],
                    "location_name": str(blk.get("location_name") or "").strip()[:120],
                    "address": str(blk.get("address") or "").strip()[:220],
                    "lat": _clean_float(blk.get("lat")),
                    "lng": _clean_float(blk.get("lng")),
                    "notes": str(blk.get("notes") or "").strip()[:300],
                    "reservation_needed": bool(blk.get("reservation_needed")),
                    "booking_url": _clean_url(blk.get("booking_url")),
                    "estimated_cost": _clean_float(blk.get("estimated_cost")),
                    "currency": (str(blk.get("currency") or "USD").strip().upper()[:8] or "USD"),
                })
            days_out.append({
                "id": _unique_id(day.get("id"), "day", d_idx, day_seen),
                "day_date": str(day.get("day_date") or "").strip()[:16],
                "day_index": _clean_int(day.get("day_index"), d_idx),
                "day_label": str(day.get("day_label") or f"Day {d_idx}").strip()[:120],
                "leg_name": str(day.get("leg_name") or "").strip()[:100],
                "theme": str(day.get("theme") or "").strip()[:160],
                "blocks": blocks_out,
            })
        normalized["days"] = days_out

    elif tpl == "prep_checklist":
        groups_out = []
        grp_seen: set[str] = set()
        for g_idx, grp in enumerate(raw.get("groups") or [], start=1):
            if not isinstance(grp, dict):
                continue
            gname = str(grp.get("name") or f"Group {g_idx}").strip()[:100]
            items_out = []
            for i_idx, it in enumerate(grp.get("items") or [], start=1):
                if isinstance(it, str) and it.strip():
                    items_out.append({
                        "id": _unique_id("", f"chk-{g_idx}", i_idx, seen_ids),
                        "text": it.strip()[:220],
                        "due_timing": "",
                        "checked": False,
                        "notes": "",
                        "link": "",
                    })
                elif isinstance(it, dict):
                    txt = str(it.get("text") or it.get("title") or "").strip()
                    if not txt:
                        continue
                    items_out.append({
                        "id": _unique_id(it.get("id"), f"chk-{g_idx}", i_idx, seen_ids),
                        "text": txt[:220],
                        "due_timing": str(it.get("due_timing") or "").strip()[:80],
                        "checked": bool(it.get("checked")),
                        "notes": str(it.get("notes") or "").strip()[:240],
                        "link": _clean_url(it.get("link") or it.get("url")),
                    })
            groups_out.append({
                "id": _unique_id(grp.get("id"), "grp", g_idx, grp_seen),
                "name": gname,
                "items": items_out,
            })
        normalized["groups"] = groups_out

    return tpl, stage, title, summary, normalized


def sync_workspace_artifacts_to_db(
    db: Database,
    trip_id: str,
    trip_dir: Path,
    *,
    actor_email: str,
    actor_name: str,
    before_mtimes: dict[str, int] | None = None,
    preferred_slug: str = "",
    preferred_leg_id: str = "",
) -> tuple[list[dict[str, Any]], str | None]:
    """Scan trip_dir/artifacts/*/data.json, normalize any new/changed files, and upsert to SQLite.

    Returns (updated_artifacts_list, open_artifact_id).
    """
    artifacts_dir = trip_dir / "artifacts"
    if not artifacts_dir.is_dir():
        return db.list_artifacts(trip_id), None

    prior_map = before_mtimes or {}
    existing_by_slug = {a["slug"]: a for a in db.list_artifacts(trip_id)}
    changed_ids: list[str] = []
    preferred_id: str | None = None

    for child in sorted(artifacts_dir.iterdir()):
        if not child.is_dir() or child.name.startswith("."):
            continue
        data_file = child / "data.json"
        if not data_file.is_file():
            continue
        slug = slugify(child.name, fallback=child.name)
        st = data_file.stat()
        mtime_ns = st.st_mtime_ns
        if slug in existing_by_slug and prior_map.get(slug) == mtime_ns:
            continue
        try:
            raw = json.loads(data_file.read_text(encoding="utf-8"))
            existing = existing_by_slug.get(slug)
            tpl, stage, title, summary, normalized = normalize_artifact_payload(
                raw,
                default_template=(existing["template_type"] if existing else "destination_comparison"),
                default_stage=(existing["stage"] if existing else ""),
                fallback_title=(existing["title"] if existing else slug.replace("-", " ").title()),
            )
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            continue

        # Write canonical normalized JSON back to disk so workspace stays tidy
        data_file.write_text(json.dumps(normalized, indent=2, ensure_ascii=False), encoding="utf-8")

        leg_id = existing["leg_id"] if existing else ""
        if slug == preferred_slug and preferred_leg_id:
            leg_id = preferred_leg_id

        saved = db.upsert_artifact(
            trip_id=trip_id,
            slug=slug,
            stage=stage,
            template_type=tpl,
            title=title,
            summary=summary,
            data=normalized,
            leg_id=leg_id,
            created_by_email=actor_email,
            created_by_name=actor_name,
        )
        changed_ids.append(saved["id"])
        if slug == preferred_slug:
            preferred_id = saved["id"]

    open_id = preferred_id or (changed_ids[-1] if changed_ids else None)
    return db.list_artifacts(trip_id), open_id


def snapshot_artifact_mtimes(trip_dir: Path) -> dict[str, int]:
    artifacts_dir = trip_dir / "artifacts"
    if not artifacts_dir.is_dir():
        return {}
    out: dict[str, int] = {}
    for child in artifacts_dir.iterdir():
        if child.is_dir() and not child.name.startswith("."):
            df = child / "data.json"
            if df.is_file():
                out[slugify(child.name, fallback=child.name)] = df.stat().st_mtime_ns
    return out


_STAGE_ALIASES: dict[str, str] = {
    "destinations": "destinations",
    "destination": "destinations",
    "route": "destinations",
    "routes": "destinations",
    "flights": "flights",
    "flight": "flights",
    "transit": "flights",
    "transport": "flights",
    "accommodations": "accommodations",
    "accommodation": "accommodations",
    "stay": "accommodations",
    "stays": "accommodations",
    "hotel": "accommodations",
    "hotels": "accommodations",
    "lodging": "accommodations",
}

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _clean_iso_date(val: Any) -> str:
    s = str(val or "").strip()
    return s if _DATE_RE.match(s) else ""


def _resolve_upload_filename(raw: Any, upload_lookup: dict[str, str] | None) -> str:
    s = str(raw or "").strip()
    if not s:
        return ""
    for prefix in ("uploads/", "/uploads/"):
        if s.startswith(prefix):
            s = s[len(prefix):]
    if upload_lookup is None:
        return s
    if s in upload_lookup:
        return upload_lookup[s]
    low = s.lower()
    for k, target in upload_lookup.items():
        if k.lower() == low:
            return target
    return ""


def _build_plan_updates_summary(payload: dict[str, Any]) -> str:
    bits: list[str] = []
    n_legs = len(payload.get("legs") or [])
    if n_legs:
        bits.append(f"{n_legs} stop" + ("s" if n_legs != 1 else ""))
    dec_counts: dict[str, int] = {}
    for d in payload.get("decisions") or []:
        st = d.get("stage") or "destinations"
        dec_counts[st] = dec_counts.get(st, 0) + 1
    stage_labels = {
        "destinations": ("destination", "destinations"),
        "flights": ("flight/transit", "flights/transit"),
        "accommodations": ("stay", "stays"),
    }
    for st in ("destinations", "flights", "accommodations"):
        c = dec_counts.get(st, 0)
        if c:
            sing, plur = stage_labels[st]
            bits.append(f"{c} {sing if c == 1 else plur}")
    n_sched = len(payload.get("schedule_items") or [])
    if n_sched:
        bits.append(f"{n_sched} schedule item" + ("s" if n_sched != 1 else ""))
    return " · ".join(bits) or "Trip plan update"


def normalize_plan_updates_payload(
    raw: Any,
    *,
    upload_lookup: dict[str, str] | None = None,
) -> dict[str, Any] | None:
    """Validate and normalize an agent-written plan_updates.json payload."""
    if not isinstance(raw, dict):
        return None

    from datetime import date as _date

    legs_out: list[dict[str, Any]] = []
    for item in (raw.get("legs") or [])[:20]:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("city") or "").strip()[:100]
        if not name:
            continue
        start_d = _clean_iso_date(item.get("start_date"))
        end_d = _clean_iso_date(item.get("end_date"))
        nights = max(0, _clean_int(item.get("nights"), 0))
        if nights == 0 and start_d and end_d:
            try:
                nights = max(0, (_date.fromisoformat(end_d) - _date.fromisoformat(start_d)).days)
            except ValueError:
                nights = 0
        legs_out.append({
            "name": name,
            "region": str(item.get("region") or "").strip()[:80],
            "country": str(item.get("country") or "").strip()[:80],
            "start_date": start_d,
            "end_date": end_d,
            "nights": nights,
            "lat": _clean_float(item.get("lat")),
            "lng": _clean_float(item.get("lng")),
            "timezone": str(item.get("timezone") or "").strip()[:64],
            "notes": str(item.get("notes") or "").strip()[:260],
        })

    decisions_out: list[dict[str, Any]] = []
    for item in (raw.get("decisions") or [])[:25]:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or item.get("name") or "").strip()[:160]
        if not title:
            continue
        raw_stage = str(item.get("stage") or "destinations").strip().lower()
        stage = _STAGE_ALIASES.get(raw_stage, "destinations")
        conf = str(item.get("confirmation_code") or "").strip()[:80]
        attach = _resolve_upload_filename(item.get("attachment_filename") or item.get("attachment"), upload_lookup)
        raw_status = str(item.get("booking_status") or "").strip().lower()
        if raw_status in {"decided", "to_book", "booked"}:
            bstatus = raw_status
        else:
            bstatus = "booked" if (conf or attach or stage in {"flights", "accommodations"}) else "decided"
        decisions_out.append({
            "stage": stage,
            "title": title,
            "summary": str(item.get("summary") or item.get("notes") or "").strip()[:360],
            "leg_name": str(item.get("leg_name") or item.get("stop") or "").strip()[:100],
            "booking_status": bstatus,
            "booking_url": _clean_url(item.get("booking_url") or item.get("url")),
            "confirmation_code": conf,
            "estimated_cost": _clean_float(item.get("estimated_cost")),
            "currency": (str(item.get("currency") or "USD").strip().upper()[:8] or "USD"),
            "attachment_filename": attach,
            "details": item.get("details") if isinstance(item.get("details"), dict) else {},
        })

    schedule_out: list[dict[str, Any]] = []
    for item in (raw.get("schedule_items") or [])[:40]:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or item.get("name") or "").strip()[:140]
        if not title:
            continue
        day_date = _clean_iso_date(item.get("day_date"))
        raw_idx = item.get("day_index")
        day_index = _clean_int(raw_idx, 0) if raw_idx not in (None, "") else None
        if day_index is not None and day_index <= 0:
            day_index = None
        slot = str(item.get("time_slot") or "anytime").strip().lower()
        if slot not in {"morning", "afternoon", "evening", "dinner", "anytime"}:
            slot = "anytime"
        conf = str(item.get("confirmation_code") or "").strip()[:80]
        attach = _resolve_upload_filename(item.get("attachment_filename") or item.get("attachment"), upload_lookup)
        raw_status = str(item.get("booking_status") or "").strip().lower()
        if raw_status in {"idea", "to_book", "booked"}:
            bstatus = raw_status
        else:
            bstatus = "booked"
        schedule_out.append({
            "title": title,
            "leg_name": str(item.get("leg_name") or item.get("stop") or "").strip()[:100],
            "day_date": day_date,
            "day_index": day_index,
            "time_slot": slot,
            "start_time": str(item.get("start_time") or "").strip()[:16],
            "end_time": str(item.get("end_time") or "").strip()[:16],
            "category": str(item.get("category") or "sight").strip().lower()[:32] or "sight",
            "location_name": str(item.get("location_name") or "").strip()[:120],
            "address": str(item.get("address") or "").strip()[:220],
            "lat": _clean_float(item.get("lat")),
            "lng": _clean_float(item.get("lng")),
            "notes": str(item.get("notes") or "").strip()[:400],
            "booking_status": bstatus,
            "booking_url": _clean_url(item.get("booking_url") or item.get("url")),
            "confirmation_code": conf,
            "estimated_cost": _clean_float(item.get("estimated_cost")),
            "currency": (str(item.get("currency") or "USD").strip().upper()[:8] or "USD"),
            "attachment_filename": attach,
        })

    raw_next_stage = str(raw.get("current_stage") or "").strip().lower()
    next_stage = raw_next_stage if raw_next_stage in STAGES else ""

    if not (legs_out or decisions_out or schedule_out or next_stage):
        return None

    normalized: dict[str, Any] = {
        "legs": legs_out,
        "decisions": decisions_out,
        "schedule_items": schedule_out,
        "current_stage": next_stage,
    }
    raw_summary = str(raw.get("summary") or "").strip()[:240]
    normalized["summary"] = raw_summary or _build_plan_updates_summary(normalized)
    return normalized


def _match_leg_id(legs: list[dict[str, Any]], leg_name: str, *, fallback_single: bool = False, day_date: str = "") -> str:
    if leg_name:
        target = leg_name.strip().lower()
        for leg in legs:
            if (leg.get("name") or "").strip().lower() == target:
                return str(leg["id"])
        matches = [leg for leg in legs if target in (leg.get("name") or "").strip().lower() or (leg.get("name") or "").strip().lower() in target]
        if len(matches) == 1:
            return str(matches[0]["id"])
    if day_date:
        for leg in legs:
            sd = leg.get("start_date") or ""
            ed = leg.get("end_date") or ""
            if sd and ed and sd <= day_date <= ed:
                return str(leg["id"])
    if fallback_single and len(legs) == 1:
        return str(legs[0]["id"])
    return ""


def apply_plan_updates_to_db(
    db: Database,
    trip_id: str,
    payload: dict[str, Any],
    *,
    actor_email: str,
    actor_name: str,
) -> dict[str, Any]:
    """Idempotently apply normalized plan_updates (legs, locked decisions, schedule items, stage) to SQLite."""
    legs_applied = 0
    decisions_applied = 0
    schedule_applied = 0

    existing_legs = db.list_legs(trip_id)
    by_leg_name = {(leg.get("name") or "").strip().lower(): leg for leg in existing_legs}
    for spec in payload.get("legs") or []:
        key = spec["name"].strip().lower()
        existing = by_leg_name.get(key)
        if existing:
            upd_fields = {
                k: spec[k]
                for k in ("region", "country", "start_date", "end_date", "timezone", "notes")
                if spec.get(k)
            }
            if spec.get("nights"):
                upd_fields["nights"] = spec["nights"]
            if spec.get("lat") is not None:
                upd_fields["lat"] = spec["lat"]
            if spec.get("lng") is not None:
                upd_fields["lng"] = spec["lng"]
            updated = db.update_leg(trip_id, existing["id"], **upd_fields)
            if updated:
                by_leg_name[key] = updated
        else:
            created = db.create_leg(
                trip_id,
                name=spec["name"],
                region=spec.get("region", ""),
                country=spec.get("country", ""),
                start_date=spec.get("start_date", ""),
                end_date=spec.get("end_date", ""),
                nights=spec.get("nights", 0),
                lat=spec.get("lat"),
                lng=spec.get("lng"),
                timezone=spec.get("timezone", ""),
                notes=spec.get("notes", ""),
            )
            by_leg_name[key] = created
        legs_applied += 1

    all_legs = db.list_legs(trip_id)
    existing_decisions = db.list_decisions(trip_id)
    by_dec_key = {
        (d["stage"], (d.get("title") or "").strip().lower()): d
        for d in existing_decisions
    }
    for spec in payload.get("decisions") or []:
        leg_id = _match_leg_id(
            all_legs,
            spec.get("leg_name", ""),
            fallback_single=(spec["stage"] == "accommodations"),
        )
        dkey = (spec["stage"], spec["title"].strip().lower())
        existing_dec = by_dec_key.get(dkey)
        if existing_dec:
            upd: dict[str, Any] = {
                "booking_status": spec["booking_status"],
            }
            if leg_id:
                upd["leg_id"] = leg_id
            for k in ("summary", "booking_url", "confirmation_code", "attachment_filename"):
                if spec.get(k):
                    upd[k] = spec[k]
            if spec.get("estimated_cost") is not None:
                upd["estimated_cost"] = spec["estimated_cost"]
                upd["currency"] = spec.get("currency", "USD")
            if spec.get("details"):
                upd["details"] = spec["details"]
            updated_dec = db.update_decision(trip_id, existing_dec["id"], **upd)
            if updated_dec:
                by_dec_key[dkey] = updated_dec
        else:
            created_dec = db.create_decision(
                trip_id=trip_id,
                stage=spec["stage"],
                title=spec["title"],
                summary=spec.get("summary", ""),
                leg_id=leg_id,
                details=spec.get("details") or {},
                booking_status=spec["booking_status"],
                booking_url=spec.get("booking_url", ""),
                confirmation_code=spec.get("confirmation_code", ""),
                estimated_cost=spec.get("estimated_cost"),
                currency=spec.get("currency", "USD"),
                attachment_filename=spec.get("attachment_filename", ""),
                locked_by_email=actor_email,
                locked_by_name=actor_name,
            )
            by_dec_key[dkey] = created_dec
        decisions_applied += 1

    existing_items = db.list_schedule_items(trip_id)
    by_item_key = {
        ((it.get("day_date") or ""), (it.get("title") or "").strip().lower()): it
        for it in existing_items
    }
    pool_by_title = {
        (it.get("title") or "").strip().lower(): it
        for it in existing_items
        if not (it.get("day_date") or "") and it.get("day_index") is None
    }
    for spec in payload.get("schedule_items") or []:
        leg_id = _match_leg_id(
            all_legs,
            spec.get("leg_name", ""),
            fallback_single=True,
            day_date=spec.get("day_date", ""),
        )
        title_key = spec["title"].strip().lower()
        ikey = (spec.get("day_date", ""), title_key)
        existing_it = by_item_key.get(ikey)
        promoted_from_pool = False
        if existing_it is None and spec.get("day_date"):
            existing_it = pool_by_title.pop(title_key, None)
            if existing_it is not None:
                promoted_from_pool = True
        if existing_it:
            upd_it: dict[str, Any] = {"booking_status": spec["booking_status"]}
            if promoted_from_pool and spec.get("day_date"):
                upd_it["day_date"] = spec["day_date"]
            if leg_id:
                upd_it["leg_id"] = leg_id
            if spec.get("day_index") is not None:
                upd_it["day_index"] = spec["day_index"]
            for k in (
                "time_slot",
                "start_time",
                "end_time",
                "category",
                "location_name",
                "address",
                "notes",
                "booking_url",
                "confirmation_code",
                "attachment_filename",
            ):
                if spec.get(k):
                    upd_it[k] = spec[k]
            if spec.get("lat") is not None:
                upd_it["lat"] = spec["lat"]
            if spec.get("lng") is not None:
                upd_it["lng"] = spec["lng"]
            if spec.get("estimated_cost") is not None:
                upd_it["estimated_cost"] = spec["estimated_cost"]
                upd_it["currency"] = spec.get("currency", "USD")
            updated_it = db.update_schedule_item(trip_id, existing_it["id"], **upd_it)
            if updated_it:
                by_item_key[ikey] = updated_it
        else:
            created_it = db.create_schedule_item(
                trip_id=trip_id,
                title=spec["title"],
                leg_id=leg_id,
                day_date=spec.get("day_date", ""),
                day_index=spec.get("day_index"),
                time_slot=spec.get("time_slot", "anytime"),
                start_time=spec.get("start_time", ""),
                end_time=spec.get("end_time", ""),
                category=spec.get("category", "sight"),
                location_name=spec.get("location_name", ""),
                address=spec.get("address", ""),
                lat=spec.get("lat"),
                lng=spec.get("lng"),
                notes=spec.get("notes", ""),
                booking_status=spec["booking_status"],
                booking_url=spec.get("booking_url", ""),
                confirmation_code=spec.get("confirmation_code", ""),
                estimated_cost=spec.get("estimated_cost"),
                currency=spec.get("currency", "USD"),
                attachment_filename=spec.get("attachment_filename", ""),
                created_by_email=actor_email,
                created_by_name=actor_name,
            )
            by_item_key[ikey] = created_it
        schedule_applied += 1

    next_stage = payload.get("current_stage") or ""
    if next_stage in STAGES:
        db.update_trip(trip_id, current_stage=next_stage, updated_by_email=actor_email)

    return {
        "summary": payload.get("summary") or _build_plan_updates_summary(payload),
        "legs_applied": legs_applied,
        "decisions_applied": decisions_applied,
        "schedule_items_applied": schedule_applied,
        "current_stage": next_stage,
    }


def consume_workspace_plan_updates(
    db: Database,
    trip_id: str,
    trip_dir: Path,
    *,
    turn_id: str,
    actor_email: str,
    actor_name: str,
    actor_role: str,
) -> dict[str, Any] | None:
    """Read and clear trip_dir/plan_updates.json.

    Admin turns auto-apply immediately; member turns queue a pending update for 1-click admin approval.
    """
    updates_file = trip_dir / "plan_updates.json"
    if not updates_file.is_file():
        return None
    try:
        raw = json.loads(updates_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raw = None
    finally:
        updates_file.unlink(missing_ok=True)

    uploads = db.list_uploads(trip_id)
    upload_lookup: dict[str, str] = {}
    for u in uploads:
        upload_lookup[u["filename"]] = u["filename"]
        if u.get("original_name"):
            upload_lookup[u["original_name"]] = u["filename"]

    normalized = normalize_plan_updates_payload(raw, upload_lookup=upload_lookup)
    if not normalized:
        return None

    if actor_role == "admin":
        result = apply_plan_updates_to_db(
            db,
            trip_id,
            normalized,
            actor_email=actor_email,
            actor_name=actor_name,
        )
        return {"mode": "applied", **result}

    pending = db.create_pending_plan_update(
        trip_id=trip_id,
        turn_id=turn_id,
        proposed_by_email=actor_email,
        proposed_by_name=actor_name,
        summary=normalized["summary"],
        payload=normalized,
    )
    return {"mode": "pending", "pending_update": pending}
