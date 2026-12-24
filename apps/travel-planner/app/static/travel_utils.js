/* Shared pure travel utilities used by both the main workspace and offline /plan PWA:
 * - Clipboard copy with focus-safe fallback
 * - Google Maps / Apple Maps search, direct directions & multi-stop route URLs
 * - Haversine leg distance formatting & per-day map palette
 * - Zero-AI starter packing & prep checklist presets
 * - Plain-text / Markdown itinerary digest generator
 */

import { formatDateRange, formatMoney, formatPlainDate } from "/static/dates.js?v=10";

// ── Editorial Badge Label Formatters (Consistent Title Case) ────────────

const BOOKING_STATUS_LABELS = Object.freeze({
  booked: "Booked",
  to_book: "To Book",
  decided: "Decided",
  idea: "Idea",
});

const CATEGORY_LABELS = Object.freeze({
  sight: "Sight",
  food: "Food",
  coffee: "Coffee",
  experience: "Experience",
  day_trip: "Day Trip",
  nightlife: "Nightlife",
  shopping: "Shopping",
  transit: "Transit",
});

const TIME_SLOT_LABELS = Object.freeze({
  morning: "Morning",
  afternoon: "Afternoon",
  evening: "Evening",
  dinner: "Dinner",
  anytime: "Anytime",
});

export function formatBadgeTitleCase(raw = "") {
  const s = String(raw || "").trim().replaceAll("_", " ");
  if (!s) return "";
  return s.replace(/\b[a-z]/g, (ch) => ch.toUpperCase());
}

export function formatBookingStatusLabel(status = "") {
  const key = String(status || "").trim().toLowerCase();
  if (!key) return "";
  return BOOKING_STATUS_LABELS[key] || formatBadgeTitleCase(key);
}

export function formatCategoryLabel(category = "") {
  const key = String(category || "").trim().toLowerCase();
  if (!key) return "";
  return CATEGORY_LABELS[key] || formatBadgeTitleCase(key);
}

export function formatTimeSlotLabel(slot = "") {
  const key = String(slot || "").trim().toLowerCase();
  if (!key) return "";
  return TIME_SLOT_LABELS[key] || formatBadgeTitleCase(key);
}

// ── Clipboard Copy (with legacy fallback & focus restoration) ────────────

function legacyCopyText(text) {
  const previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  const field = document.createElement("textarea");
  field.value = text;
  field.setAttribute("readonly", "");
  field.setAttribute("aria-hidden", "true");
  field.style.cssText = "position:fixed;inset-block-start:0;inset-inline-start:0;opacity:0;pointer-events:none;";
  document.body.append(field);
  field.select();
  try {
    return document.execCommand("copy");
  } catch {
    return false;
  } finally {
    field.remove();
    try {
      previousFocus?.focus({ preventScroll: true });
    } catch {
      // ignore focus restore failure
    }
  }
}

export async function copyText(text) {
  const val = String(text ?? "");
  if (!val) return false;
  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(val);
      return true;
    } catch {
      return legacyCopyText(val);
    }
  }
  return legacyCopyText(val);
}

const copyFeedbackTimers = new WeakMap();
const tempLabelTimers = new WeakMap();

export function flashCopyButtonState(btn, ok) {
  if (!btn) return;
  const prevTimer = copyFeedbackTimers.get(btn);
  if (prevTimer) window.clearTimeout(prevTimer);
  btn.removeAttribute("data-copied");
  btn.removeAttribute("data-failed");
  void btn.offsetWidth;
  btn.setAttribute(ok ? "data-copied" : "data-failed", "true");
  const timer = window.setTimeout(() => {
    btn.removeAttribute("data-copied");
    btn.removeAttribute("data-failed");
  }, 1600);
  copyFeedbackTimers.set(btn, timer);
}

export function flashTemporaryLabel(el, tempText, durationMs = 1600) {
  if (!el) return;
  const prevTimer = tempLabelTimers.get(el);
  if (prevTimer) window.clearTimeout(prevTimer);
  if (el.dataset.origLabel === undefined) {
    el.dataset.origLabel = el.textContent || "";
  }
  el.textContent = tempText;
  const timer = window.setTimeout(() => {
    tempLabelTimers.delete(el);
    if (el.isConnected && el.dataset.origLabel !== undefined) {
      el.textContent = el.dataset.origLabel;
    }
  }, durationMs);
  tempLabelTimers.set(el, timer);
}

