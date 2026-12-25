/* Location-agnostic calendar date & wall-clock helpers using Temporal.PlainDate/PlainTime
 * when available and pure integer (year, month, day) fallback so trip dates never drift across timezones.
 */

const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

export function parsePlainDate(iso) {
  const s = String(iso || "").trim();
  const m = s.match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (!m) return null;
  const year = Number(m[1]);
  const month = Number(m[2]);
  const day = Number(m[3]);
  if (month < 1 || month > 12 || day < 1 || day > 31) return null;
  return { year, month, day, iso: s };
}

export function detectClientTimezone() {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "";
  } catch {
    return "";
  }
}

export function syncTimezoneCookie() {
  const tz = detectClientTimezone();
  if (!tz) return "";
  try {
    const sec = typeof window !== "undefined" && window.location?.protocol === "https:" ? "; Secure" : "";
    if (typeof document !== "undefined") {
      document.cookie = `toolbox_tz=${encodeURIComponent(tz)}; Path=/; Max-Age=31536000; SameSite=Lax${sec}`;
    }
  } catch {
    // ignore cookie restrictions
  }
  return tz;
}

export function tzHeaders(extra = {}) {
  const tz = detectClientTimezone();
  return tz ? { "X-Timezone": tz, ...extra } : { ...extra };
}

export function todayPlainDateInTz(tzName) {
  const tz = String(tzName || "").trim();
  if (!tz) return todayPlainDateIso();
  if (typeof globalThis.Temporal !== "undefined" && globalThis.Temporal.Now?.zonedDateTimeISO) {
    try {
      return globalThis.Temporal.Now.zonedDateTimeISO(tz).toPlainDate().toString();
    } catch {
      // fall through
    }
  }
  try {
    const parts = new Intl.DateTimeFormat("en-US", {
      timeZone: tz,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    }).formatToParts(new Date());
    const y = parts.find((p) => p.type === "year")?.value;
    const m = parts.find((p) => p.type === "month")?.value;
    const d = parts.find((p) => p.type === "day")?.value;
    if (y && m && d) return `${y}-${m}-${d}`;
  } catch {
    // invalid tz — fall through
  }
  return todayPlainDateIso();
}

export function currentMinutesInTz(tzName) {
  const tz = String(tzName || "").trim();
  if (!tz) return currentLocalMinutes();
  if (typeof globalThis.Temporal !== "undefined" && globalThis.Temporal.Now?.zonedDateTimeISO) {
    try {
      const zdt = globalThis.Temporal.Now.zonedDateTimeISO(tz);
      return zdt.hour * 60 + zdt.minute;
    } catch {
      // fall through
    }
  }
  try {
    const parts = new Intl.DateTimeFormat("en-US", {
      timeZone: tz,
      hour: "2-digit",
      minute: "2-digit",
      hourCycle: "h23",
    }).formatToParts(new Date());
    const h = Number(parts.find((p) => p.type === "hour")?.value);
    const m = Number(parts.find((p) => p.type === "minute")?.value);
    if (Number.isFinite(h) && Number.isFinite(m)) return (h % 24) * 60 + m;
  } catch {
    // invalid tz — fall through
  }
  return currentLocalMinutes();
}

export function formatCurrentClockInTz(tzName) {
  const tz = String(tzName || "").trim();
  if (!tz) return "";
  try {
    return new Intl.DateTimeFormat(undefined, {
      timeZone: tz,
      hour: "numeric",
      minute: "2-digit",
      timeZoneName: "short",
    }).format(new Date());
  } catch {
    return "";
  }
}

export function resolveActiveTripTimezone({ days = [], legs = [] } = {}) {
  for (const day of days || []) {
    const tz = String(day?.arrival_leg_timezone || day?.leg_timezone || "").trim();
    if (!tz || !day?.day_date) continue;
    if (day.day_date === todayPlainDateInTz(tz)) {
      return {
        timezone: tz,
        label: day.arrival_leg_name || day.leg_name || "",
        isActiveDay: true,
        todayIso: day.day_date,
      };
    }
  }
  for (const leg of legs || []) {
    const tz = String(leg?.timezone || "").trim();
    if (!tz || !leg?.start_date) continue;
    const todayDest = todayPlainDateInTz(tz);
    const endDate = leg.end_date || leg.start_date;
    if (leg.start_date <= todayDest && todayDest <= endDate) {
      return {
        timezone: tz,
        label: leg.name || "",
        isActiveDay: true,
        todayIso: todayDest,
      };
    }
  }
  const firstLegWithTz = (legs || []).find((l) => String(l?.timezone || "").trim());
  if (firstLegWithTz) {
    return {
      timezone: String(firstLegWithTz.timezone).trim(),
      label: firstLegWithTz.name || "",
      isActiveDay: false,
      todayIso: "",
    };
  }
  const firstDayWithTz = (days || []).find((d) => String(d?.leg_timezone || "").trim());
  if (firstDayWithTz) {
    return {
      timezone: String(firstDayWithTz.leg_timezone).trim(),
      label: firstDayWithTz.leg_name || "",
      isActiveDay: false,
      todayIso: "",
    };
  }
  return null;
}

