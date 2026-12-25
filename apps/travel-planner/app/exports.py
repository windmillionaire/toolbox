from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from app.db import Database, utc_now
from app.tz import infer_destination_tz, validate_tz


def _parse_duration_minutes(raw: str) -> int | None:
    s = (raw or "").strip().lower()
    if not s:
        return None
    m = re.match(r"^(?:(\d+)\s*h(?:r|rs|our|ours)?)?\s*(?:(\d+)\s*m(?:in|ins|inutes)?)?$", s)
    if not m or (not m.group(1) and not m.group(2)):
        return None
    return int(m.group(1) or 0) * 60 + int(m.group(2) or 0)


def _leg_tz(leg: dict[str, Any] | None) -> str:
    if not leg:
        return ""
    return validate_tz(leg.get("timezone")) or infer_destination_tz(
        str(leg.get("name") or ""),
        str(leg.get("region") or ""),
        str(leg.get("country") or ""),
    )

_TIME_RE = re.compile(
    r"^\s*(\d{1,2}):(\d{2})(?:\s*(am|pm))?(?:\s*\(\s*\+(\d+)\s*\))?",
    re.IGNORECASE,
)


def _parse_iso_date(raw: str) -> date | None:
    s = (raw or "").strip()
    if len(s) != 10:
        return None
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def _parse_clock_time(raw: str) -> tuple[int, int, int] | None:
    """Parse '11:45', '9:30 AM', or '15:10 (+1)' into (hour24, minute, day_offset)."""
    s = str(raw or "").strip()
    if not s:
        return None
    m = _TIME_RE.match(s)
    if not m:
        return None
    hh = int(m.group(1))
    mm = int(m.group(2))
    mer = (m.group(3) or "").lower()
    day_offset = int(m.group(4) or 0)
    if mm < 0 or mm > 59:
        return None
    if mer:
        if hh < 1 or hh > 12:
            return None
        if mer == "pm" and hh != 12:
            hh += 12
        elif mer == "am" and hh == 12:
            hh = 0
    elif hh < 0 or hh > 23:
        return None
    return hh, mm, max(0, day_offset)


