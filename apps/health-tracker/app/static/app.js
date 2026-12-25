import { renderBarChart, renderLineChart, renderMiniSparkline } from "./charts.js?v=4";
import { renderMarkdown } from "./markdown.js?v=3";
import {
  checkServerAwake,
  compressImageToDataUrl,
  enqueuePendingLog,
  listPendingLogs,
  removePendingLog,
} from "./offline_queue.js";

const LB_PER_KG = 2.20462;
const CM_PER_IN = 2.54;
const KM_PER_MI = 1.60934;
const VALID_TABS = ["today", "playbook", "trends", "meds", "doctor"];
const VALID_DAYS = new Set([14, 30, 90]);
const LOWER_IS_BETTER_METRICS = new Set(["bp_systolic", "bp_diastolic", "weight_lb", "stress", "glucose_mg_dl"]);

const state = {
  user: null,
  config: {},
  suite: null,
  days: 30,
  activeTab: "today",
  timelineFilter: "all",
  timelineSearch: "",
  timelineStart: "",
  timelineEnd: "",
  timelineLimit: 150,
  timelineVisible: 60,
  labsSearch: "",
  labsAbnormalOnly: false,
  labsLatestOnly: true,
  expandedLabBiomarkers: new Set(),
  bpChartMode: "all",
  sleepChartMode: "duration",
  profileDirty: false,
  profileFormUnits: "us",
  dashboard: null,
  entries: [],
  vitals: [],
  meds: [],
  medEvents: [],
  labs: [],
  protocols: [],
  doctorSummary: null,
  reviews: [],
  threads: [],
  activeThreadId: "",
  activeMessages: [],
  activeProposals: [],
  advisorOpen: false,
  advisorStreaming: false,
  advisorController: null,
  editingEntryMetrics: null,
  latestWeeklyReviewThreadId: "",
  attachedFiles: [],
};

const pendingDeletes = new Map();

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

function isTypingTarget(el) {
  if (!el || !(el instanceof HTMLElement)) return false;
  return Boolean(el.closest("input, textarea, select, [contenteditable='true'], [contenteditable='']"));
}

const $ = (id) => document.getElementById(id);

function detectClientTimezone() {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "";
  } catch {
    return "";
  }
}

function syncTimezoneCookie() {
  const tz = detectClientTimezone();
  if (!tz) return "";
  try {
    const sec = window.location?.protocol === "https:" ? "; Secure" : "";
    document.cookie = `toolbox_tz=${encodeURIComponent(tz)}; Path=/; Max-Age=31536000; SameSite=Lax${sec}`;
  } catch {
    /* ignore cookie restrictions */
  }
  return tz;
}

function tzHeaders(extra = {}) {
  const tz = detectClientTimezone();
  return tz ? { "X-Timezone": tz, ...extra } : { ...extra };
}

function localIsoDate() {
  if (typeof globalThis.Temporal !== "undefined" && globalThis.Temporal.Now?.plainDateISO) {
    try {
      return globalThis.Temporal.Now.plainDateISO().toString();
    } catch {
      /* fall through */
    }
  }
  const d = new Date();
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

function activeTodayIso() {
  return state.dashboard?.today || localIsoDate();
}

function localIsoDatetime() {
  const d = new Date();
  return `${localIsoDate()}T${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

function toDatetimeLocalValue(raw, fallbackDate = "") {
  const s = String(raw || "").trim().replace(" ", "T");
  if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(s)) return s.slice(0, 16);
  const d = (fallbackDate || s || localIsoDate()).slice(0, 10);
  if (/^\d{4}-\d{2}-\d{2}$/.test(d)) return `${d}T12:00`;
  return localIsoDatetime();
}

function currentProfile() {
  return state.dashboard?.profile || {};
}

function isMetric(prof = currentProfile()) {
  return Boolean(prof && prof.units === "metric");
}

function lbToDisplay(lb, prof = currentProfile()) {
  if (lb === null || lb === undefined || lb === "") return null;
  const n = Number(lb);
  if (Number.isNaN(n)) return null;
  return isMetric(prof) ? Number((n / LB_PER_KG).toFixed(1)) : Number(n.toFixed(1));
}

function displayWeightToLb(val, units = "us") {
  if (val === null || val === undefined || val === "") return null;
  const n = Number(val);
  if (Number.isNaN(n)) return null;
  return units === "metric" ? Number((n * LB_PER_KG).toFixed(1)) : Number(n.toFixed(1));
}

function formatWeight(lb, prof = currentProfile()) {
  const v = lbToDisplay(lb, prof);
  if (v === null) return "—";
  return `${v.toFixed(1)} ${isMetric(prof) ? "kg" : "lb"}`;
}

function formatWeightDelta(deltaLb, prof = currentProfile()) {
  if (deltaLb === null || deltaLb === undefined) return "";
  const val = isMetric(prof) ? Number((Number(deltaLb) / LB_PER_KG).toFixed(1)) : Number(deltaLb);
  return `${val > 0 ? "+" : ""}${val} ${isMetric(prof) ? "kg" : "lb"}`;
}

function formatDistance(mi, prof = currentProfile()) {
  if (mi === null || mi === undefined) return "";
  return isMetric(prof) ? `${(Number(mi) * KM_PER_MI).toFixed(1)} km` : `${mi} mi`;
}

function formatBpReading(systolic, diastolic, pulse = null) {
  const hasSys = systolic !== null && systolic !== undefined && systolic !== "";
  const hasDia = diastolic !== null && diastolic !== undefined && diastolic !== "";
  const hasPulse = pulse !== null && pulse !== undefined && pulse !== "";
  const bpPart =
    hasSys && hasDia
      ? `${systolic}/${diastolic} mmHg`
      : hasSys || hasDia
        ? `${hasSys ? systolic : "—"}/${hasDia ? diastolic : "—"} mmHg`
        : "";
  if (bpPart && hasPulse) return `${bpPart} · pulse ${pulse} bpm`;
  if (bpPart) return bpPart;
  if (hasPulse) return `Pulse ${pulse} bpm`;
  return "Incomplete reading — click Edit";
}

const TIMELINE_TYPE_LABELS = Object.freeze({
  bp: "BP",
  sleep: "Sleep",
  weight: "Weight",
  checkin: "Check-in",
  meal: "Meal",
  activity: "Activity",
  caffeine: "Caffeine",
  alcohol: "Alcohol",
  symptom: "Symptom",
  water: "Water",
  note: "Note",
});

function formatTimelineTypeLabel(rawType) {
  const key = String(rawType || "").trim().toLowerCase();
  if (!key) return "Note";
  if (Object.hasOwn(TIMELINE_TYPE_LABELS, key)) return TIMELINE_TYPE_LABELS[key];
  const clean = key.replaceAll("_", " ");
  return clean.charAt(0).toUpperCase() + clean.slice(1);
}

function createTimelineTypeBadge(rawType, kind = "entry") {
  const key = String(rawType || "").trim().toLowerCase() || (kind === "vital" ? "vital" : "note");
  const badge = document.createElement("span");
  badge.className = "tl-type-badge";
  badge.dataset.tlType = key;
  badge.dataset.tlKind = kind === "vital" ? "vital" : "entry";

  const dot = document.createElement("span");
  dot.className = "tl-type-dot";
  dot.setAttribute("aria-hidden", "true");

  const label = document.createElement("span");
  label.className = "tl-type-label";
  label.textContent = formatTimelineTypeLabel(key);

  badge.append(dot, label);
  return badge;
}

function formatTimelineTags(tags, entryType = "") {
  const typeNorm = String(entryType || "").trim().toLowerCase().replaceAll("_", " ");
  const typeLabelNorm = formatTimelineTypeLabel(entryType).toLowerCase();
  const seen = new Set();
  const out = [];
  for (const raw of tags || []) {
    const clean = String(raw || "").trim().replaceAll("_", " ").replace(/\s+/g, " ");
    if (!clean) continue;
    const norm = clean.toLowerCase();
    if (norm === typeNorm || norm === typeLabelNorm || seen.has(norm)) continue;
    seen.add(norm);
    out.push(clean);
  }
  return out;
}

function formatSleepSummary(v) {
  const bits = [];
  if (v.sleep_hours !== null && v.sleep_hours !== undefined && v.sleep_hours !== "") {
    const hrs = Number(v.sleep_hours);
    bits.push(`${v.sleep_hours} ${hrs === 1 ? "hr" : "hrs"}`);
  }
  if (v.sleep_quality) bits.push(`quality ${v.sleep_quality}/5`);
  if (v.awakenings) {
    const n = Number(v.awakenings);
    bits.push(`${v.awakenings} ${n === 1 ? "wakeup" : "wakeups"}`);
  }
  if (v.hrv_ms !== null && v.hrv_ms !== undefined && v.hrv_ms !== "") bits.push(`HRV ${v.hrv_ms} ms`);
  if (v.resting_hr !== null && v.resting_hr !== undefined && v.resting_hr !== "") bits.push(`RHR ${v.resting_hr}`);
  return bits.length ? bits.join(" · ") : "Incomplete sleep log — click Edit";
}

const MED_SCHEDULE_LABELS = Object.freeze({
  morning: "Morning",
  evening: "Evening",
  bedtime: "Bedtime",
  with_meals: "With Meals",
  prn: "As Needed",
});

const MED_WEEKDAY_SHORT = Object.freeze({
  monday: "Mon",
  tuesday: "Tue",
  wednesday: "Wed",
  thursday: "Thu",
  friday: "Fri",
  saturday: "Sat",
  sunday: "Sun",
});

function formatMedScheduleLabel(slot, scheduleDay = "") {
  const key = String(slot || "").trim().toLowerCase();
  if (key === "weekly") {
    const dayKey = String(scheduleDay || "").trim().toLowerCase();
    const shortDay = Object.hasOwn(MED_WEEKDAY_SHORT, dayKey)
      ? MED_WEEKDAY_SHORT[dayKey]
      : dayKey
        ? dayKey.slice(0, 3).replace(/^\w/, (c) => c.toUpperCase())
        : "";
    return shortDay ? `Weekly · ${shortDay}` : "Weekly";
  }
  if (Object.hasOwn(MED_SCHEDULE_LABELS, key)) return MED_SCHEDULE_LABELS[key];
  const clean = key.replaceAll("_", " ").trim();
  if (!clean) return "Daily";
  return clean.replace(/\b\w/g, (c) => c.toUpperCase());
}

function getMedScheduleStatus(st) {
  const total = Number(st?.total_count || (st?.meds || []).length || 0);
  const taken = Number(st?.taken_count || 0);
  if (total > 0 && taken >= total) return "taken";
  if (st?.overdue || st?.due_today) return "due";
  return "upcoming";
}

function formatMedSingleStatus(st) {
  const status = getMedScheduleStatus(st);
  if (status === "taken") {
    return {
      text: "Taken",
      tone: "ok",
      title: st?.slot === "weekly" ? "Taken this week" : "Taken today",
    };
  }
  if (st?.overdue) {
    return { text: "Overdue", tone: "warm", title: "Weekly dose overdue" };
  }
  if (st?.due_today) {
    return {
      text: "Due today",
      tone: st?.slot === "weekly" ? "warm" : "muted",
      title: "",
    };
  }
  return { text: "", tone: "muted", title: "" };
}

function formatMedStackProgress(st) {
  const total = Number(st?.total_count || (st?.meds || []).length || 0);
  const taken = Number(st?.taken_count || 0);
  if (total > 0 && taken >= total) {
    return { text: `${taken} of ${total} taken`, tone: "ok" };
  }
  const base = `${taken} of ${total} taken`;
  if (st?.overdue) return { text: `${base} · Overdue`, tone: "warm" };
  if (st?.slot === "weekly" && st?.due_today) return { text: `${base} · Due today`, tone: "warm" };
  return { text: base, tone: "muted" };
}

function createMedScheduleBadge(slot, scheduleDay = "", status = "upcoming") {
  const badge = document.createElement("span");
  badge.className = "tl-type-badge med-schedule-badge";
  badge.dataset.medSlot = String(slot || "").trim().toLowerCase() || "morning";
  badge.dataset.medStatus = status || "upcoming";

  const dot = document.createElement("span");
  dot.className = "tl-type-dot";
  dot.setAttribute("aria-hidden", "true");

  const label = document.createElement("span");
  label.className = "tl-type-label";
  label.textContent = formatMedScheduleLabel(slot, scheduleDay);

  badge.append(dot, label);
  return badge;
}

const LAB_FLAG_LABELS = Object.freeze({
  normal: "Normal",
  high: "High",
  low: "Low",
  borderline: "Borderline",
  abnormal: "Abnormal",
  critical: "Critical",
});

function formatLabFlagLabel(rawFlag) {
  const key = String(rawFlag || "").trim().toLowerCase();
  if (!key) return "Normal";
  if (Object.hasOwn(LAB_FLAG_LABELS, key)) return LAB_FLAG_LABELS[key];
  const clean = key.replaceAll("_", " ").replace(/\s+/g, " ");
  return clean.replace(/\b\w/g, (c) => c.toUpperCase());
}

function getLabFlagToneClass(rawFlag) {
  const key = String(rawFlag || "").trim().toLowerCase();
  if (key === "abnormal" || key === "critical") return "pill-danger";
  if (key === "high" || key === "low" || key === "borderline") return "pill-warn";
  return "pill-ok";
}

function formatStatusLabel(rawStatus) {
  const key = String(rawStatus || "").trim().toLowerCase();
  if (!key) return "";
  if (key === "playbook") return "Habit";
  return key.replaceAll("_", " ").replace(/\s+/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

async function copyTextSafe(text) {
  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      // Fallback below
    }
  }
  const ta = disableAutofill(document.createElement("textarea"));
  ta.value = text;
  ta.setAttribute("readonly", "");
  ta.style.position = "fixed";
  ta.style.opacity = "0";
  document.body.append(ta);
  ta.select();
  let ok = false;
  try {
    ok = document.execCommand("copy");
  } catch {
    ok = false;
  }
  ta.remove();
  return ok;
}

// ── 5-Second Undo Toast (§5.4) & Delayed Delete Safety ───────────────────────

let _activeToastDismiss = null;

function announceToast(message, hasAction) {
  const text = hasAction ? `${message}. Actions available.` : message;
  if (typeof document.ariaNotify === "function") {
    document.ariaNotify(text, { priority: "normal" });
    return;
  }
  const sr = $("toast-sr");
  if (!sr) return;
  sr.textContent = "";
  window.setTimeout(() => {
    sr.textContent = text;
  }, 20);
}

function showToast(
  message,
  { undoLabel = "Undo", onUndo = null, onFinalize = null, durationMs = 5000, tone = "info" } = {},
) {
  const region = $("toast-region");
  if (!region) {
    if (typeof onFinalize === "function") onFinalize(false);
    return;
  }

  // Defer if a modal dialog is open so the toast is not lost behind inertness
  const openModal = document.querySelector("dialog:modal");
  if (openModal) {
    openModal.addEventListener(
      "close",
      () => showToast(message, { undoLabel, onUndo, onFinalize, durationMs, tone }),
      { once: true },
    );
    return;
  }

  if (_activeToastDismiss) _activeToastDismiss();

  const priorFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  const toast = document.createElement("div");
  toast.className = "toast-item";
  toast.dataset.tone = tone;
  toast.setAttribute("popover", "manual");

  const msgSpan = document.createElement("span");
  msgSpan.className = "toast-msg";
  msgSpan.textContent = message;
  toast.append(msgSpan);

  let remaining = durationMs;
  let startedAt = Date.now();
  let timer = null;
  let closed = false;

  const dismiss = ({ restoreFocus = false, undone = false } = {}) => {
    if (closed) return;
    closed = true;
    window.clearTimeout(timer);
    const hadFocus = toast.contains(document.activeElement);
    try {
      toast.hidePopover?.();
    } catch {
      /* ignore */
    }
    toast.classList.remove(":popover-open");
    toast.remove();
    if (_activeToastDismiss === dismiss) _activeToastDismiss = null;
    if ((restoreFocus || hadFocus) && priorFocus?.isConnected) priorFocus.focus();
    if (typeof onFinalize === "function") {
      Promise.resolve(onFinalize(undone)).catch(() => {});
    }
  };

  if (typeof onUndo === "function") {
    const undoBtn = document.createElement("button");
    undoBtn.type = "button";
    undoBtn.className = "toast-undo-btn";
    undoBtn.textContent = undoLabel;
    undoBtn.addEventListener("click", async () => {
      dismiss({ restoreFocus: true, undone: true });
      await onUndo();
    });
    toast.append(undoBtn);
  }

  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.className = "toast-close-btn";
  closeBtn.setAttribute("aria-label", "Dismiss notification");
  closeBtn.textContent = "✕";
  closeBtn.addEventListener("click", () => dismiss({ restoreFocus: true, undone: false }));
  toast.append(closeBtn);

  const startTimer = () => {
    if (closed || remaining <= 0) return;
    startedAt = Date.now();
    timer = window.setTimeout(() => dismiss({ undone: false }), remaining);
  };
  const pauseTimer = () => {
    if (timer === null) return;
    window.clearTimeout(timer);
    timer = null;
    remaining = Math.max(400, remaining - (Date.now() - startedAt));
  };

  toast.addEventListener("pointerenter", pauseTimer);
  toast.addEventListener("pointerleave", startTimer);
  toast.addEventListener("focusin", pauseTimer);
  toast.addEventListener("focusout", (e) => {
    if (!toast.contains(e.relatedTarget)) startTimer();
  });

  region.append(toast);
  if (typeof toast.showPopover === "function") {
    toast.showPopover();
  } else {
    toast.classList.add(":popover-open");
  }
  _activeToastDismiss = dismiss;
  announceToast(message, typeof onUndo === "function");
  startTimer();
}

function scheduleUndoableDelete({ key, label, deleteUrl, removeLocal, restoreLocal, onCommitted }) {
  removeLocal();
  pendingDeletes.set(key, { deleteUrl, restoreLocal });
  showToast(`Deleted ${label}`, {
    undoLabel: "Undo",
    durationMs: 5000,
    tone: "warm",
    onUndo: () => {
      if (!pendingDeletes.has(key)) return;
      pendingDeletes.delete(key);
      restoreLocal();
      announceToast(`Restored ${label}`, false);
    },
    onFinalize: async (undone) => {
      if (undone || !pendingDeletes.has(key)) return;
      pendingDeletes.delete(key);
      try {
        await apiJson(deleteUrl, { method: "DELETE" });
        if (typeof onCommitted === "function") await onCommitted();
      } catch (err) {
        restoreLocal();
        showToast(`Could not delete ${label}: ${err.message}`, { tone: "danger" });
      }
    },
  });
}

function flushPendingDeletesKeepalive() {
  for (const [, info] of pendingDeletes) {
    try {
      fetch(info.deleteUrl, { method: "DELETE", credentials: "same-origin", keepalive: true });
    } catch {
      /* ignore */
    }
  }
  pendingDeletes.clear();
}

async function flushPendingDeletesNow() {
  const entries = [...pendingDeletes.entries()];
  pendingDeletes.clear();
  if (_activeToastDismiss) _activeToastDismiss();
  for (const [, info] of entries) {
    try {
      await apiJson(info.deleteUrl, { method: "DELETE" });
    } catch {
      /* ignore */
    }
  }
}

window.addEventListener("pagehide", flushPendingDeletesKeepalive);
window.addEventListener("beforeunload", flushPendingDeletesKeepalive);

// ── URL Hash State (§5.5) & Shortcuts Popover (§5.6) ─────────────────────────

function readHashState() {
  const raw = window.location.hash.replace(/^#/, "");
  const out = {};
  if (!raw) return out;
  for (const [k, v] of new URLSearchParams(raw).entries()) {
    if (v !== "") out[k] = v;
  }
  return out;
}

function writeHashState(nextState, { replace = true } = {}) {
  const params = new URLSearchParams();
  for (const [k, v] of Object.entries(nextState || {})) {
    if (v !== undefined && v !== null && String(v).trim() !== "") {
      params.set(k, String(v).trim());
    }
  }
  const encoded = params.toString();
  const target = encoded ? `#${encoded}` : window.location.pathname + window.location.search;
  if (window.location.hash === (encoded ? `#${encoded}` : "")) return;
  if (replace) {
    history.replaceState(null, "", target);
  } else {
    history.pushState(null, "", target);
  }
}

function initAnchoredPopoverFallback(btn, pop, cssPrefix, { alignEnd = false } = {}) {
  if (!btn || !pop || pop.dataset.popoverFallbackWired === "1") return;
  pop.dataset.popoverFallbackWired = "1";

  const positionFallback = () => {
    const r = btn.getBoundingClientRect();
    const popW = Math.min(320, window.innerWidth - 16);
    const rawLeft = alignEnd ? r.right - popW : r.left;
    const left = Math.max(8, Math.min(rawLeft, window.innerWidth - popW - 8));
    const top = Math.min(r.bottom + 6, window.innerHeight - 160);
    pop.style.setProperty(`${cssPrefix}-top`, `${Math.round(top)}px`);
    pop.style.setProperty(`${cssPrefix}-left`, `${Math.round(left)}px`);
  };

  if (Object.hasOwn(HTMLElement.prototype, "popover")) {
    if (!CSS.supports("position-area: block-end")) {
      pop.addEventListener("toggle", (e) => {
        if (e.newState === "open") positionFallback();
      });
      window.addEventListener(
        "resize",
        () => {
          if (pop.matches(":popover-open")) positionFallback();
        },
        { passive: true },
      );
    }
    return;
  }

  const setOpen = (open) => {
    pop.classList.toggle(":popover-open", open);
    btn.setAttribute("aria-expanded", open ? "true" : "false");
    if (open) positionFallback();
  };
  btn.addEventListener("click", (e) => {
    e.stopPropagation();
    setOpen(!pop.classList.contains(":popover-open"));
  });
  document.addEventListener("click", (e) => {
    if (pop.classList.contains(":popover-open") && !pop.contains(e.target) && e.target !== btn) {
      setOpen(false);
    }
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && pop.classList.contains(":popover-open")) {
      setOpen(false);
      btn.focus();
    }
  });
}

function wireSharedShortcuts({ onTabIndex, focusSearch }) {
  const btn = $("shortcuts-btn");
  const pop = $("shortcuts-popover");
  initAnchoredPopoverFallback(btn, pop, "--shortcuts-pop", { alignEnd: true });

  document.addEventListener("keydown", (e) => {
    if ($("app-shell")?.hidden) return;
    if (document.querySelector("dialog:modal")) return;
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    if (isTypingTarget(e.target)) return;

    if (e.key === "?") {
      e.preventDefault();
      if (pop?.togglePopover) pop.togglePopover();
      else pop?.classList.toggle(":popover-open");
      return;
    }
    if (e.key === "/" && typeof focusSearch === "function") {
      e.preventDefault();
      focusSearch();
      return;
    }
    if (/^[1-5]$/.test(e.key) && typeof onTabIndex === "function") {
      e.preventDefault();
      onTabIndex(Number(e.key) - 1);
    }
  });
}

function wireChatComposer(form, textarea) {
  if (!form || !textarea) return;
  textarea.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      if (e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      if (textarea.value.trim()) form.requestSubmit();
    }
  });
  if (!CSS.supports("field-sizing", "content")) {
    const syncHeight = () => {
      textarea.style.height = "auto";
      textarea.style.height = `${Math.min(textarea.scrollHeight, 220)}px`;
    };
    textarea.addEventListener("input", syncHeight);
    form.addEventListener("reset", () => window.requestAnimationFrame(syncHeight));
  }
}

// ── Stage 3: Autofill Flash, HTML Table→Markdown Paste & Offline NL Quick-Fill ─

function flashAutofilled(elements) {
  for (const el of elements || []) {
    if (!el) continue;
    el.classList.remove("autofilled-flash");
    void el.offsetWidth;
    el.classList.add("autofilled-flash");
    window.setTimeout(() => el.classList.remove("autofilled-flash"), 920);
  }
}

function htmlTableToMarkdown(html) {
  if (!html || !/<table[\s>]/i.test(html)) return "";
  try {
    const doc = new DOMParser().parseFromString(html, "text/html");
    const tables = Array.from(doc.querySelectorAll("table"));
    const mdBlocks = [];
    for (const tbl of tables) {
      const rows = Array.from(tbl.querySelectorAll("tr"))
        .map((tr) =>
          Array.from(tr.querySelectorAll("th, td")).map((cell) =>
            (cell.textContent || "").replace(/\s+/g, " ").replace(/\|/g, "/").trim(),
          ),
        )
        .filter((cells) => cells.some((c) => c.length > 0));
      if (rows.length < 2) continue;
      const cols = Math.max(...rows.map((r) => r.length));
      if (cols < 2) continue;
      const pad = (r) => Array.from({ length: cols }, (_, i) => r[i] || "");
      const head = pad(rows[0]);
      const sep = Array.from({ length: cols }, () => "---");
      const lines = [`| ${head.join(" | ")} |`, `| ${sep.join(" | ")} |`];
      for (const r of rows.slice(1)) {
        lines.push(`| ${pad(r).join(" | ")} |`);
      }
      mdBlocks.push(lines.join("\n"));
    }
    return mdBlocks.join("\n\n");
  } catch {
    return "";
  }
}

function wireTablePaste(textarea, { label = "composer" } = {}) {
  if (!textarea) return;
  textarea.addEventListener("paste", (e) => {
    // Prioritize copied HTML tables (e.g. Excel/Sheets/web) over spreadsheet-generated bitmap fallbacks
    const html = e.clipboardData?.getData("text/html") || "";
    const mdTable = htmlTableToMarkdown(html);
    if (mdTable) {
      e.preventDefault();
      const start = textarea.selectionStart ?? textarea.value.length;
      const end = textarea.selectionEnd ?? textarea.value.length;
      const prefix = start > 0 && !textarea.value.slice(0, start).endsWith("\n") ? "\n" : "";
      const insert = `${prefix}${mdTable}\n`;
      textarea.value = textarea.value.slice(0, start) + insert + textarea.value.slice(end);
      const pos = start + insert.length;
      textarea.selectionStart = textarea.selectionEnd = pos;
      textarea.dispatchEvent(new Event("input", { bubbles: true }));
      showToast(`Formatted pasted table for ${label}`, { tone: "info" });
    }
  });
}

const WEEKDAY_MAP = {
  mon: "monday",
  monday: "monday",
  tue: "tuesday",
  tues: "tuesday",
  tuesday: "tuesday",
  wed: "wednesday",
  wednesday: "wednesday",
  thu: "thursday",
  thur: "thursday",
  thurs: "thursday",
  thursday: "thursday",
  fri: "friday",
  friday: "friday",
  sat: "saturday",
  saturday: "saturday",
  sun: "sunday",
  sunday: "sunday",
};

const SUPPLEMENT_KEYWORDS_RE =
  /\b(supplement|vitamin|vit\s+[a-ek]\d?|magnesium|omega[\s-]?3|fish\s+oil|creatine|probiotic|prebiotic|zinc|melatonin|electrolyte|ashwagandha|coq10|berberine|psyllium|collagen|iron|b12|b-complex|d3|k2|folate|l-theanine|theanine|glycinate|citrate|curcumin|turmeric|multivitamin|calcium|potassium|biotin|nac|taurine|fiber)\b/i;

function parseMedQuickFill(rawText) {
  const src = String(rawText || "").trim();
  if (!src) return null;

  const notesParts = [];
  let work = src;

  // 1. Extract dose (e.g., "500mg", "2000 IU", "0.5 mg", "5/10 mg")
  let dose = "";
  const doseRe =
    /\b(\d+(?:\.\d+)?(?:\s*\/\s*\d+(?:\.\d+)?)?)\s*(mcg|mg|g|iu|ml|units?|meq|%|pills?|tabs?|tablets?|caps?|capsules?|drops?|sprays?|puffs?)\b/i;
  const doseMatch = work.match(doseRe);
  if (doseMatch) {
    const unitRaw = doseMatch[2];
    const unitNorm = /^iu$/i.test(unitRaw) ? "IU" : /^ml$/i.test(unitRaw) ? "mL" : unitRaw.toLowerCase();
    dose = `${doseMatch[1].replace(/\s+/g, "")} ${unitNorm}`;
    work = work.replace(doseMatch[0], " ");
  }

  // 2. Extract reason phrase ("for sleep", "for blood pressure", etc.)
  const reasonMatch = work.match(/\bfor\s+([^,.;]+)$/i);
  if (reasonMatch) {
    notesParts.push(`For ${reasonMatch[1].trim()}`);
    work = work.slice(0, reasonMatch.index).trim();
  }

  // 3. Detect kind
  const kind = SUPPLEMENT_KEYWORDS_RE.test(src) ? "supplement" : "medication";

  // 4. Detect schedule slot, weekday & frequency notes
  let schedule_slot = "morning";
  let schedule_day = "";

  const freqMatch = work.match(
    /\b(twice\s+(?:a\s+)?daily|two\s+times\s+(?:a\s+)?day|2x\s*(?:\/?\s*day|daily)|three\s+times\s+(?:a\s+)?day|3x\s*(?:\/?\s*day|daily)|every\s+other\s+day|bid|tid|qid)\b/i,
  );
  if (freqMatch) {
    const fTxt = freqMatch[0].trim();
    notesParts.unshift(fTxt.charAt(0).toUpperCase() + fTxt.slice(1));
  }

  const mealMatch = work.match(/\bwith\s+(?:meals?|food|dinner|breakfast|lunch)\b/i);
  if (mealMatch) {
    schedule_slot = "with_meals";
    if (!notesParts.some((p) => p.toLowerCase().includes(mealMatch[0].toLowerCase()))) {
      if (freqMatch) {
        notesParts[0] = `${notesParts[0]} ${mealMatch[0].toLowerCase()}`;
      } else {
        const mTxt = mealMatch[0].trim();
        notesParts.push(mTxt.charAt(0).toUpperCase() + mTxt.slice(1));
      }
    }
  } else if (/\b(prn|as\s+needed|when\s+needed|if\s+needed)\b/i.test(work)) {
    schedule_slot = "prn";
  } else if (/\b(weekly|once\s+a\s+week|every\s+(?:mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun|monday|tuesday|wednesday|thursday|friday|saturday|sunday))\b/i.test(work)) {
    schedule_slot = "weekly";
    const dayMatch = work.match(
      /\b(monday|tuesday|wednesday|thursday|friday|saturday|sunday|mon|tues|tue|wed|thurs|thur|thu|fri|sat|sun)\b/i,
    );
    if (dayMatch) {
      schedule_day = WEEKDAY_MAP[dayMatch[1].toLowerCase()] || "friday";
    }
  } else if (/\b(bedtime|before\s+bed|at\s+night|qhs|hs)\b/i.test(work)) {
    schedule_slot = "bedtime";
  } else if (/\b(evening|pm|dinner|night)\b/i.test(work)) {
    schedule_slot = "evening";
  } else if (/\b(morning|am|breakfast|daily|once\s+daily|qday)\b/i.test(work)) {
    schedule_slot = "morning";
  }

  // 5. Strip schedule, frequency, dosage filler words to isolate clean medication/supplement name
  let cleanedName = work
    .replace(/^(?:take|add|start)\s+/i, "")
    .replace(
      /\b(twice\s+(?:a\s+)?daily|two\s+times\s+(?:a\s+)?day|three\s+times\s+(?:a\s+)?day|once\s+(?:a\s+)?(?:daily|day|week)|every\s+other\s+day|every\s+(?:morning|evening|night|day|monday|tuesday|wednesday|thursday|friday|saturday|sunday|mon|tues?|wed|thurs?|fri|sat|sun)|(?:on\s+)?(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)|with\s+(?:meals?|food|dinner|breakfast|lunch)|before\s+bed|at\s+(?:bedtime|night)|in\s+the\s+(?:morning|evening)|as\s+needed|when\s+needed|if\s+needed|2x\s*(?:\/?\s*day|daily)|3x\s*(?:\/?\s*day|daily)|daily|weekly|morning|evening|bedtime|prn|qhs|qday|bid|tid|qid|supplement|medication|rx)\b/gi,
      " ",
    );
  if (schedule_slot === "weekly") {
    cleanedName = cleanedName.replace(/(?:\bon\s+)?\b(?:mon|tues?|wed|thurs?|fri|sat|sun)\b/gi, " ");
  }
  cleanedName = cleanedName
    .replace(/^[\s,;:\-–—]+/g, "")
    .replace(/[\s,;:\-–—]+$/g, "")
    .replace(/\s+/g, " ")
    .trim();

  if (!cleanedName) {
    cleanedName = src.split(/[,;]/)[0].trim().slice(0, 80);
  }
  if (cleanedName === cleanedName.toLowerCase()) {
    cleanedName = cleanedName.replace(/\b[a-z]/g, (c) => c.toUpperCase());
  }

  return {
    name: cleanedName.slice(0, 120),
    kind,
    dose,
    schedule_slot,
    schedule_day,
    notes: notesParts.join(" · ").slice(0, 400),
  };
}

const METRIC_LABELS = {
  sleep_hours: "Sleep Duration (hrs)",
  sleep_quality: "Sleep Quality (/5)",
  bp_systolic: "Systolic BP (mmHg)",
  bp_diastolic: "Diastolic BP (mmHg)",
  weight_lb: "Weight",
  energy: "Energy (/5)",
  mood: "Mood (/5)",
  stress: "Stress (/5)",
  active_min: "Active Minutes",
  glucose_mg_dl: "Blood Glucose (mg/dL)",
};

const AUTO_RULE_LABELS = Object.freeze({
  no_caffeine_after_13: "checks caffeine logs (before 1 PM)",
  no_caffeine_after_14: "checks caffeine logs (before 2 PM)",
  no_alcohol: "checks alcohol logs",
  walk_30m: "≥25m walk logged",
  activity_30m: "≥25m activity logged",
  dinner_before_1930: "checks dinner time (before 7:30 PM)",
  protein_100g: "≥100g protein logged",
  sodium_under_2300: "checks daily sodium (<2,300mg)",
  sleep_7h: "≥7h sleep logged",
});

const SLEEP_LAG_AUTO_RULES = new Set([
  "no_alcohol",
  "no_caffeine_after_13",
  "no_caffeine_after_14",
  "dinner_before_1930",
  "walk_30m",
  "activity_30m",
]);

const BP_LAG_AUTO_RULES = new Set(["sodium_under_2300", "walk_30m", "activity_30m", "no_alcohol"]);

function inferOutcomeLagDaysClient({
  target_metric = "",
  auto_detect_rule = "",
  title = "",
  rule_text = "",
  hypothesis = "",
} = {}) {
  const m = String(target_metric || "").trim().toLowerCase();
  const r = String(auto_detect_rule || "").trim().toLowerCase();
  if (m === "sleep_hours" || m === "sleep_quality") {
    if (SLEEP_LAG_AUTO_RULES.has(r)) return 1;
    if (/\b(night|evening|bed|bedtime|pre[- ]?bed|alcohol|caffeine|coffee|dinner|wind[- ]?down|brain\s*dump)\b/i.test(`${title} ${rule_text} ${hypothesis}`)) {
      return 1;
    }
  }
  if ((m === "bp_systolic" || m === "bp_diastolic") && BP_LAG_AUTO_RULES.has(r)) {
    return 1;
  }
  return 0;
}