export function todayPlainDateIso() {
  if (typeof globalThis.Temporal !== "undefined" && globalThis.Temporal.Now?.plainDateISO) {
    try {
      return globalThis.Temporal.Now.plainDateISO().toString();
    } catch {
      // fall through
    }
  }
  const now = new Date();
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, "0");
  const d = String(now.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

export function diffPlainDays(startIso, endIso) {
  const s = parsePlainDate(startIso);
  const e = parsePlainDate(endIso);
  if (!s || !e) return null;
  if (typeof globalThis.Temporal !== "undefined" && globalThis.Temporal.PlainDate) {
    try {
      const ts = globalThis.Temporal.PlainDate.from(s.iso);
      const te = globalThis.Temporal.PlainDate.from(e.iso);
      return ts.until(te, { largestUnit: "day" }).days;
    } catch {
      // fall through
    }
  }
  const ms = Date.UTC(e.year, e.month - 1, e.day) - Date.UTC(s.year, s.month - 1, s.day);
  return Math.round(ms / 86400000);
}

export function currentLocalMinutes() {
  if (typeof globalThis.Temporal !== "undefined" && globalThis.Temporal.Now?.plainTimeISO) {
    try {
      const t = globalThis.Temporal.Now.plainTimeISO();
      return t.hour * 60 + t.minute;
    } catch {
      // fall through
    }
  }
  const now = new Date();
  return now.getHours() * 60 + now.getMinutes();
}

export function parseTimeMinutes(raw) {
  const s = String(raw || "").trim();
  if (!s) return null;
  const m = s.match(/^(\d{1,2}):(\d{2})(?:\s*(am|pm))?/i);
  if (!m) return null;
  let hh = Number(m[1]);
  const mm = Number(m[2]);
  const mer = (m[3] || "").toLowerCase();
  if (!Number.isFinite(hh) || !Number.isFinite(mm) || mm < 0 || mm > 59) return null;
  if (mer) {
    if (hh < 1 || hh > 12) return null;
    if (mer === "pm" && hh !== 12) hh += 12;
    else if (mer === "am" && hh === 12) hh = 0;
  } else if (hh < 0 || hh > 23) {
    return null;
  }
  return hh * 60 + mm;
}

export function parseNextDayOffset(raw) {
  const m = String(raw || "").match(/\(\s*\+(\d+)\s*\)/);
  return m ? Math.max(0, Number(m[1]) || 0) : 0;
}

export function formatShortDuration(totalMinutes) {
  const mins = Math.max(0, Math.round(Number(totalMinutes) || 0));
  if (mins < 60) return `${mins}m`;
  const h = Math.floor(mins / 60);
  const rem = mins % 60;
  return rem ? `${h}h ${rem}m` : `${h}h`;
}

export function getTripTimingStatus({ days = [], legs = [], todayIso = todayPlainDateIso() } = {}) {
  const datedDays = (days || []).filter((d) => parsePlainDate(d?.day_date));
  let firstDate = datedDays[0]?.day_date || "";
  let lastDate = datedDays[datedDays.length - 1]?.day_date || "";

  for (const leg of legs || []) {
    const sd = parsePlainDate(leg?.start_date)?.iso || "";
    const ed = parsePlainDate(leg?.end_date)?.iso || "";
    if (sd && (!firstDate || sd < firstDate)) firstDate = sd;
    if (ed && (!lastDate || ed > lastDate)) lastDate = ed;
    if (sd && (!lastDate || sd > lastDate)) lastDate = sd;
  }
  if (!firstDate) return null;
  if (!lastDate || lastDate < firstDate) lastDate = firstDate;

  const untilStart = diffPlainDays(todayIso, firstDate);
  if (untilStart === null) return null;
  if (untilStart > 0) {
    return {
      mode: "upcoming",
      daysUntil: untilStart,
      firstDate,
      lastDate,
      todayIso,
      todayDay: null,
      label: untilStart === 1 ? "Tomorrow" : `In ${untilStart}d`,
      longLabel: untilStart === 1 ? "Starts tomorrow" : `Starts in ${untilStart} days`,
    };
  }

  const untilEnd = diffPlainDays(todayIso, lastDate);
  if (untilEnd !== null && untilEnd >= 0) {
    const todayDay = datedDays.find((d) => d.day_date === todayIso) || null;
    const totalDays = datedDays.length || (diffPlainDays(firstDate, lastDate) + 1);
    const dayIndex = todayDay ? Number(todayDay.day_index) : (diffPlainDays(firstDate, todayIso) + 1);
    return {
      mode: "active",
      dayIndex,
      totalDays,
      firstDate,
      lastDate,
      todayIso,
      todayDay,
      label: `Day ${dayIndex}`,
      longLabel: totalDays > 1 ? `Day ${dayIndex} of ${totalDays}` : `Day ${dayIndex}`,
    };
  }

  const daysAgo = diffPlainDays(lastDate, todayIso) || 0;
  return {
    mode: "past",
    daysAgo,
    firstDate,
    lastDate,
    todayIso,
    todayDay: null,
    label: "Completed",
    longLabel: daysAgo === 1 ? "Ended yesterday" : `Ended ${daysAgo}d ago`,
  };
}

function weekdayIndex(year, month, day) {
  // Sakamoto's algorithm — timezone-agnostic calendar weekday (0=Sun..6=Sat)
  const t = [0, 3, 2, 5, 0, 3, 5, 1, 4, 6, 2, 4];
  let y = year;
  if (month < 3) y -= 1;
  return (y + Math.floor(y / 4) - Math.floor(y / 100) + Math.floor(y / 400) + t[month - 1] + day) % 7;
}

export function formatPlainDate(iso, { includeYear = false } = {}) {
  const pd = parsePlainDate(iso);
  if (!pd) return iso || "";
  if (typeof globalThis.Temporal !== "undefined" && globalThis.Temporal.PlainDate) {
    try {
      const tpd = globalThis.Temporal.PlainDate.from(pd.iso);
      const opts = includeYear
        ? { weekday: "short", month: "short", day: "numeric", year: "numeric" }
        : { weekday: "short", month: "short", day: "numeric" };
      return tpd.toLocaleString("en-US", opts);
    } catch {
      // fall through
    }
  }
  const wd = WEEKDAYS[weekdayIndex(pd.year, pd.month, pd.day)];
  const mo = MONTHS[pd.month - 1];
  return includeYear ? `${wd}, ${mo} ${pd.day}, ${pd.year}` : `${wd}, ${mo} ${pd.day}`;
}

export function formatDateRange(startIso, endIso) {
  const s = parsePlainDate(startIso);
  const e = parsePlainDate(endIso);
  if (!s && !e) return "";
  if (s && !e) return formatPlainDate(s.iso, { includeYear: true });
  if (!s && e) return formatPlainDate(e.iso, { includeYear: true });
  const sameYear = s.year === e.year;
  const sameMonth = sameYear && s.month === e.month;
  if (sameMonth) {
    return `${MONTHS[s.month - 1]} ${s.day}–${e.day}, ${s.year}`;
  }
  if (sameYear) {
    return `${MONTHS[s.month - 1]} ${s.day} – ${MONTHS[e.month - 1]} ${e.day}, ${s.year}`;
  }
  return `${MONTHS[s.month - 1]} ${s.day}, ${s.year} – ${MONTHS[e.month - 1]} ${e.day}, ${e.year}`;
}

export function formatRelativeTime(isoTimestamp) {
  if (!isoTimestamp) return "";
  try {
    const dt = new Date(isoTimestamp);
    if (Number.isNaN(dt.getTime())) return isoTimestamp;
    return dt.toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
  } catch {
    return isoTimestamp;
  }
}

export function formatMoney(amount, currency = "USD") {
  if (amount === null || amount === undefined || amount === "") return "";
  const num = Number(amount);
  if (Number.isNaN(num)) return "";
  try {
    return new Intl.NumberFormat(undefined, {
      style: "currency",
      currency: currency || "USD",
      maximumFractionDigits: num % 1 === 0 ? 0 : 2,
    }).format(num);
  } catch {
    return `${currency || "USD"} ${num.toLocaleString()}`;
  }
}
