import {
  formatDateRange,
  formatMoney,
  formatPlainDate,
  formatShortDuration,
  getTripTimingStatus,
  parseNextDayOffset,
  parseTimeMinutes,
} from "/static/dates.js?v=8";
import { destroyMap, googleMapsUrl, renderLeafletMap } from "/static/map_view.js?v=8";
import {
  appleMapsDirectionsUrl,
  dayColor,
  formatBookingStatusLabel,
  formatCategoryLabel,
  formatDistanceKm,
  formatTimeSlotLabel,
  googleMapsDirectionsUrl,
  googleMapsMultiStopRouteUrl,
  haversineKm,
} from "/static/travel_utils.js?v=8";
import {
  authorColor,
  countUnscheduledShortlistOptions,
  makeCopyAddressButton,
  makeCopyTagButton,
  renderArtifactDetail,
  renderQuickAskBox,
  renderVoteControls,
  renderVoteSummary,
} from "/static/boards.js?v=8";

const NO_AUTOFILL_ATTRS = Object.freeze({
  autocomplete: "off",
  "data-1p-ignore": "true",
  "data-lpignore": "true",
  "data-bwignore": "true",
  "data-form-type": "other",
});

const SKIP_AUTOFILL_INPUT_TYPES = new Set([
  "hidden",
  "submit",
  "button",
  "reset",
  "checkbox",
  "radio",
  "file",
  "range",
  "color",
]);

function disableAutofill(node, attrs = {}) {
  if (!node || attrs?.["data-auth-form"] === "true") return node;
  const tag = node.tagName?.toLowerCase();
  if (tag === "form") {
    node.setAttribute("autocomplete", "off");
  } else if (tag === "textarea") {
    for (const [k, v] of Object.entries(NO_AUTOFILL_ATTRS)) node.setAttribute(k, v);
  } else if (tag === "input") {
    const inputType = String(attrs?.type || "text").toLowerCase();
    if (!SKIP_AUTOFILL_INPUT_TYPES.has(inputType)) {
      for (const [k, v] of Object.entries(NO_AUTOFILL_ATTRS)) node.setAttribute(k, v);
    }
  }
  return node;
}

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  disableAutofill(node, attrs);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "className") node.className = v;
    else if (k === "textContent") node.textContent = v;
    else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2).toLowerCase(), v);
    else node.setAttribute(k, String(v));
  }
  for (const ch of children.flat()) {
    if (ch === null || ch === undefined || ch === false) continue;
    node.append(typeof ch === "string" ? document.createTextNode(ch) : ch);
  }
  return node;
}

function buildScheduleMapData(days, ideasPool, { selectedDay = "all", showStays = true, showIdeas = true } = {}) {
  const points = [];
  const polylines = [];
  const daySummaries = [];
  const seenStayKeys = new Set();

  for (const day of days || []) {
    const color = dayColor(day.day_index);
    const inScope = selectedDay === "all" || Number(selectedDay) === Number(day.day_index);

    const coordStops = [];
    const routeStops = [];
    const legs = [];
    let totalKm = 0;

    let prevCoordStop = null;
    for (const it of day.items || []) {
      const hasCoord = typeof it.lat === "number" && typeof it.lng === "number" && !Number.isNaN(it.lat) && !Number.isNaN(it.lng);
      if (hasCoord || it.address || it.location_name) {
        routeStops.push({
          name: it.location_name || it.title,
          address: it.address,
          lat: hasCoord ? it.lat : null,
          lng: hasCoord ? it.lng : null,
          title: it.title,
        });
      }
      if (hasCoord) {
        const order = coordStops.length + 1;
        let legKm = null;
        if (prevCoordStop) {
          legKm = haversineKm(prevCoordStop.lat, prevCoordStop.lng, it.lat, it.lng);
          if (legKm !== null) {
            totalKm += legKm;
            legs.push({ from: prevCoordStop.title, to: it.title, km: legKm });
          }
        }
        coordStops.push({
          order,
          title: it.title,
          lat: it.lat,
          lng: it.lng,
          address: it.address,
          time: it.start_time || it.time_slot,
          legKm,
        });
        if (inScope) {
          points.push({
            lat: it.lat,
            lng: it.lng,
            order,
            color,
            label: it.title,
            subtitle: `Day ${day.day_index}${day.day_date ? ` (${day.day_date})` : ""} · ${it.start_time || it.time_slot}`,
            legDistanceLabel: legKm !== null ? `${formatDistanceKm(legKm)} from stop #${order - 1}` : "",
            address: it.address,
            kind: it.category === "food" || it.category === "coffee" ? "food" : "sight",
          });
        }
        prevCoordStop = it;
      }
    }

    if (inScope && showStays) {
      for (const stay of day.stays || []) {
        const det = stay.details || {};
        if (typeof det.lat === "number" && typeof det.lng === "number" && !Number.isNaN(det.lat) && !Number.isNaN(det.lng)) {
          const stayKey = stay.id || `${stay.title}:${det.lat}:${det.lng}`;
          if (seenStayKeys.has(stayKey)) continue;
          seenStayKeys.add(stayKey);
          points.push({
            lat: det.lat,
            lng: det.lng,
            label: `🏨 ${stay.title}`,
            subtitle: day.leg_name || "Stay",
            address: det.address,
            kind: "stay",
            primary: true,
          });
        }
      }
    }

    if (inScope && coordStops.length >= 2) {
      polylines.push({
        coords: coordStops.map((s) => [s.lat, s.lng]),
        color,
      });
    }

    // Build Google Maps multi-stop route URL (if 1 stop + 1 stay, route stay -> stop)
    let routeCandidates = routeStops;
    if (routeCandidates.length === 1 && (day.stays || []).length) {
      const st = day.stays[0];
      const det = st.details || {};
      if ((typeof det.lat === "number" && typeof det.lng === "number") || det.address) {
        routeCandidates = [
          { name: st.title, address: det.address, lat: det.lat, lng: det.lng, title: st.title },
          routeCandidates[0],
        ];
      }
    }
    const routeUrl = googleMapsMultiStopRouteUrl(routeCandidates);

    daySummaries.push({
      day,
      color,
      coordStops,
      routeStops: routeCandidates,
      legs,
      totalKm,
      routeUrl,
    });
  }

  if (showIdeas) {
    for (const it of ideasPool || []) {
      if (typeof it.lat === "number" && typeof it.lng === "number" && !Number.isNaN(it.lat) && !Number.isNaN(it.lng)) {
        points.push({
          lat: it.lat,
          lng: it.lng,
          label: `💡 ${it.title}`,
          subtitle: "Ideas Pool",
          address: it.address,
          kind: "experience",
        });
      }
    }
  }

  return { points, polylines, daySummaries };
}

const SLOT_ANCHOR_MINUTES = {
  morning: 540,
  afternoon: 840,
  evening: 1080,
  dinner: 1140,
  anytime: 1440,
};

