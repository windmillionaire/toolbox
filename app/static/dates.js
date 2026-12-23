/* Location-agnostic calendar date helpers using Temporal.PlainDate when available
 * and pure integer (year, month, day) fallback so trip dates never drift across timezones.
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