function formatHabitTimingLine(iv) {
  const rule = String(iv?.auto_detect_rule || "").trim();
  const autoPart =
    rule && Object.hasOwn(AUTO_RULE_LABELS, rule)
      ? `Auto: ${AUTO_RULE_LABELS[rule]}`
      : "Manual check-off";
  const lag = Number(iv?.outcome_lag_days || 0);
  const metric = String(iv?.target_metric || "").toLowerCase();
  let timingPart = "Same-day metric";
  if (lag >= 1) {
    if (metric === "sleep_hours" || metric === "sleep_quality") {
      const textBlob = `${iv?.title || ""} ${iv?.rule_text || ""} ${rule}`;
      const isEvening = /\b(night|evening|bed|bedtime|pre[- ]?bed|alcohol|dinner|wind[- ]?down|brain\s*dump|no_alcohol|dinner_before_1930)\b/i.test(textBlob);
      timingPart = `${isEvening ? "Tonight" : "Today"} → tomorrow's sleep (+${lag}d lag)`;
    } else if (metric === "bp_systolic" || metric === "bp_diastolic") {
      timingPart = `Today → next-morning BP (+${lag}d lag)`;
    } else {
      const mLbl = (iv?.metric_label || METRIC_LABELS[metric] || "metric").replace(/\s*\([^)]*\)/g, "").toLowerCase();
      timingPart = `Today → next-day ${mLbl} (+${lag}d lag)`;
    }
  }
  return `${autoPart} · ${timingPart}`;
}

function addIsoDays(isoDate, deltaDays) {
  const base = String(isoDate || localIsoDate()).slice(0, 10);
  const [y, m, d] = base.split("-").map(Number);
  const dt = new Date(y, m - 1, d);
  if (Number.isNaN(dt.getTime())) return base;
  dt.setDate(dt.getDate() + Number(deltaDays || 0));
  return `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, "0")}-${String(dt.getDate()).padStart(2, "0")}`;
}

function weekdayMetaForIso(isoDate) {
  const [y, m, d] = String(isoDate || "").slice(0, 10).split("-").map(Number);
  const dt = new Date(y, m - 1, d);
  if (Number.isNaN(dt.getTime())) return { letter: "?", short: "" };
  const letters = ["S", "M", "T", "W", "T", "F", "S"];
  const shorts = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
  const idx = dt.getDay();
  return { letter: letters[idx], short: shorts[idx] };
}

function extractDefaultTitleFromMarkdown(rawText, fallback = "Saved Note") {
  const src = String(rawText || "").trim();
  if (!src) return fallback;
  const headingMatch = src.match(/^#{1,6}\s+(.+)$/m);
  let candidate = headingMatch ? headingMatch[1] : "";
  if (!candidate) {
    for (const line of src.split(/\r?\n/)) {
      const cleaned = line.trim();
      if (cleaned && !/^[-*_]{3,}$/.test(cleaned)) {
        candidate = cleaned;
        break;
      }
    }
  }
  candidate = candidate
    .replace(/^[-*•]\s+/, "")
    .replace(/^\d+[.)]\s+/, "")
    .replace(/\*\*([^*]+)\*\*/g, "$1")
    .replace(/\*([^*]+)\*/g, "$1")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1")
    .replace(/[:;.\s]+$/, "")
    .trim();
  if (!candidate) return fallback;
  return candidate.length > 88 ? `${candidate.slice(0, 85).trimEnd()}…` : candidate;
}

function getBubbleSelectedText(bodyEl) {
  try {
    const sel = window.getSelection?.();
    if (!sel || sel.isCollapsed || sel.rangeCount === 0) return "";
    const txt = sel.toString().trim();
    if (!txt) return "";
    const range = sel.getRangeAt(0);
    if (bodyEl && (bodyEl.contains(range.commonAncestorContainer) || range.intersectsNode(bodyEl))) {
      return txt;
    }
  } catch {
    /* ignore */
  }
  return "";
}

function parseInterventionQuickFill(rawText) {
  const src = String(rawText || "").trim();
  if (!src) return null;

  let work = src;
  let duration_days = null;

  // 1. Duration (e.g., "14 days", "for 21 days", "3 weeks", "30d", "1 month")
  const durDaysMatch = work.match(/\b(?:for\s+)?(\d{1,3})\s*(?:days?|d)\b/i);
  const durWeeksMatch = work.match(/\b(?:for\s+)?(\d{1,2})\s*(?:weeks?|wks?)\b/i);
  const durMonthMatch = work.match(/\b(?:for\s+)?(\d)\s*(?:months?|mos?)\b/i);
  if (durDaysMatch) {
    duration_days = Math.max(5, Math.min(90, Number(durDaysMatch[1])));
    work = work.replace(durDaysMatch[0], " ");
  } else if (durWeeksMatch) {
    duration_days = Math.max(5, Math.min(90, Number(durWeeksMatch[1]) * 7));
    work = work.replace(durWeeksMatch[0], " ");
  } else if (durMonthMatch) {
    duration_days = Math.max(5, Math.min(90, Number(durMonthMatch[1]) * 30));
    work = work.replace(durMonthMatch[0], " ");
  }

  // 2. Target metric & hypothesis extraction
  let target_metric = "";
  let target_direction = "";
  let hypothesis = "";

  const targetClause = work.match(
    /(?:[,;]\s*|\s+)(?:target(?:ing)?|goal|(?:to\s+)?(?:improve|lower|reduce|decrease|drop|raise|increase|boost|stabilize)|for)\s+([^,;]+)$/i,
  );
  const metricText = targetClause ? targetClause[1] : src;
  const dirText = targetClause ? targetClause[0] : src;
  if (targetClause) {
    const rawClause = targetClause[0].replace(/^[,;\s]+/, "").trim();
    hypothesis = rawClause.charAt(0).toUpperCase() + rawClause.slice(1);
    work = work.slice(0, targetClause.index).trim();
  }

  const pickMetric = (txt) => {
    const t = txt.toLowerCase();
    if (/\b(glucose|blood\s+sugar|glycemic|a1c|cgm)\b/.test(t)) return "glucose_mg_dl";
    if (/\b(sleep\s+quality|deep\s+sleep|restful)\b/.test(t)) return "sleep_quality";
    if (/\b(sleep|insomnia|rem)\b/.test(t)) return "sleep_hours";
    if (/\bdiastolic\b/.test(t)) return "bp_diastolic";
    if (/\b(bp|blood\s+pressure|systolic|hypertension)\b/.test(t)) return "bp_systolic";
    if (/\b(weight|lbs?|kg|body\s+fat)\b/.test(t)) return "weight_lb";
    if (/\b(energy|fatigue|slump)\b/.test(t)) return "energy";
    if (/\b(mood|focus|clarity)\b/.test(t)) return "mood";
    if (/\b(stress|cortisol|anxiety)\b/.test(t)) return "stress";
    if (/\b(active|steps|cardio|fitness|activity)\b/.test(t)) return "active_min";
    return "";
  };

  target_metric = pickMetric(metricText) || pickMetric(src) || "sleep_hours";
  if (/\b(lower|reduce|decrease|drop|cut|less)\b/i.test(dirText)) {
    target_direction = "lower";
  } else if (/\b(higher|increase|boost|raise|more)\b/i.test(dirText)) {
    target_direction = "higher";
  } else {
    target_direction = LOWER_IS_BETTER_METRICS.has(target_metric) ? "lower" : "higher";
  }

  // 3. Auto-detect rule inference
  const low = src.toLowerCase();
  let auto_detect_rule = "";
  if (/\bno\s+caffeine\b/.test(low) && /\b(1(?::00)?\s*pm|13(?::00)?)\b/.test(low)) {
    auto_detect_rule = "no_caffeine_after_13";
  } else if (/\bno\s+caffeine\b/.test(low) && /\b(2(?::00)?\s*pm|14(?::00)?)\b/.test(low)) {
    auto_detect_rule = "no_caffeine_after_14";
  } else if (/\b(no\s+alcohol|alcohol[\s-]free|dry\s+|zero\s+alcohol)\b/.test(low)) {
    auto_detect_rule = "no_alcohol";
  } else if (/\bwalk(?:ing)?\b/.test(low) && (/\b(2[5-9]|[3-9]\d)\s*(?:m|min|mins|minutes?)\b/.test(low) || /\bhalf\s*(?:an?\s*)?hour\b/.test(low))) {
    auto_detect_rule = "walk_30m";
  } else if (/\b(workout|exercise|run|jog|bike|cycling|active|cardio)\b/.test(low) && /\b(2[5-9]|[3-9]\d)\s*(?:m|min|mins|minutes?)\b/.test(low)) {
    auto_detect_rule = "activity_30m";
  } else if (/\bdinner\s+before\s+(?:7(?::30)?|19(?::30)?)\b/.test(low)) {
    auto_detect_rule = "dinner_before_1930";
  } else if (/\b1\d{2}\s*g\+?\s*protein\b|\bprotein\s*(?:>=?|over|at\s+least)?\s*1\d{2}\s*g\b/.test(low)) {
    auto_detect_rule = "protein_100g";
  } else if (/\bsodium\b/.test(low) && /\b(under|below|less|<|low)\b/.test(low)) {
    auto_detect_rule = "sodium_under_2300";
  } else if (/\b(7\+?\s*(?:h|hrs?|hours?)\s+sleep|sleep\s+(?:7|8)\+?\s*(?:h|hrs?|hours?))\b/.test(low)) {
    auto_detect_rule = "sleep_7h";
  }

  // 4. Clean title & rule text
  let status = /\b(proven|playbook|already\s+works)\b/i.test(low)
    ? "playbook"
    : /\b(idea|backlog|up\s+next|later)\b/i.test(low)
      ? "idea"
      : "testing";
  const cleanedCore = work
    .replace(/\b(proven\s+habit|playbook|experiment|trial|idea|backlog)\b/gi, " ")
    .replace(/^[\s,;:\-–—]+/g, "")
    .replace(/[\s,;:\-–—]+$/g, "")
    .replace(/\s+/g, " ")
    .trim();

  const title = (cleanedCore || src).slice(0, 140);
  const formattedTitle = title.charAt(0).toUpperCase() + title.slice(1);
  const rule_text = formattedTitle;

  if (!hypothesis && target_metric && METRIC_LABELS[target_metric]) {
    hypothesis = `Target: ${target_direction} ${METRIC_LABELS[target_metric]}`;
  }

  const outcome_lag_days = inferOutcomeLagDaysClient({
    target_metric,
    auto_detect_rule,
    title: formattedTitle,
    rule_text,
    hypothesis,
  });

  return {
    title: formattedTitle,
    rule_text,
    status,
    target_metric,
    target_direction,
    auto_detect_rule,
    outcome_lag_days,
    duration_days: duration_days ?? 14,
    hypothesis,
  };
}

async function apiJson(url, opts = {}) {
  const resp = await fetch(url, {
    credentials: "same-origin",
    ...opts,
    headers: tzHeaders({ "Content-Type": "application/json", ...(opts.headers || {}) }),
  });
  if (resp.status === 401) {
    showAuthGate();
    $("dev-login-wrap").hidden = !state.config.dev_bypass_enabled;
    initGoogleSignIn();
    throw new Error("Please sign in.");
  }
  if (!resp.ok) {
    const body = await resp.json().catch(() => ({}));
    throw new Error(body.detail || body.error || `Request failed (${resp.status})`);
  }
  return await resp.json();
}

function setText(id, txt) {
  const el = $(id);
  if (el) el.textContent = txt;
}

// ── Native <dialog> light-dismiss fallback & confirmation modal ──────────────

function initDialogClosedByFallback(dialog) {
  if (!dialog || "closedBy" in HTMLDialogElement.prototype || dialog.dataset.closedByFallback === "1") {
    return;
  }
  dialog.dataset.closedByFallback = "1";
  const isOutside = (e) => {
    const r = dialog.getBoundingClientRect();
    return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
  };
  let pressedOutside = false;
  dialog.addEventListener("pointerdown", (e) => {
    pressedOutside = isOutside(e);
  });
  dialog.addEventListener("pointerup", (e) => {
    if (pressedOutside && isOutside(e)) dialog.close("");
    pressedOutside = false;
  });
}

function initDialogFallbacks() {
  for (const dialog of document.querySelectorAll('dialog[closedby="any"]')) {
    initDialogClosedByFallback(dialog);
  }
  for (const dialog of document.querySelectorAll("dialog")) {
    dialog.addEventListener("close", () => {
      if (dialog.id !== "confirm-dialog") {
        dialog.returnValue = "";
      }
    });
  }
  for (const btn of document.querySelectorAll("[data-close-dialog]")) {
    btn.addEventListener("click", () => {
      const target = $(btn.dataset.closeDialog);
      if (target && target.open) target.close();
    });
  }
}

function confirmAction({
  title = "Confirm action",
  body = "",
  confirmLabel = "Confirm",
  cancelLabel = "Cancel",
  danger = false,
} = {}) {
  const dialog = $("confirm-dialog");
  if (!dialog) return Promise.resolve(false);
  initDialogClosedByFallback(dialog);

  $("confirm-dialog-title").textContent = title;
  $("confirm-dialog-body").textContent = body;
  const cancelBtn = $("confirm-dialog-cancel");
  const okBtn = $("confirm-dialog-ok");
  cancelBtn.textContent = cancelLabel;
  okBtn.textContent = confirmLabel;
  okBtn.classList.toggle("btn-danger", Boolean(danger));
  okBtn.classList.toggle("btn-primary", !danger);

  return new Promise((resolve) => {
    dialog.addEventListener(
      "close",
      () => {
        const confirmed = dialog.returnValue === "confirm";
        dialog.returnValue = "";
        resolve(confirmed);
      },
      { once: true },
    );
    dialog.showModal();
    cancelBtn.focus();
  });
}

// ── Allowlist-Aware Personal Suite Switcher (§2.5) ───────────────────────────

function initSuiteSwitcherFallbacks() {
  const btn = $("suite-switcher-btn");
  const pop = $("suite-switcher-popover");
  if (!btn || !pop || pop.dataset.suiteWired === "1") return;
  pop.dataset.suiteWired = "1";

  const positionFallback = () => {
    const r = btn.getBoundingClientRect();
    const popW = Math.min(260, window.innerWidth - 16);
    const left = Math.max(8, Math.min(r.left, window.innerWidth - popW - 8));
    const top = Math.min(r.bottom + 6, window.innerHeight - 120);
    pop.style.setProperty("--suite-pop-top", `${Math.round(top)}px`);
    pop.style.setProperty("--suite-pop-left", `${Math.round(left)}px`);
  };

  // Fallback 1: Firefox / browsers with Popover API but without CSS Anchor Positioning
  if (Object.hasOwn(HTMLElement.prototype, "popover")) {
    if (!CSS.supports("position-area: block-end")) {
      pop.addEventListener("toggle", (e) => {
        if (e.newState === "open") positionFallback();
      });
      window.addEventListener(
        "resize",
        () => {
          if (pop.matches(":popover-open")) positionFallback();
        },
        { passive: true },
      );
    }
    return;
  }

  // Fallback 2: Browsers without native Popover API (zero external dependencies)
  const setOpen = (open) => {
    pop.classList.toggle(":popover-open", open);
    btn.setAttribute("aria-expanded", open ? "true" : "false");
    if (open) positionFallback();
  };
  btn.addEventListener("click", (e) => {
    e.stopPropagation();
    setOpen(!pop.classList.contains(":popover-open"));
  });
  document.addEventListener("click", (e) => {
    if (pop.classList.contains(":popover-open") && !pop.contains(e.target) && e.target !== btn) {
      setOpen(false);
    }
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && pop.classList.contains(":popover-open")) {
      setOpen(false);
      btn.focus();
    }
  });
}

function closeSuiteSwitcherPopover() {
  const pop = $("suite-switcher-popover");
  if (!pop) return;
  if (typeof pop.hidePopover === "function") {
    try {
      if (pop.matches(":popover-open")) pop.hidePopover();
    } catch {
      /* ignore */
    }
  }
  pop.classList.remove(":popover-open");
  const btn = $("suite-switcher-btn");
  if (btn && !Object.hasOwn(HTMLElement.prototype, "popover")) {
    btn.setAttribute("aria-expanded", "false");
  }
}

function updateSuiteAccountUser(label = "") {
  const el = $("suite-account-user");
  if (!el) return;
  const text = String(label || "").trim();
  el.textContent = text;
  el.hidden = !text;
}

function renderSuiteSwitcher(suite, { allowMobileMenu = Boolean(state.user) } = {}) {
  const btn = $("suite-switcher-btn");
  const appsSection = $("suite-apps-section");
  const list = $("suite-app-list");
  const footer = $("suite-popover-footer");
  if (!btn || !list || !footer) return;

  initSuiteSwitcherFallbacks();

  const apps = Array.isArray(suite?.suite_apps) ? suite.suite_apps : [];
  const wakeOrigin = String(suite?.wake_origin || "").trim().replace(/\/+$/, "");
  const isAdmin = Boolean(suite?.is_admin);
  const hasSuiteLinks = Boolean(apps.length || wakeOrigin);

  list.replaceChildren();
  footer.replaceChildren();

  if (appsSection) appsSection.hidden = apps.length === 0;

  if (!hasSuiteLinks && !allowMobileMenu) {
    btn.hidden = true;
    btn.classList.remove("suite-switcher-mobile-only");
    return;
  }

  for (const app of apps) {
    const li = document.createElement("li");
    const a = document.createElement("a");
    a.className = "suite-app-link";
    a.href = app.url;
    if (app.current) a.setAttribute("aria-current", "page");

    const dot = document.createElement("span");
    dot.className = "suite-dot";
    dot.setAttribute("aria-hidden", "true");
    dot.style.setProperty("--dot-light", app.color_light || "#5c626b");
    dot.style.setProperty("--dot-dark", app.color_dark || "#9aa3b2");

    const name = document.createElement("span");
    name.className = "suite-app-name";
    name.textContent = app.name || app.key;

    a.append(dot, name);
    if (app.current) {
      const check = document.createElement("span");
      check.className = "suite-check";
      check.setAttribute("aria-hidden", "true");
      check.textContent = "✓";
      a.append(check);
    }
    li.append(a);
    list.append(li);
  }

  if (wakeOrigin) {
    const hubLink = document.createElement("a");
    hubLink.className = "suite-footer-link";
    hubLink.href = wakeOrigin;
    hubLink.textContent = "Wake Hub ↗";
    footer.append(hubLink);

    if (isAdmin) {
      const adminLink = document.createElement("a");
      adminLink.className = "suite-footer-link";
      adminLink.href = `${wakeOrigin}/admin`;
      adminLink.textContent = "Manage Allowlists ↗";
      footer.append(adminLink);
    }
    footer.hidden = false;
  } else {
    footer.hidden = true;
  }

  btn.classList.toggle("suite-switcher-mobile-only", !hasSuiteLinks);
  btn.hidden = false;
}

// ── Service Worker & Offline Queue ───────────────────────────────────────────

async function registerServiceWorker() {
  if ("serviceWorker" in navigator) {
    try {
      await navigator.serviceWorker.register("/sw.js", { scope: "/" });
    } catch {
      // Ignore SW registration failures on non-HTTPS dev
    }
  }
}

async function refreshOfflineQueueBanner() {
  const pending = await listPendingLogs();
  const banner = $("offline-queue-banner");
  const pill = $("offline-pill");
  if (!pending.length) {
    banner.hidden = true;
    pill.hidden = true;
    return;
  }
  pill.hidden = false;
  pill.textContent = `${pending.length} Queued`;
  banner.hidden = false;
  setText("offline-queue-title", `${pending.length} offline log${pending.length > 1 ? "s" : ""} waiting to sync`);
  setText("offline-queue-detail", "Saved safely on this device — will sync automatically when the server is awake.");
  const wakeLink = $("wake-server-link");
  if (state.config.wake_origin) {
    wakeLink.href = `${state.config.wake_origin}/?next=health`;
    wakeLink.hidden = false;
  } else {
    wakeLink.hidden = true;
  }
}

async function flushOfflineQueue(silent = false) {
  const pending = await listPendingLogs();
  if (!pending.length) return;
  const awake = await checkServerAwake(2500);
  if (!awake) {
    if (!silent) setText("omni-status", "Server is still asleep — queued items are safe locally.");
    return;
  }
  const btn = $("sync-queue-btn");
  if (btn) btn.disabled = true;
  try {
    const res = await apiJson("/api/omni-log/batch-sync", {
      method: "POST",
      body: JSON.stringify({ items: pending }),
    });
    let synced = 0;
    for (const r of res.results || []) {
      if (r.ok) {
        await removePendingLog(r.client_id);
        synced += 1;
      }
    }
    await refreshOfflineQueueBanner();
    if (synced > 0) {
      setText("omni-status", `Synced ${synced} queued log${synced > 1 ? "s" : ""}!`);
      await loadAllData();
    }
  } catch (err) {
    if (!silent) setText("omni-status", `Sync failed: ${err.message}`);
  } finally {
    if (btn) btn.disabled = false;
  }
}

// ── Auth ─────────────────────────────────────────────────────────────────────

function showAuthGate(errMsg = "") {
  closeSuiteSwitcherPopover();
  updateSuiteAccountUser("");
  state.user = null;
  state.suite = null;
  $("auth-view").hidden = false;
  $("app-shell").hidden = true;
  const errEl = $("auth-error");
  if (errMsg) {
    errEl.textContent = errMsg;
    errEl.hidden = false;
  } else {
    errEl.hidden = true;
  }
}

const darkSchemeMedia = window.matchMedia("(prefers-color-scheme: dark)");
let googleButtonInitialized = false;

function paintGoogleButton() {
  const slot = $("google-signin-slot");
  if (!slot || !window.google?.accounts?.id || $("auth-view").hidden) return;
  slot.replaceChildren();
  window.google.accounts.id.renderButton(slot, {
    theme: darkSchemeMedia.matches ? "filled_black" : "outline",
    size: "large",
    width: 300,
  });
}

darkSchemeMedia.addEventListener("change", () => {
  if (!$("auth-view").hidden) paintGoogleButton();
});

function initGoogleSignIn() {
  const cid = state.config.google_oauth_client_id;
  if (!cid) return;
  const tryInit = () => {
    if (!window.google?.accounts?.id) return false;
    if (!googleButtonInitialized) {
      window.google.accounts.id.initialize({
        client_id: cid,
        callback: async (resp) => {
          try {
            const authRes = await apiJson("/api/auth/google", {
              method: "POST",
              body: JSON.stringify({ credential: resp.credential }),
            });
            state.user = authRes.user || null;
            await bootstrapAuthenticated();
          } catch (err) {
            showAuthGate(err.message);
          }
        },
      });
      googleButtonInitialized = true;
    }
    paintGoogleButton();
    return true;
  };
  if (!tryInit()) {
    let attempts = 0;
    const timer = setInterval(() => {
      attempts += 1;
      if (tryInit() || attempts > 30) clearInterval(timer);
    }, 150);
  }
}

async function checkAuthAndBoot() {
  syncTimezoneCookie();
  try {
    const resp = await fetch("/api/auth/me", { credentials: "same-origin", headers: tzHeaders() });
    if (!resp.ok) throw new Error("offline");
    const data = await resp.json();
    state.config = data.config || {};
    if (data.authenticated && data.user) {
      state.user = data.user;
      state.suite = data.suite || null;
      await bootstrapAuthenticated();
      return;
    }
    state.suite = null;
    renderSuiteSwitcher(null);
    $("dev-login-wrap").hidden = !state.config.dev_bypass_enabled;
    showAuthGate();
    setTimeout(initGoogleSignIn, 250);
  } catch {
    // Host server might be asleep while PWA opened from home screen — show app shell in offline capture mode!
    $("auth-view").hidden = true;
    $("app-shell").hidden = false;
    setText("user-pill", "Offline Capture");
    updateSuiteAccountUser("Offline Capture");
    renderSuiteSwitcher(null, { allowMobileMenu: true });
    setText("omni-status", "Server unreachable/asleep — entries & screenshots will queue locally on this device.");
    await refreshOfflineQueueBanner();
  }
}

async function bootstrapAuthenticated() {
  $("auth-view").hidden = true;
  $("app-shell").hidden = false;
  if (!state.user || !state.suite) {
    try {
      const me = await apiJson("/api/auth/me");
      if (me.authenticated && me.user) {
        state.user = me.user;
        state.config = me.config || state.config;
        state.suite = me.suite || null;
      }
    } catch {
      // ignore
    }
  }
  renderSuiteSwitcher(state.suite);
  if (state.user) {
    const label = state.user.email || state.user.name || "Signed in";
    setText("user-pill", `${label} (${state.user.role || "member"})`);
    updateSuiteAccountUser(label);
  }
  await refreshOfflineQueueBanner();
  await flushOfflineQueue(true);
  await loadAllData();
  if (state.activeTab === "doctor") await loadDoctorSummary();
  await loadThreads();
}

// ── Data Loading ─────────────────────────────────────────────────────────────

function buildTimelineQueryParams(includeSearch = true) {
  const p = new URLSearchParams();
  p.set("limit", String(state.timelineLimit));
  if (state.timelineStart) p.set("start_date", state.timelineStart);
  if (state.timelineEnd) p.set("end_date", state.timelineEnd);
  if (includeSearch && state.timelineSearch.trim()) p.set("search", state.timelineSearch.trim());
  return p.toString();
}

async function loadTimelineOnly() {
  try {
    const [entRes, vitRes] = await Promise.all([
      apiJson(`/api/entries?${buildTimelineQueryParams(true)}`),
      apiJson(`/api/vitals?${buildTimelineQueryParams(false)}`),
    ]);
    state.entries = (entRes.entries || []).filter((e) => !pendingDeletes.has(`entry:${e.id}`));
    state.vitals = (vitRes.vitals || []).filter((v) => !pendingDeletes.has(`vital:${v.id}`));
    renderTimeline();
  } catch (err) {
    showToast(`Could not load timeline: ${err.message}`, { tone: "danger" });
  }
}

async function loadAllData() {
  try {
    const [dash, entRes, vitRes, medRes, labRes, revRes] = await Promise.all([
      apiJson(`/api/dashboard?days=${state.days}`),
      apiJson(`/api/entries?${buildTimelineQueryParams(true)}`),
      apiJson(`/api/vitals?${buildTimelineQueryParams(false)}`),
      apiJson("/api/meds"),
      apiJson("/api/labs"),
      apiJson("/api/weekly-reviews"),
    ]);
    if (dash?.interventions) {
      dash.interventions = dash.interventions.filter((i) => !pendingDeletes.has(`intervention:${i.id}`));
    }
    if (dash?.protocols) {
      dash.protocols = dash.protocols.filter((p) => !pendingDeletes.has(`protocol:${p.id}`));
    }
    state.dashboard = dash;
    state.protocols = dash?.protocols || [];
    state.entries = (entRes.entries || []).filter((e) => !pendingDeletes.has(`entry:${e.id}`));
    state.vitals = (vitRes.vitals || []).filter((v) => !pendingDeletes.has(`vital:${v.id}`));
    state.meds = (medRes.meds || []).filter((m) => !pendingDeletes.has(`med:${m.id}`));
    state.medEvents = medRes.recent_events || [];
    state.labs = (labRes.labs || []).filter((lb) => !pendingDeletes.has(`lab:${lb.id}`));
    state.reviews = revRes.reviews || [];
    renderAll();
  } catch (err) {
    setText("omni-status", err.message);
    showToast(`Failed to refresh health data: ${err.message}`, { tone: "danger" });
  }
}

async function loadDoctorSummary() {
  try {
    const doc = await apiJson("/api/doctor-summary?days=90");
    state.doctorSummary = doc;
    renderMarkdown($("doctor-summary-body"), doc.markdown || "");
  } catch (err) {
    setText("doctor-summary-body", `Could not load summary: ${err.message}`);
  }
}

// ── Rendering ────────────────────────────────────────────────────────────────

function renderAll() {
  const dash = state.dashboard;
  if (!dash) return;

  // Urgent BP banner
  const bpBanner = $("urgent-bp-banner");
  if (dash.urgent_bp) {
    setText("urgent-bp-text", dash.urgent_bp.message);
    bpBanner.hidden = false;
  } else {
    bpBanner.hidden = true;
  }

  // Sample banner & onboarding
  const prof = dash.profile || {};
  $("sample-banner").hidden = !prof.sample_seeded;
  const isEmpty = !state.entries.length && !state.vitals.length && !state.meds.length;
  $("empty-onboarding-card").hidden = !isEmpty;

  // Badges
  const revCount = dash.kpis?.needs_review_count || 0;
  const revBadge = $("badge-review");
  revBadge.textContent = String(revCount);
  revBadge.hidden = revCount === 0;

  const regCount = dash.kpis?.regression_count || 0;
  const regBadge = $("badge-regression");
  regBadge.textContent = String(regCount);
  regBadge.hidden = regCount === 0;

  renderRegressionWatch(dash.regression_alerts || []);
  renderFrequentChips(dash.frequent_entries || []);
  renderKpis(dash.kpis || {}, prof);
  renderDailyGuardrails(dash.kpis || {}, dash.interventions || [], isEmpty);
  renderDailyPlaybook(dash.interventions || []);
  renderMedStacks(dash.med_stacks || [], dash.prn_meds || []);
  renderCheckinPills(dash.today_checkin || {});
  renderTimeline();
  renderPlaybookTab(dash.interventions || [], state.protocols || []);
  renderTrendsTab(dash);
  renderMedsLabsProfile(prof);
}

function renderRegressionWatch(alerts) {
  const card = $("regression-watch-card");
  const list = $("regression-watch-list");
  list.replaceChildren();
  if (!alerts.length) {
    card.hidden = true;
    return;
  }
  card.hidden = false;
  for (const al of alerts) {
    const row = document.createElement("div");
    row.className = "regression-row";
    const left = document.createElement("div");
    left.className = "regression-copy";
    const strong = document.createElement("strong");
    strong.textContent = al.title;
    const msg = document.createElement("div");
    msg.className = "muted";
    msg.style.fontSize = "0.82rem";
    msg.textContent = al.message;
    left.append(strong, msg);

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn btn-ok btn-sm";
    btn.textContent = "Mark Done";
    btn.setAttribute("aria-label", `Mark "${al.title}" done today`);
    btn.addEventListener("click", () => toggleInterventionToday(al.intervention_id, "done"));
    row.append(left, btn);
    list.append(row);
  }
}

function formatQuickRepeatMeta(item) {
  const m = item?.metrics || {};
  if (m.kcal) return `~${Math.round(m.kcal)} kcal`;
  if (m.duration_min) return `${Math.round(m.duration_min)}m`;
  if (m.caffeine_mg) return `${Math.round(m.caffeine_mg)}mg`;
  if (m.std_drinks) return `${m.std_drinks} drk`;
  if (m.protein_g) return `${Math.round(m.protein_g)}g pro`;
  return "";
}

async function quickLogEntryAgain(template, triggerBtn = null) {
  if (!template?.title) return;
  if (triggerBtn) triggerBtn.disabled = true;
  try {
    const created = await apiJson("/api/entries", {
      method: "POST",
      body: JSON.stringify({
        entry_type: template.entry_type || "meal",
        title: template.title,
        meal_slot: template.meal_slot || "",
        tags: Array.isArray(template.tags) ? template.tags : [],
        metrics: template.metrics && typeof template.metrics === "object" ? template.metrics : {},
        local_date: localIsoDate(),
        occurred_at: localIsoDatetime(),
        confidence: "high",
        needs_review: false,
        notes: "",
      }),
    });
    await loadAllData();
    showToast(`Logged "${created.title}"`, {
      tone: "ok",
      durationMs: 5000,
      undoLabel: "Undo",
      onUndo: async () => {
        try {
          await apiJson(`/api/entries/${created.id}`, { method: "DELETE" });
          showToast(`Removed "${created.title}"`, { tone: "info" });
          await loadAllData();
        } catch (err) {
          showToast(`Could not undo: ${err.message}`, { tone: "danger" });
        }
      },
    });
  } catch (err) {
    showToast(`Could not log entry: ${err.message}`, { tone: "danger" });
  } finally {
    if (triggerBtn) triggerBtn.disabled = false;
  }
}

function renderFrequentChips(frequent) {
  const wrap = $("frequent-chips-wrap");
  const container = $("frequent-chips");
  if (!wrap || !container) return;
  container.replaceChildren();
  const list = Array.isArray(frequent) ? frequent : [];
  if (!list.length) {
    wrap.hidden = true;
    return;
  }
  wrap.hidden = false;
  for (const item of list) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "frequent-chip";
    btn.dataset.tlType = String(item.entry_type || "meal").toLowerCase();
    const metaTxt = formatQuickRepeatMeta(item);
    btn.title = `1-tap log "${item.title}"${metaTxt ? ` (${metaTxt})` : ""}${item.count > 1 ? ` · logged ${item.count}×` : ""}`;
    btn.setAttribute("aria-label", `Log ${item.title} again`);

    const dot = document.createElement("span");
    dot.className = "tl-type-dot";
    dot.setAttribute("aria-hidden", "true");

    const title = document.createElement("span");
    title.className = "frequent-chip-title";
    title.textContent = item.title;

    btn.append(dot, title);
    if (metaTxt) {
      const meta = document.createElement("span");
      meta.className = "frequent-chip-meta num";
      meta.textContent = metaTxt;
      btn.append(meta);
    }
    if (item.count >= 2) {
      const cnt = document.createElement("span");
      cnt.className = "frequent-chip-count num";
      cnt.textContent = `×${item.count}`;
      btn.append(cnt);
    }
    btn.addEventListener("click", () => quickLogEntryAgain(item, btn));
    container.append(btn);
  }
}

function formatSignedInt(n) {
  const num = Math.round(Number(n));
  if (num > 0) return `+${num}`;
  return String(num);
}