function analyzeDaySchedule(day) {
  const items = day?.items || [];
  const warningsByItemId = new Map();
  let conflictCount = 0;
  let gapCount = 0;

  const addWarning = (itemId, tone, text) => {
    if (!warningsByItemId.has(itemId)) warningsByItemId.set(itemId, []);
    const list = warningsByItemId.get(itemId);
    if (!list.some((w) => w.text === text)) {
      list.push({ tone, text });
      if (tone === "danger") conflictCount += 1;
      else gapCount += 1;
    }
  };

  const parsed = items.map((item, origIdx) => {
    const startMins = parseTimeMinutes(item.start_time);
    const endMinsRaw = parseTimeMinutes(item.end_time);
    const endMins = startMins !== null && endMinsRaw !== null
      ? (endMinsRaw >= startMins ? endMinsRaw : endMinsRaw + 1440)
      : null;
    const anchor = startMins !== null ? startMins : (SLOT_ANCHOR_MINUTES[item.time_slot] ?? 1440);
    return { item, origIdx, startMins, endMins, anchor };
  });

  // 1. Order drift check (timed items appearing out of ascending start_time order)
  const timedInManualOrder = parsed.filter((p) => p.startMins !== null);
  let isOutOfTimeOrder = false;
  for (let i = 1; i < timedInManualOrder.length; i += 1) {
    if (timedInManualOrder[i].startMins < timedInManualOrder[i - 1].startMins) {
      isOutOfTimeOrder = true;
      break;
    }
  }
  const sortedIds = [...parsed]
    .sort((a, b) => {
      if (a.anchor !== b.anchor) return a.anchor - b.anchor;
      const aTimed = a.startMins !== null ? 0 : 1;
      const bTimed = b.startMins !== null ? 0 : 1;
      if (aTimed !== bTimed) return aTimed - bTimed;
      return a.origIdx - b.origIdx;
    })
    .map((p) => p.item.id);

  // 2. Same-day overlaps (including earlier spanning events) & tight gaps (evaluated chronologically)
  const chronoTimed = [...timedInManualOrder].sort((a, b) => a.startMins - b.startMins || a.origIdx - b.origIdx);
  let maxEndEntry = chronoTimed.length && chronoTimed[0].endMins !== null ? chronoTimed[0] : null;
  for (let i = 1; i < chronoTimed.length; i += 1) {
    const prev = chronoTimed[i - 1];
    const cur = chronoTimed[i];
    const distKm = haversineKm(prev.item.lat, prev.item.lng, cur.item.lat, cur.item.lng);
    const distSuffix = distKm !== null && distKm >= 0.4 ? ` · ${formatDistanceKm(distKm)} apart` : "";

    let hasOverlap = false;
    if (cur.startMins === prev.startMins) {
      addWarning(cur.item.id, "danger", `⚠ Overlaps "${prev.item.title}" (same start time)`);
      hasOverlap = true;
    } else if (prev.endMins !== null && cur.startMins < prev.endMins) {
      const overlap = prev.endMins - cur.startMins;
      addWarning(cur.item.id, "danger", `⚠ Overlaps "${prev.item.title}" by ${formatShortDuration(overlap)}`);
      hasOverlap = true;
    }
    if (maxEndEntry && maxEndEntry !== prev && cur.startMins < maxEndEntry.endMins) {
      const spanOverlap = maxEndEntry.endMins - cur.startMins;
      addWarning(cur.item.id, "danger", `⚠ Overlaps "${maxEndEntry.item.title}" by ${formatShortDuration(spanOverlap)}`);
      hasOverlap = true;
    }

    if (!hasOverlap) {
      if (prev.endMins !== null) {
        const gap = cur.startMins - prev.endMins;
        if (gap >= 0 && gap <= 25) {
          addWarning(cur.item.id, "warm", `⏱ ${formatShortDuration(gap)} gap after "${prev.item.title}"${distSuffix}`);
        } else if (gap > 25 && gap <= 60 && distKm !== null && distKm >= 4) {
          addWarning(cur.item.id, "warm", `⏱ ${formatShortDuration(gap)} gap${distSuffix}`);
        }
      } else {
        const delta = cur.startMins - prev.startMins;
        if (delta > 0 && delta <= 25) {
          addWarning(cur.item.id, "warm", `⏱ ${formatShortDuration(delta)} after "${prev.item.title}"${distSuffix}`);
        } else if (delta > 25 && delta <= 45 && distKm !== null && distKm >= 4) {
          addWarning(cur.item.id, "warm", `⏱ ${formatShortDuration(delta)} after "${prev.item.title}"${distSuffix}`);
        }
      }
    }

    if (cur.endMins !== null && (!maxEndEntry || cur.endMins > maxEndEntry.endMins)) {
      maxEndEntry = cur;
    }
  }

  // 3. Flight / transit time conflicts
  for (const tr of day?.transit || []) {
    const det = tr.details || {};
    const depMins = parseTimeMinutes(det.depart_time);
    if (depMins === null) continue;
    const arrMinsRaw = parseTimeMinutes(det.arrive_time);
    const arrOffset = parseNextDayOffset(det.arrive_time);
    const flDate = String(det.date || det.depart_date || "").trim();
    const isArrivalDay = Boolean(flDate && day?.day_date && flDate < day.day_date && arrOffset > 0);
    let trStart = depMins;
    let trEnd = depMins + 120;
    if (isArrivalDay) {
      // Overnight transit departed an earlier day and arrives on this day (00:00 -> arrive_time)
      trStart = 0;
      trEnd = arrMinsRaw !== null ? arrMinsRaw : 0;
    } else if (arrOffset > 0) {
      trEnd = 1440;
    } else if (arrMinsRaw !== null) {
      trEnd = arrMinsRaw > depMins ? arrMinsRaw : 1440;
    }
    if (trEnd <= trStart) continue;
    const mode = String(det.mode || "flight").toLowerCase();
    const trTimeLabel = det.arrive_time ? `${det.depart_time}→${det.arrive_time}` : det.depart_time;

    for (const entry of chronoTimed) {
      const itStart = entry.startMins;
      const itEnd = entry.endMins !== null ? entry.endMins : itStart + 60;
      if (itStart < trEnd && itEnd > trStart) {
        addWarning(entry.item.id, "danger", `⚠ Conflicts with ${tr.title} (${trTimeLabel})`);
      } else if (!isArrivalDay && mode === "flight" && itEnd <= trStart && (trStart - itEnd) < 60) {
        const beforeGap = trStart - itEnd;
        addWarning(entry.item.id, "warm", `⏱ Ends ${formatShortDuration(beforeGap)} before ${tr.title} (${det.depart_time})`);
      }
    }
  }

  return {
    warningsByItemId,
    conflictCount,
    gapCount,
    isOutOfTimeOrder,
    sortedIds,
  };
}

function matchesScheduleFilter(item, filter) {
  if (!filter || filter === "all") return true;
  if (filter === "to_book") return item.booking_status === "to_book";
  if (filter === "booked") return item.booking_status === "booked";
  if (filter === "food") return ["food", "coffee", "nightlife"].includes(item.category);
  if (filter === "sight") return ["sight", "experience", "day_trip"].includes(item.category);
  return true;
}

const MONTH_NAME_MAP = {
  jan: 1, january: 1, feb: 2, february: 2, mar: 3, march: 3, apr: 4, april: 4,
  may: 5, jun: 6, june: 6, jul: 7, july: 7, aug: 8, august: 8,
  sep: 9, sept: 9, september: 9, oct: 10, october: 10, nov: 11, november: 11, dec: 12, december: 12,
};

const WEEKDAY_MAP = {
  sun: "Sun", sunday: "Sun",
  mon: "Mon", monday: "Mon",
  tue: "Tue", tues: "Tue", tuesday: "Tue",
  wed: "Wed", wednesday: "Wed",
  thu: "Thu", thur: "Thu", thurs: "Thu", thursday: "Thu",
  fri: "Fri", friday: "Fri",
  sat: "Sat", saturday: "Sat",
};

function to24h(hourRaw, minRaw, merRaw) {
  let hh = Number(hourRaw);
  const mm = Number(minRaw || 0);
  if (!Number.isFinite(hh) || !Number.isFinite(mm) || mm < 0 || mm > 59) return "";
  if (merRaw) {
    const mer = merRaw.toLowerCase().replace(/\./g, "");
    if (hh < 1 || hh > 12) return "";
    if (mer === "pm" && hh !== 12) hh += 12;
    else if (mer === "am" && hh === 12) hh = 0;
  } else if (hh < 0 || hh > 23) {
    return "";
  }
  return `${String(hh).padStart(2, "0")}:${String(mm).padStart(2, "0")}`;
}