// ── Maps, Directions & Multi-Stop Routes ────────────────────────────────

function hasCoords(lat, lng) {
  return typeof lat === "number" && typeof lng === "number" && !Number.isNaN(lat) && !Number.isNaN(lng);
}

export function googleMapsSearchUrl({ name = "", address = "", lat = null, lng = null } = {}) {
  const cleanName = String(name || "").trim();
  const cleanAddr = String(address || "").trim();
  if (cleanAddr) {
    const query = cleanName && !cleanAddr.toLowerCase().includes(cleanName.toLowerCase())
      ? `${cleanName}, ${cleanAddr}`
      : cleanAddr;
    return `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(query)}`;
  }
  if (hasCoords(lat, lng)) {
    return `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(`${lat},${lng}`)}`;
  }
  if (cleanName) {
    return `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(cleanName)}`;
  }
  return "";
}

export function googleMapsDirectionsUrl({ name = "", address = "", lat = null, lng = null } = {}) {
  if (hasCoords(lat, lng)) {
    return `https://www.google.com/maps/dir/?api=1&destination=${encodeURIComponent(`${lat},${lng}`)}`;
  }
  const dest = [name, address].filter(Boolean).join(", ");
  if (!dest) return "";
  return `https://www.google.com/maps/dir/?api=1&destination=${encodeURIComponent(dest)}`;
}

export function appleMapsDirectionsUrl({ name = "", address = "", lat = null, lng = null } = {}) {
  if (hasCoords(lat, lng)) {
    const base = `https://maps.apple.com/?daddr=${encodeURIComponent(`${lat},${lng}`)}`;
    return name ? `${base}&q=${encodeURIComponent(name)}` : base;
  }
  const dest = [name, address].filter(Boolean).join(", ");
  if (!dest) return "";
  return `https://maps.apple.com/?daddr=${encodeURIComponent(dest)}`;
}

function stopToRouteEndpoint(stop) {
  if (!stop) return "";
  if (hasCoords(stop.lat, stop.lng)) return `${stop.lat},${stop.lng}`;
  return [stop.name || stop.location_name || stop.title, stop.address].filter(Boolean).join(", ").trim();
}

export function googleMapsMultiStopRouteUrl(stops = []) {
  const endpoints = [];
  for (const stop of stops || []) {
    const ep = stopToRouteEndpoint(stop);
    if (!ep) continue;
    if (endpoints[endpoints.length - 1] !== ep) endpoints.push(ep);
  }
  if (endpoints.length < 2) return "";
  const origin = endpoints[0];
  const destination = endpoints[endpoints.length - 1];
  // Google Maps Directions URL supports up to 9 intermediate waypoints cleanly
  const waypoints = endpoints.slice(1, -1).slice(0, 9);
  const params = new URLSearchParams({
    api: "1",
    origin,
    destination,
  });
  if (waypoints.length) {
    params.set("waypoints", waypoints.join("|"));
  }
  return `https://www.google.com/maps/dir/?${params.toString()}`;
}

// ── Haversine Distance & Per-Day Map Palette ────────────────────────────

export function haversineKm(lat1, lng1, lat2, lng2) {
  if (!hasCoords(lat1, lng1) || !hasCoords(lat2, lng2)) return null;
  const R = 6371;
  const toRad = (deg) => (deg * Math.PI) / 180;
  const dLat = toRad(lat2 - lat1);
  const dLng = toRad(lng2 - lng1);
  const a =
    Math.sin(dLat / 2) ** 2
    + Math.cos(toRad(lat1)) * Math.cos(toRad(lat2)) * Math.sin(dLng / 2) ** 2;
  const c = 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
  return R * c;
}

export function formatDistanceKm(km) {
  if (typeof km !== "number" || Number.isNaN(km) || km < 0) return "";
  if (km < 0.1) return "<100 m";
  if (km < 1) return `${Math.round(km * 1000)} m`;
  if (km < 10) return `${km.toFixed(1)} km`;
  return `${Math.round(km)} km`;
}