function renderKpis(kpis, prof) {
  const grid = $("today-kpis");
  grid.replaceChildren();

  const targetBpStr = `${prof.target_bp_sys || 120}/${prof.target_bp_dia || 80}`;
  let bpSub = `Target < ${targetBpStr} mmHg`;
  let bpSubTone = "";
  if (
    kpis.bp_sys_delta_7d_vs_30d !== null &&
    kpis.bp_sys_delta_7d_vs_30d !== undefined &&
    kpis.bp_dia_delta_7d_vs_30d !== null &&
    kpis.bp_dia_delta_7d_vs_30d !== undefined &&
    kpis.bp_sys_30d != null &&
    kpis.bp_dia_30d != null
  ) {
    const sDelta = kpis.bp_sys_delta_7d_vs_30d;
    const dDelta = kpis.bp_dia_delta_7d_vs_30d;
    if (sDelta === 0 && dDelta === 0) {
      bpSub = `Flat vs 30d (${kpis.bp_sys_30d}/${kpis.bp_dia_30d}) · Goal <${targetBpStr}`;
    } else {
      bpSub = `${formatSignedInt(sDelta)}/${formatSignedInt(dDelta)} vs 30d (${kpis.bp_sys_30d}/${kpis.bp_dia_30d}) · Goal <${targetBpStr}`;
      if (sDelta <= -2) bpSubTone = "text-ok";
      else if (sDelta >= 2) bpSubTone = "text-warm";
    }
  } else if (kpis.bp_sys_30d != null && kpis.bp_dia_30d != null) {
    bpSub = `30d avg ${kpis.bp_sys_30d}/${kpis.bp_dia_30d} · Goal <${targetBpStr}`;
  }

  const bpBadgeToneClass =
    kpis.bp_aha_tone === "danger" ? "pill-danger" : kpis.bp_aha_tone === "warn" ? "pill-warn" : "pill-ok";

  const items = [
    {
      label: "Weight (7d MA)",
      val: formatWeight(kpis.weight_ma7_lb ?? kpis.latest_weight_lb, prof),
      sub:
        kpis.weight_delta_7d_lb !== null && kpis.weight_delta_7d_lb !== undefined
          ? `${formatWeightDelta(kpis.weight_delta_7d_lb, prof)} vs prior wk`
          : "Log weight to track trend",
    },
    {
      label: "7d Avg BP",
      val: kpis.bp_sys_7d != null && kpis.bp_dia_7d != null ? `${kpis.bp_sys_7d}/${kpis.bp_dia_7d}` : "—",
      badge: kpis.bp_aha_stage
        ? {
            text: kpis.bp_aha_stage,
            cls: bpBadgeToneClass,
            title: "AHA/ACC blood pressure category based on 7-day average",
          }
        : null,
      sub: bpSub,
      subTone: bpSubTone,
    },
    {
      label: "7d Avg Sleep",
      val: kpis.sleep_7d_hrs != null ? `${kpis.sleep_7d_hrs} hrs` : "—",
      sub:
        kpis.sleep_delta_7d_hrs !== null && kpis.sleep_delta_7d_hrs !== undefined
          ? `${kpis.sleep_delta_7d_hrs > 0 ? "+" : ""}${kpis.sleep_delta_7d_hrs}h vs prior wk`
          : `Goal ${prof.target_sleep_hours || 7.5} hrs`,
    },
    {
      label: "7d Activity",
      val: `${kpis.active_7d_min || 0} min`,
      sub: `Today: ${kpis.today_active_min || 0} min`,
    },
    {
      label: "Today Ballpark",
      val: kpis.today_kcal_est ? `~${kpis.today_kcal_est} kcal` : "—",
      sub: `~${Math.round(kpis.today_protein_g || 0)}g pro · ~${Math.round(kpis.today_fiber_g || 0)}g fib · ~${kpis.today_sodium_mg || 0}mg Na`,
    },
    {
      label: "Active Habits",
      val: `${kpis.playbook_count || 0} active`,
      sub: `${kpis.testing_count || 0} testing · ${kpis.regression_count || 0} slipping`,
    },
  ];
  for (const it of items) {
    const card = document.createElement("div");
    card.className = "kpi-card";
    const lbl = document.createElement("div");
    lbl.className = "kpi-label";
    lbl.textContent = it.label;

    const valRow = document.createElement("div");
    valRow.className = "kpi-value-row";
    const val = document.createElement("div");
    val.className = "kpi-value";
    val.textContent = it.val;
    valRow.append(val);
    if (it.badge) {
      const b = document.createElement("span");
      b.className = `pill kpi-stage-pill ${it.badge.cls}`;
      b.textContent = it.badge.text;
      b.title = it.badge.title;
      valRow.append(b);
    }

    const sub = document.createElement("div");
    sub.className = `kpi-sub num${it.subTone ? ` ${it.subTone}` : ""}`;
    sub.textContent = it.sub;
    card.append(lbl, valRow, sub);
    grid.append(card);
  }
}

function renderDailyGuardrails(kpis, interventions, isEmpty) {
  const strip = $("daily-guardrails");
  if (!strip) return;
  strip.replaceChildren();
  if (isEmpty) {
    strip.hidden = true;
    return;
  }
  strip.hidden = false;

  const activeRules = new Set(
    (interventions || [])
      .filter((i) => i.status === "playbook" || i.status === "testing")
      .map((i) => i.auto_detect_rule)
      .filter(Boolean),
  );

  const pro = Math.round(Number(kpis.today_protein_g || 0));
  const fib = Math.round(Number(kpis.today_fiber_g || 0));
  const act = Math.round(Number(kpis.today_active_min || 0));
  const sod = Math.round(Number(kpis.today_sodium_mg || 0));
  const caf = Math.round(Number(kpis.today_caffeine_mg || 0));
  const drinks = Number(kpis.today_std_drinks || 0);
  const lateCaf = Boolean(kpis.today_late_caffeine_13);
  const highSodMeal = Boolean(kpis.today_has_high_sodium_meal);
  const highSodMealCount = Number(kpis.today_high_sodium_meal_count || (highSodMeal ? 1 : 0));

  const actGoal = activeRules.has("walk_30m") || activeRules.has("activity_30m") ? 25 : 30;
  const noAlcRule = activeRules.has("no_alcohol");
  const noLateCafRule = activeRules.has("no_caffeine_after_13");

  let sodTone = "ok";
  let sodNote = "";
  let sodNoteTone = "ok";
  if (sod >= 2300) {
    sodTone = "danger";
    sodNote = "Over limit";
    sodNoteTone = "danger";
  } else if (sod >= 1725) {
    sodTone = "warm";
    sodNote = "Nearing cap";
    sodNoteTone = "warm";
  } else if (sod === 0 && highSodMeal) {
    sodTone = "warm";
    sodNote = highSodMealCount > 1 ? `${highSodMealCount} high-Na meals` : "High-Na meal";
    sodNoteTone = "warm";
  } else if (sod > 0 && highSodMeal) {
    sodTone = "ok";
    sodNote = highSodMealCount > 1 ? `${highSodMealCount} high-Na meals` : "1 high-Na meal";
    sodNoteTone = "muted";
  }

  const items = [
    {
      label: "Protein",
      valText: `${pro} / 100g`,
      value: Math.min(pro, 100),
      max: 100,
      tone: pro >= 100 ? "ok" : "accent",
      note: pro >= 100 ? "Goal met" : activeRules.has("protein_100g") ? "Habit target" : "",
    },
    {
      label: "Fiber",
      valText: `${fib} / 30g`,
      value: Math.min(fib, 30),
      max: 30,
      tone: fib >= 28 ? "ok" : "accent",
      note: fib >= 28 ? "Goal met" : "",
    },
    {
      label: "Activity",
      valText: `${act} / ${actGoal}m`,
      value: Math.min(act, actGoal),
      max: actGoal,
      tone: act >= actGoal ? "ok" : "accent",
      note: act >= actGoal ? "Goal met" : "",
    },
    {
      label: "Sodium",
      valText: `${sod.toLocaleString()} / 2,300mg`,
      value: Math.min(sod, 2300),
      max: 2300,
      tone: sodTone,
      note: sodNote,
      noteTone: sodNoteTone,
    },
    {
      label: "Caffeine",
      valText: `${caf} / 400mg`,
      value: Math.min(caf, 400),
      max: 400,
      tone:
        caf >= 400 || (lateCaf && noLateCafRule)
          ? "danger"
          : caf >= 300 || lateCaf
            ? "warm"
            : "ok",
      note: lateCaf ? "After 1 PM" : caf >= 400 ? "Over cap" : "",
    },
    {
      label: "Alcohol",
      valText: noAlcRule ? `${drinks} / 0 drinks` : `${drinks} / 2 drinks`,
      value: noAlcRule ? (drinks > 0 ? 1 : 0) : Math.min(drinks, 2),
      max: noAlcRule ? 1 : 2,
      tone:
        drinks === 0
          ? "ok"
          : noAlcRule || drinks > 2
            ? "danger"
            : "warm",
      note: drinks === 0 ? "Dry today" : noAlcRule ? "Habit slip" : drinks > 2 ? "Over cap" : "",
    },
  ];

  for (const g of items) {
    const cell = document.createElement("div");
    cell.className = "guardrail-item";
    cell.dataset.tone = g.tone;

    const head = document.createElement("div");
    head.className = "guardrail-head";
    const lbl = document.createElement("span");
    lbl.className = "guardrail-label";
    lbl.textContent = g.label;
    const val = document.createElement("span");
    val.className = "guardrail-val num";
    val.textContent = g.valText;
    head.append(lbl, val);

    const prog = document.createElement("progress");
    prog.className = "guardrail-progress";
    prog.max = g.max;
    prog.value = g.value;
    prog.setAttribute("aria-label", `${g.label}: ${g.valText}${g.note ? ` (${g.note})` : ""}`);

    cell.append(head, prog);
    if (g.note) {
      const note = document.createElement("div");
      note.className = `guardrail-note guardrail-note-${g.noteTone || g.tone}`;
      note.textContent = g.note;
      cell.append(note);
    }
    strip.append(cell);
  }
}

const DOT_STATUS_WORDS = Object.freeze({
  done: "Done",
  missed: "Missed",
  partial: "Partial",
  on_track: "On track",
  pre_start: "Before start date",
  none: "Not logged",
});

function buildDots7d(dots, interventionId = "") {
  const wrap = document.createElement("div");
  wrap.className = "dots-7d";
  wrap.title = interventionId ? "Last 7 days adherence — tap any active day to toggle" : "Last 7 days adherence";
  const todayStr = state.dashboard?.today || localIsoDate();

  for (const d of dots || []) {
    const cur = d.status || "none";
    const isToday = d.date === todayStr;
    const wd = weekdayMetaForIso(d.date);
    const dayDesc = isToday ? "Today" : wd.short || d.date;
    const statusWord = DOT_STATUS_WORDS[cur] || cur;
    const sourceTag = d.source ? ` (${d.source})` : "";

    const col = document.createElement("div");
    col.className = `dot-day-col${isToday ? " is-today" : ""}`;

    if (cur === "pre_start") {
      const el = document.createElement("span");
      el.className = "dot-day pre_start";
      const tip = `${d.date} (${dayDesc}): Before start date`;
      el.title = tip;
      el.setAttribute("aria-label", tip);
      col.append(el);
    } else if (interventionId) {
      const btn = document.createElement("button");
      btn.type = "button";
      const nextStatus =
        cur === "done"
          ? "missed"
          : cur === "missed"
            ? d.source === "auto"
              ? "done"
              : "clear"
            : "done";
      const actionDesc = nextStatus === "clear" ? "clear override" : `mark ${nextStatus}`;
      btn.className = `dot-day dot-day-btn ${cur}${isToday ? " is-today" : ""}`;
      const tip = `${d.date} (${dayDesc}): ${statusWord}${sourceTag} — tap to ${actionDesc}`;
      btn.title = tip;
      btn.setAttribute("aria-label", tip);
      btn.addEventListener("click", () => toggleInterventionOnDate(interventionId, d.date, nextStatus));
      col.append(btn);
    } else {
      const el = document.createElement("span");
      el.className = `dot-day ${cur}${isToday ? " is-today" : ""}`;
      el.title = `${d.date} (${dayDesc}): ${statusWord}${sourceTag}`;
      col.append(el);
    }

    const lbl = document.createElement("span");
    lbl.className = "dot-day-lbl";
    lbl.setAttribute("aria-hidden", "true");
    lbl.textContent = isToday ? "Today" : wd.letter;
    col.append(lbl);
    wrap.append(col);
  }
  return wrap;
}

function buildTodayStatusBadge(iv) {
  const autoDesc =
    iv.auto_detect_rule && Object.hasOwn(AUTO_RULE_LABELS, iv.auto_detect_rule)
      ? AUTO_RULE_LABELS[iv.auto_detect_rule]
      : "today's logs";
  if (iv.today_status === "on_track") {
    const b = document.createElement("span");
    b.className = "pill pill-accent";
    b.textContent = "On track (Auto)";
    b.title = `Auto-rule (${autoDesc}) has no violations yet today — tap Done tonight to confirm.`;
    return b;
  }
  if (iv.today_source === "auto" && iv.today_status === "done") {
    const b = document.createElement("span");
    b.className = "pill";
    b.textContent = "Auto-detected";
    b.title = `Auto-detected as done (${autoDesc}).`;
    return b;
  }
  if (iv.today_source === "auto" && iv.today_status === "missed") {
    const b = document.createElement("span");
    b.className = "pill pill-warn";
    b.textContent = "Auto-flagged";
    b.title = `Flagged from today's logs (${autoDesc}) — tap Done to override if needed.`;
    return b;
  }
  return null;
}

function renderDailyPlaybook(interventions) {
  const list = $("daily-playbook-list");
  list.replaceChildren();
  const pinned = interventions.filter((i) => i.status === "playbook" || i.status === "testing");
  if (!pinned.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "No active habits or experiments yet. Ask the AI Advisor to suggest one!";
    list.append(p);
    return;
  }
  for (const iv of pinned) {
    const row = document.createElement("div");
    row.className = `playbook-item${iv.regression_alert ? " has-regression" : ""}`;

    const top = document.createElement("div");
    top.className = "habit-row-head";

    const titleWrap = document.createElement("div");
    titleWrap.className = "habit-row-title";
    const title = document.createElement("strong");
    title.textContent = iv.title;
    const badges = document.createElement("span");
    badges.className = "habit-row-badges";
    const badge = document.createElement("span");
    badge.className = `pill ${iv.status === "playbook" ? "pill-ok" : ""}`;
    badge.textContent = iv.status === "playbook" ? "Habit" : "Testing";
    badges.append(badge);
    const statusBadge = buildTodayStatusBadge(iv);
    if (statusBadge) badges.append(statusBadge);
    titleWrap.append(title, badges);

    const actions = document.createElement("div");
    actions.className = "row-inline habit-row-actions";
    const isDone = iv.today_status === "done";
    const isMissed = iv.today_status === "missed";
    const isManualDone = isDone && iv.today_source === "manual";
    const isManualMiss = isMissed && iv.today_source === "manual";

    const doneBtn = document.createElement("button");
    doneBtn.type = "button";
    doneBtn.className = isDone ? "btn btn-ok btn-sm" : "btn btn-sm";
    doneBtn.textContent = isDone ? "✓ Done" : "Done";
    doneBtn.title = isManualDone
      ? "Marked done manually — tap again to clear override"
      : iv.today_status === "on_track"
        ? "Confirm done for today"
        : "Mark done for today";
    doneBtn.addEventListener("click", () =>
      toggleInterventionToday(iv.id, isManualDone ? "clear" : "done"),
    );

    const missBtn = document.createElement("button");
    missBtn.type = "button";
    missBtn.className = isMissed ? "btn btn-danger btn-sm" : "btn btn-ghost btn-sm";
    missBtn.textContent = "Miss";
    missBtn.title = isManualMiss
      ? "Marked missed manually — tap again to clear override"
      : "Mark missed for today";
    missBtn.addEventListener("click", () =>
      toggleInterventionToday(iv.id, isManualMiss ? "clear" : "missed"),
    );
    actions.append(doneBtn, missBtn);
    top.append(titleWrap, actions);

    const meta = document.createElement("div");
    meta.className = "habit-meta-row";
    const leftMeta = document.createElement("div");
    leftMeta.className = "habit-meta-left";
    const ruleLine = document.createElement("span");
    ruleLine.className = "muted";
    ruleLine.style.fontSize = "0.8rem";
    ruleLine.textContent = iv.proven_effect_summary || iv.rule_text;
    const timingLine = document.createElement("span");
    timingLine.className = "habit-timing-line";
    timingLine.textContent = formatHabitTimingLine(iv);
    leftMeta.append(ruleLine, timingLine);

    const rightMeta = document.createElement("div");
    rightMeta.className = "habit-meta-right";
    const adhTxt = document.createElement("span");
    adhTxt.className = "muted num";
    adhTxt.style.fontSize = "0.78rem";
    adhTxt.textContent = `7d: ${iv.adherence_7d_done}/${iv.adherence_7d_total}`;
    rightMeta.append(buildDots7d(iv.recent_dots, iv.id), adhTxt);
    meta.append(leftMeta, rightMeta);

    row.append(top, meta);
    if (iv.regression_alert) {
      const warn = document.createElement("div");
      warn.className = "text-warm";
      warn.style.fontSize = "0.8rem";
      warn.textContent = `⚠ ${iv.regression_alert.message}`;
      row.append(warn);
    }
    list.append(row);
  }
}