export function parseScheduleQuickAdd(rawText, days = []) {
  const input = String(rawText || "").trim();
  if (!input) return null;

  let work = input;
  let day_date = "";
  let day_index = null;
  let leg_id = "";
  let start_time = "";
  let end_time = "";
  let time_slot = "anytime";
  let booking_status = "idea";
  let explicitStatus = false;
  let confirmation_code = "";
  let estimated_cost = null;
  let currency = "USD";
  let category = "";
  let explicitUnscheduled = false;

  const take = (re, fn) => {
    const m = work.match(re);
    if (!m) return false;
    const consumed = fn(m);
    if (consumed !== false) {
      work = `${work.slice(0, m.index)} ${work.slice(m.index + m[0].length)}`;
    }
    return consumed !== false;
  };

  // 1. Confirmation code (#ABC123 or conf:ABC123 / ref:ABC123)
  take(/(?:^|\s)(?:conf|ref|confirmation)\s*[:#]\s*([A-Za-z0-9_-]{2,24})\b/i, (m) => {
    confirmation_code = m[1].toUpperCase();
  }) || take(/(?:^|\s)#([A-Za-z0-9][A-Za-z0-9_-]{1,20})\b/, (m) => {
    confirmation_code = m[1].toUpperCase();
  });

  // 2. Cost & currency ($120, €85.50, £60, ¥4500, 120 USD, CHF 50)
  const symMap = { "$": "USD", "€": "EUR", "£": "GBP", "¥": "JPY" };
  take(/(?:^|\s)([$€£¥])\s*(\d[\d,]*(?:\.\d{1,2})?)\b/, (m) => {
    const val = Number(m[2].replace(/,/g, ""));
    if (!Number.isFinite(val)) return false;
    estimated_cost = val;
    currency = symMap[m[1]] || "USD";
  }) || take(/(?:^|\s)(\d[\d,]*(?:\.\d{1,2})?)\s*(USD|EUR|GBP|JPY|CAD|AUD|CHF|MXN|THB|KRW|SGD|NZD)\b/i, (m) => {
    const val = Number(m[1].replace(/,/g, ""));
    if (!Number.isFinite(val)) return false;
    estimated_cost = val;
    currency = m[2].toUpperCase();
  }) || take(/(?:^|\s)(USD|EUR|GBP|JPY|CAD|AUD|CHF|MXN|THB|KRW|SGD|NZD)\s*(\d[\d,]*(?:\.\d{1,2})?)\b/i, (m) => {
    const val = Number(m[2].replace(/,/g, ""));
    if (!Number.isFinite(val)) return false;
    estimated_cost = val;
    currency = m[1].toUpperCase();
  });

  // 3. Booking status
  take(/\b(booked|confirmed|reserved)\b/i, () => {
    booking_status = "booked";
    explicitStatus = true;
  }) || take(/\b(need to book|to[- ]?book|unbooked)\b/i, () => {
    booking_status = "to_book";
    explicitStatus = true;
  }) || take(/\b(idea|maybe)\b/i, () => {
    booking_status = "idea";
    explicitStatus = true;
  });
  if (!explicitStatus && confirmation_code) booking_status = "booked";

  // 4. Day / Date / Weekday / Ideas Pool
  const matchDayObj = (d) => {
    if (!d) return;
    day_date = d.day_date || "";
    day_index = d.day_date ? null : d.day_index;
    leg_id = d.leg_id || "";
  };

  if (take(/(?:^|\s)(?:ideas?\s*pool|unscheduled|pool)\b/i, () => { explicitUnscheduled = true; })) {
    day_date = "";
    day_index = null;
  } else if (take(/(?:^|\s)(\d{4}-\d{2}-\d{2})\b/, (m) => {
    const found = (days || []).find((d) => d.day_date === m[1]);
    if (found) matchDayObj(found);
    else day_date = m[1];
  })) {
    // matched ISO date
  } else if (take(/(?:^|\s)(?:day\s*|d)(\d{1,2})\b/i, (m) => {
    const idx = Number(m[1]);
    if (idx < 1) return false;
    const found = (days || []).find((d) => Number(d.day_index) === idx);
    if (found) matchDayObj(found);
    else day_index = idx;
  })) {
    // matched Day N
  } else if (take(/(?:^|\s)(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t|tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\s+(\d{1,2})\b/i, (m) => {
    const mo = MONTH_NAME_MAP[m[1].toLowerCase()];
    const dd = Number(m[2]);
    if (!mo || dd < 1 || dd > 31) return false;
    const suffix = `-${String(mo).padStart(2, "0")}-${String(dd).padStart(2, "0")}`;
    const found = (days || []).find((d) => d.day_date && d.day_date.endsWith(suffix));
    if (found) {
      matchDayObj(found);
    } else {
      const refYear = (days || []).find((d) => d.day_date)?.day_date?.slice(0, 4) || String(new Date().getFullYear());
      day_date = `${refYear}${suffix}`;
    }
  })) {
    // matched Month Day
  } else {
    take(/(?:^|\s)(mon(?:day)?|tue(?:s|sday)?|wed(?:nesday)?|thu(?:r|rs|rsday)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?)\b/i, (m) => {
      const wd = WEEKDAY_MAP[m[1].toLowerCase()];
      const found = (days || []).find((d) => d.day_date && formatPlainDate(d.day_date).startsWith(wd));
      if (!found) return false;
      matchDayObj(found);
    });
  }

  // 5. Time range or single time (7:30pm-9pm, 19:30-21:00, 7:30pm, 19:30)
  take(
    /(?:^|\s)(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s*[-–]\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b/i,
    (m) => {
      if (!m[2] && !m[3] && !m[5] && !m[6]) return false;
      const mer1 = m[3] || m[6] || "";
      const mer2 = m[6] || m[3] || "";
      const t1 = to24h(m[1], m[2] || "00", mer1);
      const t2 = to24h(m[4], m[5] || "00", mer2);
      if (!t1 || !t2) return false;
      start_time = t1;
      end_time = t2;
    },
  ) || take(/(?:^|\s)(\d{1,2}):(\d{2})\s*(am|pm)?\b/i, (m) => {
    const t = to24h(m[1], m[2], m[3] || "");
    if (!t) return false;
    start_time = t;
  }) || take(/(?:^|\s)(\d{1,2})\s*(am|pm)\b/i, (m) => {
    const t = to24h(m[1], "00", m[2]);
    if (!t) return false;
    start_time = t;
  });

  // 6. Infer category from remaining text (before stripping optional time-slot word)
  const lowerAll = input.toLowerCase();
  if (/\b(coffee|cafe|café|bakery|espresso|matcha|pastry)\b/.test(lowerAll)) {
    category = "coffee";
  } else if (/\b(dinner|lunch|breakfast|brunch|food|restaurant|osteria|trattoria|bistro|ramen|sushi|izakaya|tacos|pizza|tapas|eat|dining)\b/.test(lowerAll)) {
    category = "food";
  } else if (/\b(bar|drinks|cocktail|pub|nightlife|club|wine bar|speakeasy)\b/.test(lowerAll)) {
    category = "nightlife";
  } else if (/\b(train|flight|ferry|bus|taxi|uber|transfer|shinkansen|metro|transit|airport|stay|hotel|check[- ]?in|check[- ]?out)\b/.test(lowerAll)) {
    category = "transit";
  } else if (/\b(day[- ]?trip|excursion)\b/.test(lowerAll)) {
    category = "day_trip";
  } else if (/\b(shop|shopping|market|boutique|souvenir)\b/.test(lowerAll)) {
    category = "shopping";
  } else if (/\b(activity|tour|show|concert|theater|theatre|opera|cooking class|workshop|experience|spa|onsen|tickets?)\b/.test(lowerAll)) {
    category = "experience";
  } else {
    category = "sight";
  }

  // 7. Time slot keyword (consume bare morning/afternoon/evening only if other title words remain)
  const slotMatch = work.match(/\b(morning|afternoon|evening|dinner)\b/i);
  if (slotMatch) {
    time_slot = slotMatch[1].toLowerCase();
    if (time_slot !== "dinner") {
      const stripped = `${work.slice(0, slotMatch.index)} ${work.slice(slotMatch.index + slotMatch[0].length)}`.trim();
      if (stripped.length >= 2) work = stripped;
    }
  }
  if (time_slot === "anytime" && start_time) {
    const hr = Number(start_time.split(":")[0]);
    if (hr < 12) time_slot = "morning";
    else if (hr < 17) time_slot = "afternoon";
    else time_slot = category === "food" ? "dinner" : "evening";
  }

  // 8. Clean up title & extract venue after "at <Location>"
  let title = work
    .replace(/\s+/g, " ")
    .replace(/^[\s,.;:–-]+|[\s,.;:–-]+$/g, "")
    .replace(/^(?:at|in|on)\s+/i, "")
    .trim();

  if (!title) title = input;
  if (title) title = title.charAt(0).toUpperCase() + title.slice(1);

  let location_name = "";
  const atMatch = title.match(/\bat\s+([^,;]+)$/i);
  if (atMatch && atMatch[1].trim().length >= 2) {
    location_name = atMatch[1].trim();
  }

  return {
    title: title.slice(0, 140),
    day_date: explicitUnscheduled ? "" : day_date,
    day_index: explicitUnscheduled ? null : day_index,
    leg_id: explicitUnscheduled ? "" : leg_id,
    start_time,
    end_time,
    time_slot,
    category,
    booking_status,
    location_name: location_name.slice(0, 120),
    confirmation_code: confirmation_code.slice(0, 80),
    estimated_cost,
    currency,
  };
}

let activeScheduleDrag = null;

function dayTargetKey(day) {
  return day.day_date ? `date:${day.day_date}:${day.leg_id || ""}` : `idx:${day.day_index}:${day.leg_id || ""}`;
}

function clearScheduleDropIndicators(root) {
  if (!root) return;
  for (const node of root.querySelectorAll(".drop-before, .drop-after, .drag-over")) {
    node.classList.remove("drop-before", "drop-after", "drag-over");
  }
}

function renderScheduleItemCard(item, { user, trip, days, callbacks, reorderContext = null, dndContext = null, warnings = [] }) {
  const isAdmin = user?.role === "admin";
  const canDelete = isAdmin || item.created_by_email === user?.email;
  const approvers = item.approvals || [];
  const gurl = googleMapsUrl({ name: item.location_name || item.title, address: item.address, lat: item.lat, lng: item.lng });
  const dirUrl = googleMapsDirectionsUrl({ name: item.location_name || item.title, address: item.address, lat: item.lat, lng: item.lng });
  const appleUrl = appleMapsDirectionsUrl({ name: item.location_name || item.title, address: item.address, lat: item.lat, lng: item.lng });

  const isBooked = item.booking_status === "booked";
  const statusClass = isBooked ? "ok" : (item.booking_status === "to_book" ? "warm" : "");
  const timeText = item.start_time
    ? (item.end_time ? `${item.start_time}–${item.end_time}` : item.start_time)
    : formatTimeSlotLabel(item.time_slot || "anytime");

  const askSlot = el("div", { className: "quick-ask-slot" });
  const toggleItemAsk = () => {
    if (askSlot.childElementCount) {
      askSlot.replaceChildren();
      return;
    }
    askSlot.replaceChildren(
      renderQuickAskBox({
        placeholder: `Ask AI about "${item.title}"...`,
        presets: [
          { label: "Booking tips & timing", prompt: `Give practical tips for "${item.title}"${item.location_name ? ` (${item.location_name})` : ""}: best time of day, whether reservations are needed, and nearby pairings.` },
          { label: "Nearby alternatives", prompt: `Suggest 2–3 strong alternatives to "${item.title}"${item.location_name ? ` near ${item.location_name}` : ""} in case we want to swap it.` },
        ],
        onCancel: () => askSlot.replaceChildren(),
        onAsk: (q) => callbacks.sendQuickPrompt(`Regarding schedule item "${item.title}"${item.day_date ? ` on ${item.day_date}` : ""}: ${q}`),
      }),
    );
  };

  const swapOrder = (dir) => {
    if (!reorderContext) return;
    const { itemIds, index } = reorderContext;
    const target = index + dir;
    if (target < 0 || target >= itemIds.length) return;
    const next = [...itemIds];
    [next[index], next[target]] = [next[target], next[index]];
    callbacks.reorderScheduleItems(next);
  };

  const card = el("article", { className: "sched-item-card", draggable: dndContext ? "true" : null },
    el("div", { className: "sched-item-top" },
      el("div", { className: "meta-row", style: "align-items:center" },
        dndContext ? el("span", { className: "drag-handle", "aria-hidden": "true", title: "Drag to reorder or move to another day", textContent: "⠿" }) : null,
        el("span", { className: "tag-chip num", textContent: timeText }),
        el("strong", { textContent: item.title }),
        el("span", { className: `tag-chip ${statusClass}`, textContent: formatBookingStatusLabel(item.booking_status) }),
        item.confirmation_code
          ? makeCopyTagButton({
              value: item.confirmation_code,
              display: `Conf: ${item.confirmation_code}`,
              ariaLabel: `Copy confirmation code ${item.confirmation_code}`,
              toastLabel: "confirmation code",
              callbacks,
            })
          : null,
        item.estimated_cost ? el("span", { className: "tag-chip num", textContent: formatMoney(item.estimated_cost, item.currency) }) : null,
      ),
      el("div", { className: "option-actions" },
        reorderContext
          ? el("button", {
              type: "button",
              className: "order-btn",
              title: "Move item up",
              "aria-label": `Move ${item.title} up`,
              disabled: reorderContext.index === 0,
              textContent: "↑",
              onClick: () => swapOrder(-1),
            })
          : null,
        reorderContext
          ? el("button", {
              type: "button",
              className: "order-btn",
              title: "Move item down",
              "aria-label": `Move ${item.title} down`,
              disabled: reorderContext.index === reorderContext.itemIds.length - 1,
              textContent: "↓",
              onClick: () => swapOrder(1),
            })
          : null,
        !isBooked
          ? renderVoteControls({
              approvals: approvers,
              currentUser: user,
              compact: true,
              onVote: (v) => callbacks.toggleScheduleApproval(item.id, v),
            })
          : null,
        el("button", {
          type: "button",
          className: "ghost-btn small",
          textContent: "💬 Ask AI",
          onClick: toggleItemAsk,
        }),
        el("button", {
          type: "button",
          className: "ghost-btn small",
          textContent: item.day_date || item.day_index !== null ? "Edit" : "Schedule / Book",
          "aria-label": `${item.day_date || item.day_index !== null ? "Edit" : "Schedule / Book"} ${item.title}`,
          onClick: () => callbacks.openScheduleDialog(item),
        }),
        canDelete
          ? el("button", {
              type: "button",
              className: "ghost-btn small danger",
              textContent: "✕",
              title: "Remove item",
              "aria-label": `Remove ${item.title}`,
              onClick: () => callbacks.deleteScheduleItem(item),
            })
          : null,
      ),
    ),
    askSlot,
  );

  if (warnings.length) {
    card.append(
      el("div", { className: "sched-warnings-row" },
        ...warnings.map((w) =>
          el("span", { className: `sched-warning-chip ${w.tone}`, textContent: w.text }),
        ),
      ),
    );
  }

  if (item.location_name || item.address) {
    const addrToCopy = item.address || item.location_name;
    const displayAddr = [item.location_name, item.address].filter(Boolean).join(" · ");
    card.append(makeCopyAddressButton({ value: addrToCopy, display: displayAddr, label: "address", callbacks }));
  }
  if (item.notes) {
    card.append(el("div", { className: "muted-small", textContent: item.notes }));
  }

  const linkRow = el("div", { className: "meta-row" });
  if (dirUrl) linkRow.append(el("a", { className: "tag-chip", href: dirUrl, target: "_blank", rel: "noopener noreferrer", textContent: "Directions ↗" }));
  if (appleUrl) linkRow.append(el("a", { className: "tag-chip", href: appleUrl, target: "_blank", rel: "noopener noreferrer", textContent: "Apple Maps ↗" }));
  if (!dirUrl && gurl) linkRow.append(el("a", { className: "tag-chip", href: gurl, target: "_blank", rel: "noopener noreferrer", textContent: "Google Maps ↗" }));
  if (item.booking_url) linkRow.append(el("a", { className: "tag-chip", href: item.booking_url, target: "_blank", rel: "noopener noreferrer", textContent: "Booking ↗" }));
  if (item.attachment_filename) {
    linkRow.append(
      el("a", {
        className: "tag-chip",
        href: `/api/trips/${encodeURIComponent(trip.id)}/uploads/${encodeURIComponent(item.attachment_filename)}`,
        target: "_blank",
        textContent: `📎 ${item.attachment_filename}`,
      }),
    );
  }
  // Quick Move-to-Day dropdown for unscheduled ideas or quick rescheduling
  if (days.length) {
    const moveSel = el("select", {
      "aria-label": "Move to day",
      style: "font-size:0.78rem;padding:0.15rem 0.35rem;border-radius:6px;border:1px solid var(--border);background:var(--surface);color:var(--text)",
      onChange: (ev) => {
        const val = ev.target.value;
        if (!val) return;
        callbacks.quickMoveScheduleItem(item, val);
      },
    },
      el("option", { value: "", textContent: item.day_date || item.day_index ? "Move to…" : "Schedule on day…" }),
      el("option", { value: "pool", textContent: "Ideas Pool (unscheduled)" }),
      ...days.map((d) =>
        el("option", {
          value: d.day_date ? `date:${d.day_date}:${d.leg_id || ""}` : `idx:${d.day_index}:${d.leg_id || ""}`,
          textContent: d.day_date
            ? `Day ${d.day_index} · ${formatPlainDate(d.day_date)} (${d.leg_name || ""})`
            : `Day ${d.day_index} (${d.leg_name || ""})`,
        }),
      ),
    );
    linkRow.append(moveSel);
  }
  if (linkRow.childElementCount) card.append(linkRow);

  if (!isBooked && approvers.length) {
    card.append(renderVoteSummary(approvers));
  }

  // Inline compact comments
  const box = el("div", { className: "comments-box" });
  if ((item.comments || []).length) {
    const list = el("div", { className: "comment-list" });
    for (const cm of item.comments || []) {
      const canDelComment = isAdmin || (user && user.email === cm.user_email);
      list.append(
        el("div", { className: "comment-item" },
          el("div", { className: "comment-content" },
            el("span", {
              className: "comment-author",
              style: `color:${authorColor(cm.user_email)}`,
              textContent: cm.user_name || cm.user_email,
            }),
            el("span", { className: "comment-body", textContent: cm.body }),
          ),
          canDelComment
            ? el("button", {
                type: "button",
                className: "comment-del-btn",
                title: "Delete comment",
                "aria-label": "Delete comment",
                textContent: "✕",
                onClick: () => callbacks.deleteScheduleComment(item.id, cm.id),
              })
            : null,
        ),
      );
    }
    box.append(list);
  }
    const input = el("input", {
      type: "text",
      placeholder: "Comment...",
      maxlength: 800,
      autocomplete: "off",
      "data-1p-ignore": "true",
      "data-lpignore": "true",
      "data-bwignore": "true",
      "data-form-type": "other",
    });
    input.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && (event.isComposing || event.keyCode === 229)) event.preventDefault();
    });
    box.append(
      el("form", {
        className: "comment-form",
        autocomplete: "off",
        onSubmit: async (ev) => {
          ev.preventDefault();
          const txt = input.value.trim();
          if (!txt) return;
          input.disabled = true;
          try {
            await callbacks.addScheduleComment(item.id, txt);
            input.value = "";
          } finally {
            input.disabled = false;
          }
        },
      },
        input,
        el("button", { type: "submit", className: "ghost-btn small", textContent: "Post" }),
      ),
    );
    card.append(box);

  if (dndContext) {
    const { containerKey, containerItemIds, allowReorder, rootContainer } = dndContext;
    card.addEventListener("dragstart", (ev) => {
      if (ev.target instanceof Element && ev.target.closest("input, textarea, select, button, a")) {
        ev.preventDefault();
        return;
      }
      activeScheduleDrag = { item, sourceKey: containerKey };
      card.classList.add("dragging");
      rootContainer?.classList.add("is-dragging-schedule");
      if (ev.dataTransfer) {
        ev.dataTransfer.effectAllowed = "move";
        ev.dataTransfer.setData("text/plain", item.id);
      }
    });
    card.addEventListener("dragend", () => {
      card.classList.remove("dragging");
      rootContainer?.classList.remove("is-dragging-schedule");
      clearScheduleDropIndicators(rootContainer);
      activeScheduleDrag = null;
    });
    card.addEventListener("dragover", (ev) => {
      if (!activeScheduleDrag || activeScheduleDrag.item.id === item.id) return;
      ev.preventDefault();
      if (ev.dataTransfer) ev.dataTransfer.dropEffect = "move";
      const rect = card.getBoundingClientRect();
      const before = ev.clientY - rect.top < rect.height / 2;
      card.classList.toggle("drop-before", before);
      card.classList.toggle("drop-after", !before);
    });
    card.addEventListener("dragleave", () => {
      card.classList.remove("drop-before", "drop-after");
    });
    card.addEventListener("drop", (ev) => {
      if (!activeScheduleDrag || activeScheduleDrag.item.id === item.id) return;
      ev.preventDefault();
      ev.stopPropagation();
      const rect = card.getBoundingClientRect();
      const before = ev.clientY - rect.top < rect.height / 2;
      const dragged = activeScheduleDrag;
      clearScheduleDropIndicators(rootContainer);
      rootContainer?.classList.remove("is-dragging-schedule");
      activeScheduleDrag = null;

      const baseIds = containerItemIds.filter((id) => id !== dragged.item.id);
      const targetIdx = baseIds.indexOf(item.id);
      const insertAt = targetIdx >= 0 ? (before ? targetIdx : targetIdx + 1) : baseIds.length;
      baseIds.splice(insertAt, 0, dragged.item.id);

      if (dragged.sourceKey === containerKey) {
        if (allowReorder && baseIds.join(",") !== containerItemIds.join(",")) {
          callbacks.reorderScheduleItems(baseIds);
        }
      } else {
        callbacks.moveScheduleItemToDay(dragged.item, containerKey, allowReorder ? baseIds : null);
      }
    });
  }

  return card;
}