export const DAY_MAP_PALETTE = Object.freeze([
  "#a84624", // Travel Terracotta
  "#1e4e79", // Steel Navy
  "#1b6e3c", // Forest Green
  "#7d2e5c", // Editorial Plum
  "#9e5210", // Warm Ochre
  "#11645c", // Pine Teal
  "#4a3b96", // Deep Indigo
  "#a62626", // Crimson
]);

export function dayColor(dayIndex) {
  const idx = Math.max(1, Number(dayIndex) || 1) - 1;
  return DAY_MAP_PALETTE[idx % DAY_MAP_PALETTE.length];
}

// ── Zero-AI Starter Packing & Prep Checklist Presets ────────────────────

export const STARTER_CHECKLISTS = Object.freeze([
  {
    key: "international_flight",
    icon: "✈️",
    label: "International Flight",
    title: "International Flight Prep & Packing",
    summary: "Passport, entry docs, eSIM, transit cards, and long-haul carry-on essentials.",
    groups: [
      {
        id: "grp-docs",
        name: "Documents & Entry",
        items: [
          { id: "if-1", text: "Check passport validity (6+ months remaining) & blank pages", due_timing: "30+ days before", notes: "Keep a photo copy saved offline." },
          { id: "if-2", text: "Confirm visa, ETA, or digital arrival declaration requirements", due_timing: "14–30 days before", notes: "" },
          { id: "if-3", text: "Save offline copies of flights, stays & travel insurance in /plan", due_timing: "2–3 days before", notes: "Tap 'Save Offline Copy' on your phone." },
          { id: "if-4", text: "Notify bank / confirm no-foreign-transaction-fee cards & ATM PIN", due_timing: "1 week before", notes: "" },
        ],
      },
      {
        id: "grp-tech",
        name: "Tech & Connectivity",
        items: [
          { id: "if-5", text: "Install international eSIM or verify carrier roaming pass", due_timing: "2–3 days before", notes: "Activate on arrival." },
          { id: "if-6", text: "Universal travel power adapter + multi-port USB-C charger", due_timing: "Packing", notes: "" },
          { id: "if-7", text: "Power bank (carry-on only) & charging cables", due_timing: "Packing", notes: "Keep lithium batteries out of checked bags." },
          { id: "if-8", text: "Download offline Google Maps regions & translation language pack", due_timing: "1 day before", notes: "" },
        ],
      },
      {
        id: "grp-carryon",
        name: "Long-Haul Carry-On & Health",
        items: [
          { id: "if-9", text: "Prescription medications (in original labeled bottles) + basic pain/cold kit", due_timing: "Packing", notes: "Always pack in carry-on." },
          { id: "if-10", text: "Noise-cancelling headphones, eye mask, earplugs & refillable water bottle", due_timing: "Packing", notes: "" },
          { id: "if-11", text: "Check-in online & verify seat assignments / baggage allowance", due_timing: "24 hours before", notes: "" },
          { id: "if-12", text: "Spare change of clothes & travel toiletries in carry-on", due_timing: "Packing", notes: "" },
        ],
      },
    ],
  },
  {
    key: "city_weekend",
    icon: "🏙️",
    label: "City Weekend",
    title: "City Weekend Packing & Prep",
    summary: "Light-packing urban essentials, dining confirmations, and walking gear.",
    groups: [
      {
        id: "grp-before",
        name: "Before You Go",
        items: [
          { id: "cw-1", text: "Confirm restaurant reservations, timed museum tickets & check-in window", due_timing: "2–3 days before", notes: "" },
          { id: "cw-2", text: "Add local transit card to phone wallet or check airport express route", due_timing: "1 day before", notes: "" },
          { id: "cw-3", text: "Check 5-day weather forecast & adjust layers / umbrella", due_timing: "1 day before", notes: "" },
          { id: "cw-4", text: "Save offline /plan itinerary on phone", due_timing: "Day before", notes: "" },
        ],
      },
      {
        id: "grp-wardrobe",
        name: "Clothing & Walking Gear",
        items: [
          { id: "cw-5", text: "Broken-in comfortable walking shoes", due_timing: "Packing", notes: "" },
          { id: "cw-6", text: "1 smart-casual dinner outfit + lightweight layering jacket", due_timing: "Packing", notes: "" },
          { id: "cw-7", text: "Compact daypack or crossbody bag + foldable umbrella", due_timing: "Packing", notes: "" },
          { id: "cw-8", text: "Toiletries, sunglasses & lip balm", due_timing: "Packing", notes: "" },
        ],
      },
      {
        id: "grp-essentials",
        name: "Tech & Essentials",
        items: [
          { id: "cw-9", text: "Photo ID, payment cards & small local cash", due_timing: "Packing", notes: "" },
          { id: "cw-10", text: "Phone charger, compact battery pack & earbuds", due_timing: "Packing", notes: "" },
        ],
      },
    ],
  },
  {
    key: "beach_warm",
    icon: "🏖️",
    label: "Beach / Warm",
    title: "Beach & Warm-Weather Checklist",
    summary: "Sun protection, swimwear, breezy outfits, and resort/water-activity essentials.",
    groups: [
      {
        id: "grp-sun",
        name: "Sun & Swim",
        items: [
          { id: "bw-1", text: "Reef-safe SPF 30–50 sunscreen, SPF lip balm & after-sun aloe", due_timing: "Packing", notes: "" },
          { id: "bw-2", text: "2–3 swimsuits + quick-dry cover-up or sarong", due_timing: "Packing", notes: "" },
          { id: "bw-3", text: "Polarized sunglasses & wide-brim sun hat / cap", due_timing: "Packing", notes: "" },
          { id: "bw-4", text: "Waterproof phone pouch, dry bag & quick-dry beach towel", due_timing: "Packing", notes: "" },
        ],
      },
      {
        id: "grp-warm-clothes",
        name: "Warm-Weather Wardrobe",
        items: [
          { id: "bw-5", text: "Breathable linen/cotton tops, shorts & relaxed evening outfits", due_timing: "Packing", notes: "" },
          { id: "bw-6", text: "Sandals / flip-flops + water shoes (if rocky coves) + light walking shoes", due_timing: "Packing", notes: "" },
          { id: "bw-7", text: "Light sweater or wrap for breezy evenings & AC", due_timing: "Packing", notes: "" },
        ],
      },
      {
        id: "grp-warm-prep",
        name: "Prep & Comfort",
        items: [
          { id: "bw-8", text: "Insect repellent & electrolyte packets", due_timing: "Packing", notes: "" },
          { id: "bw-9", text: "Insulated water bottle & beach book / e-reader", due_timing: "Packing", notes: "" },
          { id: "bw-10", text: "Confirm boat tours, snorkel gear rentals & airport transfer", due_timing: "3–5 days before", notes: "" },
        ],
      },
    ],
  },
  {
    key: "winter_active",
    icon: "🏔️",
    label: "Winter / Active",
    title: "Winter & Active Travel Checklist",
    summary: "Thermal layering, weatherproof outerwear, gear checks, and cold-weather prep.",
    groups: [
      {
        id: "grp-layers",
        name: "Cold-Weather Layering",
        items: [
          { id: "wa-1", text: "Moisture-wicking thermal base layers (top & bottoms)", due_timing: "Packing", notes: "Merino wool or synthetic — avoid cotton." },
          { id: "wa-2", text: "Insulating mid-layer (fleece or packable down jacket)", due_timing: "Packing", notes: "" },
          { id: "wa-3", text: "Waterproof / windproof outer shell jacket & snow/trail pants", due_timing: "Packing", notes: "" },
          { id: "wa-4", text: "Wool hiking/ski socks (3–4 pairs) & insulated waterproof boots", due_timing: "Packing", notes: "" },
          { id: "wa-5", text: "Warm beanie, neck gaiter/scarf & insulated waterproof gloves", due_timing: "Packing", notes: "" },
        ],
      },
      {
        id: "grp-gear",
        name: "Active Gear & Protection",
        items: [
          { id: "wa-6", text: "UV sunglasses / goggles & high-SPF sunscreen + lip balm", due_timing: "Packing", notes: "Snow glare intensifies UV exposure." },
          { id: "wa-7", text: "Daypack, hand warmers, headlamp & blister care kit", due_timing: "Packing", notes: "" },
          { id: "wa-8", text: "Power bank kept in inner pocket (cold drains phone batteries fast)", due_timing: "Packing", notes: "" },
        ],
      },
      {
        id: "grp-active-prep",
        name: "Logistics & Safety",
        items: [
          { id: "wa-9", text: "Verify lift passes, equipment rentals, or trail permits", due_timing: "1 week before", notes: "" },
          { id: "wa-10", text: "Check road / chain requirements & mountain weather advisories", due_timing: "1–2 days before", notes: "" },
        ],
      },
    ],
  },
]);