async function logSingleMedTaken(med, slot, btn = null) {
  if (btn) btn.disabled = true;
  try {
    const ev = await apiJson("/api/med-events", {
      method: "POST",
      body: JSON.stringify({
        regimen_id: med.id,
        med_name: med.name,
        dose: med.dose || "",
        schedule_slot: slot || "morning",
        local_date: localIsoDate(),
        taken_at: localIsoDatetime(),
        status: "taken",
      }),
    });
    await loadAllData();
    showToast(`Logged ${med.name}${med.dose ? ` ${med.dose}` : ""}`, {
      tone: "ok",
      durationMs: 5000,
      undoLabel: "Undo",
      onUndo: async () => {
        try {
          await apiJson(`/api/med-events/${ev.id}`, { method: "DELETE" });
          showToast(`Undid ${med.name}`, { tone: "info" });
          await loadAllData();
        } catch (err) {
          showToast(`Could not undo: ${err.message}`, { tone: "danger" });
        }
      },
    });
  } catch (err) {
    showToast(`Could not log ${med.name}: ${err.message}`, { tone: "danger" });
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function undoSingleMedTaken(med, slot, eventId, btn = null) {
  if (!eventId) return;
  if (btn) btn.disabled = true;
  try {
    await apiJson(`/api/med-events/${eventId}`, { method: "DELETE" });
    await loadAllData();
    showToast(`Unchecked ${med.name}`, {
      tone: "info",
      durationMs: 5000,
      undoLabel: "Undo",
      onUndo: async () => {
        await logSingleMedTaken(med, slot);
      },
    });
  } catch (err) {
    showToast(`Could not undo ${med.name}: ${err.message}`, { tone: "danger" });
  } finally {
    if (btn) btn.disabled = false;
  }
}

function renderMedStacks(stacks, prnMeds = []) {
  const list = $("med-stacks-list");
  list.replaceChildren();
  const hasStacks = Array.isArray(stacks) && stacks.length > 0;
  const hasPrn = Array.isArray(prnMeds) && prnMeds.length > 0;
  if (!hasStacks && !hasPrn) {
    const p = document.createElement("p");
    p.className = "muted";
    p.style.fontSize = "0.85rem";
    p.textContent = "No recurring medications or supplements set up yet.";
    list.append(p);
    return;
  }

  for (const st of stacks || []) {
    const meds = Array.isArray(st.meds) ? st.meds : [];
    if (!meds.length) continue;

    const schedLabel = formatMedScheduleLabel(st.slot, st.schedule_day);
    const status = getMedScheduleStatus(st);
    const allTaken = st.taken_count >= st.total_count && st.total_count > 0;

    // 1-med stack: sleek single-line timeline-style row
    if (meds.length === 1) {
      const m = meds[0];
      const medLabel = `${m.name}${m.dose ? ` ${m.dose}` : ""}`.trim();
      const row = document.createElement("div");
      row.className = "med-stack-block med-stack-single";
      row.dataset.medStatus = status;

      const main = document.createElement("div");
      main.className = "med-row-main";
      main.append(createMedScheduleBadge(st.slot, st.schedule_day, status));

      const title = document.createElement("strong");
      title.className = "med-row-title";
      title.textContent = medLabel;
      main.append(title);

      const singleStatus = formatMedSingleStatus(st);
      if (singleStatus.text) {
        const statusEl = document.createElement("span");
        statusEl.className = `med-row-status${singleStatus.tone !== "muted" ? ` is-${singleStatus.tone}` : ""}`;
        statusEl.textContent = singleStatus.text;
        if (singleStatus.title) statusEl.title = singleStatus.title;
        main.append(statusEl);
      }

      const actions = document.createElement("div");
      actions.className = "med-row-actions";
      if (!m.taken) {
        const markBtn = document.createElement("button");
        markBtn.type = "button";
        markBtn.className = `btn btn-sm med-action-btn med-action-mark${st.due_today || st.overdue ? " is-due" : ""}`;
        markBtn.textContent = "Mark Taken";
        markBtn.setAttribute("aria-label", `Mark Taken: ${medLabel}`);
        markBtn.addEventListener("click", () => logSingleMedTaken(m, st.slot, markBtn));
        actions.append(markBtn);
      } else if (m.today_event_id) {
        const undoBtn = document.createElement("button");
        undoBtn.type = "button";
        undoBtn.className = "btn btn-ghost btn-sm med-action-btn med-action-undo";
        undoBtn.textContent = "Undo";
        undoBtn.setAttribute("aria-label", `Undo ${medLabel}`);
        undoBtn.title = `Undo ${medLabel}`;
        undoBtn.addEventListener("click", () => undoSingleMedTaken(m, st.slot, m.today_event_id, undoBtn));
        actions.append(undoBtn);
      }

      row.append(main, actions);
      list.append(row);
      continue;
    }

    // Multi-med stack (2+ meds): editorial header + compact rectangular toggle chips
    const block = document.createElement("div");
    block.className = "med-stack-block";
    block.dataset.medStatus = status;

    const head = document.createElement("div");
    head.className = "med-stack-head";

    const main = document.createElement("div");
    main.className = "med-row-main";
    main.append(createMedScheduleBadge(st.slot, st.schedule_day, status));

    const prog = formatMedStackProgress(st);
    const progEl = document.createElement("span");
    progEl.className = `med-stack-progress num${prog.tone !== "muted" ? ` is-${prog.tone}` : ""}`;
    progEl.textContent = prog.text;
    main.append(progEl);

    const actions = document.createElement("div");
    actions.className = "med-row-actions";
    if (!allTaken) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `btn btn-sm med-action-btn med-action-mark${st.due_today || st.overdue ? " is-due" : ""}`;
      const btnText = st.taken_count > 0 ? "Mark Rest" : "Mark All";
      btn.textContent = btnText;
      btn.setAttribute("aria-label", `${btnText} ${schedLabel}`);
      btn.addEventListener("click", async () => {
        btn.disabled = true;
        const alreadyIds = new Set(meds.map((m) => m.today_event_id).filter(Boolean));
        try {
          const res = await apiJson("/api/meds/log-stack", {
            method: "POST",
            body: JSON.stringify({
              schedule_slot: st.slot,
              schedule_day: st.schedule_day || "",
              local_date: localIsoDate(),
              taken_at: localIsoDatetime(),
            }),
          });
          const createdIds = (res.events || []).map((ev) => ev.id).filter((id) => id && !alreadyIds.has(id));
          await loadAllData();
          showToast(`Logged ${schedLabel}`, {
            tone: "ok",
            durationMs: 5000,
            undoLabel: createdIds.length ? "Undo" : undefined,
            onUndo: createdIds.length
              ? async () => {
                  try {
                    await Promise.all(createdIds.map((eid) => apiJson(`/api/med-events/${eid}`, { method: "DELETE" })));
                    showToast(`Undid ${schedLabel}`, { tone: "info" });
                    await loadAllData();
                  } catch (err) {
                    showToast(`Could not undo stack: ${err.message}`, { tone: "danger" });
                  }
                }
              : null,
          });
        } catch (err) {
          btn.disabled = false;
          showToast(`Could not log medications: ${err.message}`, { tone: "danger" });
        }
      });
      actions.append(btn);
    } else {
      const evIds = meds.map((m) => m.today_event_id).filter(Boolean);
      if (evIds.length) {
        const undoAllBtn = document.createElement("button");
        undoAllBtn.type = "button";
        undoAllBtn.className = "btn btn-ghost btn-sm med-action-btn med-action-undo";
        undoAllBtn.textContent = "Undo";
        undoAllBtn.setAttribute("aria-label", `Undo ${schedLabel}`);
        undoAllBtn.title = `Undo ${schedLabel}`;
        undoAllBtn.addEventListener("click", async () => {
          undoAllBtn.disabled = true;
          try {
            await Promise.all(evIds.map((eid) => apiJson(`/api/med-events/${eid}`, { method: "DELETE" })));
            await loadAllData();
            showToast(`Unchecked ${schedLabel}`, {
              tone: "info",
              durationMs: 5000,
              undoLabel: "Undo",
              onUndo: async () => {
                try {
                  await apiJson("/api/meds/log-stack", {
                    method: "POST",
                    body: JSON.stringify({
                      schedule_slot: st.slot,
                      schedule_day: st.schedule_day || "",
                      local_date: localIsoDate(),
                      taken_at: localIsoDatetime(),
                    }),
                  });
                  showToast(`Restored ${schedLabel}`, { tone: "ok" });
                  await loadAllData();
                } catch (err) {
                  showToast(`Could not restore stack: ${err.message}`, { tone: "danger" });
                }
              },
            });
          } catch (err) {
            undoAllBtn.disabled = false;
            showToast(`Could not undo stack: ${err.message}`, { tone: "danger" });
          }
        });
        actions.append(undoAllBtn);
      }
    }

    head.append(main, actions);
    block.append(head);

    // Per-med compact rectangular toggle chips
    const chips = document.createElement("div");
    chips.className = "med-chip-row";
    for (const m of meds) {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = `med-chip${m.taken ? " is-taken" : ""}`;
      chip.setAttribute("aria-pressed", String(Boolean(m.taken)));
      const lbl = `${m.name}${m.dose ? ` ${m.dose}` : ""}`.trim();
      chip.title = m.taken
        ? `${lbl} marked taken — click to undo`
        : `Click to mark ${lbl} taken`;
      if (m.taken) {
        const chk = document.createElement("span");
        chk.className = "med-chip-check";
        chk.setAttribute("aria-hidden", "true");
        chk.textContent = "✓";
        chip.append(chk);
      }
      const chipLabel = document.createElement("span");
      chipLabel.className = "med-chip-label";
      chipLabel.textContent = lbl;
      chip.append(chipLabel);
      chip.addEventListener("click", () => {
        if (m.taken && m.today_event_id) {
          undoSingleMedTaken(m, st.slot, m.today_event_id, chip);
        } else {
          logSingleMedTaken(m, st.slot, chip);
        }
      });
      chips.append(chip);
    }
    block.append(chips);
    list.append(block);
  }

  // PRN ("As Needed") medications in matching compact timeline-row style
  for (const pm of prnMeds || []) {
    const lbl = `${pm.name}${pm.dose ? ` ${pm.dose}` : ""}`.trim();
    const prnStatus = pm.today_count > 0 ? "taken" : "prn";
    const row = document.createElement("div");
    row.className = "med-stack-block med-stack-single med-prn-row";
    row.dataset.medStatus = prnStatus;

    const main = document.createElement("div");
    main.className = "med-row-main";
    main.append(createMedScheduleBadge("prn", "", prnStatus));

    const title = document.createElement("strong");
    title.className = "med-row-title";
    title.textContent = lbl;
    main.append(title);

    if (pm.today_count > 0) {
      const statusEl = document.createElement("span");
      statusEl.className = "med-row-status is-ok num";
      statusEl.textContent = `Logged ${pm.today_count}× today`;
      if (pm.latest_today_time) {
        statusEl.title = `Last logged today at ${pm.latest_today_time}`;
      }
      main.append(statusEl);
    }

    const actions = document.createElement("div");
    actions.className = "med-row-actions";

    const logBtn = document.createElement("button");
    logBtn.type = "button";
    logBtn.className = "btn btn-sm med-action-btn med-action-mark";
    logBtn.setAttribute("aria-label", `Log ${lbl}`);
    logBtn.title = pm.latest_today_time
      ? `Log another dose of ${lbl} (last today at ${pm.latest_today_time})`
      : `Log dose of ${lbl}`;
    const plus = document.createElement("span");
    plus.setAttribute("aria-hidden", "true");
    plus.textContent = "+ ";
    logBtn.append(plus, document.createTextNode("Log"));
    logBtn.addEventListener("click", () => logSingleMedTaken(pm, "prn", logBtn));
    actions.append(logBtn);

    if (pm.today_count > 0 && pm.latest_today_event_id) {
      const undoBtn = document.createElement("button");
      undoBtn.type = "button";
      undoBtn.className = "btn btn-ghost btn-sm med-action-btn med-action-undo";
      undoBtn.textContent = "Undo";
      undoBtn.setAttribute("aria-label", `Undo latest ${pm.name} dose`);
      undoBtn.title = `Undo latest ${pm.name} dose`;
      undoBtn.addEventListener("click", () => undoSingleMedTaken(pm, "prn", pm.latest_today_event_id, undoBtn));
      actions.append(undoBtn);
    }

    row.append(main, actions);
    list.append(row);
  }
}

function renderCheckinPills(todayCheckin) {
  for (const group of document.querySelectorAll(".rating-pills[data-checkin-field]")) {
    const field = group.dataset.checkinField;
    const val = todayCheckin[field];
    for (const btn of group.querySelectorAll("button")) {
      btn.setAttribute("aria-pressed", String(Number(btn.dataset.val) === Math.round(Number(val || 0))));
    }
  }
}

function prevIsoDateStr(isoDate) {
  if (!isoDate || isoDate.length < 10) return "";
  const [y, m, d] = isoDate.slice(0, 10).split("-").map(Number);
  const dt = new Date(y, m - 1, d);
  if (Number.isNaN(dt.getTime())) return "";
  dt.setDate(dt.getDate() - 1);
  return `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, "0")}-${String(dt.getDate()).padStart(2, "0")}`;
}

function formatDayGroupHeading(isoDate) {
  if (!isoDate || isoDate.length < 10) return isoDate || "Unknown Date";
  const ds = isoDate.slice(0, 10);
  const [y, m, d] = ds.split("-").map(Number);
  const dt = new Date(y, m - 1, d);
  if (Number.isNaN(dt.getTime())) return ds;
  const nice = dt.toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" });
  const today = localIsoDate();
  if (ds === today) return `Today · ${nice}`;
  if (ds === prevIsoDateStr(today)) return `Yesterday · ${nice}`;
  return nice;
}

function formatTimelineShortTime(rawTs) {
  const s = String(rawTs || "").trim();
  const idx = s.indexOf("T");
  if (idx === -1 || s.length < idx + 6) return "";
  const hh = Number(s.slice(idx + 1, idx + 3));
  const mm = s.slice(idx + 4, idx + 6);
  if (Number.isNaN(hh)) return s.slice(idx + 1, idx + 6);
  const ampm = hh >= 12 ? "PM" : "AM";
  const h12 = hh % 12 || 12;
  return `${h12}:${mm} ${ampm}`;
}

function buildDayRollupSummary(dayDate, dayItems, seriesByDate, prof) {
  const rec = seriesByDate.get(dayDate);
  const bits = [];
  if (rec) {
    if (rec.sleep_hours != null) bits.push(`${Number(Number(rec.sleep_hours).toFixed(1))}h sleep`);
    if (rec.bp_systolic != null && rec.bp_diastolic != null) {
      bits.push(`${Math.round(rec.bp_systolic)}/${Math.round(rec.bp_diastolic)}`);
    }
    if (rec.weight_lb != null) bits.push(formatWeight(rec.weight_lb, prof));
    if (rec.kcal_est > 0) bits.push(`~${Math.round(rec.kcal_est).toLocaleString()} kcal`);
    if (rec.active_min > 0) bits.push(`${Math.round(rec.active_min)}m active`);
  } else {
    let kcal = 0;
    let act = 0;
    let sleepHrs = null;
    let bpSys = null;
    let bpDia = null;
    for (const it of dayItems || []) {
      if (it.kind === "entry") {
        const m = it.data.metrics || {};
        if (m.kcal) kcal += Number(m.kcal);
        if (it.data.entry_type === "activity" && m.duration_min) act += Number(m.duration_min);
      } else if (it.kind === "vital") {
        if (it.data.vital_type === "sleep" && it.data.sleep_hours != null && sleepHrs === null) {
          sleepHrs = Number(it.data.sleep_hours);
        }
        if (it.data.vital_type === "bp" && it.data.systolic != null && it.data.diastolic != null && bpSys === null) {
          bpSys = Math.round(Number(it.data.systolic));
          bpDia = Math.round(Number(it.data.diastolic));
        }
      }
    }
    if (sleepHrs !== null) bits.push(`${Number(sleepHrs.toFixed(1))}h sleep`);
    if (bpSys !== null && bpDia !== null) bits.push(`${bpSys}/${bpDia}`);
    if (kcal > 0) bits.push(`~${Math.round(kcal).toLocaleString()} kcal`);
    if (act > 0) bits.push(`${Math.round(act)}m active`);
  }
  return bits.join(" · ");
}

function buildSymptomTriggerFlags(dayDate, seriesByDate) {
  const dayRec = seriesByDate.get(dayDate);
  const prevRec = seriesByDate.get(prevIsoDateStr(dayDate));
  if (!dayRec && !prevRec) return [];
  const flags = [];
  if (dayRec?.sleep_hours != null && Number(dayRec.sleep_hours) < 6.5) {
    flags.push(`Sleep ${Number(Number(dayRec.sleep_hours).toFixed(1))}h`);
  }
  if (dayRec?.late_caffeine_13 || prevRec?.late_caffeine_13) {
    flags.push("Late caf");
  } else if ((dayRec?.caffeine_mg || 0) >= 300) {
    flags.push(`${Math.round(dayRec.caffeine_mg)}mg caf`);
  }
  if (dayRec?.high_sodium_day || prevRec?.high_sodium_day) {
    flags.push("High Na");
  }
  if (dayRec?.had_alcohol || prevRec?.had_alcohol) {
    const d = Math.max(Number(dayRec?.std_drinks || 0), Number(prevRec?.std_drinks || 0));
    flags.push(d > 0 ? `Alcohol ${d} drk` : "Alcohol");
  }
  if (prevRec?.late_dinner || dayRec?.late_dinner) {
    flags.push("Late dinner");
  }
  const peakStress = Math.max(Number(dayRec?.stress || 0), Number(prevRec?.stress || 0));
  if (peakStress >= 4) {
    flags.push(`Stress ${Math.round(peakStress)}/5`);
  }
  if (dayRec?.bp_systolic != null && dayRec?.bp_diastolic != null && (dayRec.bp_systolic >= 135 || dayRec.bp_diastolic >= 85)) {
    flags.push(`BP ${Math.round(dayRec.bp_systolic)}/${Math.round(dayRec.bp_diastolic)}`);
  }
  return flags;
}

function renderTimeline() {
  const list = $("timeline-list");
  list.replaceChildren();
  const filt = state.timelineFilter;
  const searchQ = state.timelineSearch.trim().toLowerCase();
  const prof = currentProfile();

  const clearBtn = $("timeline-clear-filters-btn");
  if (clearBtn) {
    clearBtn.hidden = !(searchQ || state.timelineStart || state.timelineEnd);
  }

  const combined = [];
  for (const e of state.entries) {
    if (pendingDeletes.has(`entry:${e.id}`)) continue;
    combined.push({ kind: "entry", sortKey: e.occurred_at || e.local_date, data: e });
  }
  for (const v of state.vitals) {
    if (v.vital_type === "checkin" || pendingDeletes.has(`vital:${v.id}`)) continue;
    if (searchQ) {
      const weightText = v.weight_lb != null ? formatWeight(v.weight_lb, prof) : "";
      const hay = `${v.vital_type} ${v.weight_lb ?? ""} ${weightText} ${v.systolic ?? ""}/${v.diastolic ?? ""} ${v.pulse ?? ""} ${v.sleep_hours ?? ""} ${v.notes || ""} ${v.local_date || ""}`.toLowerCase();
      if (!hay.includes(searchQ)) continue;
    }
    combined.push({ kind: "vital", sortKey: v.recorded_at || v.local_date, data: v });
  }
  combined.sort((a, b) => String(b.sortKey).localeCompare(String(a.sortKey)));

  const filtered = combined.filter((item) => {
    if (filt === "all") return true;
    if (filt === "vitals") return item.kind === "vital";
    if (filt === "needs_review") return Boolean(item.data.needs_review);
    if (filt === "caffeine_alcohol") {
      return item.kind === "entry" && (item.data.entry_type === "caffeine" || item.data.entry_type === "alcohol");
    }
    return item.kind === "entry" && item.data.entry_type === filt;
  });

  const footer = $("timeline-footer");
  const countLbl = $("timeline-count-label");
  const moreBtn = $("timeline-load-more-btn");

  if (!filtered.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = searchQ || state.timelineStart || state.timelineEnd ? "No entries match your search/date filter." : "No matching entries yet.";
    list.append(p);
    if (footer) footer.hidden = true;
    return;
  }

  const seriesByDate = new Map();
  for (const d of state.dashboard?.series || []) {
    if (d?.date) seriesByDate.set(String(d.date).slice(0, 10), d);
  }

  const visibleItems = filtered.slice(0, state.timelineVisible);
  const grouped = [];
  const groupByDate = new Map();
  for (const item of visibleItems) {
    const dayDate = String(item.data.local_date || item.sortKey || "").slice(0, 10);
    let grp = groupByDate.get(dayDate);
    if (!grp) {
      grp = { date: dayDate, items: [] };
      groupByDate.set(dayDate, grp);
      grouped.push(grp);
    }
    grp.items.push(item);
  }

  for (const grp of grouped) {
    const section = document.createElement("section");
    section.className = "tl-day-group";
    section.setAttribute("aria-label", formatDayGroupHeading(grp.date));

    const header = document.createElement("header");
    header.className = "tl-day-header";
    const dayTitle = document.createElement("span");
    dayTitle.className = "tl-day-title";
    dayTitle.textContent = formatDayGroupHeading(grp.date);
    dayTitle.title = grp.date;
    header.append(dayTitle);

    const rollupTxt = buildDayRollupSummary(grp.date, grp.items, seriesByDate, prof);
    if (rollupTxt) {
      const rollup = document.createElement("span");
      rollup.className = "tl-day-rollup num";
      rollup.textContent = rollupTxt;
      header.append(rollup);
    }
    section.append(header);

    const rowsWrap = document.createElement("div");
    rowsWrap.className = "tl-day-rows";

    for (const item of grp.items) {
      const row = document.createElement("div");
      row.className = "timeline-row";

      if (item.kind === "entry") {
        const e = item.data;
        const left = document.createElement("div");
        left.className = "row-inline timeline-head";
        const typePill = createTimelineTypeBadge(e.entry_type, "entry");
        const title = document.createElement("strong");
        title.textContent = e.title;
        left.append(typePill, title);
        const shortTime = formatTimelineShortTime(e.occurred_at);
        if (shortTime) {
          const when = document.createElement("span");
          when.className = "muted num timeline-time";
          when.textContent = shortTime;
          when.title = (e.occurred_at || e.local_date).replace("T", " ");
          left.append(when);
        }
        if (e.needs_review) {
          const nr = document.createElement("span");
          nr.className = "pill pill-warn";
          nr.textContent = "Needs Review";
          left.append(nr);
        }

        const actions = document.createElement("div");
        actions.className = "row-inline timeline-actions";
        if (e.needs_review) {
          const approveBtn = document.createElement("button");
          approveBtn.type = "button";
          approveBtn.className = "btn btn-ok btn-sm";
          approveBtn.textContent = "✓ Approve";
          approveBtn.addEventListener("click", async () => {
            approveBtn.disabled = true;
            try {
              await apiJson(`/api/entries/${e.id}`, {
                method: "PATCH",
                body: JSON.stringify({ needs_review: false }),
              });
              showToast(`Approved "${e.title}"`, { tone: "ok" });
              await loadAllData();
            } catch (err) {
              approveBtn.disabled = false;
              showToast(`Could not approve entry: ${err.message}`, { tone: "danger" });
            }
          });
          actions.append(approveBtn);
        }

        const againBtn = document.createElement("button");
        againBtn.type = "button";
        againBtn.className = "btn btn-ghost btn-sm";
        againBtn.textContent = "Again";
        againBtn.title = `Log "${e.title}" again right now`;
        againBtn.addEventListener("click", () => quickLogEntryAgain(e, againBtn));

        const editBtn = document.createElement("button");
        editBtn.type = "button";
        editBtn.className = "btn btn-ghost btn-sm";
        editBtn.textContent = "Edit";
        editBtn.addEventListener("click", () => openEditEntryDialog(e));

        const delBtn = document.createElement("button");
        delBtn.type = "button";
        delBtn.className = "btn btn-ghost btn-sm text-danger";
        delBtn.textContent = "Delete";
        delBtn.addEventListener("click", () => {
          const snapshot = e;
          scheduleUndoableDelete({
            key: `entry:${e.id}`,
            label: `"${e.title}"`,
            deleteUrl: `/api/entries/${e.id}`,
            removeLocal: () => {
              state.entries = state.entries.filter((x) => x.id !== e.id);
              renderTimeline();
            },
            restoreLocal: () => {
              if (!state.entries.some((x) => x.id === snapshot.id)) {
                state.entries = [snapshot, ...state.entries];
              }
              renderTimeline();
            },
            onCommitted: () => loadAllData(),
          });
        });
        actions.append(againBtn, editBtn, delBtn);
        row.append(left, actions);

        // Metrics & tags line
        const m = e.metrics || {};
        const metricBits = [];
        if (m.kcal) metricBits.push(`~${Math.round(m.kcal)} kcal`);
        if (m.protein_g) metricBits.push(`~${Math.round(m.protein_g)}g protein`);
        if (m.fiber_g) metricBits.push(`~${Math.round(m.fiber_g)}g fiber`);
        if (m.sodium_mg) metricBits.push(`~${Math.round(m.sodium_mg)}mg sodium`);
        if (m.duration_min) metricBits.push(`${Math.round(m.duration_min)} min`);
        if (m.distance_mi) metricBits.push(formatDistance(m.distance_mi, prof));
        if (m.active_kcal) metricBits.push(`${Math.round(m.active_kcal)} active kcal`);
        if (m.avg_hr) metricBits.push(`${Math.round(m.avg_hr)} avg HR`);
        if (m.caffeine_mg) metricBits.push(`~${Math.round(m.caffeine_mg)} mg caffeine`);
        if (m.std_drinks) {
          const drinks = Number(m.std_drinks);
          metricBits.push(`${m.std_drinks} ${drinks === 1 ? "std drink" : "std drinks"}`);
        }
        if (m.severity_1_5) metricBits.push(`severity ${m.severity_1_5}/5`);

        const cleanTags = formatTimelineTags(e.tags, e.entry_type);
        if (metricBits.length || cleanTags.length) {
          const sub = document.createElement("div");
          sub.className = "timeline-sub";
          if (metricBits.length) {
            const mEl = document.createElement("span");
            mEl.className = "timeline-metrics num";
            mEl.textContent = metricBits.join(" · ");
            sub.append(mEl);
          }
          if (cleanTags.length) {
            const tagsEl = document.createElement("span");
            tagsEl.className = "timeline-tags";
            tagsEl.textContent = cleanTags.join(" · ");
            sub.append(tagsEl);
          }
          row.append(sub);
        }

        if ((e.notes || "").trim()) {
          const noteEl = document.createElement("div");
          noteEl.className = "timeline-note";
          noteEl.textContent = e.notes.trim();
          row.append(noteEl);
        }

        if (e.entry_type === "symptom") {
          const triggers = buildSymptomTriggerFlags(grp.date, seriesByDate);
          const ctx = document.createElement("div");
          ctx.className = "tl-symptom-context";
          const ctxText = document.createElement("span");
          ctxText.className = "tl-trigger-summary num";
          ctxText.textContent = triggers.length
            ? `24h context: ${triggers.join(" · ")}`
            : "24h context: no high-risk flags logged";
          const analyzeBtn = document.createElement("button");
          analyzeBtn.type = "button";
          analyzeBtn.className = "btn btn-ghost btn-sm";
          analyzeBtn.textContent = "Analyze triggers →";
          analyzeBtn.addEventListener("click", () => {
            openAdvisorWithPrompt(
              `Analyze potential triggers for my symptom "${e.title}" on ${grp.date}${m.severity_1_5 ? ` (severity ${m.severity_1_5}/5)` : ""}${triggers.length ? ` (24h context: ${triggers.join(", ")})` : ""}. Check my meals, caffeine, sodium, alcohol, sleep, meds, and stress over the 24–48 hours before every occurrence of this symptom in Python.`,
            );
          });
          ctx.append(ctxText, analyzeBtn);
          row.append(ctx);
        }
      } else {
        const v = item.data;
        const left = document.createElement("div");
        left.className = "row-inline timeline-head";
        const pill = createTimelineTypeBadge(v.vital_type, "vital");
        const summary = document.createElement("strong");
        summary.className = "num";
        if (v.vital_type === "weight") {
          summary.textContent = `${formatWeight(v.weight_lb, prof)}${v.body_fat_pct ? ` (${v.body_fat_pct}% BF)` : ""}`;
        } else if (v.vital_type === "bp") {
          summary.textContent = formatBpReading(v.systolic, v.diastolic, v.pulse);
        } else if (v.vital_type === "sleep") {
          summary.textContent = formatSleepSummary(v);
        }
        left.append(pill, summary);
        const shortTime = formatTimelineShortTime(v.recorded_at);
        if (shortTime) {
          const when = document.createElement("span");
          when.className = "muted num timeline-time";
          when.textContent = shortTime;
          when.title = (v.recorded_at || v.local_date).replace("T", " ");
          left.append(when);
        }
        if (v.needs_review) {
          const nr = document.createElement("span");
          nr.className = "pill pill-warn";
          nr.textContent = "Needs Review";
          left.append(nr);
        }

        const actions = document.createElement("div");
        actions.className = "row-inline timeline-actions";
        const editBtn = document.createElement("button");
        editBtn.type = "button";
        editBtn.className = "btn btn-ghost btn-sm";
        editBtn.textContent = "Edit";
        editBtn.addEventListener("click", () => openEditVitalDialog(v));

        const delBtn = document.createElement("button");
        delBtn.type = "button";
        delBtn.className = "btn btn-ghost btn-sm text-danger";
        delBtn.textContent = "Delete";
        delBtn.addEventListener("click", () => {
          const snapshot = v;
          scheduleUndoableDelete({
            key: `vital:${v.id}`,
            label: `${formatTimelineTypeLabel(v.vital_type)} (${v.local_date})`,
            deleteUrl: `/api/vitals/${v.id}`,
            removeLocal: () => {
              state.vitals = state.vitals.filter((x) => x.id !== v.id);
              renderTimeline();
            },
            restoreLocal: () => {
              if (!state.vitals.some((x) => x.id === snapshot.id)) {
                state.vitals = [snapshot, ...state.vitals];
              }
              renderTimeline();
            },
            onCommitted: () => loadAllData(),
          });
        });
        actions.append(editBtn, delBtn);
        row.append(left, actions);

        if ((v.notes || "").trim()) {
          const noteEl = document.createElement("div");
          noteEl.className = "timeline-note";
          noteEl.textContent = v.notes.trim();
          row.append(noteEl);
        }
      }
      rowsWrap.append(row);
    }
    section.append(rowsWrap);
    list.append(section);
  }

  const canLoadMoreServer =
    (state.entries.length >= state.timelineLimit || state.vitals.length >= state.timelineLimit) &&
    state.timelineLimit < 1000;
  const hasMore = filtered.length > visibleItems.length || canLoadMoreServer;
  if (footer && countLbl && moreBtn) {
    countLbl.textContent = `Showing ${visibleItems.length} of ${filtered.length}${canLoadMoreServer ? "+" : ""} items`;
    moreBtn.hidden = !hasMore;
    footer.hidden = filtered.length <= 60 && !hasMore;
  }
}

function renderPlaybookTab(interventions, protocols = state.protocols || []) {
  const activeEl = $("playbook-active-list");
  const testEl = $("playbook-testing-list");
  const ideasEl = $("playbook-ideas-list");
  const archEl = $("playbook-archived-list");
  activeEl.replaceChildren();
  testEl.replaceChildren();
  if (ideasEl) ideasEl.replaceChildren();
  archEl.replaceChildren();

  const playbook = interventions.filter((i) => i.status === "playbook");
  const testing = interventions.filter((i) => i.status === "testing");
  const ideas = interventions.filter((i) => i.status === "idea");
  const archived = interventions.filter((i) => i.status === "archived" || i.status === "paused");

  if (!playbook.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "No proven habits yet. When an experiment works, click 'Keep as Habit' to track it permanently.";
    activeEl.append(p);
  }
  for (const iv of playbook) {
    const card = document.createElement("div");
    card.className = `exp-card${iv.regression_alert ? " has-regression" : ""}`;

    const top = document.createElement("div");
    top.className = "row-between";
    const left = document.createElement("div");
    const titleRow = document.createElement("div");
    titleRow.className = "row-inline";
    const h = document.createElement("strong");
    h.textContent = iv.title;
    titleRow.append(h);
    const stBadge = buildTodayStatusBadge(iv);
    if (stBadge) titleRow.append(stBadge);
    const rule = document.createElement("div");
    rule.className = "muted";
    rule.style.fontSize = "0.84rem";
    rule.textContent = iv.rule_text;
    const timing = document.createElement("div");
    timing.className = "habit-timing-line";
    timing.textContent = formatHabitTimingLine(iv);
    left.append(titleRow, rule, timing);

    const actions = document.createElement("div");
    actions.className = "row-inline";
    const isManualDone = iv.today_status === "done" && iv.today_source === "manual";
    const doneBtn = document.createElement("button");
    doneBtn.type = "button";
    doneBtn.className = iv.today_status === "done" ? "btn btn-ok btn-sm" : "btn btn-sm";
    doneBtn.textContent = iv.today_status === "done" ? "✓ Done Today" : "Mark Done";
    doneBtn.addEventListener("click", () =>
      toggleInterventionToday(iv.id, isManualDone ? "clear" : "done"),
    );

    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "btn btn-ghost btn-sm";
    editBtn.textContent = "Edit";
    editBtn.addEventListener("click", () => openEditInterventionDialog(iv));

    const pauseBtn = document.createElement("button");
    pauseBtn.type = "button";
    pauseBtn.className = "btn btn-ghost btn-sm";
    pauseBtn.textContent = "Pause";
    pauseBtn.addEventListener("click", async () => {
      try {
        await apiJson(`/api/interventions/${iv.id}`, { method: "PATCH", body: JSON.stringify({ status: "paused" }) });
        showToast(`Paused "${iv.title}"`, { tone: "info" });
        await loadAllData();
      } catch (err) {
        showToast(`Could not pause habit: ${err.message}`, { tone: "danger" });
      }
    });
    actions.append(doneBtn, editBtn, pauseBtn);
    top.append(left, actions);

    const stats = document.createElement("div");
    stats.className = "habit-meta-row";
    const pills = document.createElement("div");
    pills.className = "row-inline";
    if (iv.proven_effect_summary) {
      const p1 = document.createElement("span");
      p1.className = "pill pill-ok pill-wrap";
      p1.textContent = iv.proven_effect_summary;
      pills.append(p1);
    }
    const p2 = document.createElement("span");
    p2.className = "muted num";
    p2.style.fontSize = "0.78rem";
    p2.textContent = `7d: ${iv.adherence_7d_done}/${iv.adherence_7d_total} · 30d: ${iv.adherence_30d_done}/${iv.adherence_30d_total} · Streak: ${iv.streak_days}d`;
    pills.append(p2);
    stats.append(pills, buildDots7d(iv.recent_dots, iv.id));

    card.append(top, stats);
    if (iv.regression_alert) {
      const warn = document.createElement("div");
      warn.className = "text-warm strong";
      warn.style.fontSize = "0.84rem";
      warn.textContent = `⚠ Regression Watch: ${iv.regression_alert.message}`;
      card.append(warn);
    }
    activeEl.append(card);
  }

  if (!testing.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "No active experiments running right now.";
    testEl.append(p);
  }
  for (const iv of testing) {
    const card = document.createElement("div");
    card.className = "exp-card";

    const top = document.createElement("div");
    top.className = "row-between";
    const left = document.createElement("div");
    const titleRow = document.createElement("div");
    titleRow.className = "row-inline";
    const h = document.createElement("strong");
    h.textContent = iv.title;
    titleRow.append(h);
    const stBadge = buildTodayStatusBadge(iv);
    if (stBadge) titleRow.append(stBadge);
    const sub = document.createElement("div");
    sub.className = "muted";
    sub.style.fontSize = "0.84rem";
    sub.textContent = `${iv.rule_text} · Day ${iv.days_active}/${iv.planned_days} (started ${iv.start_date})`;
    const timing = document.createElement("div");
    timing.className = "habit-timing-line";
    timing.textContent = formatHabitTimingLine(iv);
    left.append(titleRow, sub, timing);

    const actions = document.createElement("div");
    actions.className = "row-inline";
    const gradBtn = document.createElement("button");
    gradBtn.type = "button";
    gradBtn.className = "btn btn-ok btn-sm";
    gradBtn.textContent = "Keep as Habit";
    gradBtn.addEventListener("click", async () => {
      try {
        const deltaStr =
          iv.delta !== null && iv.delta !== undefined
            ? `${iv.delta > 0 ? "+" : ""}${iv.delta} ${iv.metric_unit} ${iv.metric_label} vs. baseline`
            : "Graduated from trial";
        await apiJson(`/api/interventions/${iv.id}/graduate`, {
          method: "POST",
          body: JSON.stringify({ proven_effect_summary: deltaStr }),
        });
        showToast(`Graduated "${iv.title}" to Proven Habits`, { tone: "ok" });
        await loadAllData();
      } catch (err) {
        showToast(`Could not graduate experiment: ${err.message}`, { tone: "danger" });
      }
    });

    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "btn btn-ghost btn-sm";
    editBtn.textContent = "Edit";
    editBtn.addEventListener("click", () => openEditInterventionDialog(iv));

    const archBtn = document.createElement("button");
    archBtn.type = "button";
    archBtn.className = "btn btn-ghost btn-sm text-danger";
    archBtn.textContent = "Archive (Didn't Help)";
    archBtn.addEventListener("click", async () => {
      try {
        await apiJson(`/api/interventions/${iv.id}`, {
          method: "PATCH",
          body: JSON.stringify({ status: "archived", outcome_notes: "Archived after trial — did not show enough benefit." }),
        });
        showToast(`Archived "${iv.title}"`, { tone: "info" });
        await loadAllData();
      } catch (err) {
        showToast(`Could not archive experiment: ${err.message}`, { tone: "danger" });
      }
    });
    actions.append(gradBtn, editBtn, archBtn);
    top.append(left, actions);

    const deltaLine = document.createElement("div");
    deltaLine.className = "habit-meta-row";
    const deltaLeft = document.createElement("div");
    deltaLeft.className = "row-inline";
    const deltaPill = document.createElement("span");
    deltaPill.className = `pill pill-wrap num ${iv.improving === true ? "pill-ok" : iv.improving === false ? "pill-warn" : ""}`;
    const lagNote = Number(iv.outcome_lag_days || 0) >= 1 ? ` · +${iv.outcome_lag_days}d lag` : "";
    if (iv.baseline_avg !== null && iv.during_avg !== null) {
      const sign = iv.delta > 0 ? "+" : "";
      deltaPill.textContent = `${iv.metric_label}: Baseline ${iv.baseline_avg} → During ${iv.during_avg} ${iv.metric_unit} (${sign}${iv.delta}${lagNote})`;
    } else {
      deltaPill.textContent = `${iv.metric_label}: Gathering baseline & trial data${lagNote}`;
    }
    const adhTxt = document.createElement("span");
    adhTxt.className = "muted num";
    adhTxt.style.fontSize = "0.78rem";
    adhTxt.textContent = `7d: ${iv.adherence_7d_done}/${iv.adherence_7d_total}`;
    deltaLeft.append(deltaPill, adhTxt);
    deltaLine.append(deltaLeft, buildDots7d(iv.recent_dots, iv.id));
    card.append(top, deltaLine);
    testEl.append(card);
  }

  // Ideas / Up Next Backlog Lane
  if (ideasEl) {
    if (!ideas.length) {
      const p = document.createElement("p");
      p.className = "muted";
      p.textContent = "No saved ideas yet. Add one manually or tap + Idea on any AI Advisor reply.";
      ideasEl.append(p);
    }
    for (const iv of ideas) {
      const card = document.createElement("div");
      card.className = "idea-card";

      const head = document.createElement("div");
      head.className = "idea-head";

      const titleWrap = document.createElement("div");
      titleWrap.className = "idea-title-wrap";
      const h = document.createElement("strong");
      h.textContent = iv.title;
      const metricPill = document.createElement("span");
      metricPill.className = "pill";
      metricPill.textContent = iv.metric_label || METRIC_LABELS[iv.target_metric] || iv.target_metric || "Sleep";
      titleWrap.append(h, metricPill);

      const trialDays = Math.max(3, Number(iv.planned_days || 14));
      const actions = document.createElement("div");
      actions.className = "row-inline";
      const startBtn = document.createElement("button");
      startBtn.type = "button";
      startBtn.className = "btn btn-primary btn-sm";
      startBtn.textContent = `Start ${trialDays}-Day Trial`;
      startBtn.addEventListener("click", async () => {
        startBtn.disabled = true;
        try {
          const today = localIsoDate();
          await apiJson(`/api/interventions/${iv.id}`, {
            method: "PATCH",
            body: JSON.stringify({
              status: "testing",
              start_date: today,
              planned_end_date: addIsoDays(today, trialDays),
            }),
          });
          showToast(`Started ${trialDays}-day trial: "${iv.title}"`, { tone: "ok" });
          await loadAllData();
        } catch (err) {
          startBtn.disabled = false;
          showToast(`Could not start trial: ${err.message}`, { tone: "danger" });
        }
      });

      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "btn btn-ghost btn-sm";
      editBtn.textContent = "Edit";
      editBtn.addEventListener("click", () => openEditInterventionDialog(iv));

      const remBtn = document.createElement("button");
      remBtn.type = "button";
      remBtn.className = "btn btn-ghost btn-sm text-danger";
      remBtn.textContent = "Remove";
      remBtn.addEventListener("click", () => {
        const snapshot = iv;
        scheduleUndoableDelete({
          key: `intervention:${iv.id}`,
          label: `idea "${iv.title}"`,
          deleteUrl: `/api/interventions/${iv.id}`,
          removeLocal: () => {
            if (state.dashboard?.interventions) {
              state.dashboard.interventions = state.dashboard.interventions.filter((x) => x.id !== iv.id);
            }
            renderPlaybookTab(state.dashboard?.interventions || [], state.protocols || []);
          },
          restoreLocal: () => {
            if (state.dashboard?.interventions && !state.dashboard.interventions.some((x) => x.id === snapshot.id)) {
              state.dashboard.interventions = [...state.dashboard.interventions, snapshot];
            }
            renderPlaybookTab(state.dashboard?.interventions || [], state.protocols || []);
          },
          onCommitted: () => loadAllData(),
        });
      });

      actions.append(startBtn, editBtn, remBtn);
      head.append(titleWrap, actions);
      card.append(head);

      if ((iv.rule_text || "").trim() && iv.rule_text.trim() !== iv.title.trim()) {
        const ruleEl = document.createElement("div");
        ruleEl.className = "idea-rule";
        ruleEl.textContent = iv.rule_text.trim();
        card.append(ruleEl);
      }
      if ((iv.hypothesis || "").trim()) {
        const hypEl = document.createElement("div");
        hypEl.className = "idea-hyp";
        hypEl.textContent = iv.hypothesis.trim();
        card.append(hypEl);
      }
      if (iv.auto_detect_rule || Number(iv.outcome_lag_days || 0) >= 1) {
        const timingEl = document.createElement("div");
        timingEl.className = "habit-timing-line";
        timingEl.textContent = formatHabitTimingLine(iv);
        card.append(timingEl);
      }
      ideasEl.append(card);
    }
  }

  // Protocols & Guides Reference Section
  renderProtocolsSection(protocols);

  if (!archived.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "No paused or archived interventions yet.";
    archEl.append(p);
  }
  for (const iv of archived) {
    const row = document.createElement("div");
    row.className = "playbook-item";
    const top = document.createElement("div");
    top.className = "row-between";
    const left = document.createElement("div");
    const h = document.createElement("strong");
    h.textContent = iv.title;
    const tag = document.createElement("span");
    tag.className = "pill";
    tag.style.marginInlineStart = "0.4rem";
    tag.textContent = formatStatusLabel(iv.status);
    const notes = document.createElement("div");
    notes.className = "muted";
    notes.style.fontSize = "0.82rem";
    notes.textContent = iv.outcome_notes || iv.proven_effect_summary || iv.rule_text;
    left.append(h, tag, notes);

    const actions = document.createElement("div");
    actions.className = "row-inline";
    const retest = document.createElement("button");
    retest.type = "button";
    retest.className = "btn btn-sm";
    retest.textContent = iv.status === "paused" ? "Resume Habit" : "Re-test";
    retest.addEventListener("click", async () => {
      try {
        await apiJson(`/api/interventions/${iv.id}`, {
          method: "PATCH",
          body: JSON.stringify({
            status: iv.status === "paused" ? "playbook" : "testing",
            start_date: localIsoDate(),
          }),
        });
        showToast(iv.status === "paused" ? `Resumed "${iv.title}"` : `Re-started "${iv.title}"`, { tone: "ok" });
        await loadAllData();
      } catch (err) {
        showToast(`Could not update habit: ${err.message}`, { tone: "danger" });
      }
    });
    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "btn btn-ghost btn-sm";
    editBtn.textContent = "Edit";
    editBtn.addEventListener("click", () => openEditInterventionDialog(iv));

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn btn-ghost btn-sm text-danger";
    delBtn.textContent = "Delete";
    delBtn.addEventListener("click", () => {
      const snapshot = iv;
      scheduleUndoableDelete({
        key: `intervention:${iv.id}`,
        label: `"${iv.title}"`,
        deleteUrl: `/api/interventions/${iv.id}`,
        removeLocal: () => {
          if (state.dashboard?.interventions) {
            state.dashboard.interventions = state.dashboard.interventions.filter((x) => x.id !== iv.id);
          }
          renderPlaybookTab(state.dashboard?.interventions || [], state.protocols || []);
          renderDailyPlaybook(state.dashboard?.interventions || []);
        },
        restoreLocal: () => {
          if (state.dashboard?.interventions && !state.dashboard.interventions.some((x) => x.id === snapshot.id)) {
            state.dashboard.interventions = [...state.dashboard.interventions, snapshot];
          }
          renderPlaybookTab(state.dashboard?.interventions || [], state.protocols || []);
          renderDailyPlaybook(state.dashboard?.interventions || []);
        },
        onCommitted: () => loadAllData(),
      });
    });
    actions.append(retest, editBtn, delBtn);
    top.append(left, actions);
    row.append(top);
    archEl.append(row);
  }
}

function renderProtocolsSection(protocols = []) {
  const listEl = $("protocols-list");
  if (!listEl) return;
  listEl.replaceChildren();
  const visible = (protocols || []).filter((p) => !pendingDeletes.has(`protocol:${p.id}`));
  if (!visible.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "No protocols saved yet. Add a situational guide manually or tap + Protocol on any AI Advisor reply.";
    listEl.append(p);
    return;
  }

  for (const proto of visible) {
    const card = document.createElement("article");
    card.className = "protocol-card";

    const head = document.createElement("div");
    head.className = "protocol-head";

    const copy = document.createElement("div");
    copy.className = "protocol-head-copy";
    const title = document.createElement("strong");
    title.className = "protocol-title";
    title.textContent = proto.title;
    copy.append(title);

    if ((proto.when_to_use || "").trim()) {
      const when = document.createElement("div");
      when.className = "protocol-when";
      const lbl = document.createElement("span");
      lbl.className = "protocol-when-label";
      lbl.textContent = "When to use: ";
      when.append(lbl, document.createTextNode(proto.when_to_use.trim()));
      copy.append(when);
    }

    const tags = Array.isArray(proto.tags) ? proto.tags.filter(Boolean) : [];
    if (tags.length) {
      const tagWrap = document.createElement("div");
      tagWrap.className = "tag-list";
      const ACRONYMS = { cbti: "CBT-I", bp: "BP", hrv: "HRV", rem: "REM", rhr: "RHR", na: "Na" };
      for (const t of tags) {
        const chip = document.createElement("span");
        chip.className = "tag-chip";
        const words = String(t).replaceAll("_", " ").trim().split(/\s+/);
        chip.textContent = words
          .map((w, idx) => {
            const low = w.toLowerCase();
            if (Object.hasOwn(ACRONYMS, low)) return ACRONYMS[low];
            if (idx > 0 && (low === "of" || low === "and" || low === "the" || low === "to")) return low;
            return low.charAt(0).toUpperCase() + low.slice(1);
          })
          .join(" ");
        tagWrap.append(chip);
      }
      copy.append(tagWrap);
    }

    const actions = document.createElement("div");
    actions.className = "row-inline";
    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "btn btn-ghost btn-sm";
    editBtn.textContent = "Edit";
    editBtn.addEventListener("click", () => openEditProtocolDialog(proto));

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn btn-ghost btn-sm text-danger";
    delBtn.textContent = "Delete";
    delBtn.addEventListener("click", () => {
      const snapshot = proto;
      scheduleUndoableDelete({
        key: `protocol:${proto.id}`,
        label: `"${proto.title}"`,
        deleteUrl: `/api/protocols/${proto.id}`,
        removeLocal: () => {
          state.protocols = (state.protocols || []).filter((x) => x.id !== proto.id);
          if (state.dashboard) state.dashboard.protocols = state.protocols;
          renderProtocolsSection(state.protocols);
        },
        restoreLocal: () => {
          if (!state.protocols.some((x) => x.id === snapshot.id)) {
            state.protocols = [snapshot, ...state.protocols];
          }
          if (state.dashboard) state.dashboard.protocols = state.protocols;
          renderProtocolsSection(state.protocols);
        },
        onCommitted: () => loadAllData(),
      });
    });
    actions.append(editBtn, delBtn);
    head.append(copy, actions);
    card.append(head);

    const bodyText = String(proto.body_md || "").trim();
    if (bodyText) {
      const isLong = bodyText.length > 900 || bodyText.split(/\r?\n/).length > 14;
      if (isLong) {
        const det = document.createElement("details");
        det.className = "protocol-disclosure";
        if (visible.length <= 2) det.open = true;
        const sum = document.createElement("summary");
        sum.textContent = "Protocol steps & notes";
        const body = document.createElement("div");
        body.className = "md-body protocol-body";
        renderMarkdown(body, bodyText);
        det.append(sum, body);
        card.append(det);
      } else {
        const body = document.createElement("div");
        body.className = "md-body protocol-body";
        renderMarkdown(body, bodyText);
        card.append(body);
      }
    }

    listEl.append(card);
  }
}

const CORRELATION_EXPERIMENT_PRESETS = Object.freeze({
  late_caffeine_sleep: {
    title: "No caffeine after 1:00 PM",
    rule_text: "Finish all coffee, tea, and espresso before 1:00 PM",
    target_metric: "sleep_hours",
    target_direction: "higher",
    auto_detect_rule: "no_caffeine_after_13",
    duration_days: 14,
  },
  alcohol_sleep: {
    title: "Alcohol-free evenings",
    rule_text: "Skip alcohol in the evening and track sleep continuity",
    target_metric: "sleep_hours",
    target_direction: "higher",
    auto_detect_rule: "no_alcohol",
    duration_days: 14,
  },
  walk_next_bp: {
    title: "25+ min daily walk / activity",
    rule_text: "Log at least 25 minutes of brisk walking or activity daily",
    target_metric: "bp_systolic",
    target_direction: "lower",
    auto_detect_rule: "walk_30m",
    duration_days: 14,
  },
  sodium_next_bp: {
    title: "Keep daily sodium under 2,300 mg",
    rule_text: "Stay below 2,300 mg sodium per day",
    target_metric: "bp_systolic",
    target_direction: "lower",
    auto_detect_rule: "sodium_under_2300",
    duration_days: 14,
  },
  walk_sleep: {
    title: "25+ min daily activity for sleep",
    rule_text: "Log at least 25 minutes of movement each day",
    target_metric: "sleep_hours",
    target_direction: "higher",
    auto_detect_rule: "activity_30m",
    duration_days: 14,
  },
  late_dinner_sleep: {
    title: "Finish dinner before 7:30 PM",
    rule_text: "Finish dinner by 7:30 PM each evening",
    target_metric: "sleep_hours",
    target_direction: "higher",
    auto_detect_rule: "dinner_before_1930",
    duration_days: 14,
  },
  sleep_energy: {
    title: "7+ hours sleep nightly",
    rule_text: "Aim for at least 7 hours of sleep each night",
    target_metric: "energy",
    target_direction: "higher",
    auto_detect_rule: "sleep_7h",
    duration_days: 14,
  },
});

function openPrefilledInterventionDialog(corr) {
  const base = CORRELATION_EXPERIMENT_PRESETS[corr?.id] || {
    title: `Test: ${corr?.factor || "New habit"}`,
    rule_text: `Adjust ${corr?.factor || "daily routine"} consistently`,
    target_metric: corr?.outcome_key || "sleep_hours",
    target_direction: LOWER_IS_BETTER_METRICS.has(corr?.outcome_key) ? "lower" : "higher",
    auto_detect_rule: "",
    duration_days: 14,
  };
  $("intervention-form").reset();
  if ($("if-quickfill")) $("if-quickfill").value = "";
  setQuickFillStatus("if-quickfill-status", "Prefilled from 90-day correlation — review & start.");
  $("int-dialog-title").textContent = "Start Experiment";
  $("if-submit-btn").textContent = "Start Experiment";
  $("if-id").value = "";
  $("if-title").value = base.title;
  $("if-rule").value = base.rule_text;
  $("if-status").value = "testing";
  $("if-metric").value = base.target_metric;
  $("if-dir").value = base.target_direction;
  $("if-auto").value = base.auto_detect_rule || "";
  $("if-lag").value = String(
    corr?.lag_days
      ? Math.min(1, Number(corr.lag_days))
      : inferOutcomeLagDaysClient({
          target_metric: base.target_metric,
          auto_detect_rule: base.auto_detect_rule || "",
          title: base.title,
          rule_text: base.rule_text,
        }),
  );
  $("if-days").value = String(base.duration_days || 14);
  $("if-days-wrap").hidden = false;
  $("if-edit-extras").hidden = true;
  $("if-hyp").value = corr?.summary
    ? `Based on 90d correlation (${corr.factor} → ${corr.outcome_label}): ${corr.summary}`
    : "";
  $("intervention-dialog").showModal();
  flashAutofilled([$("if-title"), $("if-rule"), $("if-metric"), $("if-auto"), $("if-hyp")]);
}

function renderBpChart(dash) {
  const series = dash?.series || [];
  const markers = dash?.markers || [];
  const prof = dash?.profile || {};
  const mode = state.bpChartMode || "all";

  let lines;
  let emptyText = "Not enough blood pressure readings yet.";
  if (mode === "am") {
    lines = [
      { key: "bp_sys_am", label: "Systolic (AM)", color: "var(--danger)", width: 2.2 },
      { key: "bp_dia_am", label: "Diastolic (AM)", color: "var(--accent)", width: 2.0 },
    ];
    emptyText = "No morning (AM) blood pressure readings in this timeframe.";
  } else if (mode === "pm") {
    lines = [
      { key: "bp_sys_pm", label: "Systolic (PM)", color: "var(--danger)", width: 2.2 },
      { key: "bp_dia_pm", label: "Diastolic (PM)", color: "var(--accent)", width: 2.0 },
    ];
    emptyText = "No afternoon / evening (PM) blood pressure readings in this timeframe.";
  } else {
    lines = [
      { key: "bp_systolic", label: "Systolic", color: "var(--danger)", width: 2.2 },
      { key: "bp_diastolic", label: "Diastolic", color: "var(--accent)", width: 2.0 },
    ];
  }

  renderLineChart($("chart-bp"), series, {
    ariaLabel: `Blood pressure trend (${mode.toUpperCase()})`,
    unit: "mmHg",
    targetLine: prof.target_bp_sys || 120,
    markers,
    emptyText,
    lines,
  });
}

function renderSleepChart(dash) {
  const series = dash?.series || [];
  const markers = dash?.markers || [];
  const prof = dash?.profile || {};
  const mode = state.sleepChartMode || "duration";
  const titleEl = $("chart-sleep-title");
  const legendEl = $("chart-sleep-legend");

  if (mode === "recovery") {
    if (titleEl) titleEl.textContent = "Sleep Quality & Recovery";
    if (legendEl) {
      legendEl.replaceChildren();
      for (const [dotCls, txt] of [
        ["dot-purple", "Quality (/5)"],
        ["dot-danger", "RHR"],
        ["dot-accent", "HRV"],
      ]) {
        const dot = document.createElement("span");
        dot.className = `dot ${dotCls}`;
        legendEl.append(dot, document.createTextNode(`${txt} `));
      }
    }
    renderLineChart($("chart-sleep"), series, {
      ariaLabel: "Sleep quality, resting heart rate, and HRV trend",
      unit: "",
      rightYMin: 1,
      rightYMax: 5,
      markers,
      emptyText: "Log sleep quality, resting HR, or HRV to see recovery trends.",
      lines: [
        { key: "resting_hr", label: "Resting HR", color: "var(--danger)", width: 2.0, unit: "bpm" },
        { key: "hrv_ms", label: "HRV", color: "var(--accent)", width: 2.0, unit: "ms" },
        { key: "sleep_quality", label: "Quality", color: "var(--purple)", width: 2.2, axis: "right", unit: "/5" },
      ],
    });
    return;
  }

  if (titleEl) titleEl.textContent = "Sleep Duration (hrs)";
  if (legendEl) {
    legendEl.replaceChildren();
    const dot = document.createElement("span");
    dot.className = "dot dot-purple";
    legendEl.append(dot, document.createTextNode("Hours"));
  }
  renderLineChart($("chart-sleep"), series, {
    ariaLabel: "Sleep duration trend",
    unit: "hrs",
    targetLine: prof.target_sleep_hours || 7.5,
    markers,
    lines: [{ key: "sleep_hours", label: "Sleep", color: "var(--purple)", width: 2.2 }],
  });
}

function renderTrendsTab(dash) {
  const corrsEl = $("correlations-grid");
  corrsEl.replaceChildren();
  const corrs = dash.correlations || [];
  if (!corrs.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "Log a couple weeks of varied days to unlock sample-size-guarded correlations (requires ≥4 observations in each group).";
    corrsEl.append(p);
  } else {
    for (const c of corrs) {
      const card = document.createElement("div");
      card.className = "corr-card";
      const top = document.createElement("div");
      top.className = "row-between";
      const title = document.createElement("strong");
      title.textContent = `${c.factor} → ${c.outcome_label}`;
      const pill = document.createElement("span");
      pill.className = `pill num ${c.favorable ? "pill-ok" : "pill-warn"}`;
      const unitSep = String(c.unit || "").startsWith("/") ? "" : " ";
      pill.textContent = `${c.delta > 0 ? "+" : ""}${c.delta}${unitSep}${c.unit}`;
      top.append(title, pill);

      const desc = document.createElement("div");
      desc.className = "muted";
      desc.style.fontSize = "0.84rem";
      desc.textContent = c.summary;

      const foot = document.createElement("div");
      foot.className = "row-between";
      const conf = document.createElement("span");
      conf.className = "tag-chip";
      conf.textContent = `${formatStatusLabel(c.confidence)} Signal${c.lag_days ? ` · +${c.lag_days}d lag` : ""}`;

      const footActs = document.createElement("div");
      footActs.className = "row-inline";
      const startBtn = document.createElement("button");
      startBtn.type = "button";
      startBtn.className = "btn btn-sm";
      startBtn.textContent = "Start Experiment";
      startBtn.addEventListener("click", () => openPrefilledInterventionDialog(c));

      const askBtn = document.createElement("button");
      askBtn.type = "button";
      askBtn.className = "btn btn-ghost btn-sm";
      askBtn.textContent = "Ask Advisor →";
      askBtn.addEventListener("click", () => {
        openAdvisorWithPrompt(
          `Dig deeper into this pattern in my data: "${c.factor} → ${c.outcome_label} (${c.summary})". Is it confounded by anything else, and should I run an intervention?`,
        );
      });
      footActs.append(startBtn, askBtn);
      foot.append(conf, footActs);
      card.append(top, desc, foot);
      corrsEl.append(card);
    }
  }

  const series = dash.series || [];
  const markers = dash.markers || [];
  const prof = dash.profile || {};
  const metricUnits = isMetric(prof);
  const weightSeries = metricUnits
    ? series.map((d) => ({
        ...d,
        weight_disp: d.weight_lb != null ? Number((d.weight_lb / LB_PER_KG).toFixed(1)) : null,
        weight_ma7_disp: d.weight_ma7 != null ? Number((d.weight_ma7 / LB_PER_KG).toFixed(1)) : null,
      }))
    : series.map((d) => ({
        ...d,
        weight_disp: d.weight_lb,
        weight_ma7_disp: d.weight_ma7,
      }));

  renderLineChart($("chart-weight"), weightSeries, {
    ariaLabel: "Weight trend",
    unit: metricUnits ? "kg" : "lb",
    targetLine: lbToDisplay(prof.target_weight_lb, prof),
    markers,
    lines: [
      { key: "weight_disp", label: "Daily Weight", color: "var(--accent)", width: 1.6, pointRadius: 3 },
      { key: "weight_ma7_disp", label: "7-Day MA", color: "var(--warm)", width: 2.5, hidePoints: true },
    ],
  });

  renderBpChart(dash);
  renderSleepChart(dash);

  renderBarChart($("chart-activity"), series, {
    ariaLabel: "Daily active minutes",
    key: "active_min",
    label: "Active min",
    unit: "min",
    targetLine: 30,
    color: "var(--ok)",
    markers,
  });

  renderLineChart($("chart-checkin"), series, {
    ariaLabel: "Daily check-in ratings trend",
    unit: "/5",
    yMin: 1,
    yMax: 5,
    markers,
    emptyText: "Tap Energy, Mood, or Stress on Today to chart daily check-ins.",
    lines: [
      { key: "energy", label: "Energy", color: "var(--ok)", width: 2.1 },
      { key: "mood", label: "Mood", color: "var(--accent)", width: 2.0 },
      { key: "stress", label: "Stress", color: "var(--warm)", width: 2.0, dashed: true },
    ],
  });

  // Saved weekly reviews
  const revList = $("weekly-reviews-list");
  revList.replaceChildren();
  const reviews = state.reviews || [];
  revList.hidden = !reviews.length;
  for (const rev of reviews) {
    const box = document.createElement("details");
    box.className = "playbook-item";
    const sum = document.createElement("summary");
    sum.className = "strong";
    sum.style.cursor = "pointer";
    sum.textContent = `Weekly Review — week ending ${rev.week_end_date}`;
    const body = document.createElement("div");
    body.className = "md-body";
    body.style.marginTop = "0.55rem";
    renderMarkdown(body, rev.content);
    box.append(sum, body);
    revList.append(box);
  }
}

function buildLabRangeBar(lb) {
  const rawVal = lb?.value_num;
  if (rawVal === null || rawVal === undefined || Number.isNaN(Number(rawVal))) return null;
  const val = Number(rawVal);
  const hasLow = lb.ref_low !== null && lb.ref_low !== undefined && lb.ref_low !== "" && !Number.isNaN(Number(lb.ref_low));
  const hasHigh = lb.ref_high !== null && lb.ref_high !== undefined && lb.ref_high !== "" && !Number.isNaN(Number(lb.ref_high));
  if (!hasLow && !hasHigh) return null;

  const low = hasLow ? Number(lb.ref_low) : null;
  const high = hasHigh ? Number(lb.ref_high) : null;
  let scaleMin;
  let scaleMax;
  let zoneStart;
  let zoneEnd;

  if (hasLow && hasHigh && high > low) {
    const span = high - low;
    const pad = span * 0.35;
    scaleMin = Math.min(low - pad, val - span * 0.12);
    scaleMax = Math.max(high + pad, val + span * 0.12);
    zoneStart = low;
    zoneEnd = high;
  } else if (hasHigh) {
    const baseMax = high > 0 ? high * 1.45 : Math.abs(high) + 10;
    scaleMin = Math.min(0, val);
    scaleMax = Math.max(baseMax, val * 1.12);
    zoneStart = scaleMin;
    zoneEnd = high;
  } else {
    const baseMax = low > 0 ? low * 1.7 : Math.abs(low) + 10;
    scaleMin = Math.min(0, val);
    scaleMax = Math.max(baseMax, val * 1.15);
    zoneStart = low;
    zoneEnd = scaleMax;
  }

  const totalSpan = Math.max(0.0001, scaleMax - scaleMin);
  const pct = (v) => Math.max(3, Math.min(97, ((v - scaleMin) / totalSpan) * 100));
  const zLeft = Math.max(0, Math.min(100, ((zoneStart - scaleMin) / totalSpan) * 100));
  const zRight = Math.max(0, Math.min(100, ((zoneEnd - scaleMin) / totalSpan) * 100));
  const mPos = pct(val);

  const outLow = hasLow && val < low;
  const outHigh = hasHigh && val > high;
  const flagNorm = String(lb.flag || "").trim().toLowerCase();
  const tone =
    flagNorm === "abnormal" || flagNorm === "critical"
      ? "danger"
      : outLow || outHigh || flagNorm === "high" || flagNorm === "low" || flagNorm === "borderline"
        ? "warn"
        : "ok";

  const track = document.createElement("div");
  track.className = "lab-range-bar";
  track.dataset.tone = tone;
  track.setAttribute("role", "img");
  const refDesc = hasLow && hasHigh ? `${low} to ${high}` : hasHigh ? `under ${high}` : `over ${low}`;
  track.setAttribute("aria-label", `Value ${val}${lb.unit ? ` ${lb.unit}` : ""} vs reference ${refDesc}`);
  track.title = `${val}${lb.unit ? ` ${lb.unit}` : ""} (ref ${refDesc})`;

  const zone = document.createElement("span");
  zone.className = "lab-range-zone";
  zone.style.left = `${zLeft.toFixed(1)}%`;
  zone.style.width = `${Math.max(4, zRight - zLeft).toFixed(1)}%`;

  const marker = document.createElement("span");
  marker.className = "lab-range-marker";
  marker.style.left = `${mPos.toFixed(1)}%`;

  track.append(zone, marker);
  return track;
}

function formatLabDelta(latest, prev) {
  if (!latest || !prev) return "";
  if (latest.value_num === null || latest.value_num === undefined || prev.value_num === null || prev.value_num === undefined) {
    return "";
  }
  const diff = Number(latest.value_num) - Number(prev.value_num);
  if (Number.isNaN(diff)) return "";
  const rounded = Math.abs(diff) >= 10 ? Math.round(diff) : Number(diff.toFixed(2));
  const sign = rounded > 0 ? "+" : "";
  return `${sign}${rounded}${latest.unit ? ` ${latest.unit}` : ""}`;
}

function askAdvisorAboutLab(biomarker, draws) {
  const summaryLines = (draws || [])
    .slice(0, 6)
    .map((d) => {
      const v = d.value_text || (d.value_num != null ? String(d.value_num) : "—");
      const ref =
        d.ref_low != null && d.ref_high != null
          ? `ref ${d.ref_low}–${d.ref_high}`
          : d.ref_high != null
            ? `ref <${d.ref_high}`
            : d.ref_low != null
              ? `ref >${d.ref_low}`
              : "";
      return `${d.test_date}: ${v}${d.unit ? ` ${d.unit}` : ""}${ref ? ` (${ref})` : ""}${d.flag && d.flag !== "normal" ? ` [${d.flag}]` : ""}`;
    })
    .join("; ");
  openAdvisorWithPrompt(
    `Analyze my "${biomarker}" lab history (${summaryLines}). How does it trend relative to optimal/reference ranges, what lifestyle levers in my logs relate to it, and what should I ask my doctor?`,
  );
}

function renderLabsTable() {
  const labsEl = $("labs-list");
  labsEl.replaceChildren();
  const q = state.labsSearch.trim().toLowerCase();
  const abOnly = state.labsAbnormalOnly;
  const latestOnly = state.labsLatestOnly;

  const activeLabs = state.labs.filter((lb) => !pendingDeletes.has(`lab:${lb.id}`));

  const formatRefRange = (lb) => {
    const hasLow = lb.ref_low !== null && lb.ref_low !== undefined && lb.ref_low !== "";
    const hasHigh = lb.ref_high !== null && lb.ref_high !== undefined && lb.ref_high !== "";
    if (hasLow && hasHigh) return `${lb.ref_low}–${lb.ref_high}`;
    if (hasHigh) return `<${lb.ref_high}`;
    if (hasLow) return `>${lb.ref_low}`;
    return "—";
  };
  const makeLabActionWrap = (lb, allDraws = [lb]) => {
    const actWrap = document.createElement("div");
    actWrap.className = "lab-actions-group";
    if (lb.attachment_name) {
      const pdfLink = document.createElement("a");
      pdfLink.className = "btn btn-ghost btn-sm";
      pdfLink.href = `/api/labs/files/${encodeURIComponent(lb.attachment_name)}`;
      pdfLink.target = "_blank";
      pdfLink.rel = "noopener noreferrer";
      pdfLink.textContent = "PDF";
      pdfLink.title = "View saved lab report";
      actWrap.append(pdfLink);
    }
    const askBtn = document.createElement("button");
    askBtn.type = "button";
    askBtn.className = "btn btn-ghost btn-sm";
    askBtn.textContent = "Ask";
    askBtn.title = `Ask AI Advisor about ${lb.biomarker}`;
    askBtn.addEventListener("click", () => askAdvisorAboutLab(lb.biomarker, allDraws));

    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "btn btn-ghost btn-sm";
    editBtn.textContent = "Edit";
    editBtn.addEventListener("click", () => openEditLabDialog(lb));

    const del = document.createElement("button");
    del.type = "button";
    del.className = "btn btn-ghost btn-sm text-danger";
    del.textContent = "✕";
    del.setAttribute("aria-label", `Delete ${lb.biomarker}`);
    del.addEventListener("click", () => {
      const snapshot = lb;
      scheduleUndoableDelete({
        key: `lab:${lb.id}`,
        label: `${lb.biomarker} (${lb.test_date})`,
        deleteUrl: `/api/labs/${lb.id}`,
        removeLocal: () => {
          state.labs = state.labs.filter((x) => x.id !== lb.id);
          renderLabsTable();
        },
        restoreLocal: () => {
          if (!state.labs.some((x) => x.id === snapshot.id)) {
            state.labs = [snapshot, ...state.labs];
          }
          renderLabsTable();
        },
        onCommitted: () => loadAllData(),
      });
    });
    actWrap.append(askBtn, editBtn, del);
    return actWrap;
  };

  // Group by biomarker (sorted newest draw first)
  const groupedMap = new Map();
  for (const lb of activeLabs) {
    const key = String(lb.biomarker || "").trim().toLowerCase();
    if (!groupedMap.has(key)) groupedMap.set(key, []);
    groupedMap.get(key).push(lb);
  }
  for (const draws of groupedMap.values()) {
    draws.sort((a, b) => String(b.test_date || "").localeCompare(String(a.test_date || "")));
  }

  let rowsToRender;
  if (latestOnly) {
    rowsToRender = [];
    for (const [key, draws] of groupedMap.entries()) {
      const latest = draws[0];
      if (abOnly && (!latest.flag || latest.flag === "normal")) continue;
      if (q) {
        const hit = draws.some((d) =>
          `${d.biomarker || ""} ${d.panel_name || ""} ${d.notes || ""} ${d.test_date || ""}`.toLowerCase().includes(q),
        );
        if (!hit) continue;
      }
      rowsToRender.push({ key, latest, draws });
    }
    rowsToRender.sort(
      (a, b) =>
        String(b.latest.test_date || "").localeCompare(String(a.latest.test_date || "")) ||
        String(a.latest.panel_name || "").localeCompare(String(b.latest.panel_name || "")) ||
        String(a.latest.biomarker || "").localeCompare(String(b.latest.biomarker || "")),
    );
  } else {
    const flat = activeLabs.filter((lb) => {
      if (abOnly && (!lb.flag || lb.flag === "normal")) return false;
      if (q) {
        const hay = `${lb.biomarker || ""} ${lb.panel_name || ""} ${lb.notes || ""} ${lb.test_date || ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
    rowsToRender = flat.map((lb) => {
      const key = String(lb.biomarker || "").trim().toLowerCase();
      return { key, latest: lb, draws: groupedMap.get(key) || [lb] };
    });
  }

  if (!rowsToRender.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = state.labs.length ? "No lab results match your filter." : "No lab results yet.";
    labsEl.append(p);
    return;
  }

  const wrap = document.createElement("div");
  wrap.className = "table-wrapper labs-table-wrapper";
  wrap.setAttribute("tabindex", "0");
  wrap.setAttribute("role", "region");
  wrap.setAttribute("aria-label", "Lab results");
  const table = document.createElement("table");
  table.className = "labs-table";
  const thead = document.createElement("thead");
  const htr = document.createElement("tr");
  for (const h of ["Biomarker", "Date", "Panel", "Value", "Ref Range", "Flag", ""]) {
    const th = document.createElement("th");
    th.scope = "col";
    if (!h) {
      th.className = "lab-actions-col";
      const sr = document.createElement("span");
      sr.className = "visually-hidden";
      sr.textContent = "Actions";
      th.append(sr);
    } else {
      th.textContent = h;
    }
    htr.append(th);
  }
  thead.append(htr);
  const tbody = document.createElement("tbody");

  for (const item of rowsToRender) {
    const lb = item.latest;
    const draws = item.draws;
    const hasHistory = latestOnly && draws.length > 1;
    const isExpanded = hasHistory && state.expandedLabBiomarkers.has(item.key);
    const toggleExpand = () => {
      if (!hasHistory) return;
      if (state.expandedLabBiomarkers.has(item.key)) state.expandedLabBiomarkers.delete(item.key);
      else state.expandedLabBiomarkers.add(item.key);
      renderLabsTable();
    };

    const tr = document.createElement("tr");
    if (isExpanded) tr.className = "lab-row-expanded";

    const thBio = document.createElement("th");
    thBio.scope = "row";
    const bioHead = document.createElement("div");
    bioHead.className = "lab-bio-head";
    const bioName = document.createElement("span");
    bioName.className = "strong";
    bioName.textContent = lb.biomarker;
    bioHead.append(bioName);
    if (hasHistory) {
      const expBtn = document.createElement("button");
      expBtn.type = "button";
      expBtn.className = "lab-history-toggle num";
      expBtn.setAttribute("aria-expanded", String(isExpanded));
      expBtn.textContent = `${isExpanded ? "▾" : "▸"} ${draws.length} draws`;
      expBtn.title = isExpanded ? "Hide prior draws" : "Expand draw history";
      expBtn.addEventListener("click", toggleExpand);
      bioHead.append(expBtn);
    }
    thBio.append(bioHead);
    if (lb.notes) {
      const noteEl = document.createElement("div");
      noteEl.className = "muted lab-note";
      noteEl.textContent = lb.notes;
      thBio.append(noteEl);
    }

    const tdDate = document.createElement("td");
    tdDate.className = "num lab-date-cell";
    tdDate.textContent = lb.test_date;

    const tdPanel = document.createElement("td");
    tdPanel.className = "muted";
    tdPanel.textContent = lb.panel_name || "General";

    const tdVal = document.createElement("td");
    tdVal.className = "num";
    const valWrap = document.createElement("div");
    valWrap.className = "lab-val-cell";
    const valMain = document.createElement("div");
    valMain.className = "lab-val-main";
    const valSpan = document.createElement("strong");
    const valStr = lb.value_text || (lb.value_num !== null && lb.value_num !== undefined ? String(lb.value_num) : "");
    valSpan.textContent = `${valStr} ${lb.unit || ""}`.trim() || "—";
    valMain.append(valSpan);

    if (hasHistory) {
      const deltaTxt = formatLabDelta(draws[0], draws[1]);
      if (deltaTxt) {
        const dEl = document.createElement("span");
        dEl.className = "lab-delta num";
        dEl.textContent = deltaTxt;
        dEl.title = `Change since ${draws[1].test_date} (${draws[1].value_text || draws[1].value_num})`;
        valMain.append(dEl);
      }
    }
    valWrap.append(valMain);

    if (hasHistory) {
      const chronoPts = [...draws]
        .reverse()
        .filter((d) => d.value_num !== null && d.value_num !== undefined)
        .map((d) => ({ date: d.test_date, value: d.value_num }));
      if (chronoPts.length >= 2) {
        const flagNorm = String(lb.flag || "").trim().toLowerCase();
        const dotColor =
          flagNorm === "abnormal" || flagNorm === "critical"
            ? "var(--danger)"
            : flagNorm && flagNorm !== "normal"
              ? "var(--warm)"
              : "var(--ok)";
        const spark = renderMiniSparkline(chronoPts, {
          refLow: lb.ref_low,
          refHigh: lb.ref_high,
          dotColor,
          ariaLabel: `${lb.biomarker} trend across ${chronoPts.length} draws: ${chronoPts[0].value} to ${chronoPts[chronoPts.length - 1].value}`,
        });
        if (spark) {
          const sparkBtn = document.createElement("button");
          sparkBtn.type = "button";
          sparkBtn.className = "lab-spark-btn";
          sparkBtn.title = isExpanded ? "Hide draw history" : "Click to inspect draw history";
          sparkBtn.setAttribute("aria-expanded", String(isExpanded));
          sparkBtn.append(spark);
          sparkBtn.addEventListener("click", toggleExpand);
          valWrap.append(sparkBtn);
        }
      }
    }
    tdVal.append(valWrap);

    const tdRef = document.createElement("td");
    tdRef.className = "num muted";
    const refCell = document.createElement("div");
    refCell.className = "lab-ref-cell";
    const refTxt = document.createElement("span");
    refTxt.textContent = formatRefRange(lb);
    refCell.append(refTxt);
    const rangeBar = buildLabRangeBar(lb);
    if (rangeBar) refCell.append(rangeBar);
    tdRef.append(refCell);

    const tdFlag = document.createElement("td");
    const pill = document.createElement("span");
    pill.className = `pill ${getLabFlagToneClass(lb.flag)}`;
    pill.textContent = formatLabFlagLabel(lb.flag);
    tdFlag.append(pill);

    const tdAct = document.createElement("td");
    tdAct.className = "lab-actions";
    tdAct.append(makeLabActionWrap(lb, draws));

    tr.append(thBio, tdDate, tdPanel, tdVal, tdRef, tdFlag, tdAct);
    tbody.append(tr);

    if (isExpanded) {
      const hRow = document.createElement("tr");
      hRow.className = "lab-history-row";
      const hCell = document.createElement("td");
      hCell.colSpan = 7;

      const histBox = document.createElement("div");
      histBox.className = "lab-history-list";
      const histTitle = document.createElement("div");
      histTitle.className = "lab-history-heading";
      histTitle.textContent = `Draw history for ${lb.biomarker} (${draws.length} results)`;
      histBox.append(histTitle);

      for (let i = 0; i < draws.length; i += 1) {
        const d = draws[i];
        const prev = draws[i + 1] || null;
        const itemRow = document.createElement("div");
        itemRow.className = "lab-history-item";

        const left = document.createElement("div");
        left.className = "row-inline";
        const dt = document.createElement("span");
        dt.className = "num strong";
        dt.textContent = d.test_date;
        const dv = document.createElement("span");
        dv.className = "num";
        const dValStr = d.value_text || (d.value_num != null ? String(d.value_num) : "—");
        dv.textContent = `${dValStr} ${d.unit || ""}`.trim();
        left.append(dt, dv);

        const dDelta = formatLabDelta(d, prev);
        if (dDelta) {
          const dd = document.createElement("span");
          dd.className = "lab-delta num";
          dd.textContent = dDelta;
          left.append(dd);
        }

        const dp = document.createElement("span");
        dp.className = `pill ${getLabFlagToneClass(d.flag)}`;
        dp.textContent = formatLabFlagLabel(d.flag);
        left.append(dp);

        const dBar = buildLabRangeBar(d);
        if (dBar) left.append(dBar);
        if (d.notes) {
          const dn = document.createElement("span");
          dn.className = "muted";
          dn.style.fontSize = "0.78rem";
          dn.textContent = d.notes;
          left.append(dn);
        }

        itemRow.append(left, makeLabActionWrap(d, draws));
        histBox.append(itemRow);
      }

      hCell.append(histBox);
      hRow.append(hCell);
      tbody.append(hRow);
    }
  }
  table.append(thead, tbody);
  wrap.append(table);
  labsEl.append(wrap);
}

function updateProfileUnitLabels(units, { convertInputs = false, prevUnits = null } = {}) {
  const toMetric = units === "metric";
  setText("prof-height-label", toMetric ? "Height (cm)" : "Height (in)");
  setText("prof-target-weight-label", toMetric ? "Target Weight (kg)" : "Target Weight (lb)");
  const hInput = $("prof-height");
  const wInput = $("prof-target-weight");
  if (hInput) {
    hInput.min = toMetric ? "90" : "36";
    hInput.max = toMetric ? "243" : "96";
  }
  if (convertInputs && prevUnits && prevUnits !== units) {
    if (hInput && hInput.value.trim()) {
      const v = Number(hInput.value);
      if (!Number.isNaN(v)) {
        hInput.value = toMetric ? (v * CM_PER_IN).toFixed(1) : (v / CM_PER_IN).toFixed(1);
      }
    }
    if (wInput && wInput.value.trim()) {
      const v = Number(wInput.value);
      if (!Number.isNaN(v)) {
        wInput.value = toMetric ? (v / LB_PER_KG).toFixed(1) : (v * LB_PER_KG).toFixed(1);
      }
    }
  }
  state.profileFormUnits = units;
}

function setProfileDirty(dirty) {
  state.profileDirty = Boolean(dirty);
  const pill = $("profile-dirty-pill");
  if (pill) pill.hidden = !state.profileDirty;
  if (state.profileDirty) setText("profile-save-status", "");
}

function computeMedAdherence30d(med, medEvents) {
  const todayStr = localIsoDate();
  const [ty, tm, td] = todayStr.split("-").map(Number);
  const todayDt = new Date(ty, tm - 1, td);
  const cutoffDt = new Date(ty, tm - 1, td - 29);
  const cutoffStr = `${cutoffDt.getFullYear()}-${String(cutoffDt.getMonth() + 1).padStart(2, "0")}-${String(cutoffDt.getDate()).padStart(2, "0")}`;

  const matching = (medEvents || []).filter(
    (ev) =>
      ev.regimen_id === med.id &&
      (ev.status || "taken") === "taken" &&
      String(ev.local_date || "").slice(0, 10) >= cutoffStr,
  );
  const distinctDays = new Set(matching.map((ev) => String(ev.local_date || "").slice(0, 10))).size;

  if (med.schedule_slot === "prn") {
    return {
      text: `30d: ${matching.length} ${matching.length === 1 ? "dose" : "doses"}`,
      cls: "",
    };
  }

  let daysActive = 30;
  if (med.started_on && med.started_on.length >= 10) {
    const [sy, sm, sd] = med.started_on.slice(0, 10).split("-").map(Number);
    const startDt = new Date(sy, sm - 1, sd);
    if (!Number.isNaN(startDt.getTime())) {
      const diff = Math.floor((todayDt - startDt) / 86400000) + 1;
      daysActive = Math.max(1, Math.min(30, diff));
    }
  }

  if (med.schedule_slot === "weekly") {
    const expectedWeeks = Math.max(1, Math.min(4, Math.ceil(daysActive / 7)));
    const pct = Math.min(100, Math.round((distinctDays / expectedWeeks) * 100));
    const cls = pct >= 75 ? "pill-ok" : pct >= 50 ? "pill-warn" : expectedWeeks >= 2 ? "pill-danger" : "";
    return {
      text: `30d: ${distinctDays}/${expectedWeeks} wk`,
      cls,
    };
  }

  const pct = Math.min(100, Math.round((distinctDays / daysActive) * 100));
  const cls =
    daysActive < 4
      ? pct >= 85
        ? "pill-ok"
        : ""
      : pct >= 85
        ? "pill-ok"
        : pct >= 55
          ? "pill-warn"
          : "pill-danger";
  return {
    text: `30d: ${distinctDays}/${daysActive}d (${pct}%)`,
    cls,
  };
}

function renderMedsLabsProfile(prof) {
  const medsEl = $("meds-list");
  medsEl.replaceChildren();
  const visibleMeds = state.meds.filter((m) => !pendingDeletes.has(`med:${m.id}`));
  if (!visibleMeds.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "No medications or supplements recorded.";
    medsEl.append(p);
  }
  for (const m of visibleMeds) {
    const row = document.createElement("div");
    row.className = "med-row";
    const top = document.createElement("div");
    top.className = "row-between";
    const left = document.createElement("div");
    const nameRow = document.createElement("div");
    nameRow.className = "row-inline";
    const name = document.createElement("strong");
    name.textContent = `${m.name} ${m.dose}`.trim();
    nameRow.append(name);
    if (m.active) {
      const adh = computeMedAdherence30d(m, state.medEvents);
      const adhPill = document.createElement("span");
      adhPill.className = `pill med-adherence-badge num${adh.cls ? ` ${adh.cls}` : ""}`;
      adhPill.textContent = adh.text;
      nameRow.append(adhPill);
    } else {
      const stoppedPill = document.createElement("span");
      stoppedPill.className = "pill";
      stoppedPill.textContent = "Stopped";
      nameRow.append(stoppedPill);
    }
    const meta = document.createElement("div");
    meta.className = "muted";
    meta.style.fontSize = "0.8rem";
    const kindLabel = m.kind === "supplement" ? "Supplement" : "Medication";
    const schedLabel = formatMedScheduleLabel(m.schedule_slot, m.schedule_day);
    meta.textContent = `${kindLabel} · ${schedLabel} · Started ${m.started_on}${m.ended_on ? ` · Ended ${m.ended_on}` : ""}`;
    left.append(nameRow, meta);

    const actions = document.createElement("div");
    actions.className = "row-inline";
    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "btn btn-ghost btn-sm";
    editBtn.textContent = "Edit";
    editBtn.addEventListener("click", () => openEditMedDialog(m));

    const toggleBtn = document.createElement("button");
    toggleBtn.type = "button";
    toggleBtn.className = "btn btn-sm";
    toggleBtn.textContent = m.active ? "Stop" : "Reactivate";
    toggleBtn.addEventListener("click", async () => {
      try {
        await apiJson(`/api/meds/${m.id}`, {
          method: "PATCH",
          body: JSON.stringify({ active: !m.active, ended_on: m.active ? localIsoDate() : "" }),
        });
        showToast(m.active ? `Stopped ${m.name}` : `Reactivated ${m.name}`, { tone: "info" });
        await loadAllData();
      } catch (err) {
        showToast(`Could not update medication: ${err.message}`, { tone: "danger" });
      }
    });
    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn btn-ghost btn-sm text-danger";
    delBtn.textContent = "Delete";
    delBtn.addEventListener("click", () => {
      const snapshot = m;
      scheduleUndoableDelete({
        key: `med:${m.id}`,
        label: `"${m.name}"`,
        deleteUrl: `/api/meds/${m.id}`,
        removeLocal: () => {
          state.meds = state.meds.filter((x) => x.id !== m.id);
          renderMedsLabsProfile(currentProfile());
        },
        restoreLocal: () => {
          if (!state.meds.some((x) => x.id === snapshot.id)) {
            state.meds = [snapshot, ...state.meds];
          }
          renderMedsLabsProfile(currentProfile());
        },
        onCommitted: () => loadAllData(),
      });
    });
    actions.append(editBtn, toggleBtn, delBtn);
    top.append(left, actions);
    row.append(top);
    medsEl.append(row);
  }

  renderLabsTable();

  // Dirty-guard Profile fields so background refreshes never clobber unsaved user edits
  if (state.profileDirty) return;

  const units = prof.units || "us";
  $("prof-age").value = prof.age ?? "";
  $("prof-sex").value = prof.sex ?? "";
  $("prof-units").value = units;
  updateProfileUnitLabels(units);
  $("prof-height").value =
    prof.height_in != null
      ? units === "metric"
        ? (Number(prof.height_in) * CM_PER_IN).toFixed(1)
        : prof.height_in
      : "";
  const pinnedTz = (prof.timezone || "").trim();
  const deviceTz = detectClientTimezone();
  $("prof-tz").value = pinnedTz;
  $("prof-tz").placeholder = deviceTz ? `Auto (${deviceTz})` : "Auto (device timezone)";
  const tzHint = $("prof-tz-hint");
  if (tzHint) {
    if (!pinnedTz) {
      tzHint.textContent = deviceTz
        ? `Following device timezone automatically (${deviceTz}).`
        : "Following device timezone automatically.";
      tzHint.className = "muted";
    } else if (deviceTz && pinnedTz !== deviceTz) {
      tzHint.textContent = `Pinned to ${pinnedTz} (this device is in ${deviceTz}). Click Auto to follow your device.`;
      tzHint.className = "text-warm";
    } else {
      tzHint.textContent = `Pinned to ${pinnedTz}. Click Auto to follow your device when traveling.`;
      tzHint.className = "muted";
    }
  }
  $("prof-target-weight").value =
    prof.target_weight_lb != null
      ? units === "metric"
        ? (Number(prof.target_weight_lb) / LB_PER_KG).toFixed(1)
        : prof.target_weight_lb
      : "";
  $("prof-target-sleep").value = prof.target_sleep_hours ?? 7.5;
  $("prof-target-bp").value = prof.target_bp_sys ?? 120;
  $("prof-target-bp-dia").value = prof.target_bp_dia ?? 80;
  $("prof-goals").value = prof.goals_text || "";
  $("prof-notes").value = prof.health_notes || "";
  $("prof-doc-q").value = (prof.doctor_questions || []).join("\n");
}

// ── Actions & Modals ─────────────────────────────────────────────────────────

async function toggleInterventionOnDate(id, localDate, status) {
  try {
    await apiJson(`/api/interventions/${id}/checkin`, {
      method: "POST",
      body: JSON.stringify({ local_date: localDate, status }),
    });
    const label = status === "clear" ? "Cleared" : `Marked ${status}`;
    showToast(`${localDate}: ${label}`, { tone: status === "done" ? "ok" : "info" });
    await loadAllData();
  } catch (err) {
    showToast(`Could not update habit check-in: ${err.message}`, { tone: "danger" });
  }
}

async function toggleInterventionToday(id, status) {
  await toggleInterventionOnDate(id, activeTodayIso(), status);
}

function formatFileSize(bytes) {
  const n = Number(bytes || 0);
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${Math.round(n / 1024)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

function renderAttachedFileChips() {
  const wrap = $("omni-preview-wrap");
  const chips = $("omni-file-chips");
  const clearBtn = $("omni-clear-file-btn");
  if (!wrap || !chips) return;
  chips.replaceChildren();
  const list = state.attachedFiles;
  if (!list.length) {
    wrap.hidden = true;
    $("omni-file-input").value = "";
    $("omni-keep-lab").checked = false;
    return;
  }
  wrap.hidden = false;
  if (clearBtn) {
    clearBtn.textContent = list.length > 1 ? `Clear all (${list.length})` : "Remove";
  }
  for (const item of list) {
    const chip = document.createElement("div");
    chip.className = "omni-file-chip";
    chip.dataset.fileId = item.id;

    if (!item.isPdf && item.dataUrl) {
      const thumb = document.createElement("img");
      thumb.className = "omni-file-thumb";
      thumb.src = item.dataUrl;
      thumb.alt = "";
      chip.append(thumb);
    } else {
      const badge = document.createElement("span");
      badge.className = "omni-file-badge";
      badge.textContent = item.isPdf ? "PDF" : "IMG";
      chip.append(badge);
    }

    const info = document.createElement("div");
    info.className = "omni-file-chip-info";
    const nameEl = document.createElement("span");
    nameEl.className = "omni-file-chip-name";
    nameEl.textContent = item.file.name || "Pasted screenshot";
    nameEl.title = item.file.name || "Pasted screenshot";
    const sizeEl = document.createElement("span");
    sizeEl.className = "omni-file-chip-size num";
    sizeEl.textContent = formatFileSize(item.file.size);
    info.append(nameEl, sizeEl);

    const rm = document.createElement("button");
    rm.type = "button";
    rm.className = "omni-chip-remove";
    rm.textContent = "✕";
    rm.setAttribute("aria-label", `Remove ${item.file.name || "attachment"}`);
    rm.addEventListener("click", () => removeAttachedFile(item.id));

    chip.append(info, rm);
    chips.append(chip);
  }
}

function addAttachedFiles(fileList) {
  const incoming = Array.from(fileList || []).filter(Boolean);
  if (!incoming.length) return 0;
  let added = 0;
  let skippedLimit = 0;
  for (const file of incoming) {
    const isPdf = file.type === "application/pdf" || (file.name || "").toLowerCase().endsWith(".pdf");
    const isImg = (file.type || "").startsWith("image/") || /\.(png|jpe?g|webp|gif|heic|heif)$/i.test(file.name || "");
    if (!isPdf && !isImg) continue;
    const dup = state.attachedFiles.some(
      (x) =>
        x.file.name === file.name &&
        x.file.size === file.size &&
        x.file.lastModified === file.lastModified &&
        Boolean(file.name),
    );
    if (dup) continue;
    if (state.attachedFiles.length >= 10) {
      skippedLimit += 1;
      continue;
    }
    const entry = {
      id: `att_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`,
      file,
      dataUrl: "",
      isPdf,
    };
    state.attachedFiles.push(entry);
    added += 1;
    if (isPdf) {
      $("omni-keep-lab").checked = true;
    } else {
      compressImageToDataUrl(file)
        .then((dataUrl) => {
          entry.dataUrl = dataUrl;
          renderAttachedFileChips();
        })
        .catch(() => {});
    }
  }
  if (skippedLimit > 0) {
    showToast("Maximum 10 attachments queued at once.", { tone: "warm" });
  }
  renderAttachedFileChips();
  return added;
}

function removeAttachedFile(id) {
  state.attachedFiles = state.attachedFiles.filter((x) => x.id !== id);
  if (!state.attachedFiles.some((x) => x.isPdf)) {
    $("omni-keep-lab").checked = false;
  }
  renderAttachedFileChips();
}

function clearAttachedFiles() {
  state.attachedFiles = [];
  renderAttachedFileChips();
}

async function handleOmniSubmit(e) {
  e.preventDefault();
  const text = $("omni-input").value.trim();
  const queued = [...state.attachedFiles];
  if (!text && !queued.length) {
    setText("omni-status", "Type an entry or paste/attach screenshot(s) or lab PDF(s) first.");
    return;
  }
  const hasPdf = queued.some((q) => q.isPdf);
  const btn = $("omni-submit-btn");
  btn.disabled = true;
  setText(
    "omni-status",
    queued.length > 1
      ? `Processing ${queued.length} attachments...`
      : hasPdf
        ? "Extracting lab results from PDF..."
        : queued.length
          ? "Extracting from screenshot..."
          : "Parsing & saving...",
  );

  const localDate = localIsoDate();
  const occurredAt = localIsoDatetime();
  const keepLab = $("omni-keep-lab").checked;

  // Check if offline or host server asleep — queue locally in IndexedDB!
  const awake = navigator.onLine && (await checkServerAwake(2200));
  if (!awake) {
    if (hasPdf) {
      setText("omni-status", "Server is asleep/offline — wake the server before uploading lab PDFs.");
      btn.disabled = false;
      return;
    }
    if (!queued.length) {
      await enqueuePendingLog({
        text,
        local_date: localDate,
        occurred_at: occurredAt,
        image_data_url: "",
        image_name: "",
        keep_lab_file: keepLab,
      });
    } else {
      for (let i = 0; i < queued.length; i += 1) {
        const item = queued[i];
        const dataUrl = item.dataUrl || (await compressImageToDataUrl(item.file));
        await enqueuePendingLog({
          text: i === 0 ? text : "",
          local_date: localDate,
          occurred_at: occurredAt,
          image_data_url: dataUrl,
          image_name: item.file.name || `screenshot_${i + 1}.jpg`,
          keep_lab_file: keepLab,
        });
      }
    }
    $("omni-input").value = "";
    clearAttachedFiles();
    const countLabel = queued.length > 1 ? `${queued.length} attachments` : "entry";
    setText("omni-status", `Server asleep/offline — saved ${countLabel} to local queue! Will sync once awake.`);
    btn.disabled = false;
    await refreshOfflineQueueBanner();
    return;
  }

  const submitOne = async (partText, fileObj) => {
    const fd = new FormData();
    fd.append("text", partText);
    fd.append("local_date", localDate);
    fd.append("occurred_at", occurredAt);
    fd.append("keep_lab_file", keepLab ? "true" : "false");
    if (fileObj) {
      fd.append("file", fileObj, fileObj.name || "screenshot.png");
    }
    const resp = await fetch("/api/omni-log", {
      method: "POST",
      body: fd,
      credentials: "same-origin",
      headers: tzHeaders(),
    });
    if (resp.status === 401) {
      showAuthGate();
      $("dev-login-wrap").hidden = !state.config.dev_bypass_enabled;
      initGoogleSignIn();
      const authErr = new Error("Please sign in.");
      authErr.isAuthError = true;
      throw authErr;
    }
    if (!resp.ok) {
      const errBody = await resp.json().catch(() => ({}));
      throw new Error(errBody.detail || `Failed (${resp.status})`);
    }
    return await resp.json();
  };

  try {
    if (queued.length <= 1) {
      const res = await submitOne(text, queued[0]?.file || null);
      $("omni-input").value = "";
      clearAttachedFiles();
      const c = res.created || {};
      const total =
        (c.entries?.length || 0) + (c.vitals?.length || 0) + (c.med_events?.length || 0) + (c.labs?.length || 0);
      const purgeNote = res.screenshot_purged ? " · file purged" : "";
      if (total === 0) {
        setText("omni-status", res.summary || "No structured items could be saved from that upload.");
      } else if (res.summary) {
        setText("omni-status", `${res.summary} (${total} saved${purgeNote})`);
      } else {
        setText("omni-status", `Logged ${total} item${total === 1 ? "" : "s"}${purgeNote}.`);
      }
      await loadAllData();
      return;
    }

    // Multi-file sequential batch with live progress & partial-failure preservation
    let totalSaved = 0;
    let purgedCount = 0;
    let abortedAuth = false;
    const failedIds = new Set();
    const errors = [];
    for (let i = 0; i < queued.length; i += 1) {
      const item = queued[i];
      setText("omni-status", `Processing attachment ${i + 1} of ${queued.length} (${item.file.name || "image"})...`);
      try {
        const res = await submitOne(i === 0 ? text : "", item.file);
        const c = res.created || {};
        totalSaved +=
          (c.entries?.length || 0) + (c.vitals?.length || 0) + (c.med_events?.length || 0) + (c.labs?.length || 0);
        if (res.screenshot_purged) purgedCount += 1;
      } catch (err) {
        if (err?.isAuthError) {
          abortedAuth = true;
          for (let j = i; j < queued.length; j += 1) failedIds.add(queued[j].id);
          errors.push(err.message);
          break;
        }
        failedIds.add(item.id);
        errors.push(`${item.file.name || `file ${i + 1}`}: ${err.message}`);
      }
    }

    if (abortedAuth) {
      state.attachedFiles = state.attachedFiles.filter((x) => failedIds.has(x.id));
      renderAttachedFileChips();
      setText("omni-status", "Please sign in to upload attachments.");
      return;
    }

    if (!failedIds.size) {
      $("omni-input").value = "";
      clearAttachedFiles();
      const purgeNote = purgedCount ? ` · ${purgedCount} file${purgedCount === 1 ? "" : "s"} purged` : "";
      setText(
        "omni-status",
        `Processed ${queued.length} files — ${totalSaved} item${totalSaved === 1 ? "" : "s"} saved${purgeNote}.`,
      );
      showToast(`Logged ${totalSaved} item${totalSaved === 1 ? "" : "s"} from ${queued.length} files`, { tone: "ok" });
    } else {
      state.attachedFiles = state.attachedFiles.filter((x) => failedIds.has(x.id));
      renderAttachedFileChips();
      if (!failedIds.has(queued[0].id)) $("omni-input").value = "";
      setText(
        "omni-status",
        `Saved ${totalSaved} item${totalSaved === 1 ? "" : "s"}, ${failedIds.size} failed: ${errors[0]}`,
      );
      showToast(`${failedIds.size} attachment${failedIds.size === 1 ? "" : "s"} failed — kept queued for retry.`, {
        tone: "danger",
      });
    }
    await loadAllData();
  } catch (err) {
    setText("omni-status", `Error: ${err.message}`);
  } finally {
    btn.disabled = false;
  }
}

function setQuickFillStatus(elId, msg, { isError = false } = {}) {
  const el = $(elId);
  if (!el) return;
  el.textContent = msg;
  el.classList.toggle("is-error", Boolean(isError));
}

function applyMedFields(fields, { sourceLabel = "quick fill" } = {}) {
  if (!fields || typeof fields !== "object") return 0;
  const touched = [];
  if (fields.name) {
    $("mf-name").value = fields.name;
    touched.push($("mf-name"));
  }
  if (fields.kind && ["medication", "supplement"].includes(fields.kind)) {
    $("mf-kind").value = fields.kind;
    touched.push($("mf-kind"));
  }
  if (fields.dose) {
    $("mf-dose").value = fields.dose;
    touched.push($("mf-dose"));
  }
  if (fields.schedule_slot) {
    $("mf-slot").value = fields.schedule_slot;
    touched.push($("mf-slot"));
    $("mf-day-wrap").hidden = $("mf-slot").value !== "weekly";
  }
  if (fields.schedule_slot === "weekly" && fields.schedule_day) {
    $("mf-day").value = fields.schedule_day;
    touched.push($("mf-day"));
  }
  if (fields.started_on) {
    $("mf-started").value = fields.started_on;
    touched.push($("mf-started"));
  }
  if (fields.notes) {
    $("mf-notes").value = fields.notes;
    touched.push($("mf-notes"));
  }
  flashAutofilled(touched);
  if (touched.length) {
    setQuickFillStatus(
      "mf-quickfill-status",
      `Prefilled ${touched.length} field${touched.length === 1 ? "" : "s"} from ${sourceLabel}. Review & save.`,
    );
  } else {
    setQuickFillStatus("mf-quickfill-status", "No fields detected — enter details below.", { isError: true });
  }
  return touched.length;
}

async function extractMedFromPhoto(file) {
  if (!file) return;
  const photoBtn = $("mf-photo-btn");
  if (photoBtn) photoBtn.disabled = true;
  setQuickFillStatus("mf-quickfill-status", `Reading ${file.name || "bottle photo"} with AI...`);
  try {
    const fd = new FormData();
    fd.append("file", file, file.name || "bottle.png");
    const extraTxt = $("mf-quickfill")?.value.trim() || "";
    if (extraTxt) fd.append("text", extraTxt);
    const resp = await fetch("/api/meds/extract", {
      method: "POST",
      body: fd,
      credentials: "same-origin",
      headers: tzHeaders(),
    });
    if (resp.status === 401) {
      showAuthGate();
      $("dev-login-wrap").hidden = !state.config.dev_bypass_enabled;
      initGoogleSignIn();
      return;
    }
    if (!resp.ok) {
      const errBody = await resp.json().catch(() => ({}));
      throw new Error(errBody.detail || `Extraction failed (${resp.status})`);
    }
    const res = await resp.json();
    applyMedFields(res.extracted, { sourceLabel: "bottle photo (image purged)" });
  } catch (err) {
    setQuickFillStatus("mf-quickfill-status", err.message, { isError: true });
    showToast(`Bottle scan unavailable: ${err.message}`, { tone: "warm" });
  } finally {
    if (photoBtn) photoBtn.disabled = false;
  }
}

function applyInterventionQuickFill(rawText) {
  const parsed = parseInterventionQuickFill(rawText);
  if (!parsed) {
    setQuickFillStatus("if-quickfill-status", "Type a short habit or experiment first.", { isError: true });
    return;
  }
  const touched = [];
  if (parsed.title) {
    $("if-title").value = parsed.title;
    touched.push($("if-title"));
  }
  if (parsed.rule_text) {
    $("if-rule").value = parsed.rule_text;
    touched.push($("if-rule"));
  }
  if (parsed.status) {
    $("if-status").value = parsed.status;
    touched.push($("if-status"));
  }
  if (parsed.target_metric) {
    $("if-metric").value = parsed.target_metric;
    touched.push($("if-metric"));
  }
  if (parsed.target_direction) {
    $("if-dir").value = parsed.target_direction;
    touched.push($("if-dir"));
  }
  if (parsed.auto_detect_rule !== undefined) {
    $("if-auto").value = parsed.auto_detect_rule;
    if (parsed.auto_detect_rule) touched.push($("if-auto"));
  }
  if (parsed.outcome_lag_days !== undefined && $("if-lag")) {
    $("if-lag").value = String(parsed.outcome_lag_days ? 1 : 0);
    touched.push($("if-lag"));
  }
  if (parsed.duration_days && !$("if-days-wrap").hidden) {
    $("if-days").value = String(parsed.duration_days);
    touched.push($("if-days"));
  }
  if (parsed.hypothesis) {
    $("if-hyp").value = parsed.hypothesis;
    touched.push($("if-hyp"));
  }
  flashAutofilled(touched);
  setQuickFillStatus(
    "if-quickfill-status",
    `Prefilled ${touched.length} field${touched.length === 1 ? "" : "s"}. Review & save.`,
  );
}

function openEditEntryDialog(entry) {
  const dlg = $("entry-dialog");
  state.editingEntryMetrics = { ...(entry.metrics || {}) };
  $("ef-id").value = entry.id;
  $("ef-title").value = entry.title || "";
  $("ef-type").value = entry.entry_type || "meal";
  $("ef-occurred").value = toDatetimeLocalValue(entry.occurred_at, entry.local_date);
  $("ef-tags").value = (entry.tags || []).join(", ");
  const m = entry.metrics || {};
  $("ef-kcal").value = m.kcal ?? "";
  $("ef-protein").value = m.protein_g ?? "";
  $("ef-sodium").value = m.sodium_mg ?? "";
  $("ef-dur").value = m.duration_min ?? "";
  $("ef-notes").value = entry.notes || "";
  dlg.showModal();
}

function openEditVitalDialog(vital) {
  const dlg = $("edit-vital-dialog");
  const prof = currentProfile();
  const metric = isMetric(prof);
  $("edit-vital-dialog-title").textContent = `Edit ${formatTimelineTypeLabel(vital.vital_type)} Vital`;
  $("vf-id").value = vital.id;
  $("vf-type").value = vital.vital_type;
  $("vf-recorded").value = toDatetimeLocalValue(vital.recorded_at, vital.local_date);
  $("vf-notes").value = vital.notes || "";

  $("vf-weight-fields").hidden = vital.vital_type !== "weight";
  $("vf-bp-fields").hidden = vital.vital_type !== "bp";
  $("vf-sleep-fields").hidden = vital.vital_type !== "sleep";

  if (vital.vital_type === "weight") {
    setText("vf-weight-label", metric ? "Weight (kg)" : "Weight (lb)");
    $("vf-weight").value = lbToDisplay(vital.weight_lb, prof) ?? "";
    $("vf-bf").value = vital.body_fat_pct ?? "";
  } else if (vital.vital_type === "bp") {
    $("vf-sys").value = vital.systolic ?? "";
    $("vf-dia").value = vital.diastolic ?? "";
    $("vf-pulse").value = vital.pulse ?? "";
    $("vf-tod").value = vital.time_of_day || "am";
  } else if (vital.vital_type === "sleep") {
    $("vf-sleep-hrs").value = vital.sleep_hours ?? "";
    $("vf-sleep-qual").value = vital.sleep_quality ?? "";
    $("vf-awakenings").value = vital.awakenings ?? "";
    $("vf-rhr").value = vital.resting_hr ?? "";
    $("vf-hrv").value = vital.hrv_ms ?? "";
  }
  dlg.showModal();
}

function openEditInterventionDialog(iv) {
  $("intervention-form").reset();
  if ($("if-quickfill")) $("if-quickfill").value = "";
  setQuickFillStatus("if-quickfill-status", "");
  $("int-dialog-title").textContent = "Edit Habit / Experiment";
  $("if-submit-btn").textContent = "Save Changes";
  $("if-id").value = iv.id;
  $("if-title").value = iv.title || "";
  $("if-rule").value = iv.rule_text || "";
  $("if-status").value = iv.status || "testing";
  $("if-metric").value = iv.target_metric || "sleep_hours";
  $("if-dir").value = iv.target_direction || "higher";
  $("if-auto").value = iv.auto_detect_rule || "";
  if ($("if-lag")) $("if-lag").value = String(Number(iv.outcome_lag_days || 0) >= 1 ? 1 : 0);
  $("if-days").value = iv.planned_days || 14;
  $("if-days-wrap").hidden = true;
  $("if-hyp").value = iv.hypothesis || "";
  $("if-proven").value = iv.proven_effect_summary || "";
  $("if-outcome").value = iv.outcome_notes || "";
  $("if-edit-extras").hidden = false;
  $("intervention-dialog").showModal();
}

function openNewProtocolDialog({ title = "", when_to_use = "", tags = "", body_md = "", source = "manual" } = {}) {
  $("protocol-form").reset();
  $("protocol-modal-title").textContent = "New Protocol / Guide";
  $("pf-submit-btn").textContent = "Save Protocol";
  $("pf-id").value = "";
  $("pf-source").value = source || "manual";
  $("pf-title").value = title || "";
  $("pf-when").value = when_to_use || "";
  $("pf-tags").value = Array.isArray(tags) ? tags.join(", ") : String(tags || "");
  $("pf-body").value = body_md || "";
  $("protocol-modal").showModal();
  if (title || body_md) {
    flashAutofilled([$("pf-title"), $("pf-body")]);
  }
}

function openEditProtocolDialog(proto) {
  $("protocol-form").reset();
  $("protocol-modal-title").textContent = "Edit Protocol / Guide";
  $("pf-submit-btn").textContent = "Save Changes";
  $("pf-id").value = proto.id || "";
  $("pf-source").value = proto.source || "manual";
  $("pf-title").value = proto.title || "";
  $("pf-when").value = proto.when_to_use || "";
  $("pf-tags").value = Array.isArray(proto.tags) ? proto.tags.join(", ") : "";
  $("pf-body").value = proto.body_md || "";
  $("protocol-modal").showModal();
}

function openNewIdeaDialog({ title = "", rule_text = "", hypothesis = "", rawText = "" } = {}) {
  $("intervention-form").reset();
  if ($("if-quickfill")) $("if-quickfill").value = "";
  setQuickFillStatus("if-quickfill-status", rawText ? "Prefilled from Advisor reply — review & save to Ideas / Up Next." : "");
  $("int-dialog-title").textContent = "New Experiment Idea";
  $("if-submit-btn").textContent = "Save Idea";
  $("if-id").value = "";
  $("if-days-wrap").hidden = false;
  $("if-edit-extras").hidden = true;

  const parsed = rawText ? parseInterventionQuickFill(title || rawText.slice(0, 220)) : null;
  const finalTitle = title || parsed?.title || "";
  const finalRule = rule_text || finalTitle;
  const finalMetric = parsed?.target_metric || "sleep_hours";
  const finalDir = parsed?.target_direction || (LOWER_IS_BETTER_METRICS.has(finalMetric) ? "lower" : "higher");
  const finalAuto = parsed?.auto_detect_rule || "";
  const finalLag = inferOutcomeLagDaysClient({
    target_metric: finalMetric,
    auto_detect_rule: finalAuto,
    title: finalTitle,
    rule_text: finalRule,
    hypothesis: hypothesis || rawText.slice(0, 300),
  });

  $("if-title").value = finalTitle;
  $("if-rule").value = finalRule;
  $("if-status").value = "idea";
  $("if-metric").value = finalMetric;
  $("if-dir").value = finalDir;
  $("if-auto").value = finalAuto;
  if ($("if-lag")) $("if-lag").value = String(finalLag);
  $("if-days").value = String(parsed?.duration_days || 14);
  $("if-hyp").value = hypothesis || "";
  $("intervention-dialog").showModal();
  if (rawText) {
    flashAutofilled([$("if-title"), $("if-rule"), $("if-status"), $("if-hyp")]);
  }
}

function openEditMedDialog(med) {
  $("med-form").reset();
  if ($("mf-quickfill")) $("mf-quickfill").value = "";
  setQuickFillStatus("mf-quickfill-status", "");
  $("med-dialog-title").textContent = "Edit Medication / Supplement";
  $("mf-submit-btn").textContent = "Save Changes";
  $("mf-id").value = med.id;
  $("mf-name").value = med.name || "";
  $("mf-kind").value = med.kind || "medication";
  $("mf-dose").value = med.dose || "";
  $("mf-slot").value = med.schedule_slot || "morning";
  $("mf-day").value = med.schedule_day || "friday";
  $("mf-day-wrap").hidden = $("mf-slot").value !== "weekly";
  $("mf-started").value = med.started_on || localIsoDate();
  $("mf-ended").value = med.ended_on || "";
  $("mf-ended-wrap").hidden = false;
  $("mf-notes").value = med.notes || "";
  $("med-dialog").showModal();
}

function openEditLabDialog(lb) {
  $("lab-form").reset();
  $("lab-dialog-title").textContent = "Edit Lab Result";
  $("lf-submit-btn").textContent = "Save Changes";
  $("lf-id").value = lb.id;
  $("lf-date").value = lb.test_date || localIsoDate();
  $("lf-panel").value = lb.panel_name || "General";
  $("lf-bio").value = lb.biomarker || "";
  $("lf-val").value = lb.value_text || (lb.value_num != null ? String(lb.value_num) : "");
  $("lf-unit").value = lb.unit || "";
  $("lf-ref-low").value = lb.ref_low ?? "";
  $("lf-ref-high").value = lb.ref_high ?? "";
  $("lf-flag").value = lb.flag || "normal";
  $("lf-notes").value = lb.notes || "";
  $("lab-dialog").showModal();
}

async function downloadExport(format) {
  try {
    const resp = await fetch(`/api/export?format=${encodeURIComponent(format)}`, {
      credentials: "same-origin",
      headers: tzHeaders(),
    });
    if (resp.status === 401) {
      showAuthGate();
      $("dev-login-wrap").hidden = !state.config.dev_bypass_enabled;
      initGoogleSignIn();
      return;
    }
    if (!resp.ok) {
      const body = await resp.json().catch(() => ({}));
      throw new Error(body.detail || `Export failed (${resp.status})`);
    }
    const blob = await resp.blob();
    const disp = resp.headers.get("Content-Disposition") || "";
    const match = disp.match(/filename="([^"]+)"/);
    const filename = match ? match[1] : `health-export-${localIsoDate()}.${format}`;
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.append(a);
    a.click();
    a.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    showToast(`Downloaded ${filename}`, { tone: "ok" });
  } catch (err) {
    showToast(`Export failed: ${err.message}`, { tone: "danger" });
  }
}

// ── AI Health Advisor Split-Pane & Zero-Leak Streaming (§3.2 & §4) ───────────

function setAdvisorOpen(open, opts) {
  state.advisorOpen = Boolean(open);
  if (state.advisorController) {
    state.advisorController.setAdvisorOpen(open, opts);
  }
}

function sanitizeStreamingProposals(rawText, fenceTag, { isFinal = false } = {}) {
  const src = String(rawText || "");
  const tag = String(fenceTag || "").trim().toLowerCase();
  if (!tag) {
    return { text: src, pendingProposals: 0, buildingProposal: false, titles: [], malformedBlocks: [] };
  }

  const escaped = tag.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const marker = "```" + tag;
  const titles = [];
  const malformedBlocks = [];
  let pendingProposals = 0;
  let buildingProposal = false;

  const peekTitle = (block) => {
    const m = block.match(/"title"\s*:\s*"((?:[^"\\]|\\.){1,120})"/);
    if (!m) return "";
    try {
      return String(JSON.parse(`"${m[1]}"`)).trim();
    } catch {
      return m[1].trim();
    }
  };

  // 1. Strip completed fenced proposal blocks
  const completeRe = new RegExp("```" + escaped + "(?:[ \\t]*(?:\\r?\\n|\\{))[\\s\\S]*?```", "gi");
  let cleaned = src.replace(completeRe, (match) => {
    if (isFinal) {
      malformedBlocks.push(match);
    } else {
      pendingProposals += 1;
      const t = peekTitle(match);
      if (t) titles.push(t);
    }
    return "";
  });

  // 2. Strip unclosed opening proposal block
  const openRe = new RegExp("```" + escaped + "(?:[ \\t]*(?:\\r?\\n|\\{|$))", "i");
  const openIdx = cleaned.search(openRe);
  if (openIdx !== -1) {
    const tail = cleaned.slice(openIdx);
    cleaned = cleaned.slice(0, openIdx);
    if (isFinal) {
      malformedBlocks.push(tail);
    } else {
      const t = peekTitle(tail);
      if (t) titles.push(t);
      buildingProposal = true;
      pendingProposals += 1;
    }
  } else if (!isFinal) {
    // 3. Hold back any end-of-stream partial prefix of ```<fenceTag> (zero backtick flicker)
    const lower = cleaned.toLowerCase();
    const maxLen = Math.min(marker.length, cleaned.length);
    for (let k = maxLen; k >= 1; k -= 1) {
      const suffix = lower.slice(-k);
      if (!marker.startsWith(suffix)) continue;
      cleaned = cleaned.slice(0, cleaned.length - k);
      // Only show "Building proposal..." once prefix distinguishes from ```python / ```json
      if (k >= Math.min(6, marker.length)) {
        buildingProposal = true;
      }
      break;
    }
  }

  return {
    text: cleaned.trimEnd(),
    pendingProposals,
    buildingProposal,
    titles,
    malformedBlocks,
  };
}

function attachScrollYieldingAutoScroll(scrollerEl) {
  let autoScroll = true;
  const disable = () => {
    autoScroll = false;
  };
  scrollerEl.addEventListener("wheel", disable, { passive: true });
  scrollerEl.addEventListener("touchmove", disable, { passive: true });

  return {
    scrollToBottomIfActive() {
      if (!autoScroll) return;
      scrollerEl.scrollTop = scrollerEl.scrollHeight;
    },
    keepElementTopInView(turnEl) {
      if (!autoScroll || !turnEl) return;
      const top =
        scrollerEl.scrollTop +
        (turnEl.getBoundingClientRect().top - scrollerEl.getBoundingClientRect().top) -
        12;
      const maxScroll = Math.max(0, scrollerEl.scrollHeight - scrollerEl.clientHeight);
      scrollerEl.scrollTop = Math.max(0, Math.min(maxScroll, top));
    },
    detach() {
      scrollerEl.removeEventListener("wheel", disable);
      scrollerEl.removeEventListener("touchmove", disable);
    },
  };
}

function createLiveTurnController(renderBubbleFn) {
  const startedAt = Date.now();
  let renderTimer = null;
  let elapsedTimer = null;

  const scheduleRender = () => {
    if (renderTimer !== null) return;
    renderTimer = window.setTimeout(() => {
      renderTimer = null;
      renderBubbleFn({ elapsedSec: Math.max(0, Math.round((Date.now() - startedAt) / 1000)) });
    }, 65);
  };

  const startElapsed = (onTick) => {
    elapsedTimer = window.setInterval(() => {
      onTick(Math.max(0, Math.round((Date.now() - startedAt) / 1000)));
    }, 1000);
  };

  const finish = () => {
    if (renderTimer !== null) {
      window.clearTimeout(renderTimer);
      renderTimer = null;
    }
    if (elapsedTimer !== null) {
      window.clearInterval(elapsedTimer);
      elapsedTimer = null;
    }
  };

  return { scheduleRender, startElapsed, finish };
}

function formatToolStepLabel(step) {
  const raw = String(step?.tool || "").toLowerCase();
  const detail = String(step?.detail || "").toLowerCase();
  if (raw.includes("command") || raw.includes("bash") || raw.includes("shell") || raw.includes("exec")) {
    if (detail.includes("python")) return "Running Python stats on your logs...";
    return "Running health data analysis...";
  }
  if (raw.includes("read") || raw.includes("view") || raw.includes("cat")) {
    if (detail.includes("meds") || detail.includes("lab")) return "Checking medications & labs...";
    if (detail.includes("intervention")) return "Reviewing habits & experiments...";
    return "Reading health logs...";
  }
  if (raw.includes("list") || raw.includes("find") || raw.includes("grep") || raw.includes("search")) {
    return "Inspecting health workspace...";
  }
  return "Analyzing your health data...";
}

function renderPendingProposalCard(container, { count = 0, titles = [] } = {}) {
  container.replaceChildren();
  if (!count) {
    container.hidden = true;
    return;
  }
  container.hidden = false;
  const card = document.createElement("div");
  card.className = "proposal-card proposal-pending";
  const head = document.createElement("div");
  head.className = "proposal-pending-head";
  const dot = document.createElement("span");
  dot.className = "pulse-dot";
  dot.setAttribute("aria-hidden", "true");
  const title = document.createElement("strong");
  title.textContent = count > 1 ? `Preparing ${count} 1-click proposals...` : "Preparing 1-click proposal...";
  head.append(dot, title);
  card.append(head);
  if (titles.length) {
    const p = document.createElement("p");
    p.textContent = titles.join(" · ");
    card.append(p);
  }
  container.append(card);
}

function renderMalformedProposalDetails(container, malformedBlocks) {
  for (const rawBlock of malformedBlocks || []) {
    const det = document.createElement("details");
    det.className = "proposal-malformed";
    const sum = document.createElement("summary");
    sum.textContent = "Unparsed proposal block (click to inspect)";
    const pre = document.createElement("pre");
    const code = document.createElement("code");
    code.textContent = rawBlock;
    pre.append(code);
    det.append(sum, pre);
    container.append(det);
  }
}

function buildStepsDetails(steps, { open = false } = {}) {
  const det = document.createElement("details");
  det.className = "tool-steps-details";
  det.open = Boolean(open);
  const sum = document.createElement("summary");
  sum.textContent = `Analysis steps (${steps.length})`;
  const chips = document.createElement("div");
  chips.className = "step-chips";
  for (const s of steps) {
    const chip = document.createElement("span");
    chip.className = "step-chip";
    chip.textContent = `${s.tool}${s.duration ? ` (${s.duration}s)` : ""}`;
    if (s.detail) chip.title = s.detail;
    chips.append(chip);
  }
  det.append(sum, chips);
  return det;
}

function buildActivityBar(initialLabel = "Thinking...") {
  const bar = document.createElement("div");
  bar.className = "chat-live-activity";
  const main = document.createElement("span");
  main.className = "chat-live-main";
  const dot = document.createElement("span");
  dot.className = "pulse-dot";
  dot.setAttribute("aria-hidden", "true");
  const label = document.createElement("span");
  label.textContent = initialLabel;
  main.append(dot, label);
  const elapsed = document.createElement("span");
  elapsed.className = "muted num";
  elapsed.textContent = "0s";
  bar.append(main, elapsed);
  return { bar, label, elapsed };
}

async function openAdvisorWithPrompt(promptText) {
  setAdvisorOpen(true);
  if (!state.activeThreadId) {
    await createNewThread();
  }
  $("advisor-input").value = promptText;
  $("advisor-form").requestSubmit();
}

async function loadThreads() {
  try {
    const res = await apiJson("/api/advisor/threads");
    state.threads = (res.threads || []).filter((t) => !pendingDeletes.has(`thread:${t.id}`));
    const sel = $("chat-thread-select");
    sel.replaceChildren();
    if (!state.threads.length) {
      const th = await apiJson("/api/advisor/threads", {
        method: "POST",
        body: JSON.stringify({ title: "Health Advisor" }),
      });
      state.threads = [th];
    }
    for (const th of state.threads) {
      const opt = document.createElement("option");
      opt.value = th.id;
      opt.textContent = th.title || "Health Advisor";
      sel.append(opt);
    }
    if (!state.activeThreadId || !state.threads.some((t) => t.id === state.activeThreadId)) {
      state.activeThreadId = state.threads[0].id;
    }
    sel.value = state.activeThreadId;
    $("chat-delete-thread-btn").hidden = state.threads.length <= 1;
    await loadThreadDetail(state.activeThreadId);
  } catch {
    // Offline
  }
}

async function createNewThread() {
  try {
    const th = await apiJson("/api/advisor/threads", {
      method: "POST",
      body: JSON.stringify({ title: "New Health Thread" }),
    });
    state.activeThreadId = th.id;
    await loadThreads();
  } catch (err) {
    showToast(`Could not create thread: ${err.message}`, { tone: "danger" });
  }
}

async function loadThreadDetail(threadId) {
  const res = await apiJson(`/api/advisor/threads/${threadId}`);
  state.activeMessages = res.messages || [];
  state.activeProposals = res.proposals || [];
  renderAdvisorMessages();
}

function buildProposalPreview(pr) {
  const p = pr.payload || {};
  const rows = [];
  if (pr.action === "start_experiment" || pr.action === "save_experiment_idea") {
    if (pr.action === "save_experiment_idea") rows.push(["Destination", "Ideas / Up Next backlog"]);
    if (p.rule_text) rows.push(["Rule", p.rule_text]);
    if (p.target_metric) {
      const metricName = METRIC_LABELS[p.target_metric] || p.target_metric.replaceAll("_", " ");
      rows.push(["Target", `${metricName} (${p.target_direction || "higher"} is better)`]);
    }
    if (p.duration_days) rows.push(["Trial", `${p.duration_days} days`]);
    if (p.auto_detect_rule) rows.push(["Auto-detect", AUTO_RULE_LABELS[p.auto_detect_rule] || p.auto_detect_rule.replaceAll("_", " ")]);
    if (Number(p.outcome_lag_days || 0) >= 1) rows.push(["Timing", `Next-morning / overnight (+${p.outcome_lag_days}d lag)`]);
    if (p.hypothesis) rows.push(["Hypothesis", p.hypothesis]);
  } else if (pr.action === "save_protocol") {
    rows.push(["Destination", "Protocols & Guides"]);
    if (p.when_to_use) rows.push(["When to use", p.when_to_use]);
    if (Array.isArray(p.tags) && p.tags.length) rows.push(["Tags", p.tags.join(", ")]);
    const bodyTxt = String(p.body_md || p.body || "").trim();
    if (bodyTxt) rows.push(["Guide", bodyTxt.length > 180 ? `${bodyTxt.slice(0, 177).trimEnd()}…` : bodyTxt]);
  } else if (pr.action === "graduate_intervention" || pr.action === "update_intervention") {
    const targetIv = (state.dashboard?.interventions || []).find((i) => i.id === p.intervention_id);
    if (targetIv) rows.push(["Habit", targetIv.title]);
    if (p.status) rows.push(["New stage", p.status]);
    if (p.proven_effect_summary) rows.push(["Effect", p.proven_effect_summary]);
    if (p.rule_text) rows.push(["Rule", p.rule_text]);
    if (p.outcome_notes) rows.push(["Notes", p.outcome_notes]);
  } else if (pr.action === "add_doctor_question") {
    rows.push(["Question", p.question || pr.summary || pr.title]);
  } else if (pr.action === "update_health_notes") {
    if (p.health_notes !== undefined && p.health_notes !== null) {
      rows.push(["Mode", "Replace Health Notes"]);
      rows.push(["New text", String(p.health_notes).slice(0, 220)]);
    } else {
      rows.push(["Mode", "Append to Health Notes"]);
      rows.push(["Note", String(p.append_note || pr.summary).slice(0, 220)]);
    }
  } else if (pr.action === "add_med_regimen") {
    if (p.name) rows.push(["Name", `${p.name}${p.dose ? ` (${p.dose})` : ""}`]);
    if (p.kind) rows.push(["Type", p.kind]);
    if (p.schedule_slot) {
      rows.push(["Schedule", p.schedule_slot === "weekly" && p.schedule_day ? `weekly (${p.schedule_day})` : p.schedule_slot]);
    }
    if (p.notes) rows.push(["Notes", p.notes]);
  }
  if (!rows.length) return null;
  const dl = document.createElement("dl");
  dl.className = "proposal-payload-preview";
  for (const [k, v] of rows) {
    const item = document.createElement("div");
    const dt = document.createElement("dt");
    dt.textContent = k;
    const dd = document.createElement("dd");
    dd.textContent = String(v);
    item.append(dt, dd);
    dl.append(item);
  }
  return dl;
}

function renderAdvisorMessages() {
  const box = $("advisor-messages");
  box.replaceChildren();
  if (!state.activeMessages.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.style.fontSize = "0.86rem";
    p.textContent =
      "Ask about your sleep, weight, blood pressure, labs, or habits. The advisor runs Python over your exact logs and can propose 1-click experiments or habits.";
    box.append(p);
    return;
  }

  const propsByMsg = new Map();
  for (const p of state.activeProposals) {
    const arr = propsByMsg.get(p.message_id) || [];
    arr.push(p);
    propsByMsg.set(p.message_id, arr);
  }

  let lastAssistantIdx = -1;
  for (let i = state.activeMessages.length - 1; i >= 0; i -= 1) {
    if (state.activeMessages[i].role === "assistant") {
      lastAssistantIdx = i;
      break;
    }
  }

  for (let idx = 0; idx < state.activeMessages.length; idx += 1) {
    const m = state.activeMessages[idx];
    const bubble = document.createElement("div");
    bubble.className = `msg-bubble ${m.role === "user" ? "msg-user" : "msg-assistant"}`;

    if (m.steps && m.steps.length) {
      bubble.append(buildStepsDetails(m.steps, { open: false }));
    }

    const body = document.createElement("div");
    body.className = "md-body";
    let cleanCopyText = m.content || "";
    if (m.role === "user") {
      body.textContent = m.content;
      bubble.append(body);
    } else {
      const sanitized = sanitizeStreamingProposals(m.content, "health-proposal", { isFinal: true });
      cleanCopyText = sanitized.text;
      renderMarkdown(body, sanitized.text);
      bubble.append(body);
      if (sanitized.malformedBlocks.length) {
        renderMalformedProposalDetails(bubble, sanitized.malformedBlocks);
      }
    }

    const props = propsByMsg.get(m.id) || [];
    const pendingProps = props.filter((pr) => pr.status === "pending");
    if (pendingProps.length >= 2) {
      const bulkBar = document.createElement("div");
      bulkBar.className = "proposal-bulk-bar";
      const bulkLabel = document.createElement("strong");
      bulkLabel.textContent = `${pendingProps.length} suggested actions`;
      const bulkBtns = document.createElement("div");
      bulkBtns.className = "row-inline";

      const applyAllBtn = document.createElement("button");
      applyAllBtn.type = "button";
      applyAllBtn.className = "btn btn-primary btn-sm";
      applyAllBtn.textContent = `Apply All (${pendingProps.length})`;
      applyAllBtn.addEventListener("click", async () => {
        applyAllBtn.disabled = true;
        dismissAllBtn.disabled = true;
        applyAllBtn.textContent = "Applying...";
        let applied = 0;
        let failed = 0;
        for (const pr of pendingProps) {
          try {
            await apiJson(`/api/advisor/proposals/${pr.id}/apply`, { method: "POST" });
            applied += 1;
          } catch {
            failed += 1;
          }
        }
        await loadThreadDetail(state.activeThreadId);
        await loadAllData();
        showToast(
          failed ? `Applied ${applied} proposal(s); ${failed} failed` : `Applied all ${applied} proposals`,
          { tone: failed ? "warm" : "ok" },
        );
      });

      const dismissAllBtn = document.createElement("button");
      dismissAllBtn.type = "button";
      dismissAllBtn.className = "btn btn-ghost btn-sm";
      dismissAllBtn.textContent = "Dismiss All";
      dismissAllBtn.addEventListener("click", async () => {
        applyAllBtn.disabled = true;
        dismissAllBtn.disabled = true;
        dismissAllBtn.textContent = "Dismissing...";
        try {
          for (const pr of pendingProps) {
            await apiJson(`/api/advisor/proposals/${pr.id}/dismiss`, { method: "POST" });
          }
          await loadThreadDetail(state.activeThreadId);
          showToast(`Dismissed ${pendingProps.length} proposals`, { tone: "info" });
        } catch (err) {
          showToast(`Dismiss failed: ${err.message}`, { tone: "danger" });
          await loadThreadDetail(state.activeThreadId);
        }
      });

      bulkBtns.append(applyAllBtn, dismissAllBtn);
      bulkBar.append(bulkLabel, bulkBtns);
      bubble.append(bulkBar);
    }

    for (const pr of props) {
      const pc = document.createElement("div");
      pc.className = "proposal-card";
      const h = document.createElement("strong");
      h.textContent = pr.title;
      const sum = document.createElement("div");
      sum.className = "muted";
      sum.style.fontSize = "0.82rem";
      sum.textContent = pr.summary || pr.action;
      const preview = buildProposalPreview(pr);
      const row = document.createElement("div");
      row.className = "row-inline";
      if (pr.status === "pending") {
        const appBtn = document.createElement("button");
        appBtn.type = "button";
        appBtn.className = "btn btn-primary btn-sm";
        appBtn.textContent = "Apply";
        appBtn.addEventListener("click", async () => {
          appBtn.disabled = true;
          disBtn.disabled = true;
          appBtn.textContent = "Applying...";
          try {
            await apiJson(`/api/advisor/proposals/${pr.id}/apply`, { method: "POST" });
            showToast(`Applied "${pr.title}"`, { tone: "ok" });
            await loadThreadDetail(state.activeThreadId);
            await loadAllData();
          } catch (err) {
            appBtn.disabled = false;
            disBtn.disabled = false;
            appBtn.textContent = "Apply";
            setText("advisor-status", `Apply failed: ${err.message}`);
            showToast(`Apply failed: ${err.message}`, { tone: "danger" });
          }
        });
        const disBtn = document.createElement("button");
        disBtn.type = "button";
        disBtn.className = "btn btn-ghost btn-sm";
        disBtn.textContent = "Dismiss";
        disBtn.addEventListener("click", async () => {
          appBtn.disabled = true;
          disBtn.disabled = true;
          try {
            await apiJson(`/api/advisor/proposals/${pr.id}/dismiss`, { method: "POST" });
            showToast(`Dismissed "${pr.title}"`, { tone: "info" });
            await loadThreadDetail(state.activeThreadId);
          } catch (err) {
            appBtn.disabled = false;
            disBtn.disabled = false;
            setText("advisor-status", `Dismiss failed: ${err.message}`);
            showToast(`Dismiss failed: ${err.message}`, { tone: "danger" });
          }
        });
        row.append(appBtn, disBtn);
      } else {
        const st = document.createElement("span");
        st.className = `pill ${pr.status === "applied" ? "pill-ok" : ""}`;
        st.textContent = pr.status === "applied" ? "✓ Applied" : "Dismissed";
        row.append(st);
      }
      pc.append(h, sum);
      if (preview) pc.append(preview);
      pc.append(row);
      bubble.append(pc);
    }

    if (m.role === "assistant") {
      const actBar = document.createElement("div");
      actBar.className = "chat-actions";

      const copyBtn = document.createElement("button");
      copyBtn.type = "button";
      copyBtn.className = "chat-action-btn";
      copyBtn.textContent = "Copy";
      copyBtn.addEventListener("click", async () => {
        const ok = await copyTextSafe(cleanCopyText);
        if (ok) {
          copyBtn.textContent = "Copied ✓";
          announceToast("Copied response to clipboard", false);
          window.setTimeout(() => {
            copyBtn.textContent = "Copy";
          }, 1600);
        }
      });
      actBar.append(copyBtn);

      let capturedBubbleSelection = "";
      const captureSelection = () => {
        capturedBubbleSelection = getBubbleSelectedText(body);
      };

      const saveProtoBtn = document.createElement("button");
      saveProtoBtn.type = "button";
      saveProtoBtn.className = "chat-action-btn";
      saveProtoBtn.textContent = "+ Protocol";
      saveProtoBtn.title = "Save this reply (or highlighted text) to Protocols & Guides";
      saveProtoBtn.addEventListener("pointerdown", captureSelection);
      saveProtoBtn.addEventListener("click", () => {
        const chosen = capturedBubbleSelection || getBubbleSelectedText(body) || cleanCopyText;
        capturedBubbleSelection = "";
        openNewProtocolDialog({
          title: extractDefaultTitleFromMarkdown(chosen, "Saved Advisor Protocol"),
          body_md: chosen,
          source: "advisor_chat",
        });
      });

      const saveIdeaBtn = document.createElement("button");
      saveIdeaBtn.type = "button";
      saveIdeaBtn.className = "chat-action-btn";
      saveIdeaBtn.textContent = "+ Idea";
      saveIdeaBtn.title = "Save this reply (or highlighted text) to Ideas / Up Next";
      saveIdeaBtn.addEventListener("pointerdown", captureSelection);
      saveIdeaBtn.addEventListener("click", () => {
        const chosen = capturedBubbleSelection || getBubbleSelectedText(body) || cleanCopyText;
        capturedBubbleSelection = "";
        const defaultTitle = extractDefaultTitleFromMarkdown(chosen, "New Experiment Idea");
        const cleanHyp = chosen.replace(/\s+/g, " ").trim().slice(0, 500);
        openNewIdeaDialog({
          title: defaultTitle,
          rule_text: defaultTitle,
          hypothesis: cleanHyp,
          rawText: chosen,
        });
      });

      actBar.append(saveProtoBtn, saveIdeaBtn);

      if (idx === lastAssistantIdx) {
        let prevUserText = "";
        for (let j = idx - 1; j >= 0; j -= 1) {
          if (state.activeMessages[j].role === "user") {
            prevUserText = state.activeMessages[j].content || "";
            break;
          }
        }
        if (prevUserText) {
          const retryBtn = document.createElement("button");
          retryBtn.type = "button";
          retryBtn.className = "chat-action-btn";
          retryBtn.textContent = "Retry";
          retryBtn.disabled = state.advisorStreaming;
          retryBtn.addEventListener("click", () => {
            if (state.advisorStreaming) return;
            $("advisor-input").value = prevUserText;
            $("advisor-form").requestSubmit();
          });
          actBar.append(retryBtn);
        }
      }

      if (m.model) {
        const modelPill = document.createElement("span");
        modelPill.className = "pill chat-model-pill";
        modelPill.textContent = m.model;
        actBar.append(modelPill);
      }

      bubble.append(actBar);
    }

    box.append(bubble);
  }
  box.scrollTop = box.scrollHeight;
}

async function streamSse(url, opts, onEvent) {
  const resp = await fetch(url, {
    credentials: "same-origin",
    ...opts,
    headers: tzHeaders(opts?.headers || {}),
  });
  if (!resp.ok || !resp.body) {
    const errBody = await resp.json().catch(() => ({}));
    throw new Error(errBody.detail || `Stream failed (${resp.status})`);
  }
  const reader = resp.body.getReader();
  const dec = new TextDecoder();
  let buf = "";
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let sep;
    while ((sep = buf.indexOf("\n\n")) !== -1) {
      const frame = buf.slice(0, sep).trim();
      buf = buf.slice(sep + 2);
      if (!frame.startsWith("data:")) continue;
      const jsonStr = frame.slice(5).trim();
      try {
        onEvent(JSON.parse(jsonStr));
      } catch {
        // ignore partial frame
      }
    }
  }
}

async function handleAdvisorSubmit(e) {
  e.preventDefault();
  if (state.advisorStreaming) return;
  const input = $("advisor-input");
  const text = input.value.trim();
  if (!text) return;
  if (!state.activeThreadId) await createNewThread();

  input.value = "";
  if (!CSS.supports("field-sizing", "content")) {
    input.style.height = "";
  }
  state.advisorStreaming = true;
  $("chat-send-btn").disabled = true;
  $("chat-cancel-btn").hidden = false;
  setText("advisor-status", "Thinking...");

  const box = $("advisor-messages");
  if (!state.activeMessages.length) {
    box.replaceChildren();
  }
  state.activeMessages.push({ id: "tmp_u", role: "user", content: text, steps: [] });

  // Append ONE user bubble + ONE live assistant bubble (no full-thread replaceChildren on deltas!)
  const userBubble = document.createElement("div");
  userBubble.className = "msg-bubble msg-user";
  const userBody = document.createElement("div");
  userBody.className = "md-body";
  userBody.textContent = text;
  userBubble.append(userBody);

  const liveBubble = document.createElement("div");
  liveBubble.className = "msg-bubble msg-assistant";
  const activity = buildActivityBar("Thinking...");
  const stepsSlot = document.createElement("div");
  const liveBody = document.createElement("div");
  liveBody.className = "md-body";
  const pendingWrap = document.createElement("div");
  pendingWrap.hidden = true;
  liveBubble.append(activity.bar, stepsSlot, liveBody, pendingWrap);

  box.append(userBubble, liveBubble);

  const scrollCtrl = attachScrollYieldingAutoScroll(box);
  scrollCtrl.scrollToBottomIfActive();

  let rawContent = "";
  let liveSteps = [];
  let serverProposalState = { count: 0, titles: [] };
  let activityText = "Thinking...";
  let proseStarted = false;
  let streamError = "";

  const renderLiveBubble = ({ elapsedSec } = {}) => {
    if (elapsedSec !== undefined) {
      activity.elapsed.textContent = `${elapsedSec}s`;
    }
    const sanitized = sanitizeStreamingProposals(rawContent, "health-proposal", { isFinal: false });
    if (sanitized.text) {
      proseStarted = true;
    }

    if (liveSteps.length) {
      stepsSlot.replaceChildren(buildStepsDetails(liveSteps, { open: !proseStarted }));
    }

    const totalPending = Math.max(sanitized.pendingProposals, serverProposalState.count);
    const mergedTitles = sanitized.titles.length ? sanitized.titles : serverProposalState.titles;
    const isBuildingProposal = sanitized.buildingProposal || totalPending > 0;

    if (streamError) {
      activity.bar.hidden = true;
      renderMarkdown(liveBody, `**Error:** ${streamError}`);
      pendingWrap.replaceChildren();
      pendingWrap.hidden = true;
      if (!liveBubble.querySelector(".chat-actions")) {
        const actBar = document.createElement("div");
        actBar.className = "chat-actions";
        const retryBtn = document.createElement("button");
        retryBtn.type = "button";
        retryBtn.className = "chat-action-btn";
        retryBtn.textContent = "Retry";
        retryBtn.addEventListener("click", () => {
          if (state.advisorStreaming) return;
          $("advisor-input").value = text;
          $("advisor-form").requestSubmit();
        });
        actBar.append(retryBtn);
        liveBubble.append(actBar);
      }
    } else {
      if (isBuildingProposal) {
        activityText = "Preparing 1-click proposal...";
      } else if (proseStarted) {
        activityText = "Writing response...";
      } else if (activityText === "Preparing 1-click proposal...") {
        activityText = "Thinking...";
      }
      activity.label.textContent = activityText;
      if (sanitized.text) {
        renderMarkdown(liveBody, sanitized.text);
      } else {
        liveBody.replaceChildren();
      }
      renderPendingProposalCard(pendingWrap, {
        count: isBuildingProposal ? Math.max(1, totalPending) : 0,
        titles: mergedTitles,
      });
    }
    scrollCtrl.scrollToBottomIfActive();
  };

  const liveCtrl = createLiveTurnController(renderLiveBubble);
  liveCtrl.startElapsed((sec) => {
    activity.elapsed.textContent = `${sec}s`;
  });

  try {
    await streamSse(
      `/api/advisor/threads/${state.activeThreadId}/chat`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: text }),
      },
      (ev) => {
        if (ev.type === "delta") {
          rawContent = ev.content || "";
          liveCtrl.scheduleRender();
        } else if (ev.type === "proposal_building") {
          if (ev.building === false || Number(ev.count || 0) <= 0) {
            serverProposalState = { count: 0, titles: [] };
            if (activityText === "Preparing 1-click proposal...") {
              activityText = proseStarted ? "Writing response..." : "Thinking...";
              setText("advisor-status", activityText);
            }
          } else {
            serverProposalState = {
              count: Number(ev.count || 1),
              titles: Array.isArray(ev.titles) ? ev.titles : [],
            };
            activityText = "Preparing 1-click proposal...";
            setText("advisor-status", activityText);
          }
          liveCtrl.scheduleRender();
        } else if (ev.type === "step") {
          liveSteps = [...liveSteps.filter((s) => s.index !== ev.step.index), ev.step];
          activityText = formatToolStepLabel(ev.step);
          setText("advisor-status", activityText);
          liveCtrl.scheduleRender();
        } else if (ev.type === "error") {
          streamError = ev.error || "Unknown advisor error";
          setText("advisor-status", "Error");
          renderLiveBubble();
        } else if (ev.type === "done") {
          setText("advisor-status", `Done (${ev.duration_seconds || 0}s)`);
        }
      },
    );
    liveCtrl.finish();
    scrollCtrl.detach();
    if (!streamError) {
      await loadThreads();
    }
  } catch (err) {
    liveCtrl.finish();
    scrollCtrl.detach();
    streamError = err.message;
    setText("advisor-status", err.message);
    renderLiveBubble();
  } finally {
    liveCtrl.finish();
    scrollCtrl.detach();
    state.advisorStreaming = false;
    $("chat-send-btn").disabled = false;
    $("chat-cancel-btn").hidden = true;
  }
}