export function renderScheduleStage(container, state, callbacks) {
  destroyMap();
  container.replaceChildren();

  const {
    user,
    trip,
    legs = [],
    decisions = [],
    scheduleItems = [],
    days = [],
    ideasPool = [],
    costRollup = {},
    artifacts = [],
    scheduleSubTab = "timeline",
    scheduleFilter = "all",
    scheduleMapDay = "all",
    scheduleMapShowStays = true,
    scheduleMapShowIdeas = true,
    checklistHideChecked = false,
    activeArtifactId = "",
  } = state;
  const isAdmin = user?.role === "admin";
  const scheduleArtifacts = artifacts.filter((a) => a.stage === "schedule");
  const scheduledCount = scheduleItems.filter((it) => it.day_date || it.day_index !== null).length;

  // Header & Actions (compact single-row toolbar + More popover)
  const costLines = [];
  for (const [cur, totals] of Object.entries(costRollup || {})) {
    if (totals.total > 0) {
      costLines.push(
        `Est. ${formatMoney(totals.total, cur)} · Flights ${formatMoney(totals.flights, cur) || 0} · Stays ${formatMoney(totals.accommodations, cur) || 0} · Activities ${formatMoney(totals.activities, cur) || 0}`,
      );
    }
  }

  const schedMorePopoverId = "sched-more-popover";
  const closeSchedPopover = () => {
    const pop = document.getElementById(schedMorePopoverId);
    if (!pop) return;
    try { pop.hidePopover?.(); } catch { /* ignore */ }
    pop.classList.remove(":popover-open");
  };
  const schedMoreBtn = el("button", {
    id: "sched-more-btn",
    type: "button",
    className: "icon-btn sched-more-btn",
    popovertarget: schedMorePopoverId,
    "aria-label": "More schedule tools and exports",
    title: "Generate board, checklist, copy itinerary, or export .ics",
    textContent: "⋯",
  });
  const schedMorePopover = el("div", {
    id: schedMorePopoverId,
    className: "suite-popover sched-more-popover",
    popover: "auto",
    "aria-label": "Schedule tools and exports",
  },
    el("div", { className: "suite-popover-header", textContent: "Schedule Tools" }),
    el("button", {
      type: "button",
      className: "sched-popover-item",
      textContent: "✦ Generate Plan / Shortlist",
      onClick: () => {
        closeSchedPopover();
        callbacks.openGenerateArtifact({ stage: "schedule", templateType: "activity_food_shortlist" });
      },
    }),
    el("button", {
      type: "button",
      className: "sched-popover-item",
      textContent: "☑ Prep & Packing Checklist",
      onClick: () => {
        closeSchedPopover();
        callbacks.openGenerateArtifact({ stage: "schedule", templateType: "prep_checklist" });
      },
    }),
    el("div", { className: "sched-popover-divider" }),
    el("button", {
      type: "button",
      className: "sched-popover-item",
      textContent: "Copy Itinerary Digest",
      onClick: (ev) => {
        closeSchedPopover();
        callbacks.copyItinerary?.(ev.currentTarget);
      },
    }),
    el("a", {
      className: "sched-popover-item",
      href: `/api/trips/${encodeURIComponent(trip.id)}/export.ics`,
      textContent: "Export Calendar (.ics)",
      onClick: () => closeSchedPopover(),
    }),
  );

  const positionSchedPopoverFallback = () => {
    const r = schedMoreBtn.getBoundingClientRect();
    const popW = Math.min(240, window.innerWidth - 16);
    const left = Math.max(8, Math.min(r.right - popW, window.innerWidth - popW - 8));
    const top = Math.min(r.bottom + 6, window.innerHeight - 160);
    schedMorePopover.style.setProperty("--suite-pop-top", `${Math.round(top)}px`);
    schedMorePopover.style.setProperty("--suite-pop-left", `${Math.round(left)}px`);
  };
  if (Object.hasOwn(HTMLElement.prototype, "popover")) {
    if (!CSS.supports("position-area: block-end")) {
      schedMorePopover.addEventListener("toggle", (e) => {
        if (e.newState === "open") positionSchedPopoverFallback();
      });
    }
  } else {
    schedMoreBtn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const open = !schedMorePopover.classList.contains(":popover-open");
      schedMorePopover.classList.toggle(":popover-open", open);
      if (open) positionSchedPopoverFallback();
    });
  }

  container.append(
    el("section", { className: "stage-header-card schedule-stage-header" },
      el("div", { className: "stage-header-copy" },
        el("h2", { textContent: "4. Schedule & Reservations" }),
        costLines.length
          ? el("div", { className: "muted-small num", textContent: costLines.join(" · ") })
          : el("div", { className: "muted-small", textContent: "Day-by-day schedule synced to your stays, flights, and offline /plan." }),
      ),
      el("div", { className: "stage-header-actions schedule-primary-actions" },
        el("button", {
          type: "button",
          className: "primary-btn small",
          textContent: "+ Add Activity",
          onClick: () => callbacks.openScheduleDialog(null),
        }),
        el("a", {
          className: "ghost-btn small pocket-plan-cta",
          href: `/plan/${encodeURIComponent(trip.id)}`,
          textContent: "Pocket /plan ↗",
        }),
        schedMoreBtn,
        schedMorePopover,
      ),
    ),
  );

  // T4: Pre-Trip Action & Readiness Strip
  const timing = getTripTimingStatus({ days, legs });
  const stayLegIds = new Set(decisions.filter((d) => d.stage === "accommodations" && d.leg_id).map((d) => d.leg_id));
  const missingStayLegs = legs.filter((l) => !stayLegIds.has(l.id));
  const toBookDecs = decisions.filter((d) => d.booking_status === "to_book");
  const toBookSched = scheduleItems.filter((it) => it.booking_status === "to_book");
  const totalToBook = toBookDecs.length + toBookSched.length;
  const missingConfDecs = decisions.filter((d) => d.booking_status === "booked" && !(d.confirmation_code || "").trim());
  const missingConfSched = scheduleItems.filter((it) => it.booking_status === "booked" && !(it.confirmation_code || "").trim());
  const totalMissingConf = missingConfDecs.length + missingConfSched.length;

  const prepChecklists = artifacts.filter((a) => a.template_type === "prep_checklist");
  let prepTotal = 0;
  let prepDone = 0;
  let firstIncompleteChecklist = null;
  for (const cl of prepChecklists) {
    let clTotal = 0;
    let clDone = 0;
    for (const grp of cl.data?.groups || []) {
      for (const it of grp.items || []) {
        clTotal += 1;
        if (it.checked) clDone += 1;
      }
    }
    prepTotal += clTotal;
    prepDone += clDone;
    if (!firstIncompleteChecklist && clDone < clTotal) {
      firstIncompleteChecklist = cl;
    }
  }
  if (!firstIncompleteChecklist && prepChecklists.length) {
    firstIncompleteChecklist = prepChecklists[0];
  }

  const readinessStrip = el("nav", { className: "readiness-strip", "aria-label": "Pre-trip readiness summary" });
  if (timing) {
    const tone = timing.mode === "active" ? "accent" : (timing.mode === "upcoming" ? "accent" : "ok");
    readinessStrip.append(
      el("button", {
        type: "button",
        className: `readiness-pill num ${tone}`,
        title: timing.longLabel,
        textContent: timing.mode === "active" ? `📍 ${timing.longLabel}` : (timing.mode === "upcoming" ? `🕒 ${timing.label}` : `✓ ${timing.label}`),
        onClick: () => {
          callbacks.setScheduleSubTab("timeline");
          if (timing.todayDay) {
            window.setTimeout(() => {
              const target = document.getElementById(`schedule-day-${timing.todayDay.day_index}`);
              const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
              target?.scrollIntoView({ behavior: reduced ? "auto" : "smooth", block: "start" });
            }, 30);
          }
        },
      }),
    );
  } else if (legs.length) {
    readinessStrip.append(
      el("button", {
        type: "button",
        className: "readiness-pill warm",
        textContent: "📅 Set Trip Dates",
        onClick: () => {
          const disc = container.querySelector(".shift-dates-disclosure");
          if (disc) disc.open = true;
          const inp = container.querySelector('input[aria-label="Set trip start date"]');
          if (inp) inp.focus();
          else if (isAdmin) callbacks.openLegDialog(legs[0]);
        },
      }),
    );
  }

  if (legs.length) {
    readinessStrip.append(
      el("button", {
        type: "button",
        className: `readiness-pill num ${missingStayLegs.length ? "warm" : "ok"}`,
        title: missingStayLegs.length
          ? `Missing stays: ${missingStayLegs.map((l) => l.name).join(", ")}`
          : "All trip stops have a locked stay",
        textContent: missingStayLegs.length
          ? `🏨 ${missingStayLegs.length} Stop${missingStayLegs.length === 1 ? "" : "s"} Missing Stay`
          : `🏨 Stays Locked (${legs.length}/${legs.length})`,
        onClick: () => callbacks.goToStage?.("accommodations"),
      }),
    );
  }

  readinessStrip.append(
    el("button", {
      type: "button",
      className: `readiness-pill num ${totalToBook ? "warm" : "ok"}`,
      title: totalToBook
        ? `${toBookDecs.length} decision(s) + ${toBookSched.length} schedule item(s) marked to book`
        : "Nothing marked To Book",
      textContent: totalToBook ? `📋 ${totalToBook} To Book` : "✓ 0 To Book",
      onClick: () => {
        if (toBookSched.length > 0) {
          const anyOnTimeline = toBookSched.some((it) => it.day_date || it.day_index !== null);
          callbacks.setScheduleSubTab(anyOnTimeline ? "timeline" : "ideas");
          callbacks.setScheduleFilter("to_book");
        } else if (toBookDecs.length > 0) {
          callbacks.goToStage?.(toBookDecs[0].stage);
        } else {
          callbacks.setScheduleSubTab("timeline");
          callbacks.setScheduleFilter("all");
        }
      },
    }),
  );

  if (totalMissingConf > 0) {
    readinessStrip.append(
      el("button", {
        type: "button",
        className: "readiness-pill num warm",
        title: "Booked items without a confirmation code yet — click to add",
        textContent: `🔑 ${totalMissingConf} Missing Ref`,
        onClick: () => {
          if (missingConfSched.length > 0) {
            callbacks.openScheduleDialog(missingConfSched[0]);
          } else if (missingConfDecs.length > 0) {
            if (isAdmin) callbacks.openDecisionDialog({ decision: missingConfDecs[0] });
            else callbacks.goToStage?.(missingConfDecs[0].stage);
          }
        },
      }),
    );
  }

  if (prepChecklists.length) {
    const prepDoneAll = prepTotal > 0 && prepDone === prepTotal;
    readinessStrip.append(
      el("button", {
        type: "button",
        className: `readiness-pill num ${prepDoneAll ? "ok" : ""}`,
        title: `Open "${firstIncompleteChecklist?.title || "Prep Checklist"}"`,
        textContent: `☑ Prep ${prepDone}/${prepTotal}`,
        onClick: () => {
          if (firstIncompleteChecklist) {
            callbacks.setScheduleSubTab(`art:${firstIncompleteChecklist.id}`, firstIncompleteChecklist.id);
          }
        },
      }),
    );
  } else {
    readinessStrip.append(
      el("button", {
        type: "button",
        className: "readiness-pill",
        title: "Create an instant zero-AI packing & prep checklist",
        textContent: "+ Starter Checklist",
        onClick: () => callbacks.openGenerateArtifact({ stage: "schedule", templateType: "prep_checklist" }),
      }),
    );
  }

  if (readinessStrip.childElementCount) {
    container.append(readinessStrip);
  }

  // Legs & Start-Date Shift Bar
  const legBar = el("div", { className: "legs-strip" },
    el("span", { className: "muted-small", textContent: "Stops:" }),
  );
  legs.forEach((leg, idx) => {
    const range = formatDateRange(leg.start_date, leg.end_date);
    const swapLegs = (dir) => {
      const nextIdx = idx + dir;
      if (nextIdx < 0 || nextIdx >= legs.length) return;
      const ids = legs.map((l) => l.id);
      [ids[idx], ids[nextIdx]] = [ids[nextIdx], ids[idx]];
      callbacks.reorderLegs(ids);
    };
    legBar.append(
      el("span", { className: "leg-pill" },
        el("strong", { textContent: leg.name }),
        el("span", { className: "muted-small", textContent: range || (leg.nights ? `${leg.nights}n` : "") }),
        isAdmin && legs.length > 1
          ? el("button", {
              type: "button",
              className: "order-btn",
              title: "Move stop earlier",
              "aria-label": `Move ${leg.name} earlier`,
              disabled: idx === 0,
              textContent: "←",
              onClick: () => swapLegs(-1),
            })
          : null,
        isAdmin && legs.length > 1
          ? el("button", {
              type: "button",
              className: "order-btn",
              title: "Move stop later",
              "aria-label": `Move ${leg.name} later`,
              disabled: idx === legs.length - 1,
              textContent: "→",
              onClick: () => swapLegs(1),
            })
          : null,
        isAdmin
          ? el("button", { type: "button", className: "text-btn", title: "Edit stop", "aria-label": `Edit ${leg.name}`, textContent: "✎", onClick: () => callbacks.openLegDialog(leg) })
          : null,
      ),
    );
  });
  if (isAdmin) {
    legBar.append(
      el("button", { type: "button", className: "ghost-btn small", textContent: "+ Add Stop", onClick: () => callbacks.openLegDialog(null) }),
    );
    if (legs.length) {
      const dateInput = el("input", {
        type: "date",
        value: legs[0]?.start_date || "",
        "aria-label": "Set trip start date",
        ...NO_AUTOFILL_ATTRS,
        style: "font-size:0.8rem;padding:0.2rem 0.45rem;border-radius:7px;border:1px solid var(--border);background:var(--surface);color:var(--text)",
      });
      const hasDatedItems = scheduleItems.some((it) => Boolean(it.day_date));
      const shiftItemsCheck = el("input", { type: "checkbox" });
      shiftItemsCheck.checked = hasDatedItems;
      const shiftDisclosure = el("details", { className: "shift-dates-disclosure" },
        el("summary", { className: "ghost-btn small", textContent: "Shift dates" }),
        el("div", { className: "shift-date-controls" },
          dateInput,
          hasDatedItems
            ? el("label", { className: "shift-check-label" }, shiftItemsCheck, el("span", { textContent: "Shift dated items" }))
            : null,
          el("button", {
            type: "button",
            className: "primary-btn small",
            textContent: "Apply",
            onClick: () => {
              if (dateInput.value) callbacks.shiftTripStartDate(dateInput.value, hasDatedItems && shiftItemsCheck.checked);
            },
          }),
        ),
      );
      legBar.append(shiftDisclosure);
    }
  }
  container.append(legBar);

  // Sub-tabs: Timeline | Ideas Pool | Map | Stage Boards
  const ideasTabBtn = el("button", {
    type: "button",
    className: `board-tab ${scheduleSubTab === "ideas" ? "active" : ""}`,
    textContent: `Ideas Pool (${ideasPool.length})`,
    onClick: () => callbacks.setScheduleSubTab("ideas"),
  });
  ideasTabBtn.addEventListener("dragover", (ev) => {
    if (!activeScheduleDrag || activeScheduleDrag.sourceKey === "pool") return;
    ev.preventDefault();
    if (ev.dataTransfer) ev.dataTransfer.dropEffect = "move";
    ideasTabBtn.classList.add("drag-over");
  });
  ideasTabBtn.addEventListener("dragleave", () => ideasTabBtn.classList.remove("drag-over"));
  ideasTabBtn.addEventListener("drop", (ev) => {
    if (!activeScheduleDrag || activeScheduleDrag.sourceKey === "pool") return;
    ev.preventDefault();
    const dragged = activeScheduleDrag;
    clearScheduleDropIndicators(container);
    container.classList.remove("is-dragging-schedule");
    activeScheduleDrag = null;
    callbacks.moveScheduleItemToDay(dragged.item, "pool", null);
  });

  const subTabs = el("div", { className: "board-tabs" },
    el("button", {
      type: "button",
      className: `board-tab ${scheduleSubTab === "timeline" ? "active" : ""}`,
      textContent: scheduledCount ? `Timeline (${days.length}d · ${scheduledCount})` : `Timeline (${days.length}d)`,
      onClick: () => callbacks.setScheduleSubTab("timeline"),
    }),
    ideasTabBtn,
    el("button", {
      type: "button",
      className: `board-tab ${scheduleSubTab === "map" ? "active" : ""}`,
      textContent: "🗺 Trip Map",
      onClick: () => callbacks.setScheduleSubTab("map"),
    }),
    ...scheduleArtifacts.map((art) => {
      const prefix = art.template_type === "prep_checklist" ? "☑ " : "";
      let tabLabel = `${prefix}${art.title}`;
      if (art.template_type === "activity_food_shortlist" && (art.data?.options || []).length) {
        const rem = countUnscheduledShortlistOptions(art, scheduleItems);
        tabLabel = `${art.title} (${rem ? `${rem}` : "✓"})`;
      }
      return el("button", {
        type: "button",
        className: `board-tab ${scheduleSubTab === `art:${art.id}` ? "active" : ""}`,
        title: art.title,
        textContent: tabLabel,
        onClick: () => callbacks.setScheduleSubTab(`art:${art.id}`, art.id),
      });
    }),
  );
  container.append(subTabs);
  const activeSubTab = subTabs.querySelector(".board-tab.active");
  if (activeSubTab) {
    requestAnimationFrame(() => {
      if (subTabs.scrollWidth > subTabs.clientWidth) {
        const targetLeft = Math.max(0, activeSubTab.offsetLeft - subTabs.offsetLeft - 8);
        subTabs.scrollLeft = targetLeft;
      }
    });
  }

  if (scheduleSubTab.startsWith("art:")) {
    const art = scheduleArtifacts.find((a) => `art:${a.id}` === scheduleSubTab || a.id === activeArtifactId) || scheduleArtifacts[0];
    if (art) {
      renderArtifactDetail(container, art, {
        user,
        trip,
        legs,
        decisions,
        scheduleItems,
        days,
        viewMode: state.viewMode || "list",
        checklistHideChecked,
        callbacks,
      });
    }
    return;
  }

  if (scheduleSubTab === "map") {
    const validSelectedDay = scheduleMapDay === "all" || days.some((d) => Number(d.day_index) === Number(scheduleMapDay))
      ? scheduleMapDay
      : "all";
    const { points, polylines, daySummaries } = buildScheduleMapData(days, ideasPool, {
      selectedDay: validSelectedDay,
      showStays: scheduleMapShowStays,
      showIdeas: scheduleMapShowIdeas,
    });

    const controlsCard = el("section", { className: "map-controls-card" });
    const dayFilterRow = el("div", { className: "map-controls-row", role: "group", "aria-label": "Filter map by day" },
      el("button", {
        type: "button",
        className: `filter-pill ${validSelectedDay === "all" ? "active" : ""}`,
        "aria-pressed": String(validSelectedDay === "all"),
        textContent: "All Days",
        onClick: () => callbacks.setScheduleMapOptions?.({ day: "all" }),
      }),
      ...daySummaries.map((sum) => {
        const isActive = validSelectedDay !== "all" && Number(validSelectedDay) === Number(sum.day.day_index);
        return el("button", {
          type: "button",
          className: `filter-pill num ${isActive ? "active" : ""}`,
          "aria-pressed": String(isActive),
          title: sum.day.day_date ? `Day ${sum.day.day_index} · ${formatPlainDate(sum.day.day_date)}` : `Day ${sum.day.day_index}`,
          onClick: () => callbacks.setScheduleMapOptions?.({ day: sum.day.day_index }),
        },
          el("span", { className: "map-day-dot", style: `background:${sum.color}`, "aria-hidden": "true" }),
          el("span", { textContent: sum.coordStops.length ? `Day ${sum.day.day_index} (${sum.coordStops.length})` : `Day ${sum.day.day_index}` }),
        );
      }),
    );

    const toggleRow = el("div", { className: "map-controls-row", role: "group", "aria-label": "Map layers" },
      el("button", {
        type: "button",
        className: `filter-pill ${scheduleMapShowStays ? "active" : ""}`,
        "aria-pressed": String(Boolean(scheduleMapShowStays)),
        textContent: "🏨 Stays",
        onClick: () => callbacks.setScheduleMapOptions?.({ showStays: !scheduleMapShowStays }),
      }),
      el("button", {
        type: "button",
        className: `filter-pill ${scheduleMapShowIdeas ? "active" : ""}`,
        "aria-pressed": String(Boolean(scheduleMapShowIdeas)),
        textContent: `💡 Ideas (${ideasPool.length})`,
        onClick: () => callbacks.setScheduleMapOptions?.({ showIdeas: !scheduleMapShowIdeas }),
      }),
    );

    controlsCard.append(dayFilterRow, toggleRow);
    container.append(controlsCard);

    const mapPanel = el("div", { className: "map-panel" });
    container.append(mapPanel);
    renderLeafletMap(mapPanel, points, { polylines });

    // Route & Haversine leg-distance breakdown
    if (validSelectedDay !== "all") {
      const activeSum = daySummaries.find((s) => Number(s.day.day_index) === Number(validSelectedDay));
      if (activeSum) {
        const dayHeading = activeSum.day.day_date
          ? `Day ${activeSum.day.day_index} · ${formatPlainDate(activeSum.day.day_date)}`
          : `Day ${activeSum.day.day_index}`;
        const summaryCard = el("section", { className: "map-route-summary" },
          el("div", { className: "option-head", style: "align-items:center" },
            el("div", { className: "meta-row", style: "align-items:center" },
              el("span", { className: "map-day-dot", style: `background:${activeSum.color}`, "aria-hidden": "true" }),
              el("strong", { textContent: dayHeading }),
              activeSum.coordStops.length >= 2 && activeSum.totalKm > 0
                ? el("span", { className: "tag-chip num", textContent: `${activeSum.coordStops.length} Pinned Stops · ${formatDistanceKm(activeSum.totalKm)}` })
                : el("span", { className: "tag-chip num", textContent: `${activeSum.coordStops.length} Pinned Stop${activeSum.coordStops.length === 1 ? "" : "s"}` }),
            ),
            activeSum.routeUrl
              ? el("a", {
                  className: "primary-btn small",
                  href: activeSum.routeUrl,
                  target: "_blank",
                  rel: "noopener noreferrer",
                  textContent: "Open Day Route in Google Maps ↗",
                })
              : null,
          ),
        );

        if (activeSum.coordStops.length) {
          const stopStrip = el("ol", { className: "map-route-stops" });
          activeSum.coordStops.forEach((st, idx) => {
            if (idx > 0 && st.legKm !== null) {
              stopStrip.append(
                el("li", { className: "map-route-leg-sep num", "aria-hidden": "true", textContent: `— ${formatDistanceKm(st.legKm)} →` }),
              );
            }
            stopStrip.append(
              el("li", { className: "map-route-stop-chip" },
                el("span", { className: "map-stop-num num", style: `background:${activeSum.color}`, textContent: String(st.order) }),
                el("span", { textContent: st.title }),
              ),
            );
          });
          summaryCard.append(stopStrip);
        } else {
          summaryCard.append(
            el("div", { className: "muted-small", textContent: "No geocoded stops on this day yet." }),
          );
        }
        container.append(summaryCard);
      }
    } else if (daySummaries.some((s) => s.coordStops.length > 0 || s.routeUrl)) {
      const legendGrid = el("div", { className: "map-day-legend-grid" });
      for (const sum of daySummaries) {
        if (!sum.coordStops.length && !sum.routeUrl) continue;
        const label = sum.day.day_date
          ? `Day ${sum.day.day_index} · ${formatPlainDate(sum.day.day_date).replace(/^[A-Za-z]+,\s*/, "")}`
          : `Day ${sum.day.day_index}`;
        legendGrid.append(
          el("div", { className: "map-day-legend-card" },
            el("button", {
              type: "button",
              className: "map-legend-focus-btn",
              onClick: () => callbacks.setScheduleMapOptions?.({ day: sum.day.day_index }),
            },
              el("span", { className: "map-day-dot", style: `background:${sum.color}`, "aria-hidden": "true" }),
              el("strong", { textContent: label }),
              el("span", {
                className: "muted-small num",
                textContent: sum.coordStops.length >= 2 && sum.totalKm > 0
                  ? `${sum.coordStops.length} stops · ${formatDistanceKm(sum.totalKm)}`
                  : `${sum.coordStops.length} stop${sum.coordStops.length === 1 ? "" : "s"}`,
              }),
            ),
            sum.routeUrl
              ? el("a", {
                  className: "tag-chip",
                  href: sum.routeUrl,
                  target: "_blank",
                  rel: "noopener noreferrer",
                  textContent: "Day Route ↗",
                })
              : null,
          ),
        );
      }
      if (legendGrid.childElementCount) {
        container.append(
          el("section", { className: "map-route-summary" },
            el("div", { className: "muted-small", style: "margin-bottom:0.4rem", textContent: "Click any day to isolate its numbered stops & leg distances, or open its multi-stop route directly:" }),
            legendGrid,
          ),
        );
      }
    }
    return;
  }

  if (scheduleSubTab === "ideas" || scheduleSubTab === "timeline") {
    // 1-line deterministic NL Quick-Add Bar
    const quickInput = el("input", {
      type: "text",
      className: "quick-add-input",
      placeholder: "Quick add: Day 2 7:30pm dinner at Osteria booked #ABC $120",
      "aria-label": "Quick add schedule item in natural language",
      maxlength: 240,
      ...NO_AUTOFILL_ATTRS,
    });
    const quickPreview = el("div", { className: "quick-add-preview", hidden: true });
    const quickSaveBtn = el("button", { type: "submit", className: "primary-btn small", textContent: "Quick Add", disabled: true });
    const quickEditBtn = el("button", { type: "button", className: "ghost-btn small", textContent: "Edit details", disabled: true, hidden: true });

    const renderQuickPreview = () => {
      const parsed = parseScheduleQuickAdd(quickInput.value, days);
      const hasVal = Boolean(parsed?.title);
      quickSaveBtn.disabled = !hasVal;
      quickEditBtn.disabled = !hasVal;
      quickEditBtn.hidden = !hasVal;
      quickPreview.replaceChildren();
      if (!hasVal) {
        quickPreview.hidden = true;
        return;
      }
      const bits = [];
      if (parsed.day_date) bits.push({ text: formatPlainDate(parsed.day_date), cls: "num" });
      else if (parsed.day_index !== null) bits.push({ text: `Day ${parsed.day_index}`, cls: "num" });
      else bits.push({ text: "Ideas Pool", cls: "" });
      if (parsed.start_time) bits.push({ text: parsed.end_time ? `${parsed.start_time}–${parsed.end_time}` : parsed.start_time, cls: "num" });
      else if (parsed.time_slot && parsed.time_slot !== "anytime") bits.push({ text: formatTimeSlotLabel(parsed.time_slot), cls: "" });
      bits.push({ text: formatCategoryLabel(parsed.category), cls: "" });
      if (parsed.booking_status !== "idea") {
        bits.push({
          text: formatBookingStatusLabel(parsed.booking_status),
          cls: parsed.booking_status === "booked" ? "ok" : "warm",
        });
      }
      if (parsed.confirmation_code) bits.push({ text: `Conf: ${parsed.confirmation_code}`, cls: "" });
      if (parsed.estimated_cost !== null) bits.push({ text: formatMoney(parsed.estimated_cost, parsed.currency), cls: "num" });

      quickPreview.append(el("strong", { textContent: parsed.title }));
      for (const b of bits) {
        quickPreview.append(el("span", { className: `tag-chip ${b.cls}`.trim(), textContent: b.text }));
      }
      quickPreview.hidden = false;
    };

    quickInput.addEventListener("input", renderQuickPreview);
    quickInput.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && (event.isComposing || event.keyCode === 229)) {
        event.preventDefault();
      }
    });
    quickEditBtn.addEventListener("click", () => {
      const parsed = parseScheduleQuickAdd(quickInput.value, days);
      if (!parsed) return;
      callbacks.openScheduleDialog({ ...parsed, _flashPrefill: true });
    });

    const quickForm = el("form", {
      className: "quick-add-bar",
      autocomplete: "off",
      onSubmit: async (ev) => {
        ev.preventDefault();
        const parsed = parseScheduleQuickAdd(quickInput.value, days);
        if (!parsed?.title) return;
        quickSaveBtn.disabled = true;
        quickEditBtn.disabled = true;
        quickInput.disabled = true;
        try {
          const ok = await callbacks.quickCreateScheduleItem(parsed);
          if (ok) quickInput.value = "";
        } finally {
          quickInput.disabled = false;
          renderQuickPreview();
        }
      },
    },
      el("div", { className: "quick-add-row" }, quickInput, quickSaveBtn, quickEditBtn),
      quickPreview,
    );
    container.append(quickForm);

    const scopeItems = scheduleSubTab === "ideas"
      ? ideasPool
      : days.flatMap((d) => d.items || []);
    const filterDefs = [
      { key: "all", label: "All" },
      { key: "to_book", label: "To Book" },
      { key: "booked", label: "Booked" },
      { key: "food", label: "Food" },
      { key: "sight", label: "Sights" },
    ];
    const filterRow = el("div", { className: "filter-pills-row", role: "group", "aria-label": "Filter schedule items" });
    for (const def of filterDefs) {
      const cnt = scopeItems.filter((it) => matchesScheduleFilter(it, def.key)).length;
      filterRow.append(
        el("button", {
          type: "button",
          className: `filter-pill ${scheduleFilter === def.key ? "active" : ""}`,
          "aria-pressed": String(scheduleFilter === def.key),
          textContent: `${def.label} (${cnt})`,
          onClick: () => callbacks.setScheduleFilter(def.key),
        }),
      );
    }
    container.append(filterRow);
  }

  if (scheduleSubTab === "ideas") {
    if (!ideasPool.length) {
      container.append(
        el("section", { className: "option-card" },
          el("strong", { textContent: "Ideas Pool is empty" }),
          el("p", { className: "muted-small", textContent: "Save unscheduled restaurants, cafes, or sights here from '+ Add Activity' or an Activities & Food Shortlist board, then move them onto any day." }),
        ),
      );
      return;
    }
    const filteredPool = ideasPool.filter((it) => matchesScheduleFilter(it, scheduleFilter));
    if (!filteredPool.length) {
      container.append(
        el("section", { className: "option-card" },
          el("div", { className: "muted-small", textContent: "No Ideas Pool items match this filter." }),
        ),
      );
      return;
    }
    const list = el("div", { style: "display:flex;flex-direction:column;gap:0.65rem" });
    const poolIds = filteredPool.map((x) => x.id);
    filteredPool.forEach((it, idx) => {
      const reorderContext = scheduleFilter === "all" && poolIds.length > 1 ? { itemIds: poolIds, index: idx } : null;
      const dndContext = {
        containerKey: "pool",
        containerItemIds: poolIds,
        allowReorder: scheduleFilter === "all",
        rootContainer: container,
      };
      list.append(renderScheduleItemCard(it, { user, trip, days, callbacks, reorderContext, dndContext }));
    });
    container.append(list);
    return;
  }

  // Timeline view
  if (!days.length) {
    container.append(
      el("section", { className: "option-card" },
        el("strong", { textContent: "No trip days set up yet" }),
        el("p", { className: "muted-small", textContent: "Lock a Destination / Route decision in Stage 1 or click '+ Add Stop' above to populate your daily calendar." }),
      ),
    );
    return;
  }

  if (days.length >= 2) {
    const jumpBar = el("nav", { className: "day-jump-bar", "aria-label": "Jump to day" });
    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    for (const d of days) {
      const shortLabel = d.day_date
        ? `Day ${d.day_index} · ${formatPlainDate(d.day_date).replace(/^[A-Za-z]+,\s*/, "")}`
        : `Day ${d.day_index}`;
      jumpBar.append(
        el("button", {
          type: "button",
          className: "day-jump-pill",
          textContent: shortLabel,
          onClick: () => {
            const target = document.getElementById(`schedule-day-${d.day_index}`);
            target?.scrollIntoView({ behavior: reducedMotion ? "auto" : "smooth", block: "start" });
          },
        }),
      );
    }
    container.append(jumpBar);
  }

  const ideasDropStrip = el("div", {
    className: "ideas-drop-strip",
    textContent: "Drop item here to move back to Ideas Pool (unscheduled)",
  });
  ideasDropStrip.addEventListener("dragover", (ev) => {
    if (!activeScheduleDrag || activeScheduleDrag.sourceKey === "pool") return;
    ev.preventDefault();
    if (ev.dataTransfer) ev.dataTransfer.dropEffect = "move";
    ideasDropStrip.classList.add("drag-over");
  });
  ideasDropStrip.addEventListener("dragleave", () => ideasDropStrip.classList.remove("drag-over"));
  ideasDropStrip.addEventListener("drop", (ev) => {
    if (!activeScheduleDrag || activeScheduleDrag.sourceKey === "pool") return;
    ev.preventDefault();
    const dragged = activeScheduleDrag;
    clearScheduleDropIndicators(container);
    container.classList.remove("is-dragging-schedule");
    activeScheduleDrag = null;
    callbacks.moveScheduleItemToDay(dragged.item, "pool", null);
  });
  container.append(ideasDropStrip);

  for (const day of days) {
    const dayTitle = day.day_date
      ? `Day ${day.day_index} · ${formatPlainDate(day.day_date)}`
      : `Day ${day.day_index}`;
    const locBadge = day.arrival_leg_name
      ? `${day.leg_name} → ${day.arrival_leg_name}`
      : (day.leg_name || "Flexible");
    const targetKey = dayTargetKey(day);

    const dayAnalysis = analyzeDaySchedule(day);
    const ctx = el("div", { className: "schedule-day-context" });
    if (day.stays?.length) {
      for (const s of day.stays) {
        ctx.append(
          el("span", { className: "day-context-entry" },
            el("span", { textContent: `🏨 ${s.title}` }),
            s.confirmation_code
              ? makeCopyTagButton({
                  value: s.confirmation_code,
                  display: s.confirmation_code,
                  ariaLabel: `Copy stay confirmation code ${s.confirmation_code}`,
                  toastLabel: "stay confirmation",
                  callbacks,
                })
              : null,
          ),
        );
      }
    } else {
      ctx.append(el("span", { textContent: "🏨 No accommodation locked for this stop yet" }));
    }
    for (const tr of day.transit || []) {
      const det = tr.details || {};
      const tInfo = det.depart_time ? ` (${det.depart_time}${det.arrive_time ? `→${det.arrive_time}` : ""})` : "";
      ctx.append(
        el("span", { className: "day-context-entry" },
          el("span", { textContent: `✈️ ${tr.title}${tInfo}` }),
          tr.confirmation_code
            ? makeCopyTagButton({
                value: tr.confirmation_code,
                display: tr.confirmation_code,
                ariaLabel: `Copy flight confirmation code ${tr.confirmation_code}`,
                toastLabel: "flight confirmation",
                callbacks,
              })
            : null,
        ),
      );
    }

    const dayItems = (day.items || []).filter((it) => matchesScheduleFilter(it, scheduleFilter));
    const allDayIds = (day.items || []).map((x) => x.id);
    const body = el("div", { className: "schedule-day-body" });
    if (!dayItems.length) {
      body.append(
        el("div", {
          className: "muted-small",
          textContent: scheduleFilter === "all"
            ? "Open day — ask the AI for suggestions, drag an item here, or add one."
            : "No items on this day match the active filter.",
        }),
      );
    } else {
      const dayItemIds = dayItems.map((x) => x.id);
      dayItems.forEach((it, idx) => {
        const reorderContext = scheduleFilter === "all" && dayItemIds.length > 1 ? { itemIds: dayItemIds, index: idx } : null;
        const dndContext = {
          containerKey: targetKey,
          containerItemIds: allDayIds,
          allowReorder: scheduleFilter === "all",
          rootContainer: container,
        };
        const warnings = dayAnalysis.warningsByItemId.get(it.id) || [];
        body.append(renderScheduleItemCard(it, { user, trip, days, callbacks, reorderContext, dndContext, warnings }));
      });
    }

    const dayCard = el("section", { id: `schedule-day-${day.day_index}`, className: "schedule-day-card" },
      el("div", { className: "schedule-day-head" },
        el("div", { className: "meta-row", style: "align-items:center" },
          el("strong", { textContent: dayTitle }),
          el("span", { className: "tag-chip ok", textContent: locBadge }),
          dayAnalysis.conflictCount > 0
            ? el("span", { className: "tag-chip danger num", textContent: `⚠ ${dayAnalysis.conflictCount} Conflict${dayAnalysis.conflictCount === 1 ? "" : "s"}` })
            : null,
          dayAnalysis.gapCount > 0
            ? el("span", { className: "tag-chip warm num", textContent: `⏱ ${dayAnalysis.gapCount} Tight Gap${dayAnalysis.gapCount === 1 ? "" : "s"}` })
            : null,
        ),
        el("div", { className: "option-actions" },
          dayAnalysis.isOutOfTimeOrder && scheduleFilter === "all"
            ? el("button", {
                type: "button",
                className: "ghost-btn small sort-time-btn",
                title: "Items on this day are out of start-time order — click to sort chronologically",
                textContent: "⇅ Sort day by time",
                onClick: () => callbacks.reorderScheduleItems(dayAnalysis.sortedIds),
              })
            : null,
          el("button", {
            type: "button",
            className: "ghost-btn small",
            textContent: "✦ Suggest for Day",
            onClick: () => callbacks.suggestForDay(day),
          }),
          el("button", {
            type: "button",
            className: "ghost-btn small",
            textContent: "+ Add",
            onClick: () => callbacks.openScheduleDialog({
              day_date: day.day_date,
              day_index: day.day_index,
              leg_id: day.leg_id,
            }),
          }),
        ),
      ),
      ctx,
      body,
    );

    dayCard.addEventListener("dragover", (ev) => {
      if (!activeScheduleDrag || activeScheduleDrag.sourceKey === targetKey) return;
      ev.preventDefault();
      if (ev.dataTransfer) ev.dataTransfer.dropEffect = "move";
      dayCard.classList.add("drag-over");
    });
    dayCard.addEventListener("dragleave", (ev) => {
      if (ev.relatedTarget instanceof Node && dayCard.contains(ev.relatedTarget)) return;
      dayCard.classList.remove("drag-over");
    });
    dayCard.addEventListener("drop", (ev) => {
      if (!activeScheduleDrag || activeScheduleDrag.sourceKey === targetKey) return;
      ev.preventDefault();
      const dragged = activeScheduleDrag;
      clearScheduleDropIndicators(container);
      container.classList.remove("is-dragging-schedule");
      activeScheduleDrag = null;
      callbacks.moveScheduleItemToDay(dragged.item, targetKey, null);
    });

    container.append(dayCard);
  }
}