export function buildStarterChecklistPayload(presetKey) {
  const preset = STARTER_CHECKLISTS.find((p) => p.key === presetKey);
  if (!preset) return null;
  return {
    template_type: "prep_checklist",
    stage: "schedule",
    title: preset.title,
    summary: preset.summary,
    data: {
      groups: preset.groups.map((g) => ({
        id: g.id,
        name: g.name,
        items: g.items.map((it) => ({
          id: it.id,
          text: it.text,
          due_timing: it.due_timing || "",
          checked: false,
          notes: it.notes || "",
          link: "",
        })),
      })),
    },
  };
}

// ── Plain-Text / Markdown Itinerary Digest (T7) ─────────────────────────

export function buildItineraryDigest(source) {
  if (!source?.trip) return "";
  const trip = source.trip;
  const legs = source.legs || [];
  const days = source.days || [];
  const ideasPool = source.ideas_pool || source.ideasPool || [];
  const costRollup = source.cost_rollup || source.costRollup || {};

  // Accept either /plan decisions object ({ flights, accommodations }) or workspace array
  let flights = [];
  let stays = [];
  if (Array.isArray(source.decisions)) {
    flights = source.decisions.filter((d) => d.stage === "flights");
    stays = source.decisions.filter((d) => d.stage === "accommodations");
  } else if (source.decisions && typeof source.decisions === "object") {
    flights = source.decisions.flights || [];
    stays = source.decisions.accommodations || [];
  }

  const checklists = Array.isArray(source.checklists)
    ? source.checklists
    : (source.artifacts || [])
        .filter((a) => a.template_type === "prep_checklist")
        .map((a) => ({ title: a.title, groups: a.data?.groups || [] }));

  const lines = [];
  lines.push(`# ${trip.title || "Trip Itinerary"}`);

  const firstStart = legs.find((l) => l.start_date)?.start_date || days.find((d) => d.day_date)?.day_date || "";
  const lastEnd = [...legs].reverse().find((l) => l.end_date)?.end_date || [...days].reverse().find((d) => d.day_date)?.day_date || "";
  const dateRange = formatDateRange(firstStart, lastEnd);
  const routeLine = legs.map((l) => l.name).filter(Boolean).join(" → ");
  const headerMeta = [
    dateRange,
    routeLine,
    trip.home_origin ? `From ${trip.home_origin}` : "",
    days.length ? `${days.length} days` : "",
  ].filter(Boolean);
  if (headerMeta.length) lines.push(headerMeta.join(" · "));

  const costParts = Object.entries(costRollup)
    .filter(([, totals]) => Number(totals?.total || 0) > 0)
    .map(([cur, totals]) => formatMoney(totals.total, cur));
  if (costParts.length) lines.push(`Est. Total: ${costParts.join(" + ")}`);
  if (trip.description) lines.push(trip.description);

  // Flights & Transit
  if (flights.length) {
    lines.push("", "## Flights & Transit");
    for (const fl of flights) {
      const det = fl.details || {};
      const timeStr = det.depart_time && det.arrive_time
        ? `${det.depart_time} → ${det.arrive_time}`
        : (det.depart_time || "");
      const meta = [
        det.date || det.depart_date,
        det.direction_or_leg,
        det.carrier,
        timeStr,
        det.duration,
        fl.booking_status === "booked" ? "Booked" : (fl.booking_status === "to_book" ? "To Book" : ""),
        fl.confirmation_code ? `Ref: ${fl.confirmation_code}` : "",
      ].filter(Boolean).join(" · ");
      lines.push(`- **${fl.title}**${meta ? ` — ${meta}` : ""}`);
      if (fl.summary) lines.push(`  ${fl.summary}`);
    }
  }

  // Accommodations
  const legById = Object.fromEntries(legs.map((l) => [l.id, l]));
  if (stays.length) {
    lines.push("", "## Accommodations");
    for (const st of stays) {
      const det = st.details || {};
      const leg = legById[st.leg_id];
      const legRange = leg ? formatDateRange(leg.start_date, leg.end_date) : "";
      const meta = [
        leg ? `${leg.name}${legRange ? ` (${legRange})` : ""}` : "",
        st.booking_status === "booked" ? "Booked" : (st.booking_status === "to_book" ? "To Book" : ""),
        st.confirmation_code ? `Conf: ${st.confirmation_code}` : "",
      ].filter(Boolean).join(" · ");
      lines.push(`- **${st.title}**${meta ? ` — ${meta}` : ""}`);
      if (det.address) lines.push(`  Address: ${det.address}`);
      if (st.summary) lines.push(`  ${st.summary}`);
    }
  }

  // Day-by-Day Schedule
  if (days.length) {
    lines.push("", "## Day-by-Day Schedule");
    for (const day of days) {
      const title = day.day_date
        ? `Day ${day.day_index} · ${formatPlainDate(day.day_date)}`
        : `Day ${day.day_index}`;
      const loc = day.arrival_leg_name
        ? `${day.leg_name} → ${day.arrival_leg_name}`
        : (day.leg_name || "");
      lines.push("", `### ${title}${loc ? ` (${loc})` : ""}`);

      for (const tr of day.transit || []) {
        const det = tr.details || {};
        const tInfo = det.depart_time ? ` (${det.depart_time}${det.arrive_time ? `→${det.arrive_time}` : ""})` : "";
        const ref = tr.confirmation_code ? ` · Ref: ${tr.confirmation_code}` : "";
        lines.push(`- ✈️ ${tr.title}${tInfo}${ref}`);
      }
      if (day.stays?.length) {
        const stayStr = day.stays
          .map((s) => `${s.title}${s.confirmation_code ? ` (${s.confirmation_code})` : ""}`)
          .join(", ");
        lines.push(`- 🏨 Stay: ${stayStr}`);
      }
      if (!day.items?.length) {
        lines.push("- Open / exploratory day");
      } else {
        for (const it of day.items) {
          const timeLabel = it.start_time
            ? (it.end_time ? `${it.start_time}–${it.end_time}` : it.start_time)
            : (it.time_slot && it.time_slot !== "anytime" ? it.time_slot : "");
          const status = it.booking_status === "booked"
            ? "[Booked]"
            : (it.booking_status === "to_book" ? "[To Book]" : "");
          const conf = it.confirmation_code ? `Conf: ${it.confirmation_code}` : "";
          const place = [it.location_name, it.address].filter(Boolean).join(" · ");
          const head = [timeLabel ? `**${timeLabel}**` : "", it.title, status, conf].filter(Boolean).join(" ");
          lines.push(`- ${head}${place ? ` — ${place}` : ""}`);
          if (it.notes) lines.push(`  ${it.notes}`);
        }
      }
    }
  }

  // Unscheduled Ideas
  if (ideasPool.length) {
    lines.push("", "## Saved Ideas Pool");
    for (const it of ideasPool) {
      const place = [it.location_name, it.address].filter(Boolean).join(" · ");
      lines.push(`- ${it.title}${place ? ` — ${place}` : ""}${it.notes ? ` (${it.notes})` : ""}`);
    }
  }

  // Prep Checklists progress
  if (checklists.length) {
    const remainingLines = [];
    let totalAll = 0;
    let doneAll = 0;
    for (const cl of checklists) {
      for (const grp of cl.groups || []) {
        for (const it of grp.items || []) {
          totalAll += 1;
          if (it.checked) doneAll += 1;
          else remainingLines.push(`- [ ] ${it.text}${it.due_timing ? ` (${it.due_timing})` : ""}`);
        }
      }
    }
    if (totalAll > 0) {
      lines.push("", `## Prep Checklists (${doneAll}/${totalAll} done)`);
      if (remainingLines.length) {
        lines.push(...remainingLines.slice(0, 15));
        if (remainingLines.length > 15) {
          lines.push(`- …and ${remainingLines.length - 15} more unchecked item(s)`);
        }
      } else {
        lines.push("- All prep items checked ✓");
      }
    }
  }

  return `${lines.join("\n").trim()}\n`;
}