// ── Navigation, Split-Pane Resizer (§3.2) & Event Wiring ─────────────────────

function switchTab(tabName, { syncHash = true, replaceHash = false } = {}) {
  const safeTab = VALID_TABS.includes(tabName) ? tabName : "today";
  state.activeTab = safeTab;
  let activeBtn = null;
  for (const btn of document.querySelectorAll('.tabs-bar [role="tab"]')) {
    const isSel = btn.dataset.tab === safeTab;
    btn.setAttribute("aria-selected", String(isSel));
    if (isSel) activeBtn = btn;
  }
  activeBtn?.scrollIntoView({ block: "nearest", inline: "nearest" });
  for (const panel of document.querySelectorAll('[role="tabpanel"]')) {
    panel.hidden = panel.id !== `panel-${safeTab}`;
  }
  if (syncHash) {
    writeHashState({ tab: state.activeTab, days: state.days }, { replace: replaceHash });
  }
  if (safeTab === "doctor" && state.user) {
    loadDoctorSummary();
  }
}

function wireScrollFadeFallbacks() {
  if (CSS.supports("animation-timeline", "scroll()") || typeof IntersectionObserver === "undefined") {
    return;
  }
  for (const scroller of document.querySelectorAll(".tabs-bar, .h-scroll-fade")) {
    const first = scroller.firstElementChild;
    const last = scroller.lastElementChild;
    if (!first || !last || first === last) continue;
    const obs = new IntersectionObserver(
      (entries) => {
        for (const { target, intersectionRatio } of entries) {
          scroller.classList.toggle(target === first ? "more-start" : "more-end", intersectionRatio < 1);
        }
      },
      { root: scroller, threshold: 1, rootMargin: "1px" },
    );
    obs.observe(first);
    obs.observe(last);
  }
}