def resolve_trip_days(
    legs: list[dict[str, Any]],
    decisions: list[dict[str, Any]],
    schedule_items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Expand trip legs & scheduled items into an ordered day-by-day calendar.

    Every day knows its calendar date (if known), day number, base leg/city,
    locked accommodation for that leg, locked flights/transit, and scheduled items.
    """
    stays_by_leg: dict[str, list[dict[str, Any]]] = {}
    flights: list[dict[str, Any]] = []
    for dec in decisions:
        if dec["stage"] == "accommodations":
            stays_by_leg.setdefault(dec.get("leg_id") or "", []).append(dec)
        elif dec["stage"] == "flights":
            flights.append(dec)

    days: list[dict[str, Any]] = []
    seen_dates: set[str] = set()

    # Check if legs have exact calendar dates
    dated_legs = [
        (leg, _parse_iso_date(leg.get("start_date") or ""), _parse_iso_date(leg.get("end_date") or ""))
        for leg in legs
    ]
    has_any_dates = any(sd is not None for _, sd, _ in dated_legs)

    day_counter = 0
    if has_any_dates:
        for leg, sd, ed in dated_legs:
            if sd is None:
                continue
            nights = int(leg.get("nights") or 0)
            if ed is None:
                ed = sd + timedelta(days=max(0, nights))
            if ed < sd:
                ed = sd
            cur = sd
            leg_day_num = 0
            while cur <= ed:
                iso = cur.isoformat()
                if iso not in seen_dates:
                    seen_dates.add(iso)
                    day_counter += 1
                    leg_day_num += 1
                    days.append({
                        "day_index": day_counter,
                        "day_date": iso,
                        "leg_id": leg["id"],
                        "leg_name": leg["name"],
                        "leg_country": leg.get("country", ""),
                        "leg_timezone": _leg_tz(leg),
                        "leg_day_num": leg_day_num,
                        "stays": stays_by_leg.get(leg["id"], []),
                        "transit": [],
                        "items": [],
                    })
                else:
                    # Transition day (leaving previous leg, arriving this leg)
                    for d in days:
                        if d["day_date"] == iso:
                            d["arrival_leg_id"] = leg["id"]
                            d["arrival_leg_name"] = leg["name"]
                            d["arrival_leg_timezone"] = _leg_tz(leg)
                            if not d["stays"]:
                                d["stays"] = stays_by_leg.get(leg["id"], [])
                            else:
                                d["stays"] = stays_by_leg.get(leg["id"], d["stays"])
                cur += timedelta(days=1)
    elif legs:
        # Undated legs with relative nights
        for leg in legs:
            span = max(1, int(leg.get("nights") or 1))
            for idx in range(1, span + 1):
                day_counter += 1
                days.append({
                    "day_index": day_counter,
                    "day_date": "",
                    "leg_id": leg["id"],
                    "leg_name": leg["name"],
                    "leg_country": leg.get("country", ""),
                    "leg_timezone": _leg_tz(leg),
                    "leg_day_num": idx,
                    "stays": stays_by_leg.get(leg["id"], []),
                    "transit": [],
                    "items": [],
                })

    # Attach any extra dates present on schedule items not covered by legs
    days_by_date = {d["day_date"]: d for d in days if d["day_date"]}
    days_by_index = {d["day_index"]: d for d in days}

    for item in schedule_items:
        dd = (item.get("day_date") or "").strip()
        di = item.get("day_index")
        if dd:
            target = days_by_date.get(dd)
            if target is None:
                day_counter += 1
                target = {
                    "day_index": day_counter,
                    "day_date": dd,
                    "leg_id": item.get("leg_id") or "",
                    "leg_name": "",
                    "leg_country": "",
                    "leg_day_num": 1,
                    "stays": stays_by_leg.get(item.get("leg_id") or "", []),
                    "transit": [],
                    "items": [],
                }
                days.append(target)
                days_by_date[dd] = target
            target["items"].append(item)
        elif di is not None:
            target = days_by_index.get(int(di))
            if target is None:
                target = {
                    "day_index": int(di),
                    "day_date": "",
                    "leg_id": item.get("leg_id") or "",
                    "leg_name": "",
                    "leg_country": "",
                    "leg_day_num": 1,
                    "stays": stays_by_leg.get(item.get("leg_id") or "", []),
                    "transit": [],
                    "items": [],
                }
                days.append(target)
                days_by_index[int(di)] = target
            target["items"].append(item)

    # Sort days chronologically if dated, else by day_index
    if any(d["day_date"] for d in days):
        days.sort(key=lambda d: (d["day_date"] or "9999-99-99", d["day_index"]))
        for idx, d in enumerate(days, start=1):
            d["day_index"] = idx
    else:
        days.sort(key=lambda d: d["day_index"])

    # Attach locked transit/flights matching day_date or leg transitions
    for fl in flights:
        details = fl.get("details") or {}
        fl_date = str(details.get("date") or details.get("depart_date") or "").strip()
        attached = False
        if fl_date and fl_date in days_by_date:
            days_by_date[fl_date]["transit"].append(fl)
            attached = True
        elif not attached and days:
            dir_hint = (str(details.get("direction_or_leg") or fl.get("title") or "")).lower()
            if "return" in dir_hint or "home" in dir_hint:
                days[-1]["transit"].append(fl)
            elif "outbound" in dir_hint or "depart" in dir_hint:
                days[0]["transit"].append(fl)
            elif fl.get("leg_id"):
                for d in days:
                    if d.get("leg_id") == fl["leg_id"] or d.get("arrival_leg_id") == fl["leg_id"]:
                        d["transit"].append(fl)
                        break

    return days


def compute_cost_rollup(
    decisions: list[dict[str, Any]],
    schedule_items: list[dict[str, Any]],
) -> dict[str, dict[str, float]]:
    """Aggregate estimated costs by currency and category."""
    totals: dict[str, dict[str, float]] = {}

    def _add(currency: str, bucket: str, amount: float | None) -> None:
        if amount is None or amount <= 0:
            return
        cur = (currency or "USD").strip().upper() or "USD"
        entry = totals.setdefault(cur, {"flights": 0.0, "accommodations": 0.0, "activities": 0.0, "total": 0.0})
        entry[bucket] = round(entry[bucket] + float(amount), 2)
        entry["total"] = round(entry["total"] + float(amount), 2)

    for dec in decisions:
        bucket = "flights" if dec["stage"] == "flights" else ("accommodations" if dec["stage"] == "accommodations" else "activities")
        _add(dec.get("currency") or "USD", bucket, dec.get("estimated_cost"))

    for item in schedule_items:
        # Count scheduled items (exclude unscheduled ideas pool unless booked)
        if item.get("day_date") or item.get("day_index") is not None or item.get("booking_status") == "booked":
            _add(item.get("currency") or "USD", "activities", item.get("estimated_cost"))

    return totals


def build_offline_plan_payload(db: Database, trip_id: str) -> dict[str, Any] | None:
    trip = db.get_trip(trip_id)
    if not trip:
        return None
    legs = db.list_legs(trip_id)
    decisions = db.list_decisions(trip_id)
    schedule_items = db.list_schedule_items(trip_id)
    artifacts = db.list_artifacts(trip_id)
    uploads = db.list_uploads(trip_id)

    days = resolve_trip_days(legs, decisions, schedule_items)
    ideas_pool = [it for it in schedule_items if not it.get("day_date") and it.get("day_index") is None]
    checklists = [
        {"id": a["id"], "title": a["title"], "summary": a["summary"], "groups": (a.get("data") or {}).get("groups", [])}
        for a in artifacts
        if a["template_type"] == "prep_checklist"
    ]

    # Collect uploads explicitly flagged offline OR referenced by a decision/schedule item
    referenced_files: set[str] = set()
    for dec in decisions:
        if dec.get("attachment_filename"):
            referenced_files.add(dec["attachment_filename"])
    for it in schedule_items:
        if it.get("attachment_filename"):
            referenced_files.add(it["attachment_filename"])

    offline_uploads = [
        {
            "id": u["id"],
            "filename": u["filename"],
            "original_name": u["original_name"],
            "mime_type": u["mime_type"],
            "size_bytes": u["size_bytes"],
            "url": f"/api/trips/{trip_id}/uploads/{u['filename']}",
        }
        for u in uploads
        if u.get("offline_include") or u["filename"] in referenced_files
    ]

    return {
        "generated_at": utc_now(),
        "trip": {
            "id": trip["id"],
            "title": trip["title"],
            "description": trip["description"],
            "home_origin": trip["home_origin"],
            "budget_notes": trip["budget_notes"],
            "current_stage": trip["current_stage"],
            "updated_at": trip["updated_at"],
            "members": trip.get("members", []),
        },
        "legs": legs,
        "decisions": {
            "destinations": [d for d in decisions if d["stage"] == "destinations"],
            "flights": [d for d in decisions if d["stage"] == "flights"],
            "accommodations": [d for d in decisions if d["stage"] == "accommodations"],
        },
        "days": days,
        "ideas_pool": ideas_pool,
        "checklists": checklists,
        "cost_rollup": compute_cost_rollup(decisions, schedule_items),
        "offline_uploads": offline_uploads,
    }


def _ics_escape(text: str) -> str:
    return (
        (text or "")
        .replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
    )


def build_ics_calendar(plan: dict[str, Any]) -> str:
    trip = plan["trip"]
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Travel Planner//Trip Itinerary//EN",
        f"X-WR-CALNAME:{_ics_escape(trip['title'])}",
    ]
    stamp = utc_now().replace("-", "").replace(":", "").replace("+00:00", "Z")
    if not stamp.endswith("Z"):
        stamp += "Z"

    # All-day stay blocks per leg
    legs_by_id = {leg["id"]: leg for leg in plan.get("legs") or []}
    for stay in (plan.get("decisions") or {}).get("accommodations") or []:
        leg = legs_by_id.get(stay.get("leg_id") or "")
        if not leg:
            continue
        sd = _parse_iso_date(leg.get("start_date") or "")
        ed = _parse_iso_date(leg.get("end_date") or "")
        if not sd:
            continue
        dt_end = (ed + timedelta(days=1)) if ed and ed >= sd else (sd + timedelta(days=max(1, int(leg.get("nights") or 1))))
        desc_parts = [stay.get("summary", "")]
        if stay.get("confirmation_code"):
            desc_parts.append(f"Confirmation: {stay['confirmation_code']}")
        if stay.get("booking_url"):
            desc_parts.append(stay["booking_url"])
        address = str((stay.get("details") or {}).get("address") or "")
        lines.extend([
            "BEGIN:VEVENT",
            f"UID:stay-{stay['id']}@travel-planner",
            f"DTSTAMP:{stamp}",
            f"DTSTART;VALUE=DATE:{sd.strftime('%Y%m%d')}",
            f"DTEND;VALUE=DATE:{dt_end.strftime('%Y%m%d')}",
            f"SUMMARY:{_ics_escape('Stay: ' + stay['title'])}",
            f"LOCATION:{_ics_escape(address or leg['name'])}",
            f"DESCRIPTION:{_ics_escape(' | '.join(p for p in desc_parts if p))}",
            "END:VEVENT",
        ])

    def _append_transit_event(
        tr: dict[str, Any],
        fallback_date: date | None,
        fallback_loc: str = "",
        fallback_tz: str = "",
    ) -> None:
        details = tr.get("details") or {}
        explicit_date = _parse_iso_date(str(details.get("date") or details.get("depart_date") or ""))
        ev_date = explicit_date or fallback_date
        if not ev_date:
            return

        dep_raw = str(details.get("depart_time") or "").strip()
        arr_raw = str(details.get("arrive_time") or "").strip()
        dep_parsed = _parse_clock_time(dep_raw)
        arr_parsed = _parse_clock_time(arr_raw)
        dep_tz = validate_tz(str(details.get("depart_tz") or ""))
        arr_tz = validate_tz(str(details.get("arrive_tz") or ""))

        mode = str(details.get("mode") or "flight").strip().lower()
        title = str(tr.get("title") or "Transit").strip()
        prefix_map = {
            "flight": "Flight",
            "train": "Train",
            "rail": "Train",
            "ferry": "Ferry",
            "bus": "Bus",
            "car": "Drive",
            "transfer": "Transfer",
        }
        prefix = prefix_map.get(mode, "Transit")
        summary_text = title if title.lower().startswith(f"{prefix.lower()}:") else f"{prefix}: {title}"

        desc_parts: list[str] = []
        if details.get("direction_or_leg"):
            desc_parts.append(str(details["direction_or_leg"]).strip())
        if details.get("carrier"):
            desc_parts.append(f"Carrier: {str(details['carrier']).strip()}")
        if dep_raw and arr_raw:
            desc_parts.append(f"Times: {dep_raw} -> {arr_raw}")
        elif dep_raw:
            desc_parts.append(f"Departs: {dep_raw}")
        if details.get("duration"):
            desc_parts.append(f"Duration: {str(details['duration']).strip()}")
        if details.get("stops"):
            desc_parts.append(str(details["stops"]).strip())
        if tr.get("summary"):
            desc_parts.append(str(tr["summary"]).strip())
        if tr.get("booking_status") == "booked":
            desc_parts.append("Status: Booked")
        if tr.get("confirmation_code"):
            desc_parts.append(f"Confirmation: {tr['confirmation_code']}")
        if tr.get("booking_url"):
            desc_parts.append(str(tr["booking_url"]).strip())

        lines.append("BEGIN:VEVENT")
        lines.append(f"UID:transit-{tr['id']}@travel-planner")
        lines.append(f"DTSTAMP:{stamp}")
        if dep_parsed is not None:
            dh, dm, d_off = dep_parsed
            start_dt = datetime(ev_date.year, ev_date.month, ev_date.day, dh, dm) + timedelta(days=d_off)
            local_tz_fallback = validate_tz(fallback_tz) if mode != "flight" else None
            eff_dep_tz = dep_tz or local_tz_fallback
            eff_arr_tz = arr_tz or (eff_dep_tz if mode != "flight" else None)

            if eff_dep_tz and eff_arr_tz and arr_parsed is not None:
                ah, am, a_off = arr_parsed
                end_dt = datetime(ev_date.year, ev_date.month, ev_date.day, ah, am) + timedelta(days=a_off)
                start_z = start_dt.replace(tzinfo=ZoneInfo(eff_dep_tz))
                end_z = end_dt.replace(tzinfo=ZoneInfo(eff_arr_tz))
                while end_z.astimezone(UTC) <= start_z.astimezone(UTC):
                    end_dt += timedelta(days=1)
                    end_z = end_dt.replace(tzinfo=ZoneInfo(eff_arr_tz))
                lines.append(f"DTSTART;TZID={eff_dep_tz}:{start_dt.strftime('%Y%m%dT%H%M00')}")
                lines.append(f"DTEND;TZID={eff_arr_tz}:{end_dt.strftime('%Y%m%dT%H%M00')}")
            elif eff_dep_tz:
                dur_mins = _parse_duration_minutes(str(details.get("duration") or ""))
                start_z = start_dt.replace(tzinfo=ZoneInfo(eff_dep_tz))
                end_z = start_z + timedelta(minutes=dur_mins or 120)
                lines.append(f"DTSTART;TZID={eff_dep_tz}:{start_dt.strftime('%Y%m%dT%H%M00')}")
                lines.append(f"DTEND:{end_z.astimezone(UTC).strftime('%Y%m%dT%H%M00Z')}")
            else:
                if arr_parsed is not None:
                    ah, am, a_off = arr_parsed
                    end_dt = datetime(ev_date.year, ev_date.month, ev_date.day, ah, am) + timedelta(days=a_off)
                    while end_dt <= start_dt:
                        end_dt += timedelta(days=1)
                else:
                    end_dt = start_dt + timedelta(hours=2)
                lines.append(f"DTSTART:{start_dt.strftime('%Y%m%dT%H%M00')}")
                lines.append(f"DTEND:{end_dt.strftime('%Y%m%dT%H%M00')}")
        else:
            next_d = ev_date + timedelta(days=1)
            lines.append(f"DTSTART;VALUE=DATE:{ev_date.strftime('%Y%m%d')}")
            lines.append(f"DTEND;VALUE=DATE:{next_d.strftime('%Y%m%d')}")

        lines.append(f"SUMMARY:{_ics_escape(summary_text)}")
        loc = (
            str(details.get("route_label") or "").strip()
            or str(details.get("direction_or_leg") or "").strip()
            or fallback_loc
        )
        if loc:
            lines.append(f"LOCATION:{_ics_escape(loc)}")
        desc = " | ".join(p for p in desc_parts if p)
        if desc:
            lines.append(f"DESCRIPTION:{_ics_escape(desc)}")
        lines.append("END:VEVENT")

    # Locked flights/transit & scheduled items per day
    seen_transit_ids: set[str] = set()
    for day in plan.get("days") or []:
        dd = _parse_iso_date(day.get("day_date") or "")
        day_tz = validate_tz(day.get("arrival_leg_timezone") or day.get("leg_timezone")) or ""
        for tr in day.get("transit") or []:
            tr_id = str(tr.get("id") or "")
            if tr_id and tr_id in seen_transit_ids:
                continue
            if tr_id:
                seen_transit_ids.add(tr_id)
            _append_transit_event(tr, dd, str(day.get("leg_name") or ""), day_tz)

        if not dd:
            continue
        for item in day.get("items") or []:
            st = (item.get("start_time") or "").strip()
            et = (item.get("end_time") or "").strip()
            desc_parts = [item.get("notes", "")]
            if item.get("booking_status") == "booked":
                desc_parts.append("Status: Booked")
            if item.get("confirmation_code"):
                desc_parts.append(f"Confirmation: {item['confirmation_code']}")
            if item.get("booking_url"):
                desc_parts.append(item["booking_url"])

            lines.append("BEGIN:VEVENT")
            lines.append(f"UID:item-{item['id']}@travel-planner")
            lines.append(f"DTSTAMP:{stamp}")
            if len(st) == 5 and st[2] == ":" and st[:2].isdigit() and st[3:].isdigit():
                start_str = f"{dd.strftime('%Y%m%d')}T{st[:2]}{st[3:]}00"
                if len(et) == 5 and et[2] == ":" and et[:2].isdigit() and et[3:].isdigit():
                    end_str = f"{dd.strftime('%Y%m%d')}T{et[:2]}{et[3:]}00"
                else:
                    end_h = min(23, int(st[:2]) + 1)
                    end_str = f"{dd.strftime('%Y%m%d')}T{end_h:02d}{st[3:]}00"
                if day_tz:
                    lines.append(f"DTSTART;TZID={day_tz}:{start_str}")
                    lines.append(f"DTEND;TZID={day_tz}:{end_str}")
                else:
                    lines.append(f"DTSTART:{start_str}")
                    lines.append(f"DTEND:{end_str}")
            else:
                next_d = dd + timedelta(days=1)
                lines.append(f"DTSTART;VALUE=DATE:{dd.strftime('%Y%m%d')}")
                lines.append(f"DTEND;VALUE=DATE:{next_d.strftime('%Y%m%d')}")

            prefix = f"[{item['time_slot'].title()}] " if item.get("time_slot") and item["time_slot"] != "anytime" and not st else ""
            lines.append(f"SUMMARY:{_ics_escape(prefix + item['title'])}")
            loc = item.get("address") or item.get("location_name") or day.get("leg_name") or ""
            if loc:
                lines.append(f"LOCATION:{_ics_escape(loc)}")
            desc = " | ".join(p for p in desc_parts if p)
            if desc:
                lines.append(f"DESCRIPTION:{_ics_escape(desc)}")
            lines.append("END:VEVENT")

    # Include any remaining explicitly dated flight/transit decisions not attached to a resolved day
    for fl in (plan.get("decisions") or {}).get("flights") or []:
        fl_id = str(fl.get("id") or "")
        if fl_id and fl_id in seen_transit_ids:
            continue
        if fl_id:
            seen_transit_ids.add(fl_id)
        _append_transit_event(fl, None, "")

    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"