function applyHashStateOnLoadOrChange({ loadData = false } = {}) {
  const h = readHashState();
  let savedDays = 30;
  try {
    const lsDays = Number(localStorage.getItem("health.days") || "");
    if (VALID_DAYS.has(lsDays)) savedDays = lsDays;
  } catch {
    /* ignore */
  }
  const hashDays = Number(h.days || "");
  const nextDays = VALID_DAYS.has(hashDays) ? hashDays : savedDays;
  const daysChanged = nextDays !== state.days;
  state.days = nextDays;
  const daysSel = $("days-select");
  if (daysSel) daysSel.value = String(state.days);

  const nextTab = VALID_TABS.includes(h.tab) ? h.tab : "today";
  switchTab(nextTab, { syncHash: false });
  if (loadData && daysChanged && state.user) {
    loadAllData();
  }
}

function wireAdvisorSplitPane(appPrefix) {
  const layout = $("workspace-layout");
  const resizer = $("advisor-resizer");
  const toggleBtn = $("toggle-advisor-btn");
  const menuAdvisorBtn = $("suite-advisor-btn");
  const scrim = $("advisor-scrim");
  if (!layout || !resizer) return { setAdvisorOpen() {} };

  const WIDTH_KEY = `${appPrefix}.advisorWidthPx`;
  const OPEN_KEY = `${appPrefix}.advisorOpen`;
  const MOBILE_BP = 960;
  const MIN_W = 340;
  const isMobile = () => window.innerWidth <= MOBILE_BP;

  const getMaxW = () =>
    Math.max(460, Math.min(Math.floor(window.innerWidth * 0.72), window.innerWidth - 360));

  const applyWidth = (px, { persist = false } = {}) => {
    const maxW = getMaxW();
    const clamped = Math.max(MIN_W, Math.min(maxW, Math.round(px)));
    layout.style.setProperty("--advisor-width", `${clamped}px`);
    resizer.setAttribute("aria-valuemin", String(MIN_W));
    resizer.setAttribute("aria-valuemax", String(maxW));
    resizer.setAttribute("aria-valuenow", String(clamped));
    if (persist) {
      try {
        localStorage.setItem(WIDTH_KEY, String(clamped));
      } catch {
        /* ignore */
      }
    }
    return clamped;
  };

  const resetWidth = () => {
    layout.style.removeProperty("--advisor-width");
    try {
      localStorage.removeItem(WIDTH_KEY);
    } catch {
      /* ignore */
    }
    const computed = Math.round($("advisor-pane")?.getBoundingClientRect().width || 520);
    resizer.setAttribute("aria-valuemax", String(getMaxW()));
    resizer.setAttribute("aria-valuenow", String(computed));
  };

  const syncScrim = (open) => {
    if (scrim) scrim.hidden = !(open && isMobile());
  };

  const setOpen = (open, { persist = true } = {}) => {
    const next = Boolean(open);
    state.advisorOpen = next;
    layout.classList.toggle("advisor-collapsed", !next);
    if (toggleBtn) toggleBtn.setAttribute("aria-expanded", next ? "true" : "false");
    if (menuAdvisorBtn) menuAdvisorBtn.setAttribute("aria-expanded", next ? "true" : "false");
    syncScrim(next);
    if (persist && !isMobile()) {
      try {
        localStorage.setItem(OPEN_KEY, next ? "1" : "0");
      } catch {
        /* ignore */
      }
    }
  };

  // Restore saved width & open state (default closed on <=960px mobile so dashboard is visible first)
  try {
    const savedW = parseInt(localStorage.getItem(WIDTH_KEY) || "", 10);
    if (Number.isFinite(savedW) && savedW >= MIN_W) applyWidth(savedW);
    const savedOpen = localStorage.getItem(OPEN_KEY);
    if (isMobile()) {
      setOpen(false, { persist: false });
    } else if (savedOpen === "0") {
      setOpen(false, { persist: false });
    } else {
      setOpen(true, { persist: false });
    }
  } catch {
    setOpen(!isMobile(), { persist: false });
  }

  // Pointer drag (with pointercancel cleanup)
  let dragging = false;
  resizer.addEventListener("pointerdown", (e) => {
    if (isMobile() || e.button !== 0) return;
    dragging = true;
    resizer.classList.add("dragging");
    resizer.setPointerCapture(e.pointerId);
    document.body.style.cursor = "col-resize";
    document.body.style.userSelect = "none";
  });
  resizer.addEventListener("pointermove", (e) => {
    if (!dragging) return;
    const rect = layout.getBoundingClientRect();
    applyWidth(e.clientX - rect.left);
  });
  const endDrag = (e) => {
    if (!dragging) return;
    dragging = false;
    resizer.classList.remove("dragging");
    document.body.style.cursor = "";
    document.body.style.userSelect = "";
    try {
      resizer.releasePointerCapture(e.pointerId);
    } catch {
      /* ignore */
    }
    const cur = parseInt(layout.style.getPropertyValue("--advisor-width"), 10);
    if (Number.isFinite(cur) && cur >= MIN_W) applyWidth(cur, { persist: true });
  };
  resizer.addEventListener("pointerup", endDrag);
  resizer.addEventListener("pointercancel", endDrag);
  resizer.addEventListener("dblclick", resetWidth);

  // Keyboard resize on separator
  resizer.addEventListener("keydown", (e) => {
    if (isMobile()) return;
    const cur =
      parseInt(layout.style.getPropertyValue("--advisor-width"), 10) ||
      Math.round($("advisor-pane")?.getBoundingClientRect().width || 520);
    const step = e.shiftKey ? 48 : 24;
    if (e.key === "ArrowLeft") {
      e.preventDefault();
      applyWidth(cur - step, { persist: true });
    }
    if (e.key === "ArrowRight") {
      e.preventDefault();
      applyWidth(cur + step, { persist: true });
    }
    if (e.key === "Home") {
      e.preventDefault();
      applyWidth(MIN_W, { persist: true });
    }
    if (e.key === "End") {
      e.preventDefault();
      applyWidth(getMaxW(), { persist: true });
    }
  });

  // Re-clamp on viewport resize & sync mobile scrim
  window.addEventListener(
    "resize",
    () => {
      const isOpen = !layout.classList.contains("advisor-collapsed");
      syncScrim(isOpen);
      if (isMobile()) return;
      const inlineW = parseInt(layout.style.getPropertyValue("--advisor-width"), 10);
      if (Number.isFinite(inlineW)) applyWidth(inlineW);
    },
    { passive: true },
  );

  // Scrim click, toggle button, Esc on mobile drawer, Cmd/Ctrl+. & outside-input `a`
  toggleBtn?.addEventListener("click", () => {
    setOpen(layout.classList.contains("advisor-collapsed"));
  });
  menuAdvisorBtn?.addEventListener("click", () => {
    closeSuiteSwitcherPopover();
    setOpen(layout.classList.contains("advisor-collapsed"));
  });
  scrim?.addEventListener("click", () => setOpen(false, { persist: false }));

  document.addEventListener("keydown", (e) => {
    if ($("app-shell")?.hidden) return;
    if (document.querySelector("dialog:modal")) return;
    if ((e.metaKey || e.ctrlKey) && !e.altKey && e.key === ".") {
      e.preventDefault();
      setOpen(layout.classList.contains("advisor-collapsed"));
      return;
    }
    if (e.key === "Escape" && isMobile() && !layout.classList.contains("advisor-collapsed")) {
      setOpen(false, { persist: false });
      const returnFocusEl = toggleBtn && toggleBtn.offsetParent !== null ? toggleBtn : $("suite-switcher-btn");
      returnFocusEl?.focus();
      return;
    }
    if (!e.metaKey && !e.ctrlKey && !e.altKey && e.key.toLowerCase() === "a" && !isTypingTarget(e.target)) {
      e.preventDefault();
      setOpen(layout.classList.contains("advisor-collapsed"));
    }
  });

  return { setAdvisorOpen: setOpen, applyWidth, resetWidth };
}

function wireEvents() {
  initDialogFallbacks();
  wireScrollFadeFallbacks();
  state.advisorController = wireAdvisorSplitPane("health");
  wireChatComposer($("advisor-form"), $("advisor-input"));
  wireTablePaste($("advisor-input"), { label: "AI Advisor" });
  wireTablePaste($("omni-input"), { label: "Omni-Log" });
  wireSharedShortcuts({
    onTabIndex: (idx) => {
      if (VALID_TABS[idx]) switchTab(VALID_TABS[idx], { syncHash: true, replaceHash: false });
    },
    focusSearch: () => {
      if (state.activeTab !== "today") switchTab("today", { syncHash: true, replaceHash: false });
      const omni = $("omni-input");
      if (omni) {
        omni.focus();
        omni.scrollIntoView({ block: "nearest" });
      }
    },
  });
  applyHashStateOnLoadOrChange({ loadData: false });
  window.addEventListener("hashchange", () => applyHashStateOnLoadOrChange({ loadData: true }));

  $("dev-login-btn").addEventListener("click", async () => {
    try {
      await apiJson("/api/auth/dev-login", { method: "POST", body: JSON.stringify({}) });
      await checkAuthAndBoot();
    } catch (err) {
      showToast(`Login failed: ${err.message}`, { tone: "danger" });
    }
  });

  const handleLogout = async () => {
    closeSuiteSwitcherPopover();
    await flushPendingDeletesNow();
    try {
      await apiJson("/api/auth/logout", { method: "POST" });
    } catch {
      /* ignore */
    }
    if (navigator.serviceWorker?.controller) {
      navigator.serviceWorker.controller.postMessage({ type: "CLEAR_USER_CACHES" });
    }
    state.user = null;
    state.suite = null;
    renderSuiteSwitcher(null, { allowMobileMenu: false });
    showAuthGate();
    $("dev-login-wrap").hidden = !state.config.dev_bypass_enabled;
    initGoogleSignIn();
  };
  $("logout-btn").addEventListener("click", handleLogout);
  $("suite-logout-btn")?.addEventListener("click", handleLogout);

  $("days-select").addEventListener("change", (e) => {
    const val = Number(e.target.value) || 30;
    state.days = VALID_DAYS.has(val) ? val : 30;
    try {
      localStorage.setItem("health.days", String(state.days));
    } catch {
      /* ignore */
    }
    writeHashState({ tab: state.activeTab, days: state.days }, { replace: true });
    loadAllData();
  });

  for (const btn of document.querySelectorAll('.tabs-bar [role="tab"]')) {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab, { syncHash: true, replaceHash: false }));
  }
  for (const btn of document.querySelectorAll("[data-jump-tab]")) {
    btn.addEventListener("click", () => switchTab(btn.dataset.jumpTab, { syncHash: true, replaceHash: false }));
  }

  $("seed-demo-btn").addEventListener("click", async () => {
    $("seed-demo-btn").disabled = true;
    try {
      await apiJson("/api/sample/seed", { method: "POST" });
      showToast("Loaded 35-day sample dataset", { tone: "ok" });
      await loadAllData();
    } catch (err) {
      showToast(`Could not load sample data: ${err.message}`, { tone: "danger" });
    } finally {
      $("seed-demo-btn").disabled = false;
    }
  });

  $("clear-sample-btn").addEventListener("click", async () => {
    const confirmed = await confirmAction({
      title: "Clear sample data?",
      body: "This removes the 35-day sample entries, vitals, medications, labs, and sample habits. Any real health logs you added will be preserved.",
      confirmLabel: "Clear Sample Data",
      cancelLabel: "Cancel",
      danger: true,
    });
    if (!confirmed) return;
    try {
      await apiJson("/api/sample/clear", { method: "POST" });
      showToast("Sample data cleared", { tone: "ok" });
      await loadAllData();
    } catch (err) {
      showToast(`Could not clear sample data: ${err.message}`, { tone: "danger" });
    }
  });

  $("sync-queue-btn").addEventListener("click", () => flushOfflineQueue(false));
  window.addEventListener("online", () => flushOfflineQueue(true));

  // Omni-Log form + screenshot paste & picker
  $("omni-form").addEventListener("submit", handleOmniSubmit);
  $("omni-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
      if (e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      $("omni-form").requestSubmit();
    }
  });
  $("omni-pick-file-btn").addEventListener("click", () => $("omni-file-input").click());
  $("omni-file-input").addEventListener("change", (e) => {
    const added = addAttachedFiles(e.target.files);
    e.target.value = "";
    if (added > 0) {
      setText(
        "omni-status",
        `Attached ${state.attachedFiles.length} file${state.attachedFiles.length === 1 ? "" : "s"} — click Log Entry to extract.`,
      );
    }
  });
  $("omni-clear-file-btn").addEventListener("click", clearAttachedFiles);

  // Drag-and-drop for lab PDFs & screenshots onto the Omni-Log card (supports multiple files)
  const omniCard = $("omni-form").closest(".omni-card");
  if (omniCard) {
    omniCard.addEventListener("dragover", (e) => {
      e.preventDefault();
      omniCard.classList.add("is-dragover");
    });
    omniCard.addEventListener("dragleave", (e) => {
      if (!omniCard.contains(e.relatedTarget)) {
        omniCard.classList.remove("is-dragover");
      }
    });
    omniCard.addEventListener("drop", (e) => {
      e.preventDefault();
      omniCard.classList.remove("is-dragover");
      const added = addAttachedFiles(e.dataTransfer?.files);
      if (added > 0) {
        setText(
          "omni-status",
          `Attached ${state.attachedFiles.length} file${state.attachedFiles.length === 1 ? "" : "s"} — click Log Entry to extract.`,
        );
      }
    });
  }

  // Global clipboard paste: routes bottle photo to #med-dialog when open, else screenshots to Omni-Log
  document.addEventListener("paste", (e) => {
    if (e.defaultPrevented || $("app-shell")?.hidden) return;
    const items = Array.from(e.clipboardData?.items || []);
    const files = [];
    for (const item of items) {
      if (item.kind === "file" && (item.type.startsWith("image/") || item.type === "application/pdf")) {
        const f = item.getAsFile();
        if (f) files.push(f);
      }
    }
    if (!files.length) return;

    if ($("med-dialog")?.open) {
      e.preventDefault();
      extractMedFromPhoto(files[0]);
      return;
    }
    if (document.querySelector("dialog:modal")) return;
    if (state.activeTab !== "today") return;

    e.preventDefault();
    const added = addAttachedFiles(files);
    if (added > 0) {
      setText(
        "omni-status",
        `Pasted ${added} file${added === 1 ? "" : "s"} (${state.attachedFiles.length} queued)! Click Log Entry to extract metrics.`,
      );
    }
  });

  // 1-5 Check-in pills (tap any single rating anytime — upserts today's check-in)
  for (const group of document.querySelectorAll(".rating-pills[data-checkin-field]")) {
    group.addEventListener("click", async (e) => {
      const btn = e.target.closest("button[data-val]");
      if (!btn) return;
      const field = group.dataset.checkinField;
      const val = Number(btn.dataset.val);
      const payload = {
        vital_type: "checkin",
        local_date: localIsoDate(),
        recorded_at: localIsoDatetime(),
        [field]: val,
      };
      try {
        await apiJson("/api/vitals", { method: "POST", body: JSON.stringify(payload) });
        setText("checkin-status", `Saved ${field}: ${val}/5`);
        await loadAllData();
      } catch (err) {
        showToast(`Could not save check-in: ${err.message}`, { tone: "danger" });
      }
    });
  }

  // Timeline filters, search, date range & pagination
  $("timeline-filters").addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-filter]");
    if (!btn) return;
    state.timelineFilter = btn.dataset.filter;
    state.timelineVisible = 60;
    for (const b of $("timeline-filters").querySelectorAll("button")) {
      b.setAttribute("aria-pressed", String(b === btn));
    }
    renderTimeline();
  });

  let timelineSearchTimer = null;
  $("timeline-search")?.addEventListener("input", (e) => {
    state.timelineSearch = e.target.value || "";
    state.timelineVisible = 60;
    window.clearTimeout(timelineSearchTimer);
    timelineSearchTimer = window.setTimeout(() => loadTimelineOnly(), 240);
  });
  $("timeline-start")?.addEventListener("change", (e) => {
    state.timelineStart = e.target.value || "";
    state.timelineVisible = 60;
    loadTimelineOnly();
  });
  $("timeline-end")?.addEventListener("change", (e) => {
    state.timelineEnd = e.target.value || "";
    state.timelineVisible = 60;
    loadTimelineOnly();
  });
  $("timeline-clear-filters-btn")?.addEventListener("click", () => {
    state.timelineSearch = "";
    state.timelineStart = "";
    state.timelineEnd = "";
    state.timelineVisible = 60;
    if ($("timeline-search")) $("timeline-search").value = "";
    if ($("timeline-start")) $("timeline-start").value = "";
    if ($("timeline-end")) $("timeline-end").value = "";
    loadTimelineOnly();
  });
  $("timeline-load-more-btn")?.addEventListener("click", async () => {
    state.timelineVisible += 60;
    if (
      state.timelineVisible >= state.timelineLimit - 30 &&
      (state.entries.length >= state.timelineLimit || state.vitals.length >= state.timelineLimit) &&
      state.timelineLimit < 1000
    ) {
      state.timelineLimit = Math.min(1000, state.timelineLimit + 200);
      await loadTimelineOnly();
    } else {
      renderTimeline();
    }
  });

  // Edit entry modal submit (merge into existing metrics so unlisted metrics are preserved!)
  $("entry-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const id = $("ef-id").value;
    const occ = toDatetimeLocalValue($("ef-occurred").value.trim());
    const metrics = { ...(state.editingEntryMetrics || {}) };
    const syncNumMetric = (inputId, key) => {
      const raw = $(inputId).value.trim();
      if (raw !== "") {
        metrics[key] = Number(raw);
      } else {
        delete metrics[key];
      }
    };
    syncNumMetric("ef-kcal", "kcal");
    syncNumMetric("ef-protein", "protein_g");
    syncNumMetric("ef-sodium", "sodium_mg");
    syncNumMetric("ef-dur", "duration_min");
    const tags = $("ef-tags")
      .value.split(",")
      .map((t) => t.trim().toLowerCase().replaceAll(" ", "_"))
      .filter(Boolean);
    try {
      await apiJson(`/api/entries/${id}`, {
        method: "PATCH",
        body: JSON.stringify({
          title: $("ef-title").value.trim(),
          entry_type: $("ef-type").value,
          local_date: occ.slice(0, 10),
          occurred_at: occ,
          tags,
          metrics,
          needs_review: false,
          notes: $("ef-notes").value.trim(),
        }),
      });
      state.editingEntryMetrics = null;
      $("entry-dialog").close();
      showToast("Saved entry changes", { tone: "ok" });
      await loadAllData();
    } catch (err) {
      showToast(`Could not save entry: ${err.message}`, { tone: "danger" });
    }
  });

  // Edit vital modal submit (PATCH /api/vitals/{id})
  $("edit-vital-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const id = $("vf-id").value;
    const vt = $("vf-type").value;
    const rec = toDatetimeLocalValue($("vf-recorded").value.trim());
    const numOrNull = (inputId) => ($(inputId).value.trim() !== "" ? Number($(inputId).value) : null);
    const body = {
      local_date: rec.slice(0, 10),
      recorded_at: rec,
      notes: $("vf-notes").value.trim(),
      needs_review: false,
    };
    if (vt === "weight") {
      const units = isMetric() ? "metric" : "us";
      const wLb = displayWeightToLb(numOrNull("vf-weight"), units);
      if (wLb !== null) body.weight_lb = wLb;
      const bf = numOrNull("vf-bf");
      if (bf !== null) body.body_fat_pct = bf;
    } else if (vt === "bp") {
      const sys = numOrNull("vf-sys");
      const dia = numOrNull("vf-dia");
      const pulse = numOrNull("vf-pulse");
      if (sys === null || dia === null) {
        showToast("Enter both systolic and diastolic values.", { tone: "warm" });
        return;
      }
      body.systolic = sys;
      body.diastolic = dia;
      if (pulse !== null) body.pulse = pulse;
      body.time_of_day = $("vf-tod").value;
    } else if (vt === "sleep") {
      const hrs = numOrNull("vf-sleep-hrs");
      const qual = numOrNull("vf-sleep-qual");
      const awk = numOrNull("vf-awakenings");
      const rhr = numOrNull("vf-rhr");
      const hrv = numOrNull("vf-hrv");
      if (hrs !== null) body.sleep_hours = hrs;
      if (qual !== null) body.sleep_quality = qual;
      if (awk !== null) body.awakenings = awk;
      if (rhr !== null) body.resting_hr = rhr;
      if (hrv !== null) body.hrv_ms = hrv;
    }
    try {
      await apiJson(`/api/vitals/${id}`, {
        method: "PATCH",
        body: JSON.stringify(body),
      });
      $("edit-vital-dialog").close();
      showToast("Saved vital changes", { tone: "ok" });
      await loadAllData();
    } catch (err) {
      showToast(`Could not save vital: ${err.message}`, { tone: "danger" });
    }
  });

  // Interventions modal (New + Edit + NL Quick Fill)
  $("if-quickfill-btn")?.addEventListener("click", () => {
    applyInterventionQuickFill($("if-quickfill")?.value || "");
  });
  $("if-quickfill")?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      if (e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      applyInterventionQuickFill($("if-quickfill")?.value || "");
    }
  });
  const syncInferredLag = () => {
    if ($("if-id").value || !$("if-lag")) return;
    $("if-lag").value = String(
      inferOutcomeLagDaysClient({
        target_metric: $("if-metric").value,
        auto_detect_rule: $("if-auto").value,
        title: $("if-title").value,
        rule_text: $("if-rule").value,
        hypothesis: $("if-hyp").value,
      }),
    );
  };
  $("if-metric")?.addEventListener("change", () => {
    if (!$("if-id").value) {
      $("if-dir").value = LOWER_IS_BETTER_METRICS.has($("if-metric").value) ? "lower" : "higher";
      syncInferredLag();
    }
  });
  $("if-auto")?.addEventListener("change", syncInferredLag);
  $("new-intervention-btn").addEventListener("click", () => {
    $("intervention-form").reset();
    if ($("if-quickfill")) $("if-quickfill").value = "";
    setQuickFillStatus("if-quickfill-status", "");
    $("int-dialog-title").textContent = "New Intervention";
    $("if-submit-btn").textContent = "Save Intervention";
    $("if-id").value = "";
    if ($("if-lag")) $("if-lag").value = "0";
    $("if-days-wrap").hidden = false;
    $("if-edit-extras").hidden = true;
    $("intervention-dialog").showModal();
  });
  $("new-idea-btn")?.addEventListener("click", () => openNewIdeaDialog());
  $("new-protocol-btn")?.addEventListener("click", () => openNewProtocolDialog());
  $("protocol-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const editId = $("pf-id").value.trim();
    const tags = $("pf-tags")
      .value.split(",")
      .map((t) => t.trim().toLowerCase().replaceAll(" ", "_"))
      .filter(Boolean);
    const payload = {
      title: $("pf-title").value.trim(),
      when_to_use: $("pf-when").value.trim(),
      tags,
      body_md: $("pf-body").value.trim(),
    };
    if (!editId) {
      payload.source = $("pf-source").value.trim() || "manual";
    }
    try {
      await apiJson(editId ? `/api/protocols/${editId}` : "/api/protocols", {
        method: editId ? "PATCH" : "POST",
        body: JSON.stringify(payload),
      });
      $("protocol-modal").close();
      showToast(editId ? "Saved protocol changes" : "Saved to Protocols & Guides", { tone: "ok" });
      await loadAllData();
    } catch (err) {
      showToast(`Could not save protocol: ${err.message}`, { tone: "danger" });
    }
  });
  $("intervention-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const editId = $("if-id").value.trim();
    const fd = new FormData(e.target);
    const lagDays = Number(fd.get("outcome_lag_days") || 0);
    const statusVal = String(fd.get("status") || "testing");
    try {
      if (editId) {
        await apiJson(`/api/interventions/${editId}`, {
          method: "PATCH",
          body: JSON.stringify({
            title: String(fd.get("title") || "").trim(),
            rule_text: String(fd.get("rule_text") || "").trim(),
            status: statusVal,
            target_metric: String(fd.get("target_metric") || "sleep_hours"),
            target_direction: String(fd.get("target_direction") || "higher"),
            auto_detect_rule: String(fd.get("auto_detect_rule") || ""),
            outcome_lag_days: lagDays,
            hypothesis: String(fd.get("hypothesis") || "").trim(),
            proven_effect_summary: String(fd.get("proven_effect_summary") || "").trim(),
            outcome_notes: String(fd.get("outcome_notes") || "").trim(),
          }),
        });
        showToast("Saved habit / experiment changes", { tone: "ok" });
      } else {
        await apiJson("/api/interventions", {
          method: "POST",
          body: JSON.stringify({
            title: String(fd.get("title") || "").trim(),
            rule_text: String(fd.get("rule_text") || "").trim(),
            status: statusVal,
            target_metric: String(fd.get("target_metric") || "sleep_hours"),
            target_direction: String(fd.get("target_direction") || "higher"),
            auto_detect_rule: String(fd.get("auto_detect_rule") || ""),
            outcome_lag_days: lagDays,
            duration_days: Number(fd.get("duration_days") || 14),
            hypothesis: String(fd.get("hypothesis") || "").trim(),
            start_date: localIsoDate(),
          }),
        });
        showToast(
          statusVal === "idea" ? "Saved to Ideas / Up Next" : "Created habit / experiment",
          { tone: "ok" },
        );
      }
      $("intervention-dialog").close();
      await loadAllData();
    } catch (err) {
      showToast(`Could not save intervention: ${err.message}`, { tone: "danger" });
    }
  });

  // Meds & Labs modals (Add + Edit + NL Quick Fill + Bottle Photo Scan) + Labs filter & direct PDF upload
  const syncMedDayVisibility = () => {
    $("mf-day-wrap").hidden = $("mf-slot").value !== "weekly";
  };
  const runMedQuickFill = () => {
    const raw = $("mf-quickfill")?.value || "";
    const parsed = parseMedQuickFill(raw);
    if (!parsed) {
      setQuickFillStatus("mf-quickfill-status", "Enter a medication description or paste a bottle photo.", {
        isError: true,
      });
      return;
    }
    applyMedFields(parsed, { sourceLabel: "quick fill" });
  };
  $("mf-quickfill-btn")?.addEventListener("click", runMedQuickFill);
  $("mf-quickfill")?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      if (e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      runMedQuickFill();
    }
  });
  $("mf-photo-btn")?.addEventListener("click", () => $("mf-photo-input")?.click());
  $("mf-photo-input")?.addEventListener("change", (e) => {
    const f = e.target.files?.[0];
    e.target.value = "";
    if (f) extractMedFromPhoto(f);
  });
  const medDialogEl = $("med-dialog");
  const medQuickBox = $("med-quickfill-box");
  if (medDialogEl && medQuickBox) {
    medDialogEl.addEventListener("dragover", (e) => {
      e.preventDefault();
      medQuickBox.classList.add("is-dragover");
    });
    medDialogEl.addEventListener("dragleave", (e) => {
      if (!medDialogEl.contains(e.relatedTarget)) medQuickBox.classList.remove("is-dragover");
    });
    medDialogEl.addEventListener("drop", (e) => {
      e.preventDefault();
      medQuickBox.classList.remove("is-dragover");
      const f = e.dataTransfer?.files?.[0];
      if (f) extractMedFromPhoto(f);
    });
  }
  $("mf-slot").addEventListener("change", syncMedDayVisibility);
  $("new-med-btn").addEventListener("click", () => {
    $("med-form").reset();
    if ($("mf-quickfill")) $("mf-quickfill").value = "";
    setQuickFillStatus("mf-quickfill-status", "");
    $("med-dialog-title").textContent = "Add Medication / Supplement";
    $("mf-submit-btn").textContent = "Add to Regimen";
    $("mf-id").value = "";
    $("mf-started").value = localIsoDate();
    $("mf-ended-wrap").hidden = true;
    syncMedDayVisibility();
    $("med-dialog").showModal();
  });
  $("med-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const editId = $("mf-id").value.trim();
    const fd = new FormData(e.target);
    const slot = String(fd.get("schedule_slot") || "morning");
    const payload = {
      name: String(fd.get("name") || "").trim(),
      kind: String(fd.get("kind") || "medication"),
      dose: String(fd.get("dose") || "").trim(),
      schedule_slot: slot,
      schedule_day: slot === "weekly" ? String(fd.get("schedule_day") || "friday") : "",
      started_on: String(fd.get("started_on") || localIsoDate()),
      notes: String(fd.get("notes") || "").trim(),
    };
    if (editId) {
      payload.ended_on = String(fd.get("ended_on") || "");
    }
    try {
      await apiJson(editId ? `/api/meds/${editId}` : "/api/meds", {
        method: editId ? "PATCH" : "POST",
        body: JSON.stringify(payload),
      });
      $("med-dialog").close();
      showToast(editId ? "Saved medication changes" : "Added to regimen", { tone: "ok" });
      await loadAllData();
    } catch (err) {
      showToast(`Could not save medication: ${err.message}`, { tone: "danger" });
    }
  });

  $("labs-search")?.addEventListener("input", (e) => {
    state.labsSearch = e.target.value || "";
    renderLabsTable();
  });
  $("labs-latest-toggle")?.addEventListener("click", (e) => {
    state.labsLatestOnly = !state.labsLatestOnly;
    e.currentTarget.setAttribute("aria-pressed", String(state.labsLatestOnly));
    renderLabsTable();
  });
  $("labs-abnormal-toggle")?.addEventListener("click", (e) => {
    state.labsAbnormalOnly = !state.labsAbnormalOnly;
    e.currentTarget.setAttribute("aria-pressed", String(state.labsAbnormalOnly));
    renderLabsTable();
  });

  // Trends chart mode toggles (H2 BP All|AM|PM & H6 Sleep Duration|Quality & Recovery)
  $("bp-chart-mode")?.addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-bp-mode]");
    if (!btn) return;
    state.bpChartMode = btn.dataset.bpMode || "all";
    for (const b of $("bp-chart-mode").querySelectorAll("button")) {
      b.setAttribute("aria-pressed", String(b === btn));
    }
    if (state.dashboard) renderBpChart(state.dashboard);
  });
  $("sleep-chart-mode")?.addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-sleep-mode]");
    if (!btn) return;
    state.sleepChartMode = btn.dataset.sleepMode || "duration";
    for (const b of $("sleep-chart-mode").querySelectorAll("button")) {
      b.setAttribute("aria-pressed", String(b === btn));
    }
    if (state.dashboard) renderSleepChart(state.dashboard);
  });
  $("upload-lab-pdf-btn")?.addEventListener("click", () => $("lab-pdf-file-input")?.click());
  $("lab-pdf-file-input")?.addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    const btn = $("upload-lab-pdf-btn");
    btn.disabled = true;
    setText("lab-upload-status", `Extracting lab biomarkers from ${file.name}...`);
    try {
      const fd = new FormData();
      fd.append("text", "");
      fd.append("local_date", localIsoDate());
      fd.append("occurred_at", localIsoDatetime());
      fd.append("keep_lab_file", "true");
      fd.append("file", file, file.name);
      const resp = await fetch("/api/omni-log", {
      method: "POST",
      body: fd,
      credentials: "same-origin",
      headers: tzHeaders(),
    });
      if (resp.status === 401) {
        showAuthGate();
        $("dev-login-wrap").hidden = !state.config.dev_bypass_enabled;
        initGoogleSignIn();
        return;
      }
      if (!resp.ok) {
        const errBody = await resp.json().catch(() => ({}));
        throw new Error(errBody.detail || `Upload failed (${resp.status})`);
      }
      const res = await resp.json();
      const labCount = res.created?.labs?.length || 0;
      const msg = labCount
        ? `Extracted ${labCount} lab biomarker${labCount === 1 ? "" : "s"} from ${file.name}`
        : res.summary || "No lab biomarkers extracted from that file.";
      setText("lab-upload-status", msg);
      showToast(msg, { tone: labCount ? "ok" : "warm" });
      await loadAllData();
    } catch (err) {
      setText("lab-upload-status", `Error: ${err.message}`);
      showToast(`Lab upload failed: ${err.message}`, { tone: "danger" });
    } finally {
      btn.disabled = false;
    }
  });

  $("new-lab-btn").addEventListener("click", () => {
    $("lab-form").reset();
    $("lab-dialog-title").textContent = "Add Lab Result";
    $("lf-submit-btn").textContent = "Save Lab";
    $("lf-id").value = "";
    $("lf-date").value = localIsoDate();
    $("lab-dialog").showModal();
  });
  $("lab-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const editId = $("lf-id").value.trim();
    const fd = new FormData(e.target);
    const valText = String(fd.get("value_text") || "").trim();
    const numericMatch = /^[+-]?\d+(?:\.\d+)?$/.test(valText);
    const valNum = numericMatch ? Number(valText) : null;
    const rawLow = String(fd.get("ref_low") || "").trim();
    const rawHigh = String(fd.get("ref_high") || "").trim();
    const payload = {
      test_date: String(fd.get("test_date") || localIsoDate()),
      panel_name: String(fd.get("panel_name") || "General").trim() || "General",
      biomarker: String(fd.get("biomarker") || "").trim(),
      value_num: valNum,
      value_text: valText,
      unit: String(fd.get("unit") || "").trim(),
      ref_low: rawLow ? Number(rawLow) : null,
      ref_high: rawHigh ? Number(rawHigh) : null,
      flag: String(fd.get("flag") || "normal"),
      notes: String(fd.get("notes") || "").trim(),
    };
    try {
      await apiJson(editId ? `/api/labs/${editId}` : "/api/labs", {
        method: editId ? "PATCH" : "POST",
        body: JSON.stringify(payload),
      });
      $("lab-dialog").close();
      showToast(editId ? "Saved lab result changes" : "Saved lab result", { tone: "ok" });
      await loadAllData();
    } catch (err) {
      showToast(`Could not save lab result: ${err.message}`, { tone: "danger" });
    }
  });

  // Profile form (unit conversion, dirty guard, timezone detect, exports)
  $("profile-form").addEventListener("input", () => setProfileDirty(true));
  $("profile-form").addEventListener("change", (e) => {
    if (e.target.id === "prof-units") {
      const prev = state.profileFormUnits;
      updateProfileUnitLabels(e.target.value, { convertInputs: true, prevUnits: prev });
    }
    setProfileDirty(true);
  });
  $("detect-tz-btn")?.addEventListener("click", () => {
    const tz = detectClientTimezone();
    if (tz) {
      $("prof-tz").value = tz;
      setProfileDirty(true);
      showToast(`Pinned timezone to ${tz}`, { tone: "info" });
    } else {
      showToast("Could not detect browser timezone", { tone: "warm" });
    }
  });
  $("auto-tz-btn")?.addEventListener("click", () => {
    $("prof-tz").value = "";
    const tz = detectClientTimezone();
    $("prof-tz").placeholder = tz ? `Auto (${tz})` : "Auto (device timezone)";
    setProfileDirty(true);
    showToast(tz ? `Timezone set to Auto (${tz})` : "Timezone set to Auto (device)", { tone: "info" });
  });
  $("export-json-btn")?.addEventListener("click", () => downloadExport("json"));
  $("export-csv-btn")?.addEventListener("click", () => downloadExport("csv"));
  $("doctor-export-json-btn")?.addEventListener("click", () => downloadExport("json"));
  $("doctor-export-csv-btn")?.addEventListener("click", () => downloadExport("csv"));

  $("profile-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const numOrNull = (id) => ($(id).value.trim() ? Number($(id).value) : null);
    const units = $("prof-units").value || "us";
    const rawHeight = numOrNull("prof-height");
    const heightIn = rawHeight != null ? (units === "metric" ? Number((rawHeight / CM_PER_IN).toFixed(1)) : rawHeight) : null;
    const rawTargetW = numOrNull("prof-target-weight");
    const targetWeightLb = displayWeightToLb(rawTargetW, units);
    const qs = $("prof-doc-q")
      .value.split("\n")
      .map((s) => s.trim())
      .filter(Boolean);
    try {
      await apiJson("/api/profile", {
        method: "PUT",
        body: JSON.stringify({
          age: numOrNull("prof-age"),
          sex: $("prof-sex").value.trim(),
          height_in: heightIn,
          units,
          timezone: $("prof-tz").value.trim(),
          target_weight_lb: targetWeightLb,
          target_sleep_hours: numOrNull("prof-target-sleep"),
          target_bp_sys: numOrNull("prof-target-bp"),
          target_bp_dia: numOrNull("prof-target-bp-dia"),
          goals_text: $("prof-goals").value.trim(),
          health_notes: $("prof-notes").value.trim(),
          doctor_questions: qs,
        }),
      });
      setProfileDirty(false);
      setText("profile-save-status", "Saved!");
      showToast("Health profile saved", { tone: "ok" });
      await loadAllData();
    } catch (err) {
      showToast(`Could not save profile: ${err.message}`, { tone: "danger" });
    }
  });

  // Doctor summary actions
  $("copy-doctor-md-btn").addEventListener("click", async () => {
    if (!state.doctorSummary?.markdown) return;
    const ok = await copyTextSafe(state.doctorSummary.markdown);
    if (ok) {
      $("copy-doctor-md-btn").textContent = "Copied!";
      announceToast("Copied doctor summary markdown", false);
      setTimeout(() => ($("copy-doctor-md-btn").textContent = "Copy Markdown"), 1500);
    }
  });
  $("print-doctor-btn").addEventListener("click", () => window.print());

  // Weekly Review zero-leak streaming & proposal CTA
  $("open-weekly-review-thread-btn")?.addEventListener("click", async () => {
    const tid = state.latestWeeklyReviewThreadId;
    if (!tid) return;
    setAdvisorOpen(true);
    state.activeThreadId = tid;
    await loadThreads();
  });

  $("generate-weekly-review-btn").addEventListener("click", async () => {
    const btn = $("generate-weekly-review-btn");
    const wrap = $("weekly-review-live-wrap");
    const actEl = $("weekly-review-activity");
    const live = $("weekly-review-live");
    const pendingEl = $("weekly-review-pending-proposals");
    const ctaEl = $("weekly-review-proposal-cta");
    btn.disabled = true;
    wrap.hidden = false;
    ctaEl.hidden = true;
    pendingEl.replaceChildren();
    live.replaceChildren();
    state.latestWeeklyReviewThreadId = "";

    const act = buildActivityBar("Generating Weekly Health Review...");
    actEl.replaceChildren(...act.bar.childNodes);
    actEl.hidden = false;

    let rawContent = "";
    let serverProposalState = { count: 0, titles: [] };
    let finalReviewMd = null;
    let finalProposalCount = 0;
    let finalThreadId = "";
    let reviewError = "";

    const renderReviewLive = ({ elapsedSec } = {}) => {
      if (elapsedSec !== undefined) act.elapsed.textContent = `${elapsedSec}s`;
      if (reviewError) {
        actEl.hidden = true;
        renderMarkdown(live, `**Error:** ${reviewError}`);
        pendingEl.replaceChildren();
        pendingEl.hidden = true;
        return;
      }
      const sanitized = sanitizeStreamingProposals(rawContent, "health-proposal", { isFinal: false });
      const totalPending = Math.max(sanitized.pendingProposals, serverProposalState.count);
      const mergedTitles = sanitized.titles.length ? sanitized.titles : serverProposalState.titles;
      const isBuilding = sanitized.buildingProposal || totalPending > 0;
      if (isBuilding) {
        act.label.textContent = "Preparing 1-click proposal...";
      } else if (sanitized.text) {
        act.label.textContent = "Writing Weekly Health Review...";
      } else {
        act.label.textContent = "Generating Weekly Health Review...";
      }
      if (sanitized.text) {
        renderMarkdown(live, sanitized.text);
      } else {
        live.replaceChildren();
      }
      renderPendingProposalCard(pendingEl, {
        count: isBuilding ? Math.max(1, totalPending) : 0,
        titles: mergedTitles,
      });
    };

    const liveCtrl = createLiveTurnController(renderReviewLive);
    liveCtrl.startElapsed((sec) => {
      act.elapsed.textContent = `${sec}s`;
    });

    try {
      await streamSse("/api/weekly-reviews/generate", { method: "POST" }, (ev) => {
        if (ev.type === "delta") {
          rawContent = ev.content || "";
          liveCtrl.scheduleRender();
        } else if (ev.type === "proposal_building") {
          if (ev.building === false || Number(ev.count || 0) <= 0) {
            serverProposalState = { count: 0, titles: [] };
          } else {
            serverProposalState = {
              count: Number(ev.count || 1),
              titles: Array.isArray(ev.titles) ? ev.titles : [],
            };
            act.label.textContent = "Preparing 1-click proposal...";
          }
          liveCtrl.scheduleRender();
        } else if (ev.type === "step") {
          act.label.textContent = formatToolStepLabel(ev.step);
        } else if (ev.type === "error") {
          reviewError = ev.error || "Failed to generate weekly review.";
          renderReviewLive();
        } else if (ev.type === "done") {
          finalReviewMd = ev.review?.content ?? rawContent;
          finalProposalCount = Array.isArray(ev.proposals) ? ev.proposals.length : 0;
          finalThreadId = String(ev.proposal_thread_id || "");
        }
      });

      liveCtrl.finish();
      if (!reviewError && finalReviewMd !== null) {
        actEl.hidden = true;
        pendingEl.replaceChildren();
        pendingEl.hidden = true;
        const finalClean = sanitizeStreamingProposals(finalReviewMd, "health-proposal", { isFinal: true });
        renderMarkdown(live, finalClean.text);
        if (finalClean.malformedBlocks.length) {
          pendingEl.hidden = false;
          renderMalformedProposalDetails(pendingEl, finalClean.malformedBlocks);
        }
        if (finalProposalCount > 0 && finalThreadId) {
          state.latestWeeklyReviewThreadId = finalThreadId;
          setText(
            "weekly-review-proposal-note",
            `${finalProposalCount} 1-click proposal${finalProposalCount === 1 ? "" : "s"} saved to AI Health Advisor.`,
          );
          ctaEl.hidden = false;
        }
      }
      await loadAllData();
      await loadThreads();
    } catch (err) {
      liveCtrl.finish();
      reviewError = err.message;
      renderReviewLive();
    } finally {
      liveCtrl.finish();
      btn.disabled = false;
    }
  });

  // Advisor controls (toggle button is wired inside wireAdvisorSplitPane; Enter/auto-grow wired by wireChatComposer)
  $("chat-close-btn").addEventListener("click", () => setAdvisorOpen(false));
  $("chat-reset-btn").addEventListener("click", createNewThread);
  $("chat-thread-select").addEventListener("change", (e) => {
    state.activeThreadId = e.target.value;
    loadThreadDetail(state.activeThreadId);
  });
  $("chat-delete-thread-btn").addEventListener("click", () => {
    if (!state.activeThreadId || state.threads.length <= 1) return;
    const tid = state.activeThreadId;
    const deletedThread = state.threads.find((t) => t.id === tid);
    const prevThreads = [...state.threads];
    const prevMessages = [...state.activeMessages];
    const prevProposals = [...state.activeProposals];
    scheduleUndoableDelete({
      key: `thread:${tid}`,
      label: `thread "${deletedThread?.title || "Health Advisor"}"`,
      deleteUrl: `/api/advisor/threads/${tid}`,
      removeLocal: () => {
        state.threads = state.threads.filter((t) => t.id !== tid);
        const sel = $("chat-thread-select");
        sel.replaceChildren();
        for (const th of state.threads) {
          const opt = document.createElement("option");
          opt.value = th.id;
          opt.textContent = th.title || "Health Advisor";
          sel.append(opt);
        }
        state.activeThreadId = state.threads[0]?.id || "";
        sel.value = state.activeThreadId;
        $("chat-delete-thread-btn").hidden = state.threads.length <= 1;
        if (state.activeThreadId) {
          loadThreadDetail(state.activeThreadId).catch(() => {});
        }
      },
      restoreLocal: () => {
        state.threads = prevThreads;
        state.activeThreadId = tid;
        state.activeMessages = prevMessages;
        state.activeProposals = prevProposals;
        const sel = $("chat-thread-select");
        sel.replaceChildren();
        for (const th of state.threads) {
          const opt = document.createElement("option");
          opt.value = th.id;
          opt.textContent = th.title || "Health Advisor";
          sel.append(opt);
        }
        sel.value = state.activeThreadId;
        $("chat-delete-thread-btn").hidden = state.threads.length <= 1;
        renderAdvisorMessages();
      },
      onCommitted: () => loadThreads(),
    });
  });
  $("chat-cancel-btn").addEventListener("click", () =>
    apiJson("/api/advisor/cancel", { method: "POST" }).catch((err) =>
      showToast(`Cancel failed: ${err.message}`, { tone: "danger" }),
    ),
  );
  $("advisor-form").addEventListener("submit", handleAdvisorSubmit);
  for (const btn of document.querySelectorAll("[data-quick-prompt]")) {
    btn.addEventListener("click", () => openAdvisorWithPrompt(btn.dataset.quickPrompt));
  }
  $("ask-corrs-btn").addEventListener("click", () =>
    openAdvisorWithPrompt(
      "Run a Python correlation & lag analysis across my last 90 days of health logs (sleep, BP, weight, energy vs. caffeine, alcohol, sodium, meals, walks, and meds). Highlight the strongest actionable levers.",
    ),
  );
}

let _lastSeenLocalDate = localIsoDate();
let _lastSeenTz = detectClientTimezone();

function handleLifecycleRollover() {
  if (document.visibilityState && document.visibilityState !== "visible") return;
  const nowTz = syncTimezoneCookie();
  const nowDate = localIsoDate();
  if (nowTz !== _lastSeenTz || nowDate !== _lastSeenLocalDate) {
    _lastSeenTz = nowTz;
    _lastSeenLocalDate = nowDate;
    if (state.user) {
      loadAllData().catch(() => {});
    }
  }
}

document.addEventListener("visibilitychange", handleLifecycleRollover);
window.addEventListener("pageshow", handleLifecycleRollover);

registerServiceWorker();
wireEvents();
checkAuthAndBoot();
