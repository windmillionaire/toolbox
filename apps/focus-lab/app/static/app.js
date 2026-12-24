import { renderPostDoseChart, renderTrendChart } from "/static/charts.js?v=13";
import { renderMarkdown } from "/static/markdown.js?v=13";
import {
  checkServerAwake,
  clearOfflineActions,
  enqueueOfflineAction,
  listOfflineActions,
  removeOfflineActions,
} from "/static/offline_queue.js?v=13";

const $ = (id) => document.getElementById(id);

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

const FALLBACK_TAGS = [
  { slug: "smooth", label: "Smooth", category: "feel" },
  { slug: "flat", label: "Flat", category: "feel" },
  { slug: "wired", label: "Wired", category: "feel" },
  { slug: "anxious", label: "Anxious", category: "feel" },
  { slug: "no_appetite", label: "No appetite", category: "feel" },
  { slug: "headache", label: "Headache", category: "feel" },
  { slug: "bad_sleep", label: "Rough sleep", category: "context" },
  { slug: "good_sleep", label: "Good sleep", category: "context" },
  { slug: "ate_protein", label: "Ate protein", category: "context" },
  { slug: "skipped_meal", label: "Skipped meal", category: "context" },
  { slug: "caffeine", label: "Caffeine", category: "context" },
  { slug: "got_outside", label: "Outside", category: "context" },
  { slug: "moved", label: "Moved", category: "context" },
  { slug: "phone_spiral", label: "Screen spiral", category: "context" },
  { slug: "in_flow", label: "In flow", category: "context" },
  { slug: "stuck", label: "Stuck", category: "context" },
];

const GOAL_FILTERS = [
  ["all", "All"],
  ["start", "Starting"],
  ["focus", "Focus"],
  ["mood", "Mood"],
  ["meds", "Med Effects"],
  ["sleep", "Sleep"],
];

const GOAL_SHORT_TEXT = {
  start: "Starting",
  focus: "Focus",
  mood: "Mood",
  meds: "Med Effects",
  sleep: "Sleep",
  custom: "General",
};

const EXPERIMENT_STATUS_TEXT = {
  active: "Active",
  playbook: "Playbook",
  shelved: "Shelved",
  archived: "Archived",
};

function titleCaseLabel(raw) {
  return String(raw || "")
    .trim()
    .replace(/[_-]+/g, " ")
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

function experimentStatusLabel(status) {
  const key = String(status || "").trim().toLowerCase();
  return EXPERIMENT_STATUS_TEXT[key] || titleCaseLabel(key);
}

function experimentStatusBadgeClass(status) {
  const key = String(status || "").trim().toLowerCase();
  if (key === "playbook") return "badge badge-ok";
  if (key === "active") return "badge badge-accent";
  return "badge";
}

const FOCUS_TEXT = { 1: "Low", 2: "Okay", 3: "High" };
const MOOD_TEXT = { 1: "Low", 2: "Flat", 3: "Good" };
const ENERGY_TEXT = { 1: "Low", 2: "Steady", 3: "Wired" };
const MED_EVENT_TEXT = {
  no_med: "No Med",
  took_med: "Took Med",
  kicking_in: "Kicking In",
  peaking: "Peaking",
  wearing_off: "Wearing Off",
  crash: "Crash",
};
const MED_TYPE_TEXT = {
  stimulant: "Stimulant",
  non_stimulant: "Non-Stimulant",
  antidepressant: "Antidepressant",
  mood: "Antidepressant",
  mood_anxiety: "Anxiety / Sleep",
  anxiety_sleep: "Anxiety / Sleep",
  sleep: "Sleep",
  supplement: "Supplement",
  other: "Other",
};

function normalizeMedTypeForSelect(raw) {
  const t = String(raw || "stimulant").trim().toLowerCase();
  if (t === "mood") return "antidepressant";
  if (t === "mood_anxiety" || t === "sleep") return "anxiety_sleep";
  if (t === "other") return "supplement";
  if (["stimulant", "non_stimulant", "antidepressant", "anxiety_sleep", "supplement"].includes(t)) {
    return t;
  }
  return "supplement";
}

function isStimulantMed(med) {
  return String(med?.med_type || "").trim().toLowerCase() === "stimulant";
}

function medButtonsFor(med) {
  if (isStimulantMed(med)) {
    return [
      ["no_med", "Skipped"],
      ["took_med", "Took"],
      ["wearing_off", "Wearing off"],
      ["crash", "Crash"],
    ];
  }
  return [
    ["took_med", "Took"],
    ["no_med", "Skipped"],
  ];
}

function formatMedEventPill(ev) {
  const name = String(ev?.med_name || "").trim();
  const kind = String(ev?.event || "").trim().toLowerCase();
  if (!name) return MED_EVENT_TEXT[kind] || titleCaseLabel(kind);
  if (kind === "took_med") return `Took ${name}`;
  if (kind === "no_med") return `Skipped ${name}`;
  if (kind === "wearing_off") return `${name} Wearing Off`;
  if (kind === "crash") return `${name} Crash`;
  if (kind === "kicking_in") return `${name} Kicking In`;
  if (kind === "peaking") return `${name} Peaking`;
  return `${MED_EVENT_TEXT[kind] || titleCaseLabel(kind)} · ${name}`;
}

function medEventBadgeClass(kind) {
  if (kind === "no_med") return "badge badge-med-skip";
  if (kind === "crash") return "badge badge-danger";
  if (kind === "wearing_off") return "badge badge-warn";
  return "badge badge-accent";
}

function pulseMedEventsList(item) {
  if (Array.isArray(item?.med_events) && item.med_events.length) {
    return item.med_events.filter((e) => e && e.event);
  }
  if (item?.med_event) {
    return [
      {
        med_id: item.med_id || "",
        med_name: item.med_name || "",
        med_type: "",
        event: item.med_event,
      },
    ];
  }
  return [];
}

function buildMedPayloadFromDraft(draft, medsList) {
  if (!medsList.length) {
    const ev = String(draft.med_event || "").trim();
    return {
      med_event: ev,
      med_id: "",
      med_name: "",
      med_events: ev ? [{ med_id: "", med_name: "", med_type: "", event: ev }] : [],
    };
  }
  const events = [];
  const map = draft.med_events || {};
  for (const med of medsList) {
    const ev = String(map[med.id] || "").trim();
    if (!ev) continue;
    events.push({
      med_id: String(med.id || "").startsWith("__legacy__:") ? "" : String(med.id || ""),
      med_name: med._unspecified ? "" : medDisplayName(med),
      med_type: med.med_type || "",
      event: ev,
    });
  }
  const primary = events.find((e) => e.med_type === "stimulant") || events[0] || null;
  return {
    med_event: primary ? primary.event : "",
    med_id: primary ? primary.med_id : "",
    med_name: primary ? primary.med_name : "",
    med_events: events,
  };
}

function localDateIso(d = new Date()) {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

function localTimeHHMM(d = new Date()) {
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

function formatClock(hhmm) {
  if (!hhmm || !hhmm.includes(":")) return "";
  const [hStr, mStr] = hhmm.split(":");
  const h = Number(hStr);
  if (Number.isNaN(h)) return hhmm;
  const suffix = h >= 12 ? "PM" : "AM";
  const h12 = h % 12 || 12;
  return `${h12}:${mStr} ${suffix}`;
}

function shiftDate(iso, deltaDays) {
  const [y, m, d] = iso.split("-").map(Number);
  const dt = new Date(y, m - 1, d + deltaDays);
  return localDateIso(dt);
}

function humanDateLabel(iso) {
  const today = localDateIso();
  if (iso === today) return "Today's entries";
  if (iso === shiftDate(today, -1)) return "Yesterday's entries";
  const [y, m, d] = iso.split("-").map(Number);
  const dt = new Date(y, m - 1, d);
  return dt.toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" });
}

function effortDisplay(effort) {
  const e = String(effort || "low").toLowerCase();
  if (e === "high") return "Effort: High";
  if (e === "medium" || e === "light") return "Effort: Medium";
  return "Effort: Low";
}

function medDisplayName(med) {
  if (!med) return "";
  return `${med.name || ""} ${med.dose || ""}`.trim();
}

function fmtScore(val) {
  if (val == null || val === "") return "—";
  const n = Number(val);
  return Number.isFinite(n) ? n.toFixed(2) : "—";
}

function fmtDelta(val) {
  if (val == null || !Number.isFinite(Number(val))) return "";
  const n = Number(val);
  return `${n > 0 ? "+" : ""}${n.toFixed(2)}`;
}

const QUICK_PRESETS_STORAGE_KEY = "focus.quickPresets";

function loadQuickPresetsFromStorage() {
  try {
    const raw = localStorage.getItem(QUICK_PRESETS_STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter((p) => p && typeof p === "object" && p.id && p.name).slice(0, 8);
  } catch {
    return [];
  }
}

function saveQuickPresetsToStorage(presets) {
  try {
    localStorage.setItem(QUICK_PRESETS_STORAGE_KEY, JSON.stringify((presets || []).slice(0, 8)));
  } catch {
    /* ignore storage quota errors */
  }
}

function pulseTimestampMs(pulse) {
  if (!pulse) return null;
  if (pulse.occurred_at) {
    const parsed = Date.parse(pulse.occurred_at);
    if (Number.isFinite(parsed)) return parsed;
  }
  if (pulse.local_date && pulse.time_label && pulse.time_label.includes(":")) {
    const [y, m, d] = String(pulse.local_date).slice(0, 10).split("-").map(Number);
    const [hh, mm] = String(pulse.time_label).split(":").map(Number);
    const dt = new Date(y, (m || 1) - 1, d || 1, Number.isFinite(hh) ? hh : 12, Number.isFinite(mm) ? mm : 0);
    if (!Number.isNaN(dt.getTime())) return dt.getTime();
  }
  return null;
}

function formatElapsedDuration(ms) {
  if (!Number.isFinite(ms) || ms < 0) return "";
  const totalMins = Math.floor(ms / 60_000);
  if (totalMins < 1) return "just now";
  const hrs = Math.floor(totalMins / 60);
  const mins = totalMins % 60;
  if (hrs === 0) return `${mins}m ago`;
  return mins > 0 ? `${hrs}h ${mins}m ago` : `${hrs}h ago`;
}

function formatPostDoseDelta(diffHours) {
  if (!Number.isFinite(diffHours) || diffHours < 0.1 || diffHours > 18) return "";
  const rounded = Math.round(diffHours * 10) / 10;
  const txt = Number.isInteger(rounded) ? String(rounded) : rounded.toFixed(1);
  return `+${txt}h`;
}

function weekdayLetter(iso) {
  if (!iso || iso.length < 10) return "";
  const [y, m, d] = iso.split("-").map(Number);
  const dt = new Date(y, m - 1, d);
  if (Number.isNaN(dt.getTime())) return "";
  return ["S", "M", "T", "W", "T", "F", "S"][dt.getDay()] || "";
}

function prettyShortDate(iso) {
  if (!iso || iso.length < 10) return iso || "";
  const [y, m, d] = iso.split("-").map(Number);
  const dt = new Date(y, m - 1, d);
  if (Number.isNaN(dt.getTime())) return iso;
  return dt.toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" });
}

function pulseTimeOfDayBucket(pulse) {
  let hh = -1;
  const tl = String(pulse?.time_label || "");
  if (tl.includes(":")) {
    const parsed = Number(tl.split(":")[0]);
    if (Number.isFinite(parsed)) hh = parsed;
  }
  if (hh < 0 && pulse?.occurred_at) {
    const dt = new Date(pulse.occurred_at);
    if (!Number.isNaN(dt.getTime())) hh = dt.getHours();
  }
  if (hh < 0) return "afternoon";
  if (hh < 12) return "morning";
  if (hh < 17) return "afternoon";
  return "evening";
}

const TAB_ORDER = ["log", "lab", "patterns", "setup", "doctor"];
const VALID_WINDOWS = new Set([14, 30, 60, 90]);

const state = {
  config: {},
  user: null,
  suite: null,
  activeTab: "log",
  windowDays: 30,
  selectedDate: localDateIso(),
  dashboard: null,
  userTags: [...FALLBACK_TAGS],
  tagSuggestions: [],
  recentActivities: [],
  hasHiddenDefaults: false,
  medications: [],
  profileNotesSaved: "",
  profileNotesDirty: false,
  pulseDraft: {
    focus: null,
    mood: null,
    energy: null,
    med_event: "",
    med_events: {},
    tags: [],
    customTimeOpen: false,
  },
  editPulseId: "",
  editPulseDraft: {
    focus: null,
    mood: null,
    energy: null,
    med_event: "",
    med_events: {},
    extraMeds: [],
    tags: [],
  },
  editMedId: "",
  editExpId: "",
  labGoal: "all",
  labEffort: "low_medium",
  labExcluded: [],
  labDealt: [],
  fullCatalogLoaded: false,
  playbookFilter: "all",
  verdictExpId: "",
  verdictDraft: { helped: "", effort: "", status: "playbook" },
  summaryMarkdown: "",
  advisorOpen: false,
  advisorThreads: [],
  activeThreadId: "",
  advisorStreaming: false,
  advisorCancelRequested: false,
  offlineMode: false,
  pendingCount: 0,
  pendingOfflineActions: [],
  showEnergySeries: false,
  overlayExperimentId: "",
  showAllActivities: false,
  showAllSignals: false,
  quickPresets: loadQuickPresetsFromStorage(),
  timelineFilterOpen: false,
  timelineFilter: {
    query: "",
    days: 30,
    crash: false,
    lowFocus: false,
    lowMood: false,
    timeOfDay: "",
    medKey: "",
    tag: "",
    activity: "",
  },
  timelineRangePulses: null,
  timelineRangeLoadedDays: 0,
  timelineRangeLoading: false,
  timelineRangeLoadingDays: 0,
  pendingDeletes: {
    pulses: new Set(),
    tags: new Set(),
    meds: new Set(),
    ideas: new Set(),
    threads: new Set(),
  },
};

let advisorPaneCtl = null;
let composerCtl = null;
let activeStreamAbort = null;
let _activeToastDismiss = null;
let _pendingPagehideCommit = null;
let _timelineFetchSeq = 0;
let _doseTimerInterval = null;

function stopDoseRefreshTimer() {
  if (_doseTimerInterval !== null) {
    window.clearInterval(_doseTimerInterval);
    _doseTimerInterval = null;
  }
}

function startDoseRefreshTimer() {
  stopDoseRefreshTimer();
  _doseTimerInterval = window.setInterval(() => {
    if (
      (state.user || state.offlineMode) &&
      !$("app-shell")?.hidden &&
      state.activeTab === "log" &&
      state.selectedDate === localDateIso()
    ) {
      renderPulseMedControls();
    }
  }, 60_000);
}

function announceToast(message, hasAction) {
  const text = hasAction ? `${message}. Actions available.` : message;
  if (typeof document.ariaNotify === "function") {
    document.ariaNotify(text, { priority: "normal" });
    return;
  }
  const sr = document.getElementById("toast-sr");
  if (!sr) return;
  sr.textContent = "";
  window.setTimeout(() => { sr.textContent = text; }, 20);
}

function showToast(
  message,
  { undoLabel = "Undo", onUndo = null, onCommit = null, durationMs = 5000, tone = "info" } = {},
) {
  const region = document.getElementById("toast-region");
  if (!region) return;

  // Defer if a modal dialog is open so the toast is not lost behind inertness
  const openModal = document.querySelector("dialog:modal");
  if (openModal && typeof onCommit !== "function") {
    openModal.addEventListener(
      "close",
      () => showToast(message, { undoLabel, onUndo, onCommit, durationMs, tone }),
      { once: true },
    );
    return;
  }

  if (_activeToastDismiss) _activeToastDismiss({ commitPending: true });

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
  let committedOrUndone = false;

  const runCommit = () => {
    if (committedOrUndone) return;
    committedOrUndone = true;
    if (_pendingPagehideCommit === runCommit) _pendingPagehideCommit = null;
    if (typeof onCommit === "function") {
      Promise.resolve(onCommit()).catch(() => {});
    }
  };

  if (typeof onCommit === "function") {
    _pendingPagehideCommit = runCommit;
  }

  const dismiss = ({ restoreFocus = false, commitPending = true } = {}) => {
    if (closed) return;
    closed = true;
    window.clearTimeout(timer);
    const hadFocus = toast.contains(document.activeElement);
    try { toast.hidePopover?.(); } catch { /* ignore */ }
    toast.classList.remove(":popover-open");
    toast.remove();
    if (_activeToastDismiss === dismiss) _activeToastDismiss = null;
    if (commitPending) runCommit();
    if ((restoreFocus || hadFocus) && priorFocus?.isConnected) priorFocus.focus();
  };

  if (typeof onUndo === "function") {
    const undoBtn = document.createElement("button");
    undoBtn.type = "button";
    undoBtn.className = "toast-undo-btn";
    undoBtn.textContent = undoLabel;
    undoBtn.addEventListener("click", async () => {
      committedOrUndone = true;
      if (_pendingPagehideCommit === runCommit) _pendingPagehideCommit = null;
      dismiss({ restoreFocus: true, commitPending: false });
      await onUndo();
    });
    toast.append(undoBtn);
  }

  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.className = "toast-close-btn";
  closeBtn.setAttribute("aria-label", "Dismiss notification");
  closeBtn.textContent = "✕";
  closeBtn.addEventListener("click", () => dismiss({ restoreFocus: true, commitPending: true }));
  toast.append(closeBtn);

  const startTimer = () => {
    if (closed || remaining <= 0) return;
    startedAt = Date.now();
    timer = window.setTimeout(() => dismiss({ commitPending: true }), remaining);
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

window.addEventListener("pagehide", () => {
  stopDoseRefreshTimer();
  if (typeof _pendingPagehideCommit === "function") {
    _pendingPagehideCommit();
  }
});

async function copyTextToClipboard(text) {
  const str = String(text || "");
  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(str);
      return true;
    } catch {
      // fall through
    }
  }
  try {
    const ta = disableAutofill(document.createElement("textarea"));
    ta.value = str;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.append(ta);
    ta.select();
    const ok = document.execCommand("copy");
    ta.remove();
    return ok;
  } catch {
    return false;
  }
}

// ── URL Hash State (§5.5) ────────────────────────────────────────────────────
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

function syncViewHash({ replace = true } = {}) {
  writeHashState({ tab: state.activeTab, days: state.windowDays }, { replace });
}

function restoreInitialViewPrefs() {
  const hash = readHashState();
  const hashDays = Number(hash.days);
  let savedDays = 30;
  try {
    savedDays = Number(localStorage.getItem("focus.windowDays") || "30");
  } catch {
    savedDays = 30;
  }
  const chosenDays = VALID_WINDOWS.has(hashDays)
    ? hashDays
    : VALID_WINDOWS.has(savedDays)
      ? savedDays
      : 30;
  state.windowDays = chosenDays;
  const sel = $("days-select");
  if (sel) sel.value = String(chosenDays);

  if (hash.tab && TAB_ORDER.includes(hash.tab)) {
    state.activeTab = hash.tab;
  }
}

function applyFromHash() {
  const hash = readHashState();
  const nextDays = Number(hash.days);
  let daysChanged = false;
  if (VALID_WINDOWS.has(nextDays) && nextDays !== state.windowDays) {
    state.windowDays = nextDays;
    $("days-select").value = String(nextDays);
    try { localStorage.setItem("focus.windowDays", String(nextDays)); } catch { /* ignore */ }
    daysChanged = true;
  }
  const nextTab = hash.tab && TAB_ORDER.includes(hash.tab) ? hash.tab : "log";
  if (nextTab !== state.activeTab) {
    switchTab(nextTab, "", { syncHash: false });
  }
  if (daysChanged && state.user) {
    loadDashboard();
  }
}

async function apiJson(url, options = {}) {
  const opts = {
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  };
  const resp = await fetch(url, opts);
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    const err = new Error(data.detail || data.error || `Request failed (${resp.status})`);
    err.status = resp.status;
    throw err;
  }
  return data;
}

function activeMedications() {
  return (state.medications || []).filter(
    (m) => Number(m.active) === 1 && !state.pendingDeletes.meds.has(m.id),
  );
}

function tagLabelFor(slug) {
  const found = (state.userTags || []).find((t) => t.slug === slug);
  return found ? found.label : titleCaseLabel(slug);
}

// ── Native Dialogs (§5.3 Safari closedBy Fallback + Confirm Modal) ───────────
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

function wireDialogs() {
  for (const dialog of document.querySelectorAll("dialog.modal-dialog, dialog.suite-dialog")) {
    for (const btn of dialog.querySelectorAll(".dialog-close-btn")) {
      btn.addEventListener("click", () => dialog.close(""));
    }
    initDialogClosedByFallback(dialog);
  }
}

function confirmAction({
  title = "Confirm action",
  body = "",
  confirmLabel = "Confirm",
  cancelLabel = "Cancel",
  danger = false,
} = {}) {
  const dialog = document.getElementById("confirm-dialog");
  if (!dialog) return Promise.resolve(false);
  initDialogClosedByFallback(dialog);

  document.getElementById("confirm-dialog-title").textContent = title;
  document.getElementById("confirm-dialog-body").textContent = body;
  const cancelBtn = document.getElementById("confirm-dialog-cancel");
  const okBtn = document.getElementById("confirm-dialog-ok");
  cancelBtn.textContent = cancelLabel;
  okBtn.textContent = confirmLabel;
  okBtn.classList.toggle("btn-danger", Boolean(danger));
  okBtn.classList.toggle("btn-primary", !danger);

  return new Promise((resolve) => {
    dialog.addEventListener(
      "close",
      () => {
        const confirmed = dialog.returnValue === "confirm";
        dialog.returnValue = ""; // MANDATORY reset to avoid stale value on Esc/light-dismiss
        resolve(confirmed);
      },
      { once: true },
    );
    dialog.showModal();
    cancelBtn.focus();
  });
}

// ── Popover Positioning & Non-Popover Fallback (Suite Switcher + Shortcuts) ──
function initAnchoredPopoverFallbacks(btnId, popId, { alignEnd = false } = {}) {
  const btn = document.getElementById(btnId);
  const pop = document.getElementById(popId);
  if (!btn || !pop || pop.dataset.popoverWired === "1") return;
  pop.dataset.popoverWired = "1";

  const positionFallback = () => {
    const r = btn.getBoundingClientRect();
    const popW = Math.min(alignEnd ? 300 : 260, window.innerWidth - 16);
    const rawLeft = alignEnd ? r.right - popW : r.left;
    const left = Math.max(8, Math.min(rawLeft, window.innerWidth - popW - 8));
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
      window.addEventListener("resize", () => {
        if (pop.matches(":popover-open")) positionFallback();
      }, { passive: true });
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

function initSuiteSwitcherFallbacks() {
  initAnchoredPopoverFallbacks("suite-switcher-btn", "suite-switcher-popover", { alignEnd: false });
}

// ── Unified Keyboard Shortcuts (§5.6) ────────────────────────────────────────
function wireSharedShortcuts({ onTabIndex, focusSearch }) {
  initAnchoredPopoverFallbacks("shortcuts-btn", "shortcuts-popover", { alignEnd: true });
  const pop = document.getElementById("shortcuts-popover");
  document.addEventListener("keydown", (e) => {
    if (document.querySelector("dialog:modal")) return;
    if ($("app-shell")?.hidden) return;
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

// ── Auto-Grow Chat Composer (§5.8) ───────────────────────────────────────────
function wireChatComposer(form, textarea) {
  if (!form || !textarea) return { resetHeight() {} };

  // IME-safe Enter submit (pairs isComposing with keyCode === 229 for Safari WebKit bug 165004)
  textarea.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      if (e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      if (textarea.value.trim()) form.requestSubmit();
    }
  });

  // Progressive fallback auto-grow for browsers without CSS field-sizing: content
  const supportsFieldSizing = CSS.supports("field-sizing", "content");
  const syncHeight = () => {
    if (supportsFieldSizing) return;
    textarea.style.height = "auto";
    textarea.style.height = `${Math.min(textarea.scrollHeight, 220)}px`;
  };
  if (!supportsFieldSizing) {
    textarea.addEventListener("input", syncHeight);
    form.addEventListener("reset", () => window.requestAnimationFrame(syncHeight));
  }
  return { resetHeight: syncHeight };
}

function renderSuiteSwitcher(suite) {
  const btn = document.getElementById("suite-switcher-btn");
  const list = document.getElementById("suite-app-list");
  const footer = document.getElementById("suite-popover-footer");
  if (!btn || !list || !footer) return;

  initSuiteSwitcherFallbacks();

  const apps = Array.isArray(suite?.suite_apps) ? suite.suite_apps : [];
  const wakeOrigin = String(suite?.wake_origin || "").trim().replace(/\/+$/, "");
  const isAdmin = Boolean(suite?.is_admin);

  list.replaceChildren();
  footer.replaceChildren();

  if (!apps.length && !wakeOrigin) {
    btn.hidden = true;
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

  btn.hidden = false;
}

// ── Group A Wider AI Advisor Split-Pane (CSS Grid + localStorage + Overlay) ─
function wireAdvisorSplitPane(appPrefix, { canOpen, onOpen } = {}) {
  const layout = document.getElementById("workspace-layout");
  const resizer = document.getElementById("advisor-resizer");
  const toggleBtn = document.getElementById("toggle-advisor-btn");
  const scrim = document.getElementById("advisor-scrim");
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
      try { localStorage.setItem(WIDTH_KEY, String(clamped)); } catch { /* ignore */ }
    }
    return clamped;
  };

  const resetWidth = () => {
    layout.style.removeProperty("--advisor-width");
    try { localStorage.removeItem(WIDTH_KEY); } catch { /* ignore */ }
    const computed = Math.round(document.getElementById("advisor-pane")?.getBoundingClientRect().width || 520);
    resizer.setAttribute("aria-valuemax", String(getMaxW()));
    resizer.setAttribute("aria-valuenow", String(computed));
  };

  const syncScrim = (open) => {
    if (scrim) scrim.hidden = !(open && isMobile());
  };

  const setAdvisorOpen = (open, { persist = true } = {}) => {
    const allowed = typeof canOpen === "function" ? Boolean(canOpen()) : true;
    const next = Boolean(open) && allowed;
    state.advisorOpen = next;
    layout.classList.toggle("advisor-collapsed", !next);
    if (toggleBtn) toggleBtn.setAttribute("aria-expanded", next ? "true" : "false");
    syncScrim(next);
    if (persist && !isMobile()) {
      try { localStorage.setItem(OPEN_KEY, next ? "1" : "0"); } catch { /* ignore */ }
    }
    if (next && typeof onOpen === "function") {
      onOpen();
    }
  };

  // Restore saved width & open state (default closed on <=960px mobile so dashboard is visible first)
  try {
    const savedW = parseInt(localStorage.getItem(WIDTH_KEY) || "", 10);
    if (Number.isFinite(savedW) && savedW >= MIN_W) applyWidth(savedW);
    const savedOpen = localStorage.getItem(OPEN_KEY);
    if (isMobile()) {
      setAdvisorOpen(false, { persist: false });
    } else if (savedOpen === "0") {
      setAdvisorOpen(false, { persist: false });
    } else {
      setAdvisorOpen(true, { persist: false });
    }
  } catch {
    setAdvisorOpen(!isMobile(), { persist: false });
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
    try { resizer.releasePointerCapture(e.pointerId); } catch { /* ignore */ }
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
      Math.round(document.getElementById("advisor-pane")?.getBoundingClientRect().width || 520);
    const step = e.shiftKey ? 48 : 24;
    if (e.key === "ArrowLeft")  { e.preventDefault(); applyWidth(cur - step, { persist: true }); }
    if (e.key === "ArrowRight") { e.preventDefault(); applyWidth(cur + step, { persist: true }); }
    if (e.key === "Home")       { e.preventDefault(); applyWidth(MIN_W, { persist: true }); }
    if (e.key === "End")        { e.preventDefault(); applyWidth(getMaxW(), { persist: true }); }
  });

  // Re-clamp on viewport resize & sync mobile scrim
  window.addEventListener("resize", () => {
    const isOpen = !layout.classList.contains("advisor-collapsed");
    syncScrim(isOpen);
    if (isMobile()) return;
    const inlineW = parseInt(layout.style.getPropertyValue("--advisor-width"), 10);
    if (Number.isFinite(inlineW)) applyWidth(inlineW);
  }, { passive: true });

  // Scrim click, toggle button, Esc on mobile drawer, Cmd/Ctrl+. & outside-input `a`
  toggleBtn?.addEventListener("click", () => {
    setAdvisorOpen(layout.classList.contains("advisor-collapsed"));
  });
  scrim?.addEventListener("click", () => setAdvisorOpen(false, { persist: false }));

  document.addEventListener("keydown", (e) => {
    if (document.querySelector("dialog:modal")) return;
    if ($("app-shell")?.hidden) return;
    if ((e.metaKey || e.ctrlKey) && !e.altKey && e.key === ".") {
      e.preventDefault();
      setAdvisorOpen(layout.classList.contains("advisor-collapsed"));
      return;
    }
    if (e.key === "Escape" && isMobile() && !layout.classList.contains("advisor-collapsed")) {
      setAdvisorOpen(false, { persist: false });
      toggleBtn?.focus();
      return;
    }
    if (!e.metaKey && !e.ctrlKey && !e.altKey && e.key.toLowerCase() === "a" && !isTypingTarget(e.target)) {
      e.preventDefault();
      setAdvisorOpen(layout.classList.contains("advisor-collapsed"));
    }
  });

  return { setAdvisorOpen, applyWidth, resetWidth };
}

// ── Offline Queue ────────────────────────────────────────────────────────────
async function updateOfflineBadge() {
  const pending = await listOfflineActions();
  state.pendingOfflineActions = pending;
  state.pendingCount = pending.length;
  const pill = $("offline-pill");
  if (state.pendingCount > 0) {
    pill.textContent = `${state.pendingCount} Queued`;
    pill.hidden = false;
  } else if (state.offlineMode) {
    pill.textContent = "Offline";
    pill.hidden = false;
  } else {
    pill.hidden = true;
  }
}

async function flushOfflineQueue() {
  const pending = await listOfflineActions();
  if (!pending.length) {
    await updateOfflineBadge();
    return false;
  }
  const awake = await checkServerAwake(2500);
  if (!awake) {
    state.offlineMode = true;
    await updateOfflineBadge();
    return false;
  }
  try {
    const res = await apiJson("/api/offline/sync", {
      method: "POST",
      body: JSON.stringify({
        items: pending.map((p) => ({
          kind: p.kind,
          client_id: p.client_id,
          payload: p.payload,
        })),
      }),
    });
    if (Array.isArray(res.synced) && res.synced.length) {
      await removeOfflineActions(res.synced);
      state.offlineMode = false;
      showToast(`Synced ${res.synced.length} queued ${res.synced.length === 1 ? "entry" : "entries"}`);
      await updateOfflineBadge();
      return true;
    }
  } catch {
    state.offlineMode = true;
  }
  await updateOfflineBadge();
  return false;
}

// ── Auth & Google Sign-In (Dark Mode Aware) ──────────────────────────────────
const darkSchemeMedia = window.matchMedia("(prefers-color-scheme: dark)");
let googleButtonInitialized = false;

function showAuthGate(errMsg = "") {
  stopDoseRefreshTimer();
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

function renderGoogleSignInButton(slotEl, options = {}) {
  if (!slotEl || !window.google?.accounts?.id) return;
  slotEl.replaceChildren();
  window.google.accounts.id.renderButton(slotEl, {
    type: "standard",
    size: "large",
    shape: "pill",
    text: "signin_with",
    width: 280,
    ...options,
    theme: darkSchemeMedia.matches ? "filled_black" : "outline",
  });
}

function mountGoogleSignInButton(slotEl, options = {}) {
  if (!slotEl) return;
  renderGoogleSignInButton(slotEl, options);
  if (slotEl.dataset.gsiThemeBound === "1") return;
  slotEl.dataset.gsiThemeBound = "1";
  darkSchemeMedia.addEventListener("change", () => {
    if (slotEl.isConnected && !slotEl.closest("[hidden]")) {
      renderGoogleSignInButton(slotEl, options);
    }
  });
}

function paintGoogleButton() {
  const slot = $("google-signin-slot");
  if (!slot || $("auth-view").hidden) return;
  mountGoogleSignInButton(slot, { width: 300 });
}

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
            state.suite = authRes.suite || null;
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
    let tries = 0;
    const timer = setInterval(() => {
      tries += 1;
      if (tryInit() || tries > 30) clearInterval(timer);
    }, 150);
  }
}

async function checkAuthAndBoot() {
  try {
    const resp = await fetch("/api/auth/me", { credentials: "same-origin" });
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
    initGoogleSignIn();
  } catch {
    state.offlineMode = true;
    $("auth-view").hidden = true;
    $("app-shell").hidden = false;
    startDoseRefreshTimer();
    renderPulseTagsRow();
    await updateOfflineBadge();
    await loadDashboard();
  }
}

async function bootstrapAuthenticated() {
  $("auth-view").hidden = true;
  $("app-shell").hidden = false;
  startDoseRefreshTimer();
  const advisorEnabled = state.config.advisor_enabled !== false;
  $("toggle-advisor-btn").hidden = !advisorEnabled;
  for (const el of document.querySelectorAll(".advisor-only")) {
    el.hidden = !advisorEnabled;
  }
  $("user-pill").textContent = state.user ? state.user.email : "";
  renderSuiteSwitcher(state.suite);

  if (!advisorEnabled) {
    advisorPaneCtl?.setAdvisorOpen(false, { persist: false });
  } else if (state.advisorOpen && !state.activeThreadId) {
    loadAdvisorThreads();
  }

  await flushOfflineQueue();
  await updateOfflineBadge();
  await loadDashboard();
  await dealLabCards(false);
  switchTab(state.activeTab, "", { syncHash: false });
}

// ── Health-Tracker Style Tab Navigation ──────────────────────────────────────
function switchTab(tabName, focusScrollTargetId = "", { syncHash = true } = {}) {
  const next = TAB_ORDER.includes(tabName) ? tabName : "log";
  const changed = next !== state.activeTab;
  state.activeTab = next;
  if (syncHash) {
    syncViewHash({ replace: !changed });
  }
  const tabs = [...document.querySelectorAll('.tabs-bar [role="tab"]')];
  for (const tab of tabs) {
    const selected = tab.dataset.tab === next;
    tab.setAttribute("aria-selected", String(selected));
    tab.tabIndex = selected ? 0 : -1;
    if (selected) {
      tab.scrollIntoView({ block: "nearest", inline: "center" });
    }
  }
  for (const panel of document.querySelectorAll('[role="tabpanel"]')) {
    panel.hidden = panel.id !== `panel-${next}`;
  }
  if (next === "lab") {
    renderPlaybookList();
    renderRotateReady();
    if (!state.labDealt.length) dealLabCards(false);
  } else if (next === "patterns") {
    renderPatternsTab();
  } else if (next === "setup") {
    renderSetupTab();
    if (focusScrollTargetId) {
      const target = $(focusScrollTargetId);
      if (target) target.scrollIntoView({ behavior: "smooth", block: "start" });
    }
  } else if (next === "doctor") {
    loadDoctorSummary();
  }
}

// ── Dashboard Load & Rendering ───────────────────────────────────────────────
async function loadDashboard() {
  const d = state.selectedDate;
  try {
    const data = await apiJson(
      `/api/dashboard?today=${encodeURIComponent(d)}&window_days=${state.windowDays}`,
    );
    state.dashboard = data;
    state.offlineMode = false;
    if (Array.isArray(data.user_tags)) state.userTags = data.user_tags;
    state.tagSuggestions = Array.isArray(data.tag_suggestions) ? data.tag_suggestions : [];
    state.recentActivities = Array.isArray(data.recent_activities) ? data.recent_activities : [];
    state.hasHiddenDefaults = Boolean(data.has_hidden_defaults);
    state.medications = Array.isArray(data.medications) ? data.medications : [];

    const activeIds = new Set(activeMedications().map((m) => m.id));
    for (const key of Object.keys(state.pulseDraft.med_events || {})) {
      if (!activeIds.has(key)) delete state.pulseDraft.med_events[key];
    }

    await updateOfflineBadge();
    updateTabBadges();
    renderRecentActivitiesAutocomplete();
    renderQuickPresetsBar();
    renderPulseTagsRow();
    renderPulseMedControls();
    populateTimelineFilterOptions();
    if (hasActiveTimelineFilters()) {
      state.timelineRangePulses = null;
    }
    renderLogTab();
    renderSetupTab();
    if (state.activeTab === "lab") {
      renderPlaybookList();
      renderRotateReady();
    } else if (state.activeTab === "patterns") {
      renderPatternsTab();
    } else if (state.activeTab === "doctor") {
      loadDoctorSummary();
    }
    if (data.profile) {
      state.profileNotesSaved = data.profile.notes || "";
      const notesEl = $("profile-notes");
      if (notesEl && !state.profileNotesDirty && document.activeElement !== notesEl) {
        notesEl.value = state.profileNotesSaved;
      }
    }
  } catch (err) {
    if (err.status === 401 || err.status === 403) {
      showAuthGate("Session expired. Sign in again to continue.");
      initGoogleSignIn();
      return;
    }
    state.offlineMode = true;
    await updateOfflineBadge();
    renderLogTab();
    showToast("Offline — entries will queue locally and sync later.", { tone: "warm" });
  }
}

function renderRecentActivitiesAutocomplete() {
  const dl = $("recent-activities-list");
  const chips = $("recent-activity-chips");
  if (!dl || !chips) return;
  const seen = new Set();
  const list = [];
  for (const raw of state.recentActivities || []) {
    const clean = String(raw || "").trim();
    const key = clean.toLowerCase();
    if (!clean || seen.has(key)) continue;
    seen.add(key);
    list.push(clean);
  }
  dl.replaceChildren();
  for (const act of list) {
    const opt = document.createElement("option");
    opt.value = act;
    dl.append(opt);
  }
  chips.replaceChildren();
  const topChips = list.slice(0, 5);
  chips.hidden = topChips.length === 0;
  for (const act of topChips) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "chip-btn";
    b.textContent = act;
    b.addEventListener("click", () => {
      $("pulse-activity").value = act;
      syncPulseFormUi();
    });
    chips.append(b);
  }
}

function updateTabBadges() {
  const exps = state.dashboard?.analytics?.experiments || [];
  const reviewCount = exps.filter((e) => e.ready_for_verdict || e.rotate_ready).length;
  const revEl = $("badge-review");
  revEl.textContent = String(reviewCount);
  revEl.hidden = reviewCount === 0;

  const sugCount = state.tagSuggestions.length;
  const sugEl = $("badge-suggestions");
  sugEl.textContent = String(sugCount);
  sugEl.hidden = sugCount === 0;
}

function renderPulseTagsRow() {
  const tagBox = $("pulse-tags-row");
  tagBox.replaceChildren();
  const visibleTags = (state.userTags || []).filter((t) => !state.pendingDeletes.tags.has(t.slug));
  const activeSlugs = new Set(visibleTags.map((t) => t.slug));
  state.pulseDraft.tags = state.pulseDraft.tags.filter((s) => activeSlugs.has(s));

  for (const tag of visibleTags) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "chip-btn";
    b.dataset.value = tag.slug;
    b.setAttribute("aria-pressed", String(state.pulseDraft.tags.includes(tag.slug)));
    b.textContent = tag.label;
    b.addEventListener("click", () => {
      const idx = state.pulseDraft.tags.indexOf(tag.slug);
      if (idx >= 0) state.pulseDraft.tags.splice(idx, 1);
      else state.pulseDraft.tags.push(tag.slug);
      syncPulseFormUi();
    });
    tagBox.append(b);
  }

  $("jump-tags-btn").textContent = state.tagSuggestions.length
    ? `Edit (${state.tagSuggestions.length} suggested)`
    : "Edit";
}

function avgHoursToDropForMed(med, isSingle = false) {
  const mc = state.dashboard?.analytics?.med_comparison;
  if (!mc) return null;
  const byMed = Array.isArray(mc.by_medication) ? mc.by_medication : [];
  if (med) {
    const dispLower = medDisplayName(med).toLowerCase();
    const hit = byMed.find(
      (bm) =>
        (bm.med_id && bm.med_id === med.id) ||
        (bm.med_name && bm.med_name.toLowerCase() === dispLower),
    );
    if (hit && hit.avg_hours_to_drop != null) return Number(hit.avg_hours_to_drop);
  }
  if ((isSingle || isStimulantMed(med)) && mc.avg_hours_to_drop != null) {
    return Number(mc.avg_hours_to_drop);
  }
  return null;
}

function loggedMedStatusForDate(targetDate) {
  const statusByKey = new Map();
  const pulses = [];
  if (targetDate === state.selectedDate) {
    for (const p of state.dashboard?.today_pulses || []) {
      if (!state.pendingDeletes.pulses.has(p.id)) pulses.push(p);
    }
  }
  for (const act of state.pendingOfflineActions || []) {
    if (act.kind === "pulse" && act.payload?.local_date === targetDate) {
      pulses.push(act.payload);
    }
  }
  const record = (key, ev, occurredAtMs, timeLabel) => {
    if (!key) return;
    const prev = statusByKey.get(key);
    if (ev === "took_med") {
      if (!prev || prev.event !== "took_med") {
        statusByKey.set(key, { event: ev, occurredAtMs, timeLabel });
      } else if (
        occurredAtMs != null &&
        (prev.occurredAtMs == null || occurredAtMs >= prev.occurredAtMs)
      ) {
        statusByKey.set(key, { event: ev, occurredAtMs, timeLabel });
      }
    } else if (!prev) {
      statusByKey.set(key, { event: ev, occurredAtMs, timeLabel });
    }
  };
  for (const p of pulses) {
    const ms = pulseTimestampMs(p);
    const tl = String(p.time_label || "");
    for (const ev of pulseMedEventsList(p)) {
      if (ev.event !== "took_med" && ev.event !== "no_med") continue;
      if (ev.med_id) record(`id:${ev.med_id}`, ev.event, ms, tl);
      if (ev.med_name) record(`name:${ev.med_name.toLowerCase()}`, ev.event, ms, tl);
    }
  }
  return statusByKey;
}

function lookupLoggedMedStatus(statusMap, med) {
  if (!statusMap || !med) return null;
  return (
    statusMap.get(`id:${med.id}`) ||
    statusMap.get(`name:${medDisplayName(med).toLowerCase()}`) ||
    null
  );
}

function buildMedLoggedBadge(loggedInfo, med, { isToday = true, isSingle = false } = {}) {
  if (!loggedInfo || !loggedInfo.event) return null;
  const badge = document.createElement("span");

  if (loggedInfo.event === "took_med") {
    const clockText =
      formatClock(loggedInfo.timeLabel) ||
      (loggedInfo.occurredAtMs != null ? formatClock(localTimeHHMM(new Date(loggedInfo.occurredAtMs))) : "");
    if (isToday && loggedInfo.occurredAtMs != null) {
      const elapsedMs = Date.now() - loggedInfo.occurredAtMs;
      if (elapsedMs >= 0 && elapsedMs <= 24 * 3600_000) {
        const elapsedText = formatElapsedDuration(elapsedMs);
        const elapsedHrs = elapsedMs / 3600_000;
        const avgDrop = avgHoursToDropForMed(med, isSingle);
        const nearDrop =
          avgDrop != null &&
          avgDrop >= 1 &&
          (isStimulantMed(med) || isSingle) &&
          elapsedHrs >= Math.max(0.5, avgDrop - 1.0) &&
          elapsedHrs <= avgDrop + 3.0;
        badge.className = nearDrop
          ? "badge badge-warn med-logged-pill num"
          : "badge badge-ok med-logged-pill num";
        badge.textContent = clockText ? `Took ${clockText} · ${elapsedText}` : `Took · ${elapsedText}`;
        badge.title = nearDrop
          ? `Approaching your typical ~${avgDrop}h wear-off window`
          : "Marked Took earlier today";
        return badge;
      }
    }
    badge.className = "badge badge-ok med-logged-pill num";
    badge.textContent = clockText ? `Took ${clockText} ✓` : isToday ? "Logged Today ✓" : "Logged ✓";
    badge.title = "Marked Took earlier";
    return badge;
  }

  badge.className = "badge badge-med-skip med-logged-pill";
  badge.textContent = isToday ? "Skipped Today" : "Skipped";
  badge.title = "Marked Skipped earlier";
  return badge;
}

function renderMedControls({
  fallbackEl,
  rowsEl,
  legendLabelEl,
  hintEl,
  medsList,
  draft,
  onChange,
  loggedStatusMap = null,
  isToday = true,
  idPrefix = "pulse",
}) {
  if (!fallbackEl || !rowsEl) return;

  if (!medsList.length) {
    if (legendLabelEl) legendLabelEl.textContent = "Medication";
    if (hintEl) hintEl.textContent = "";
    fallbackEl.hidden = false;
    rowsEl.hidden = true;
    if (rowsEl.dataset.renderSig) {
      rowsEl.replaceChildren();
      rowsEl.dataset.renderSig = "";
    }
    for (const btn of fallbackEl.querySelectorAll("button")) {
      btn.setAttribute("aria-pressed", String(btn.dataset.value === (draft.med_event || "")));
    }
    return;
  }

  fallbackEl.hidden = true;
  rowsEl.hidden = false;

  if (medsList.length === 1) {
    const med = medsList[0];
    const loggedInfo = lookupLoggedMedStatus(loggedStatusMap, med);
    if (legendLabelEl) legendLabelEl.textContent = "Medication";
    if (hintEl) {
      hintEl.replaceChildren(document.createTextNode(`· ${medDisplayName(med)}`));
      const badge = buildMedLoggedBadge(loggedInfo, med, { isToday, isSingle: true });
      if (badge) {
        hintEl.append(document.createTextNode(" "), badge);
      }
    }

    const sig = `single:${med.id}:${medDisplayName(med)}:${med.med_type}`;
    if (rowsEl.dataset.renderSig !== sig) {
      rowsEl.replaceChildren();
      const buttons = medButtonsFor(med);
      const seg = document.createElement("div");
      seg.className = `seg-row ${buttons.length === 4 ? "seg-row-4" : "seg-row-2"}`;
      seg.dataset.medId = med.id;
      seg.setAttribute("role", "group");
      seg.setAttribute("aria-label", `${medDisplayName(med)} status`);

      for (const [evVal, label] of buttons) {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "seg-btn";
        b.dataset.medId = med.id;
        b.dataset.value = evVal;
        b.setAttribute("aria-label", `${label} ${medDisplayName(med)}`);
        b.textContent = label;
        b.addEventListener("click", () => {
          if (draft.med_events[med.id] === evVal) delete draft.med_events[med.id];
          else draft.med_events[med.id] = evVal;
          onChange();
        });
        seg.append(b);
      }
      rowsEl.append(seg);
      rowsEl.dataset.renderSig = sig;
    }

    for (const btn of rowsEl.querySelectorAll("button[data-med-id]")) {
      const pressed = draft.med_events[btn.dataset.medId] === btn.dataset.value;
      btn.setAttribute("aria-pressed", String(pressed));
    }
    return;
  }

  // 2+ medications: one compact row per medication
  if (legendLabelEl) legendLabelEl.textContent = "Medications";
  if (hintEl) {
    const allActive = medsList.every((m) => !m._paused && !m._historical);
    hintEl.textContent = allActive ? `· ${medsList.length} active` : `· ${medsList.length} meds`;
  }

  const sig =
    "multi:" +
    medsList
      .map((m) => `${m.id}:${medDisplayName(m)}:${m.med_type}:${m._paused ? 1 : 0}:${m._historical ? 1 : 0}`)
      .join("|");

  if (rowsEl.dataset.renderSig !== sig) {
    rowsEl.replaceChildren();
    medsList.forEach((med, idx) => {
      const row = document.createElement("div");
      row.className = "med-log-row";
      row.dataset.medId = med.id;

      const head = document.createElement("div");
      head.className = "med-log-row-head";

      const titleWrap = document.createElement("div");
      titleWrap.className = "med-log-title-wrap";
      const nameId = `${idPrefix}-med-name-${idx}`;
      const nameEl = document.createElement("span");
      nameEl.id = nameId;
      nameEl.className = "med-log-name";
      nameEl.textContent = medDisplayName(med);
      titleWrap.append(nameEl);

      if (med.med_type) {
        const typePill = document.createElement("span");
        typePill.className = "badge med-type-pill";
        typePill.textContent = MED_TYPE_TEXT[med.med_type] || titleCaseLabel(med.med_type);
        titleWrap.append(typePill);
      }
      if (med._paused) {
        const pPill = document.createElement("span");
        pPill.className = "badge";
        pPill.textContent = "Paused";
        titleWrap.append(pPill);
      } else if (med._historical) {
        const hPill = document.createElement("span");
        hPill.className = "badge";
        hPill.textContent = "Past";
        titleWrap.append(hPill);
      }
      head.append(titleWrap);

      const loggedSlot = document.createElement("span");
      loggedSlot.className = "med-logged-slot";
      loggedSlot.dataset.medSlot = med.id;
      head.append(loggedSlot);

      const buttons = medButtonsFor(med);
      const seg = document.createElement("div");
      seg.className = `seg-row ${buttons.length === 4 ? "seg-row-4" : "seg-row-2"} med-seg-row`;
      seg.setAttribute("role", "group");
      seg.setAttribute("aria-labelledby", nameId);

      for (const [evVal, label] of buttons) {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "seg-btn med-seg-btn";
        b.dataset.medId = med.id;
        b.dataset.value = evVal;
        b.setAttribute("aria-label", `${label} ${medDisplayName(med)}`);
        b.textContent = label;
        b.addEventListener("click", () => {
          if (draft.med_events[med.id] === evVal) delete draft.med_events[med.id];
          else draft.med_events[med.id] = evVal;
          onChange();
        });
        seg.append(b);
      }

      row.append(head, seg);
      rowsEl.append(row);
    });
    rowsEl.dataset.renderSig = sig;
  }

  // Update live dose timer badges in-place (preserves focus during 60s refresh)
  const medsById = new Map(medsList.map((m) => [m.id, m]));
  for (const slot of rowsEl.querySelectorAll("[data-med-slot]")) {
    const med = medsById.get(slot.dataset.medSlot);
    const loggedInfo = lookupLoggedMedStatus(loggedStatusMap, med);
    const badge = buildMedLoggedBadge(loggedInfo, med, { isToday, isSingle: false });
    slot.replaceChildren();
    if (badge) slot.append(badge);
  }

  for (const btn of rowsEl.querySelectorAll("button[data-med-id]")) {
    const pressed = draft.med_events[btn.dataset.medId] === btn.dataset.value;
    btn.setAttribute("aria-pressed", String(pressed));
  }
}

function pulseSubmitTargetDate() {
  return state.pulseDraft.customTimeOpen && $("pulse-custom-date")?.value
    ? $("pulse-custom-date").value
    : localDateIso();
}

function renderPulseMedControls() {
  const targetDate =
    state.pulseDraft.customTimeOpen && $("pulse-custom-date")?.value
      ? $("pulse-custom-date").value
      : state.selectedDate || localDateIso();
  const loggedMap = loggedMedStatusForDate(targetDate);
  const actives = activeMedications();
  renderMedControls({
    fallbackEl: $("pulse-med-fallback"),
    rowsEl: $("pulse-med-rows"),
    legendLabelEl: $("pulse-med-legend-label"),
    hintEl: $("active-med-hint"),
    medsList: actives,
    draft: state.pulseDraft,
    onChange: syncPulseFormUi,
    loggedStatusMap: loggedMap,
    isToday: targetDate === localDateIso(),
    idPrefix: "pulse",
  });

  // F4: 1-tap "Took all" chip when 2+ active meds are unlogged on the submit target date
  const tookAllBtn = $("took-all-meds-btn");
  if (tookAllBtn) {
    const submitDate = pulseSubmitTargetDate();
    const sameLoadedDay = submitDate === state.selectedDate;
    const submitLoggedMap = sameLoadedDay ? loggedMedStatusForDate(submitDate) : null;
    const unlogged = submitLoggedMap
      ? actives.filter((m) => lookupLoggedMedStatus(submitLoggedMap, m)?.event !== "took_med")
      : [];
    const showTookAll = sameLoadedDay && actives.length >= 2 && unlogged.length >= 2;
    tookAllBtn.hidden = !showTookAll;
    if (showTookAll) {
      tookAllBtn.textContent =
        unlogged.length === actives.length ? "Took All" : `Took All (${unlogged.length})`;
    }
  }
}

function renderLogTab() {
  const today = localDateIso();
  const isToday = state.selectedDate === today;
  $("timeline-heading").textContent = humanDateLabel(state.selectedDate);
  $("next-day-btn").disabled = state.selectedDate >= today;
  $("today-jump-btn").hidden = isToday;
  const dateJump = $("timeline-date-jump");
  if (dateJump) {
    dateJump.max = today;
    if (document.activeElement !== dateJump) {
      dateJump.value = state.selectedDate;
    }
  }
  const cov = state.dashboard?.analytics?.coverage;
  if (cov) {
    $("coverage-sub").textContent = `${cov.logged_7} of last 7 days · ${cov.pulses_7} ${cov.pulses_7 === 1 ? "entry" : "entries"}`;
  } else {
    $("coverage-sub").textContent = "";
  }
  renderActiveExperiments();
  renderTodayMoments();
  renderPulseMedControls();
}

function nextDotCheckinStatus(curStatus) {
  if (!curStatus) return "done";
  if (curStatus === "done") return "partial";
  if (curStatus === "partial") return "skipped";
  return "clear";
}

function renderActiveExperiments() {
  const box = $("active-exp-container");
  box.replaceChildren();
  const exps = (state.dashboard?.analytics?.experiments || []).filter((e) => e.status === "active");
  const isToday = state.selectedDate === localDateIso();

  // Merge pending offline check-ins optimistically across all dates
  const pendingCheckinByKey = new Map();
  for (const act of state.pendingOfflineActions || []) {
    if (act.kind === "experiment_checkin" && act.payload?.experiment_id && act.payload?.local_date) {
      pendingCheckinByKey.set(
        `${act.payload.experiment_id}:${act.payload.local_date}`,
        act.payload.status,
      );
    }
  }

  if (!exps.length) {
    const banner = document.createElement("div");
    banner.className = "exp-empty-banner";
    const text = document.createElement("span");
    text.className = "muted";
    text.textContent = "No active experiment.";
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn btn-secondary btn-compact";
    btn.textContent = "Pick one in Experiments →";
    btn.addEventListener("click", () => switchTab("lab"));
    banner.append(text, btn);
    box.append(banner);
    return;
  }

  for (const exp of exps) {
    const queuedToday = pendingCheckinByKey.get(`${exp.id}:${state.selectedDate}`);
    const effectiveStatus =
      queuedToday !== undefined
        ? queuedToday === "clear"
          ? ""
          : queuedToday
        : exp.today_status;

    const hasAnyQueued = (exp.recent_dates || []).some((d) =>
      pendingCheckinByKey.has(`${exp.id}:${d.date}`),
    );

    const card = document.createElement("article");
    card.className = "exp-active-card";

    const cardHead = document.createElement("div");
    cardHead.className = "exp-card-head";

    const title = document.createElement("h2");
    title.className = "exp-title";
    title.textContent = exp.title;

    const meta = document.createElement("div");
    meta.className = "exp-meta-row";
    const b1 = document.createElement("span");
    b1.className = "badge badge-accent num";
    b1.textContent = `Day ${exp.elapsed_days} of ${exp.target_days}`;
    const b2 = document.createElement("span");
    b2.className = "badge";
    b2.textContent = effortDisplay(exp.effort || exp.lift);
    meta.append(b1, b2);
    if (exp.ready_for_verdict) {
      const b4 = document.createElement("span");
      b4.className = "badge badge-warn";
      b4.textContent = "Ready to Review";
      meta.append(b4);
    }
    if (hasAnyQueued) {
      const bq = document.createElement("span");
      bq.className = "badge badge-warn";
      bq.textContent = "Queued Offline";
      meta.append(bq);
    }

    cardHead.append(title, meta);

    const rule = document.createElement("p");
    rule.className = "exp-rule";
    rule.textContent = exp.rule_text;

    // F5: Progress bar + streak & days remaining
    const progWrap = document.createElement("div");
    progWrap.className = "exp-progress-wrap";
    const progHead = document.createElement("div");
    progHead.className = "exp-progress-head num";
    const progLeft = document.createElement("span");
    const targetDays = Math.max(1, Number(exp.target_days) || 7);
    const cycleDone = Number(exp.cycle_done) || 0;
    const cyclePartial = Number(exp.cycle_partial) || 0;
    progLeft.textContent =
      cyclePartial > 0
        ? `${cycleDone}/${targetDays} done (${cyclePartial} partial)`
        : `${cycleDone}/${targetDays} done`;

    const progRight = document.createElement("span");
    const rightBits = [];
    if ((exp.current_streak || 0) > 0) rightBits.push(`${exp.current_streak}d streak`);
    if ((exp.days_remaining ?? 0) > 0) rightBits.push(`${exp.days_remaining}d left`);
    else rightBits.push("Trial window complete");
    progRight.textContent = rightBits.join(" · ");
    progHead.append(progLeft, progRight);

    const progBar = document.createElement("progress");
    progBar.className = "exp-progress";
    progBar.value = Math.min(cycleDone, targetDays);
    progBar.max = targetDays;
    progBar.setAttribute("aria-label", `${exp.title}: ${cycleDone} of ${targetDays} days done`);
    progWrap.append(progHead, progBar);

    const checkRow = document.createElement("div");
    checkRow.className = "exp-check-row";

    const pair = document.createElement("div");
    pair.className = "exp-btn-pair";

    const daySuffix = isToday ? "today" : state.selectedDate.slice(5);
    const doneBtn = document.createElement("button");
    doneBtn.type = "button";
    doneBtn.className =
      effectiveStatus === "done" ? "btn btn-primary btn-compact" : "btn btn-secondary btn-compact";
    doneBtn.setAttribute("aria-pressed", String(effectiveStatus === "done"));
    doneBtn.textContent = effectiveStatus === "done" ? `✓ Done ${daySuffix}` : `Done ${daySuffix}`;
    doneBtn.addEventListener("click", () =>
      toggleExperimentCheckin(exp.id, effectiveStatus === "done" ? "clear" : "done", state.selectedDate),
    );

    const partialBtn = document.createElement("button");
    partialBtn.type = "button";
    partialBtn.className =
      effectiveStatus === "partial" ? "btn btn-warn-active btn-compact" : "btn btn-secondary btn-compact";
    partialBtn.setAttribute("aria-pressed", String(effectiveStatus === "partial"));
    partialBtn.textContent = effectiveStatus === "partial" ? "◐ Partial" : "Partial";
    partialBtn.addEventListener("click", () =>
      toggleExperimentCheckin(
        exp.id,
        effectiveStatus === "partial" ? "clear" : "partial",
        state.selectedDate,
      ),
    );

    const skipBtn = document.createElement("button");
    skipBtn.type = "button";
    skipBtn.className =
      effectiveStatus === "skipped" ? "btn btn-secondary btn-compact" : "btn btn-ghost btn-compact";
    skipBtn.setAttribute("aria-pressed", String(effectiveStatus === "skipped"));
    skipBtn.textContent = effectiveStatus === "skipped" ? "Skipped" : "Skip";
    skipBtn.addEventListener("click", () =>
      toggleExperimentCheckin(
        exp.id,
        effectiveStatus === "skipped" ? "clear" : "skipped",
        state.selectedDate,
      ),
    );

    pair.append(doneBtn, partialBtn, skipBtn);

    if (exp.ready_for_verdict) {
      const verdictBtn = document.createElement("button");
      verdictBtn.type = "button";
      verdictBtn.className = "btn btn-primary btn-compact";
      verdictBtn.textContent = "Review";
      verdictBtn.addEventListener("click", () => openVerdictDialog(exp));
      pair.append(verdictBtn);
    }

    // F5: Interactive 7-day backfill dots
    const dots = document.createElement("div");
    dots.className = "dot-strip";
    dots.setAttribute("role", "group");
    dots.setAttribute("aria-label", `${exp.title} last 7 days check-ins`);
    for (const d of exp.recent_dates || []) {
      const qDot = pendingCheckinByKey.get(`${exp.id}:${d.date}`);
      const st = qDot !== undefined ? (qDot === "clear" ? "" : qDot) : d.status || "";
      const nextSt = nextDotCheckinStatus(st);

      const dotBtn = document.createElement("button");
      dotBtn.type = "button";
      dotBtn.className = `day-dot-btn${d.date === state.selectedDate ? " is-selected" : ""}`;
      const statusText = st || "unlogged";
      const nextText = nextSt === "clear" ? "clear" : nextSt;
      dotBtn.title = `${prettyShortDate(d.date)}: ${statusText} (click to set ${nextText})`;
      dotBtn.setAttribute(
        "aria-label",
        `${prettyShortDate(d.date)}: ${statusText}. Activate to mark ${nextText}.`,
      );
      dotBtn.addEventListener("click", () => toggleExperimentCheckin(exp.id, nextSt, d.date));

      const dot = document.createElement("span");
      dot.className = `day-dot ${st}`.trim();
      dot.setAttribute("aria-hidden", "true");
      const dayLbl = document.createElement("span");
      dayLbl.className = "day-dot-label";
      dayLbl.setAttribute("aria-hidden", "true");
      dayLbl.textContent = weekdayLetter(d.date);
      dotBtn.append(dot, dayLbl);
      dots.append(dotBtn);
    }

    checkRow.append(pair, dots);
    card.append(cardHead, rule, progWrap, checkRow);

    // F5: Live Focus on vs off impact preview right on the active card
    if (exp.impact?.sufficient) {
      const impRow = document.createElement("div");
      impRow.className = "exp-impact-preview num";
      const fOn = exp.impact.focus_on;
      const fOff = exp.impact.focus_off;
      const mOn = exp.impact.mood_on;
      const mOff = exp.impact.mood_off;

      const fGroup = document.createElement("span");
      fGroup.className = "exp-impact-item";
      const fSpan = document.createElement("span");
      fSpan.textContent = `Focus ${fmtScore(fOn)} on vs ${fmtScore(fOff)} off`;
      fGroup.append(fSpan);

      if (fOn != null && fOff != null) {
        const fDelta = Math.round((fOn - fOff) * 100) / 100;
        if (Math.abs(fDelta) >= 0.1) {
          const dBadge = document.createElement("span");
          dBadge.className = fDelta > 0 ? "delta-pos" : "delta-neg";
          dBadge.textContent = `(${fmtDelta(fDelta)})`;
          fGroup.append(dBadge);
        }
      }
      impRow.append(fGroup);

      if (mOn != null || mOff != null) {
        const mGroup = document.createElement("span");
        mGroup.className = "exp-impact-item muted";
        mGroup.textContent = `Mood ${fmtScore(mOn)} vs ${fmtScore(mOff)}`;
        if (mOn != null && mOff != null) {
          const mDelta = Math.round((mOn - mOff) * 100) / 100;
          if (Math.abs(mDelta) >= 0.1) {
            const mdBadge = document.createElement("span");
            mdBadge.className = mDelta > 0 ? "delta-pos" : "delta-neg";
            mdBadge.textContent = `(${fmtDelta(mDelta)})`;
            mGroup.append(mdBadge);
          }
        }
        impRow.append(mGroup);
      }
      card.append(impRow);
    } else if ((exp.impact?.on_days || 0) > 0) {
      const hint = document.createElement("div");
      hint.className = "tiny muted num";
      hint.textContent = `Live impact preview unlocks after 2 on & 2 off logged days (${exp.impact.on_days} on / ${exp.impact.off_days} off so far).`;
      card.append(hint);
    }

    box.append(card);
  }
}

async function toggleExperimentCheckin(expId, nextStatus, targetDate = state.selectedDate) {
  const day = targetDate || state.selectedDate || localDateIso();
  const payload = {
    experiment_id: expId,
    local_date: day,
    status: nextStatus,
  };
  try {
    if (nextStatus === "clear") {
      await apiJson(`/api/experiments/${expId}/checkin/${encodeURIComponent(day)}`, {
        method: "DELETE",
      });
    } else {
      await apiJson(`/api/experiments/${expId}/checkin`, {
        method: "PUT",
        body: JSON.stringify({ local_date: day, status: nextStatus }),
      });
    }
    await loadDashboard();
  } catch {
    await enqueueOfflineAction("experiment_checkin", payload, `chk_${expId}_${day}`);
    state.offlineMode = true;
    await updateOfflineBadge();
    renderActiveExperiments();
    showToast("Saved offline — will sync when online.", { tone: "warm" });
  }
}

// ── Natural-Language Quick-Log Parser (Offline-Capable) ──────────────────────
function escapeRegExp(str) {
  return String(str || "").replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function flashAutofilled(elements) {
  for (const el of elements) {
    if (!el) continue;
    el.classList.remove("autofilled-flash");
    void el.offsetWidth;
    el.classList.add("autofilled-flash");
    window.setTimeout(() => el.classList.remove("autofilled-flash"), 900);
  }
}

const NL_TAG_SYNONYMS = [
  ["caffeine", /\b(?:coffee|espresso|latte|matcha|cold\s+brew|energy\s+drink|caffeine|caffeinated|tea)\b/i],
  ["ate_protein", /\b(?:ate\s+protein|had\s+protein|protein\s+shake|protein|eggs)\b/i],
  ["skipped_meal", /\b(?:skipped\s+(?:a\s+)?(?:meal|lunch|breakfast|dinner)|no\s+lunch|no\s+breakfast|didn'?t\s+eat)\b/i],
  ["bad_sleep", /\b(?:bad\s+sleep|rough\s+sleep|poor\s+sleep|no\s+sleep|slept\s+badly|insomnia)\b/i],
  ["good_sleep", /\b(?:good\s+sleep|great\s+sleep|slept\s+well|well\s+rested)\b/i],
  ["got_outside", /\b(?:got\s+outside|went\s+outside|outside|outdoors|sunlight)\b/i],
  ["moved", /\b(?:worked\s+out|workout|exercised?|gym|running|ran|walked|walk|moved)\b/i],
  ["phone_spiral", /\b(?:phone\s+spiral|screen\s+spiral|doomscroll(?:ed|ing)?|scrolling|stuck\s+on\s+phone)\b/i],
  ["in_flow", /\b(?:in\s+flow|deep\s+flow|hyperfocus(?:ed)?)\b/i],
  ["stuck", /\b(?:stuck|procrastinating|paralyzed)\b/i],
  ["smooth", /\b(?:smooth|calm|zen)\b/i],
  ["flat", /\b(?:flat|blunted|numb|robotic)\b/i],
  ["wired", /\b(?:wired|jittery|overstimulated)\b/i],
  ["anxious", /\b(?:anxious|anxiety|on\s+edge|stressed)\b/i],
  ["no_appetite", /\b(?:no\s+appetite|zero\s+appetite|not\s+hungry)\b/i],
  ["headache", /\b(?:headache|migraine)\b/i],
];

const NL_FILLER_RE = /^(?:and|or|at|in|on|with|then|felt|feeling|feel|was|had|took|very|really|a|the|my|just|some)$/i;

function parseNaturalLanguagePulse(
  raw,
  { medications = [], userTags = [], recentActivities = [], now = new Date() } = {},
) {
  const input = String(raw || "").trim();
  if (!input) return null;

  const out = {
    focus: null,
    mood: null,
    energy: null,
    med_event: "",
    med_id: "",
    med_events: [],
    tags: [],
    local_date: "",
    time_label: "",
    activity: "",
    note: "",
    matchedCount: 0,
  };

  const todayIso = localDateIso(now);
  const tagSlugs = new Set((userTags || []).map((t) => t.slug));
  const addTag = (slug) => {
    if (slug && tagSlugs.has(slug) && !out.tags.includes(slug)) {
      out.tags.push(slug);
    }
  };

  // Sort medications active-first, longest display name first
  const sortedMeds = [...(medications || [])].sort((a, b) => {
    const aAct = Number(a.active ?? 1) === 1 ? 1 : 0;
    const bAct = Number(b.active ?? 1) === 1 ? 1 : 0;
    if (bAct !== aAct) return bAct - aAct;
    return medDisplayName(b).length - medDisplayName(a).length;
  });
  const activeMeds = sortedMeds.filter((m) => Number(m.active ?? 1) === 1);
  const activeStimulants = activeMeds.filter((m) => isStimulantMed(m));

  const addMedEvent = (med, event) => {
    if (!med || !event) return;
    let cleanEv = event;
    if (!isStimulantMed(med) && (cleanEv === "wearing_off" || cleanEv === "crash")) {
      cleanEv = "took_med";
    }
    const existing = out.med_events.find((e) => e.med_id === med.id);
    if (existing) {
      existing.event = cleanEv;
      return;
    }
    out.med_events.push({
      med_id: med.id,
      med_name: medDisplayName(med),
      med_type: String(med.med_type || "").trim().toLowerCase(),
      event: cleanEv,
    });
  };

  // Sort user tags longest label first
  const sortedTags = [...(userTags || [])].sort((a, b) => String(b.label || "").length - String(a.label || "").length);

  const clauses = input
    .split(/[;,]+/)
    .map((s) => s.trim())
    .filter(Boolean);
  const leftovers = [];

  const medPrefixRules = [
    ["no_med", /\b(?:skipped|skip|missed|miss|forgot|no|off|without|didn'?t\s+take|did\s+not\s+take)\s+(?:my\s+)?$/i],
    ["crash", /\b(?:crashed|crash)\s+(?:from|off|on)\s+(?:my\s+)?$/i],
    ["wearing_off", /\b(?:wearing\s+off|wore\s+off)\s+(?:my\s+)?$/i],
    ["took_med", /\b(?:took|taken|take|had)\s+(?:my\s+)?$/i],
  ];
  const medSuffixRules = [
    ["no_med", /^\s*(?:is\s+|was\s+)?(?:skipped|missed|off|none|not\s+taken)\b/i],
    ["crash", /^\s*(?:is\s+|was\s+)?(?:crashed|crash|rebound)\b/i],
    ["wearing_off", /^\s*(?:is\s+|was\s+)?(?:wearing\s+off|wore\s+off|fading|tapering)\b/i],
    ["took_med", /^\s*(?:is\s+|was\s+)?(?:taken|took)\b/i],
  ];

  for (const clause of clauses) {
    let rem = clause;

    // 1. Relative times ("2 hours ago", "30 mins ago")
    rem = rem.replace(/\b(\d+)\s*(?:hrs?|hours?|h)\s+ago\b/gi, (_, n) => {
      const dt = new Date(now.getTime() - Number(n) * 3600_000);
      out.local_date = localDateIso(dt);
      out.time_label = localTimeHHMM(dt);
      return " ";
    });
    rem = rem.replace(/\b(\d+)\s*(?:mins?|minutes?|m)\s+ago\b/gi, (_, n) => {
      const dt = new Date(now.getTime() - Number(n) * 60_000);
      out.local_date = localDateIso(dt);
      out.time_label = localTimeHHMM(dt);
      return " ";
    });

    // 2. Date words
    if (/\byesterday\b/i.test(rem)) {
      out.local_date = shiftDate(todayIso, -1);
      rem = rem.replace(/\byesterday\b/gi, " ");
    } else if (/\btoday\b/i.test(rem)) {
      out.local_date = todayIso;
      rem = rem.replace(/\btoday\b/gi, " ");
    }

    // 3. Explicit clock times ("at 9am", "2:30 pm", "14:15", "noon", "midnight")
    rem = rem.replace(/(?:\bat\s+)?\b(1[0-2]|0?[1-9])(?::([0-5]\d))?\s*(am|pm)\b/gi, (_, hStr, mStr, ap) => {
      let h = Number(hStr);
      const m = Number(mStr || "0");
      const isPm = ap.toLowerCase() === "pm";
      if (isPm && h < 12) h += 12;
      if (!isPm && h === 12) h = 0;
      out.time_label = `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}`;
      return " ";
    });
    if (!out.time_label) {
      rem = rem.replace(/(?:\bat\s+)?\b([01]?\d|2[0-3]):([0-5]\d)\b/g, (_, hStr, mStr) => {
        out.time_label = `${String(Number(hStr)).padStart(2, "0")}:${mStr}`;
        return " ";
      });
    }
    if (!out.time_label && /\bnoon\b/i.test(rem)) {
      out.time_label = "12:00";
      rem = rem.replace(/(?:\bat\s+)?\bnoon\b/gi, " ");
    }
    if (!out.time_label && /\bmidnight\b/i.test(rem)) {
      out.time_label = "00:00";
      rem = rem.replace(/(?:\bat\s+)?\bmidnight\b/gi, " ");
    }
    if (!out.time_label) {
      if (/\b(?:this\s+)?morning\b/i.test(rem)) {
        out.time_label = "09:00";
        rem = rem.replace(/\b(?:this\s+)?morning\b/gi, " ");
      } else if (/\b(?:this\s+)?afternoon\b/i.test(rem)) {
        out.time_label = "14:00";
        rem = rem.replace(/\b(?:this\s+)?afternoon\b/gi, " ");
      } else if (/\b(?:this\s+)?evening\b/i.test(rem)) {
        out.time_label = "19:00";
        rem = rem.replace(/\b(?:this\s+)?evening\b/gi, " ");
      }
    }

    // 4. Explicit Facets (Focus / Mood / Energy)
    const applyFacetPatterns = (field, patterns) => {
      for (const [val, re] of patterns) {
        if (re.test(rem)) {
          out[field] = val;
          rem = rem.replace(re, " ");
          return;
        }
      }
    };

    applyFacetPatterns("focus", [
      [3, /\b(?:focus|focused)\s*(?:is|:|=)?\s*(?:high|great|sharp|good|locked\s*in|strong|3)\b/i],
      [2, /\b(?:focus|focused)\s*(?:is|:|=)?\s*(?:okay|ok|mid|medium|meh|decent|average|2)\b/i],
      [1, /\b(?:focus|focused)\s*(?:is|:|=)?\s*(?:low|poor|bad|scattered|distracted|foggy|rough|1)\b/i],
      [3, /\b(?:high|great|sharp|good|strong)\s+focus\b/i],
      [2, /\b(?:okay|ok|mid|medium|decent)\s+focus\b/i],
      [1, /\b(?:low|poor|bad|scattered|distracted|foggy)\s+focus\b/i],
    ]);

    applyFacetPatterns("mood", [
      [3, /\bmood\s*(?:is|:|=)?\s*(?:good|great|high|happy|up|positive|bright|3)\b/i],
      [2, /\bmood\s*(?:is|:|=)?\s*(?:flat|neutral|okay|ok|mid|medium|meh|calm|2)\b/i],
      [1, /\bmood\s*(?:is|:|=)?\s*(?:low|down|bad|heavy|sad|rough|irritable|1)\b/i],
      [3, /\b(?:good|great|high|happy)\s+mood\b/i],
      [2, /\b(?:flat|neutral|okay|ok|mid)\s+mood\b/i],
      [1, /\b(?:low|down|bad|heavy|sad)\s+mood\b/i],
    ]);

    applyFacetPatterns("energy", [
      [3, /\benergy\s*(?:is|:|=)?\s*(?:wired|high|jittery|buzzing|restless|3)\b/i],
      [2, /\benergy\s*(?:is|:|=)?\s*(?:steady|mid|medium|okay|ok|normal|calm|balanced|2)\b/i],
      [1, /\benergy\s*(?:is|:|=)?\s*(?:low|tired|drained|sleepy|exhausted|sluggish|1)\b/i],
      [3, /\b(?:wired|high|jittery)\s+energy\b/i],
      [2, /\b(?:steady|mid|medium|okay|ok|calm)\s+energy\b/i],
      [1, /\b(?:low|tired|drained|sleepy)\s+energy\b/i],
    ]);

    // 5. Multi-medication events & saved medications
    rem = rem.replace(/\s+/g, " ").trim();
    const medHits = [];
    const overlapsExisting = (s, e) => medHits.some((h) => s < h.end && e > h.start);
    for (const med of sortedMeds) {
      const candidates = [...new Set([medDisplayName(med), med.name].filter(Boolean))].sort(
        (a, b) => b.length - a.length,
      );
      for (const cand of candidates) {
        const re = new RegExp(`\\b${escapeRegExp(cand)}\\b(?:\\s+\\d+(?:\\.\\d+)?\\s*(?:mg|mcg|g))?`, "gi");
        let m;
        while ((m = re.exec(rem)) !== null) {
          const s = m.index;
          const e = m.index + m[0].length;
          if (!overlapsExisting(s, e)) {
            medHits.push({ med, start: s, end: e });
            break;
          }
        }
        if (medHits.some((h) => h.med.id === med.id)) break;
      }
    }
    medHits.sort((a, b) => a.start - b.start);

    if (medHits.length) {
      const removeSpans = [];
      let prevEnd = 0;
      let prevEvent = "";
      medHits.forEach((hit, idx) => {
        const nextHit = medHits[idx + 1];
        const beforeText = rem.slice(prevEnd, hit.start);
        const afterLimit = nextHit ? nextHit.start : rem.length;
        const afterText = rem.slice(hit.end, afterLimit);

        let matchedEv = "";
        let spanStart = hit.start;
        let spanEnd = hit.end;

        for (const [evVal, re] of medPrefixRules) {
          const pm = beforeText.match(re);
          if (pm && pm.index != null) {
            matchedEv = evVal;
            spanStart = prevEnd + pm.index;
            break;
          }
        }
        if (!matchedEv) {
          for (const [evVal, re] of medSuffixRules) {
            const sm = afterText.match(re);
            if (sm) {
              matchedEv = evVal;
              spanEnd = hit.end + sm[0].length;
              break;
            }
          }
        }
        if (!matchedEv && prevEvent && /^(?:and|&|\+)$/i.test(beforeText.trim())) {
          matchedEv = prevEvent;
        }
        if (!matchedEv) {
          matchedEv = "took_med";
        }

        addMedEvent(hit.med, matchedEv);
        removeSpans.push([spanStart, spanEnd]);
        prevEnd = spanEnd;
        prevEvent = matchedEv;
      });

      // Blank out matched med spans from right to left so indices stay valid
      for (let i = removeSpans.length - 1; i >= 0; i -= 1) {
        const [s, e] = removeSpans[i];
        rem = `${rem.slice(0, s)} ${rem.slice(e)}`;
      }
    }

    // 5b. Generic / class-level med phrases not consumed by a named med
    if (activeStimulants.length) {
      if (/\b(?:no|skipped|skip|missed|off)\s+stimulants?\b/i.test(rem)) {
        for (const st of activeStimulants) {
          if (!out.med_events.some((e) => e.med_id === st.id)) addMedEvent(st, "no_med");
        }
        rem = rem.replace(/\b(?:no|skipped|skip|missed|off)\s+stimulants?\b/gi, " ");
      } else if (/\b(?:took|taken)\s+stimulants?\b/i.test(rem)) {
        for (const st of activeStimulants) {
          if (!out.med_events.some((e) => e.med_id === st.id)) addMedEvent(st, "took_med");
        }
        rem = rem.replace(/\b(?:took|taken)\s+stimulants?\b/gi, " ");
      }
    }

    const medEventRules = [
      ["no_med", /\b(?:no\s+meds?|no\s+medication|off\s+meds?|skipped\s+meds?|unmedicated)\b/i],
      ["crash", /\b(?:crashed|crash|rebound)\b/i],
      ["wearing_off", /\b(?:wearing\s+off|wore\s+off|fading|tapering)\b/i],
      ["took_med", /\b(?:took\s+meds?|took\s+medication|med\s+taken)\b/i],
    ];
    for (const [evVal, re] of medEventRules) {
      if (re.test(rem)) {
        rem = rem.replace(re, " ");
        if (!activeMeds.length) {
          out.med_event = evVal;
        } else if (evVal === "wearing_off" || evVal === "crash") {
          const targetStim =
            activeStimulants.find((m) => !out.med_events.some((e) => e.med_id === m.id)) ||
            activeStimulants[0];
          if (targetStim) {
            addMedEvent(targetStim, evVal);
          } else if (activeMeds.length === 1) {
            addMedEvent(activeMeds[0], evVal);
          }
        } else if (activeMeds.length === 1) {
          addMedEvent(activeMeds[0], evVal);
        } else {
          for (const m of activeMeds) {
            if (!out.med_events.some((e) => e.med_id === m.id)) addMedEvent(m, evVal);
          }
        }
        break;
      }
    }

    // 6. Context & feel tags (exact user tags first, then synonyms)
    for (const tag of sortedTags) {
      const variants = [tag.label, String(tag.slug || "").replace(/_/g, " ")].filter(Boolean);
      for (const v of variants) {
        const re = new RegExp(`\\b${escapeRegExp(v)}\\b`, "i");
        if (re.test(rem)) {
          addTag(tag.slug);
          rem = rem.replace(re, " ");
          break;
        }
      }
    }
    const hadCalmWord = /\bcalm\b/i.test(rem);
    for (const [slug, re] of NL_TAG_SYNONYMS) {
      if (re.test(rem)) {
        addTag(slug);
        rem = rem.replace(re, " ");
      }
    }
    if (hadCalmWord && out.energy == null) out.energy = 2;

    // 7. Standalone shorthand keywords for facets not yet populated
    if (out.focus == null) {
      if (/\b(?:locked\s+in|sharp|hyperfocused)\b/i.test(rem)) {
        out.focus = 3;
        rem = rem.replace(/\b(?:locked\s+in|sharp|hyperfocused)\b/gi, " ");
      } else if (/\b(?:distracted|foggy|scattered|unfocused)\b/i.test(rem)) {
        out.focus = 1;
        rem = rem.replace(/\b(?:distracted|foggy|scattered|unfocused)\b/gi, " ");
      }
    }
    if (out.energy == null) {
      if (/\b(?:tired|drained|sleepy|exhausted|fatigued|sluggish)\b/i.test(rem)) {
        out.energy = 1;
        rem = rem.replace(/\b(?:tired|drained|sleepy|exhausted|fatigued|sluggish)\b/gi, " ");
      } else if (/\bsteady\b/i.test(rem)) {
        out.energy = 2;
        rem = rem.replace(/\bsteady\b/gi, " ");
      } else if (out.tags.includes("wired")) {
        out.energy = 3;
      }
    }
    if (out.mood == null) {
      if (/\b(?:irritable|sad|overwhelmed|down)\b/i.test(rem)) {
        out.mood = 1;
        rem = rem.replace(/\b(?:irritable|sad|overwhelmed|down)\b/gi, " ");
      } else if (/\b(?:happy|upbeat|cheerful)\b/i.test(rem)) {
        out.mood = 3;
        rem = rem.replace(/\b(?:happy|upbeat|cheerful)\b/gi, " ");
      } else if (out.tags.includes("flat")) {
        out.mood = 2;
      }
    }

    // 8. Collect meaningful leftover text from this clause
    const cleaned = rem
      .replace(/\s+/g, " ")
      .replace(/^[\s,.;:-]+|[\s,.;:-]+$/g, "")
      .trim();
    if (cleaned) {
      const words = cleaned.split(/\s+/).filter((w) => !NL_FILLER_RE.test(w));
      if (words.length > 0) {
        leftovers.push(cleaned);
      }
    }
  }

  // Mirror primary med_event/med_id for backwards compatibility
  if (out.med_events.length) {
    const primary = out.med_events.find((e) => e.med_type === "stimulant") || out.med_events[0];
    out.med_event = primary.event;
    out.med_id = primary.med_id;
  }

  // Assign leftovers to activity (preferring recent activities or concise phrases) and note
  if (leftovers.length) {
    const recentMap = new Map(
      (recentActivities || [])
        .map((a) => String(a || "").trim())
        .filter(Boolean)
        .map((a) => [a.toLowerCase(), a]),
    );
    const remainingForNote = [];
    for (const seg of leftovers) {
      const exactRecent = recentMap.get(seg.toLowerCase());
      if (!out.activity && exactRecent) {
        out.activity = exactRecent;
      } else if (!out.activity && seg.length <= 28 && seg.split(/\s+/).length <= 4) {
        out.activity = seg;
      } else {
        remainingForNote.push(seg);
      }
    }
    if (remainingForNote.length) {
      out.note = remainingForNote.join("; ");
    }
  }

  out.matchedCount =
    (out.focus != null ? 1 : 0) +
    (out.mood != null ? 1 : 0) +
    (out.energy != null ? 1 : 0) +
    (out.med_events.length ? out.med_events.length : out.med_event ? 1 : 0) +
    (out.tags.length ? 1 : 0) +
    (out.local_date || out.time_label ? 1 : 0) +
    (out.activity ? 1 : 0) +
    (out.note ? 1 : 0);

  return out;
}

function applyNaturalLanguageQuickLog(raw) {
  const parsed = parseNaturalLanguagePulse(raw, {
    medications: activeMedications(),
    userTags: state.userTags,
    recentActivities: state.recentActivities,
  });
  if (!parsed || parsed.matchedCount === 0) {
    showToast("Try something like: 'took lexapro, skipped vyvanse, focus mid, library'", { tone: "warm" });
    return;
  }

  const flashed = [];
  const summaryParts = [];
  const actives = activeMedications();
  const matchedMedIds = [];

  if (parsed.focus != null) {
    state.pulseDraft.focus = parsed.focus;
    flashed.push(document.querySelector('#pulse-form [data-pfield="focus"]'));
    summaryParts.push(`Focus ${FOCUS_TEXT[parsed.focus]}`);
  }
  if (parsed.mood != null) {
    state.pulseDraft.mood = parsed.mood;
    flashed.push(document.querySelector('#pulse-form [data-pfield="mood"]'));
    summaryParts.push(`Mood ${MOOD_TEXT[parsed.mood]}`);
  }
  if (parsed.energy != null) {
    state.pulseDraft.energy = parsed.energy;
    flashed.push(document.querySelector('#pulse-form [data-pfield="energy"]'));
    summaryParts.push(`Energy ${ENERGY_TEXT[parsed.energy]}`);
  }
  if (actives.length && parsed.med_events.length) {
    const activeIds = new Set(actives.map((m) => m.id));
    for (const me of parsed.med_events) {
      if (!activeIds.has(me.med_id)) continue;
      state.pulseDraft.med_events[me.med_id] = me.event;
      matchedMedIds.push(me.med_id);
      summaryParts.push(formatMedEventPill(me));
    }
  } else if (!actives.length && parsed.med_event) {
    state.pulseDraft.med_event = parsed.med_event;
    flashed.push($("pulse-med-fallback"));
    summaryParts.push(MED_EVENT_TEXT[parsed.med_event] || "Med");
  }
  if (parsed.tags.length) {
    for (const slug of parsed.tags) {
      if (!state.pulseDraft.tags.includes(slug)) state.pulseDraft.tags.push(slug);
    }
    summaryParts.push(`${parsed.tags.length} ${parsed.tags.length === 1 ? "tag" : "tags"}`);
  }
  if (parsed.local_date || parsed.time_label) {
    setPulseCustomTimeOpen(true);
    $("pulse-custom-date").value = parsed.local_date || state.selectedDate || localDateIso();
    $("pulse-custom-time").value = parsed.time_label || localTimeHHMM();
    flashed.push($("pulse-time-fields"), $("pulse-time-toggle-btn"));
    summaryParts.push(parsed.time_label ? formatClock(parsed.time_label) : parsed.local_date);
  }
  if (parsed.activity) {
    $("pulse-activity").value = parsed.activity;
    flashed.push($("pulse-activity"));
    summaryParts.push(parsed.activity);
  }
  if (parsed.note) {
    const existingNote = $("pulse-note").value.trim();
    $("pulse-note").value = existingNote ? `${existingNote}; ${parsed.note}` : parsed.note;
    flashed.push($("pulse-note"));
    summaryParts.push("note");
  }

  syncPulseFormUi();
  for (const mid of matchedMedIds) {
    const medRow = document.querySelector(`#pulse-med-rows [data-med-id="${CSS.escape(mid)}"]`);
    if (medRow) flashed.push(medRow);
  }
  if (parsed.tags.length) {
    for (const slug of parsed.tags) {
      const chip = document.querySelector(`#pulse-tags-row .chip-btn[data-value="${CSS.escape(slug)}"]`);
      if (chip) flashed.push(chip);
    }
  }
  flashAutofilled(flashed);

  $("nl-quicklog-input").value = "";
  $("pulse-submit-btn")?.focus();
  showToast(`Filled ${summaryParts.join(" · ")} — tap Log entry to save`, { tone: "ok", durationMs: 3600 });
}

// ── First-Class Inline Quick Log ─────────────────────────────────────────────
function setPulseCustomTimeOpen(open) {
  state.pulseDraft.customTimeOpen = Boolean(open);
  const fields = $("pulse-time-fields");
  const btn = $("pulse-time-toggle-btn");
  fields.hidden = !state.pulseDraft.customTimeOpen;
  btn.setAttribute("aria-expanded", String(state.pulseDraft.customTimeOpen));
  if (state.pulseDraft.customTimeOpen) {
    if (!$("pulse-custom-date").value) $("pulse-custom-date").value = state.selectedDate || localDateIso();
    if (!$("pulse-custom-time").value) $("pulse-custom-time").value = localTimeHHMM();
    btn.textContent = `Time: ${$("pulse-custom-date").value} ${formatClock($("pulse-custom-time").value) || ""} ▴`.trim();
  } else {
    $("pulse-custom-date").value = "";
    $("pulse-custom-time").value = "";
    btn.textContent = "Time: Now ▾";
  }
}

function hasPulseContentInput() {
  const actives = activeMedications();
  const hasMedInput = actives.length
    ? Object.values(state.pulseDraft.med_events || {}).some(Boolean)
    : Boolean(state.pulseDraft.med_event);
  return (
    state.pulseDraft.focus != null ||
    state.pulseDraft.mood != null ||
    state.pulseDraft.energy != null ||
    hasMedInput ||
    state.pulseDraft.tags.length > 0 ||
    Boolean($("pulse-activity").value.trim()) ||
    Boolean($("pulse-note").value.trim())
  );
}

function hasPulseInput() {
  return hasPulseContentInput() || state.pulseDraft.customTimeOpen;
}

function syncPulseFormUi() {
  for (const row of document.querySelectorAll("#pulse-form [data-pfield]")) {
    const field = row.dataset.pfield;
    if (field === "med_event") continue;
    const cur = state.pulseDraft[field];
    for (const btn of row.querySelectorAll("button")) {
      btn.setAttribute("aria-pressed", String(Number(btn.dataset.value) === cur));
    }
  }
  for (const btn of document.querySelectorAll("#pulse-tags-row .chip-btn")) {
    btn.setAttribute("aria-pressed", String(state.pulseDraft.tags.includes(btn.dataset.value)));
  }
  renderPulseMedControls();
  if (state.pulseDraft.customTimeOpen) {
    const dVal = $("pulse-custom-date").value || localDateIso();
    const tVal = $("pulse-custom-time").value || localTimeHHMM();
    $("pulse-time-toggle-btn").textContent = `Time: ${dVal} ${formatClock(tVal)} ▴`;
  }
  $("pulse-clear-btn").hidden = !hasPulseInput();
  const savePresetBtn = $("pulse-save-preset-btn");
  if (savePresetBtn) savePresetBtn.hidden = !hasPulseContentInput();
}

// ── F4: 1-Tap "Took All" & Pinned Quick-Log Routine Presets ──────────────────
function summarizePulsePreset(p) {
  const parts = [];
  if (p.focus) parts.push(`Focus ${FOCUS_TEXT[p.focus] || p.focus}`);
  if (p.mood) parts.push(`Mood ${MOOD_TEXT[p.mood] || p.mood}`);
  if (p.energy) parts.push(`Energy ${ENERGY_TEXT[p.energy] || p.energy}`);
  for (const mev of pulseMedEventsList(p)) {
    parts.push(formatMedEventPill(mev));
  }
  if (p.activity) parts.push(p.activity);
  for (const slug of p.tags || []) {
    parts.push(tagLabelFor(slug));
  }
  if (p.note) parts.push(`"${p.note.slice(0, 28)}"`);
  return parts.join(" · ") || "Quick log preset";
}

function suggestPresetName(p) {
  const mevs = pulseMedEventsList(p);
  if (mevs.some((e) => e.event === "crash")) return "Afternoon crash";
  if (mevs.some((e) => e.event === "wearing_off")) return "Wearing off";
  if (mevs.length >= 2 && mevs.every((e) => e.event === "took_med")) {
    return (p.tags || []).includes("ate_protein") ? "Morning meds + protein" : "Morning meds";
  }
  if (mevs.length === 1 && mevs[0].event === "took_med") {
    return `Took ${mevs[0].med_name || "med"}`.slice(0, 36);
  }
  if (p.activity) return p.activity.slice(0, 32);
  if (p.focus === 3) return "High focus check-in";
  if (p.mood === 1) return "Low mood check-in";
  return "My routine";
}

async function quickSubmitPulseWithUndo(payload, toastLabel) {
  try {
    const res = await apiJson("/api/pulses", { method: "POST", body: JSON.stringify(payload) });
    const createdId = res.pulse?.id || "";
    state.selectedDate = payload.local_date;
    state.timelineRangePulses = null;
    state.labDealt = [];
    $("capture-status").textContent = `Logged at ${formatClock(payload.time_label)}`;
    setTimeout(() => {
      if ($("capture-status").textContent.startsWith("Logged")) $("capture-status").textContent = "";
    }, 2500);
    await loadDashboard();
    showToast(toastLabel, {
      tone: "ok",
      durationMs: 5000,
      onUndo: createdId
        ? async () => {
            try {
              await apiJson(`/api/pulses/${createdId}`, {
                method: "DELETE",
                keepalive: true,
              });
              state.timelineRangePulses = null;
              state.labDealt = [];
              await loadDashboard();
              showToast("Undid quick log");
            } catch (err) {
              showToast(err.message || "Failed to undo quick log", { tone: "danger" });
            }
          }
        : null,
    });
  } catch (err) {
    if (err.status === 400) {
      showToast(err.message, { tone: "danger" });
      return;
    }
    const offlinePayload = {
      ...payload,
      occurred_at: payload.occurred_at || new Date().toISOString(),
    };
    await enqueueOfflineAction("pulse", offlinePayload, payload.client_id);
    state.offlineMode = true;
    state.selectedDate = payload.local_date;
    $("capture-status").textContent = "Queued offline";
    await updateOfflineBadge();
    renderLogTab();
    showToast(`${toastLabel} (queued offline)`, {
      tone: "warm",
      durationMs: 5000,
      onUndo: async () => {
        await removeOfflineActions([payload.client_id]);
        await updateOfflineBadge();
        renderLogTab();
        showToast("Removed queued entry");
      },
    });
  }
}

async function handleTookAllMeds() {
  const useCustomTime = state.pulseDraft.customTimeOpen;
  const chosenDate = pulseSubmitTargetDate();
  if (chosenDate !== state.selectedDate) return;
  const loggedMap = loggedMedStatusForDate(chosenDate);
  const actives = activeMedications();
  const unlogged = actives.filter((m) => lookupLoggedMedStatus(loggedMap, m)?.event !== "took_med");
  if (unlogged.length < 2) return;

  if (hasPulseContentInput()) {
    const flashed = [];
    for (const m of unlogged) {
      state.pulseDraft.med_events[m.id] = "took_med";
    }
    syncPulseFormUi();
    for (const m of unlogged) {
      const row = document.querySelector(`#pulse-med-rows [data-med-id="${CSS.escape(m.id)}"]`);
      if (row) flashed.push(row);
    }
    flashAutofilled(flashed);
    showToast(`Marked ${unlogged.length} meds as Took — tap Log entry to save`, { tone: "ok", durationMs: 3200 });
    return;
  }

  const chosenTime = useCustomTime && $("pulse-custom-time").value ? $("pulse-custom-time").value : localTimeHHMM();
  const medEvents = unlogged.map((m) => ({
    med_id: m.id,
    med_name: medDisplayName(m),
    med_type: m.med_type || "",
    event: "took_med",
  }));
  const primary = medEvents.find((e) => e.med_type === "stimulant") || medEvents[0];
  const payload = {
    local_date: chosenDate,
    time_label: chosenTime,
    focus: null,
    mood: null,
    energy: null,
    med_event: primary.event,
    med_id: primary.med_id,
    med_name: primary.med_name,
    med_events: medEvents,
    tags: [],
    activity: "",
    note: "",
    client_id: `pls_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`,
  };
  if (useCustomTime) {
    payload.occurred_at = buildOccurredAtIso(chosenDate, chosenTime);
  }
  const namesText = unlogged.map(medDisplayName).join(" + ");
  await quickSubmitPulseWithUndo(payload, `Logged ${namesText}`);
}

function renderQuickPresetsBar() {
  const bar = $("quick-presets-bar");
  const row = $("quick-presets-row");
  if (!bar || !row) return;
  row.replaceChildren();
  const presets = state.quickPresets || [];
  bar.hidden = presets.length === 0;
  for (const preset of presets) {
    const pill = document.createElement("span");
    pill.className = "preset-pill";

    const runBtn = document.createElement("button");
    runBtn.type = "button";
    runBtn.className = "preset-run-btn";
    runBtn.textContent = preset.name;
    runBtn.title = `1-tap log: ${summarizePulsePreset(preset)}`;
    runBtn.addEventListener("click", () => runQuickPreset(preset));

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "preset-del-btn";
    delBtn.ariaLabel = `Remove preset ${preset.name}`;
    delBtn.title = "Remove preset";
    delBtn.textContent = "×";
    delBtn.addEventListener("click", () => {
      const removed = preset;
      const idx = state.quickPresets.findIndex((p) => p.id === preset.id);
      if (idx < 0) return;
      state.quickPresets.splice(idx, 1);
      saveQuickPresetsToStorage(state.quickPresets);
      renderQuickPresetsBar();
      showToast(`Removed preset "${removed.name}"`, {
        tone: "warm",
        onUndo: () => {
          state.quickPresets.splice(Math.min(idx, state.quickPresets.length), 0, removed);
          saveQuickPresetsToStorage(state.quickPresets);
          renderQuickPresetsBar();
        },
      });
    });

    pill.append(runBtn, delBtn);
    row.append(pill);
  }
}

async function runQuickPreset(preset) {
  const nowDate = localDateIso();
  const nowTime = localTimeHHMM();
  const payload = {
    local_date: nowDate,
    time_label: nowTime,
    focus: preset.focus ?? null,
    mood: preset.mood ?? null,
    energy: preset.energy ?? null,
    med_event: preset.med_event || "",
    med_id: preset.med_id || "",
    med_name: preset.med_name || "",
    med_events: Array.isArray(preset.med_events) ? preset.med_events : [],
    tags: Array.isArray(preset.tags) ? [...preset.tags] : [],
    activity: preset.activity || "",
    note: preset.note || "",
    client_id: `pls_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`,
  };
  await quickSubmitPulseWithUndo(payload, `Logged "${preset.name}"`);
}

function buildPresetSnapshotFromDraft() {
  const medPayload = buildMedPayloadFromDraft(state.pulseDraft, activeMedications());
  return {
    focus: state.pulseDraft.focus,
    mood: state.pulseDraft.mood,
    energy: state.pulseDraft.energy,
    med_event: medPayload.med_event,
    med_id: medPayload.med_id,
    med_name: medPayload.med_name,
    med_events: medPayload.med_events,
    tags: [...state.pulseDraft.tags],
    activity: $("pulse-activity").value.trim(),
    note: $("pulse-note").value.trim(),
  };
}

function openSavePresetDialog() {
  if (!hasPulseContentInput()) return;
  const snap = buildPresetSnapshotFromDraft();
  $("save-preset-preview").textContent = summarizePulsePreset(snap);
  $("save-preset-name").value = suggestPresetName(snap);
  $("save-preset-dialog").showModal();
  $("save-preset-name").focus();
  $("save-preset-name").select();
}

function submitSavePreset(e) {
  e.preventDefault();
  const name = $("save-preset-name").value.trim().slice(0, 40);
  if (!name) return;
  const snap = buildPresetSnapshotFromDraft();
  const entry = {
    id: `pre_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
    name,
    ...snap,
  };
  const next = [entry, ...(state.quickPresets || []).filter((p) => p.name.toLowerCase() !== name.toLowerCase())].slice(0, 8);
  state.quickPresets = next;
  saveQuickPresetsToStorage(next);
  renderQuickPresetsBar();
  $("save-preset-dialog").close("");
  showToast(`Saved routine "${name}"`, { tone: "ok" });
}

function resetPulseForm() {
  state.pulseDraft = {
    focus: null,
    mood: null,
    energy: null,
    med_event: "",
    med_events: {},
    tags: [],
    customTimeOpen: false,
  };
  $("pulse-activity").value = "";
  $("pulse-note").value = "";
  setPulseCustomTimeOpen(false);
  syncPulseFormUi();
}

function buildOccurredAtIso(localDateStr, hhmmStr) {
  const [y, m, d] = String(localDateStr || localDateIso()).split("-").map(Number);
  const [hh, mm] = String(hhmmStr || localTimeHHMM()).split(":").map(Number);
  const dt = new Date(y, (m || 1) - 1, d || 1, Number.isFinite(hh) ? hh : 12, Number.isFinite(mm) ? mm : 0);
  return Number.isNaN(dt.getTime()) ? new Date().toISOString() : dt.toISOString();
}

async function submitPulse(e) {
  e.preventDefault();
  const activity = $("pulse-activity").value.trim();
  const note = $("pulse-note").value.trim();
  const medPayload = buildMedPayloadFromDraft(state.pulseDraft, activeMedications());

  const useCustomTime = state.pulseDraft.customTimeOpen;
  const chosenDate = useCustomTime && $("pulse-custom-date").value ? $("pulse-custom-date").value : localDateIso();
  const chosenTime = useCustomTime && $("pulse-custom-time").value ? $("pulse-custom-time").value : localTimeHHMM();

  const payload = {
    local_date: chosenDate,
    time_label: chosenTime,
    focus: state.pulseDraft.focus,
    mood: state.pulseDraft.mood,
    energy: state.pulseDraft.energy,
    med_event: medPayload.med_event,
    med_id: medPayload.med_id,
    med_name: medPayload.med_name,
    med_events: medPayload.med_events,
    tags: [...state.pulseDraft.tags],
    activity,
    note,
    client_id: `pls_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`,
  };
  if (useCustomTime) {
    payload.occurred_at = buildOccurredAtIso(chosenDate, chosenTime);
  }

  if (
    payload.focus == null &&
    payload.mood == null &&
    payload.energy == null &&
    !payload.med_event &&
    !payload.med_events.length &&
    !payload.tags.length &&
    !payload.activity &&
    !payload.note
  ) {
    showToast("Tap at least one facet, medication, tag, activity, or note.", { tone: "warm" });
    return;
  }

  $("pulse-submit-btn").disabled = true;
  try {
    await apiJson("/api/pulses", { method: "POST", body: JSON.stringify(payload) });
    resetPulseForm();
    state.selectedDate = chosenDate;
    state.timelineRangePulses = null;
    state.labDealt = [];
    $("capture-status").textContent = `Logged at ${formatClock(payload.time_label)}`;
    setTimeout(() => {
      if ($("capture-status").textContent.startsWith("Logged")) $("capture-status").textContent = "";
    }, 2500);
    await loadDashboard();
  } catch (err) {
    if (err.status === 400) {
      showToast(err.message, { tone: "danger" });
      return;
    }
    const offlinePayload = {
      ...payload,
      occurred_at: payload.occurred_at || new Date().toISOString(),
    };
    await enqueueOfflineAction("pulse", offlinePayload, payload.client_id);
    state.offlineMode = true;
    state.selectedDate = chosenDate;
    resetPulseForm();
    $("capture-status").textContent = "Queued offline";
    await updateOfflineBadge();
    renderLogTab();
    showToast("Saved offline — queued in timeline until synced.", { tone: "warm" });
  } finally {
    $("pulse-submit-btn").disabled = false;
  }
}

// ── F1 + F3: Timeline Search, Multi-Day Filters & Post-Dose Stamps ───────────
function hasActiveTimelineFilters() {
  const f = state.timelineFilter;
  return Boolean(
    f.query.trim() ||
      f.crash ||
      f.lowFocus ||
      f.lowMood ||
      f.timeOfDay ||
      f.medKey ||
      f.tag ||
      f.activity,
  );
}

function setTimelineFilterOpen(open, { fetch = true } = {}) {
  state.timelineFilterOpen = Boolean(open);
  const bar = $("timeline-filter-bar");
  const toggleBtn = $("timeline-filter-toggle-btn");
  if (bar) bar.hidden = !state.timelineFilterOpen;
  if (toggleBtn) {
    toggleBtn.setAttribute("aria-expanded", String(state.timelineFilterOpen));
    toggleBtn.setAttribute("aria-pressed", String(state.timelineFilterOpen || hasActiveTimelineFilters()));
  }
  if (state.timelineFilterOpen) {
    populateTimelineFilterOptions();
    if (fetch) ensureTimelineRangePulses();
  }
}

function syncTimelineFilterUi() {
  const f = state.timelineFilter;
  const searchEl = $("timeline-search-input");
  if (searchEl && document.activeElement !== searchEl) searchEl.value = f.query;
  const rangeEl = $("timeline-range-select");
  if (rangeEl) rangeEl.value = String(f.days);
  const medEl = $("timeline-med-filter");
  if (medEl) medEl.value = f.medKey;
  const tagEl = $("timeline-tag-filter");
  if (tagEl) tagEl.value = f.tag;

  const chipState = {
    crash: f.crash,
    low_focus: f.lowFocus,
    low_mood: f.lowMood,
    morning: f.timeOfDay === "morning",
    afternoon: f.timeOfDay === "afternoon",
    evening: f.timeOfDay === "evening",
  };
  for (const btn of document.querySelectorAll("#timeline-quick-filters [data-tfilter]")) {
    btn.setAttribute("aria-pressed", String(Boolean(chipState[btn.dataset.tfilter])));
  }

  const active = hasActiveTimelineFilters();
  const clearBtn = $("timeline-filter-clear-btn");
  if (clearBtn) clearBtn.hidden = !active;
  const toggleBtn = $("timeline-filter-toggle-btn");
  if (toggleBtn) {
    toggleBtn.setAttribute("aria-pressed", String(state.timelineFilterOpen || active));
    toggleBtn.textContent = active ? "Search & filter •" : "Search & filter";
  }
}

function populateTimelineFilterOptions() {
  const medSel = $("timeline-med-filter");
  if (medSel) {
    const curVal = state.timelineFilter.medKey;
    medSel.replaceChildren();
    const defOpt = document.createElement("option");
    defOpt.value = "";
    defOpt.textContent = "All medications";
    medSel.append(defOpt);
    const seen = new Set();
    for (const m of state.medications || []) {
      const val = `id:${m.id}`;
      if (seen.has(val)) continue;
      seen.add(val);
      const opt = document.createElement("option");
      opt.value = val;
      opt.textContent = medDisplayName(m) + (Number(m.active) === 1 ? "" : " (paused)");
      medSel.append(opt);
    }
    for (const bm of state.dashboard?.analytics?.med_comparison?.by_medication || []) {
      const val = bm.med_id ? `id:${bm.med_id}` : `name:${String(bm.med_name || "").toLowerCase()}`;
      if (!bm.med_name || seen.has(val)) continue;
      seen.add(val);
      const opt = document.createElement("option");
      opt.value = val;
      opt.textContent = bm.med_name;
      medSel.append(opt);
    }
    medSel.value = seen.has(curVal) ? curVal : "";
  }

  const tagSel = $("timeline-tag-filter");
  if (tagSel) {
    const curTag = state.timelineFilter.tag;
    tagSel.replaceChildren();
    const defOpt = document.createElement("option");
    defOpt.value = "";
    defOpt.textContent = "All tags";
    tagSel.append(defOpt);
    const seen = new Set();
    for (const t of state.userTags || []) {
      if (seen.has(t.slug)) continue;
      seen.add(t.slug);
      const opt = document.createElement("option");
      opt.value = t.slug;
      opt.textContent = t.label;
      tagSel.append(opt);
    }
    if (curTag && !seen.has(curTag)) {
      const opt = document.createElement("option");
      opt.value = curTag;
      opt.textContent = tagLabelFor(curTag);
      tagSel.append(opt);
    }
    tagSel.value = curTag || "";
  }
}

async function ensureTimelineRangePulses(force = false) {
  const days = Math.max(1, Math.min(90, Number(state.timelineFilter.days) || 30));
  if (!force) {
    if (state.timelineRangePulses !== null && state.timelineRangeLoadedDays === days) {
      return;
    }
    if (state.timelineRangeLoading && state.timelineRangeLoadingDays === days) {
      return;
    }
  }
  const seq = ++_timelineFetchSeq;
  state.timelineRangeLoading = true;
  state.timelineRangeLoadingDays = days;
  try {
    const res = await apiJson(
      `/api/pulses?days=${days}&today=${encodeURIComponent(localDateIso())}`,
    );
    if (seq !== _timelineFetchSeq) return;
    state.timelineRangePulses = Array.isArray(res.pulses) ? res.pulses : [];
    state.timelineRangeLoadedDays = days;
  } catch {
    if (seq !== _timelineFetchSeq) return;
    state.timelineRangePulses = state.dashboard?.today_pulses || [];
    state.timelineRangeLoadedDays = days;
  } finally {
    if (seq === _timelineFetchSeq) {
      state.timelineRangeLoading = false;
      state.timelineRangeLoadingDays = 0;
      renderTodayMoments();
    }
  }
}

function clearTimelineFilters({ closeBar = false } = {}) {
  state.timelineFilter = {
    query: "",
    days: state.timelineFilter.days || 30,
    crash: false,
    lowFocus: false,
    lowMood: false,
    timeOfDay: "",
    medKey: "",
    tag: "",
    activity: "",
  };
  if (closeBar) setTimelineFilterOpen(false);
  syncTimelineFilterUi();
  renderTodayMoments();
}

async function drillDownTimelineFromPatterns(patch = {}) {
  const winDays = [7, 30, 60, 90].includes(state.windowDays)
    ? state.windowDays
    : state.windowDays <= 14
      ? 30
      : 60;
  state.timelineFilter = {
    query: "",
    days: winDays,
    crash: false,
    lowFocus: false,
    lowMood: false,
    timeOfDay: "",
    medKey: "",
    tag: "",
    activity: "",
    ...patch,
  };
  if (patch.activity && !patch.query) {
    state.timelineFilter.query = patch.activity;
  }
  switchTab("log");
  setTimelineFilterOpen(true, { fetch: false });
  populateTimelineFilterOptions();
  syncTimelineFilterUi();
  $("timeline-card")?.scrollIntoView({ behavior: "smooth", block: "start" });
  state.timelineRangePulses = null;
  const fetchPromise = ensureTimelineRangePulses(true);
  renderTodayMoments();
  await fetchPromise;
}

function buildDoseLookupByDate(pulses) {
  const map = new Map();
  for (const p of pulses || []) {
    const day = String(p.local_date || "").slice(0, 10);
    const ms = pulseTimestampMs(p);
    if (!day || ms == null) continue;
    const label = formatClock(p.time_label) || formatClock(localTimeHHMM(new Date(ms)));
    for (const ev of pulseMedEventsList(p)) {
      if (ev.event !== "took_med") continue;
      if (!map.has(day)) {
        map.set(day, { stimDoses: [], allDoses: [], byMedId: new Map() });
      }
      const rec = map.get(day);
      const entry = { ms, label, medName: ev.med_name || "", medId: ev.med_id || "" };
      rec.allDoses.push(entry);
      const medObj =
        ev.med_id && (state.medications || []).find((m) => m.id === ev.med_id);
      if (ev.med_type === "stimulant" || isStimulantMed(medObj)) {
        rec.stimDoses.push(entry);
      }
      if (ev.med_id) {
        const arr = rec.byMedId.get(ev.med_id) || [];
        arr.push(entry);
        rec.byMedId.set(ev.med_id, arr);
      }
    }
  }
  for (const rec of map.values()) {
    rec.allDoses.sort((a, b) => a.ms - b.ms);
    rec.stimDoses.sort((a, b) => a.ms - b.ms);
    for (const arr of rec.byMedId.values()) arr.sort((a, b) => a.ms - b.ms);
  }
  return map;
}

function postDoseStampForPulse(item, doseLookup) {
  const day = String(item?.local_date || "").slice(0, 10);
  const itemMs = pulseTimestampMs(item);
  if (!day || itemMs == null) return null;
  const rec = doseLookup.get(day);
  if (!rec) return null;

  let candidates = null;
  const itemEvs = pulseMedEventsList(item);
  for (const ev of itemEvs) {
    if (ev.event !== "took_med" && ev.med_id && rec.byMedId.has(ev.med_id)) {
      candidates = rec.byMedId.get(ev.med_id);
      break;
    }
  }
  if (!candidates) {
    candidates = rec.stimDoses.length ? rec.stimDoses : rec.allDoses;
  }
  if (!candidates || !candidates.length) return null;

  const prior = candidates.find((d) => itemMs - d.ms >= 6 * 60_000);
  if (!prior) return null;
  const diffHours = (itemMs - prior.ms) / 3600_000;
  const text = formatPostDoseDelta(diffHours);
  if (!text) return null;
  return { text, dose: prior };
}

function filterTimelinePulses(pulses) {
  const f = state.timelineFilter;
  const q = f.query.trim().toLowerCase();
  const actLower = f.activity.trim().toLowerCase();
  return (pulses || []).filter((p) => {
    const mevs = pulseMedEventsList(p);
    if (f.crash) {
      const isDrop =
        mevs.some((e) => e.event === "crash" || e.event === "wearing_off") ||
        (p.tags || []).includes("crash");
      if (!isDrop) return false;
    }
    if (f.lowFocus && p.focus !== 1) return false;
    if (f.lowMood && p.mood !== 1) return false;
    if (f.timeOfDay && pulseTimeOfDayBucket(p) !== f.timeOfDay) return false;
    if (f.medKey) {
      const matchedMed = mevs.some((e) => {
        if (f.medKey.startsWith("id:")) return e.med_id === f.medKey.slice(3);
        if (f.medKey.startsWith("name:")) return (e.med_name || "").toLowerCase() === f.medKey.slice(5);
        return false;
      });
      if (!matchedMed) return false;
    }
    if (f.tag && !(p.tags || []).includes(f.tag)) return false;
    if (actLower && String(p.activity || "").trim().toLowerCase() !== actLower) return false;
    if (q) {
      const hay = [
        p.note || "",
        p.activity || "",
        p.med_name || "",
        p.local_date || "",
        ...mevs.map((e) => `${e.med_name} ${MED_EVENT_TEXT[e.event] || e.event}`),
        ...(p.tags || []).map((slug) => `${slug} ${tagLabelFor(slug)}`),
      ]
        .join(" ")
        .toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
}

function renderTodayMoments() {
  const list = $("today-moments-list");
  list.replaceChildren();
  const summaryEl = $("timeline-filter-summary");
  const isFiltered = hasActiveTimelineFilters();
  syncTimelineFilterUi();

  let allSourcePulses = [];
  if (isFiltered) {
    const wantedDays = Math.max(1, Math.min(90, Number(state.timelineFilter.days) || 30));
    if (state.timelineRangePulses === null || state.timelineRangeLoadedDays !== wantedDays) {
      const loading = document.createElement("p");
      loading.className = "muted small-note";
      loading.textContent = `Searching last ${wantedDays} days…`;
      list.append(loading);
      if (summaryEl) summaryEl.hidden = true;
      ensureTimelineRangePulses();
      return;
    }
    const serverPulses = (state.timelineRangePulses || []).filter(
      (p) => !state.pendingDeletes.pulses.has(p.id),
    );
    const serverClientIds = new Set(serverPulses.map((p) => p.client_id).filter(Boolean));
    const cutoffDate = shiftDate(localDateIso(), -(wantedDays - 1));
    const queuedPulses = (state.pendingOfflineActions || [])
      .filter(
        (a) =>
          a.kind === "pulse" &&
          String(a.payload?.local_date || "") >= cutoffDate &&
          !serverClientIds.has(a.client_id),
      )
      .map((a) => ({
        ...a.payload,
        id: a.client_id,
        _offlineQueued: true,
        _clientId: a.client_id,
      }));
    allSourcePulses = [...serverPulses, ...queuedPulses];
  } else {
    const serverPulses = (state.dashboard?.today_pulses || []).filter(
      (p) => !state.pendingDeletes.pulses.has(p.id),
    );
    const serverClientIds = new Set(serverPulses.map((p) => p.client_id).filter(Boolean));
    const queuedPulses = (state.pendingOfflineActions || [])
      .filter(
        (a) =>
          a.kind === "pulse" &&
          a.payload?.local_date === state.selectedDate &&
          !serverClientIds.has(a.client_id),
      )
      .map((a) => ({
        ...a.payload,
        id: a.client_id,
        _offlineQueued: true,
        _clientId: a.client_id,
      }));
    allSourcePulses = [...serverPulses, ...queuedPulses];
  }

  const doseLookup = buildDoseLookupByDate(allSourcePulses);
  const pulses = (isFiltered ? filterTimelinePulses(allSourcePulses) : allSourcePulses).sort((a, b) =>
    String(b.occurred_at || `${b.local_date || ""}T${b.time_label || ""}`).localeCompare(
      String(a.occurred_at || `${a.local_date || ""}T${a.time_label || ""}`),
    ),
  );

  if (summaryEl) {
    if (isFiltered) {
      const f = state.timelineFilter;
      const filterDesc = [];
      if (f.crash) filterDesc.push("Crash / Wear-off");
      if (f.lowFocus) filterDesc.push("Low Focus");
      if (f.lowMood) filterDesc.push("Low Mood");
      if (f.timeOfDay) filterDesc.push(f.timeOfDay);
      if (f.tag) filterDesc.push(`Tag: ${tagLabelFor(f.tag)}`);
      if (f.activity) filterDesc.push(`Activity: ${f.activity}`);
      summaryEl.textContent = `Showing ${pulses.length} matching ${pulses.length === 1 ? "entry" : "entries"} (last ${f.days}d)${filterDesc.length ? ` · ${filterDesc.join(" · ")}` : ""}`;
      summaryEl.hidden = false;
    } else {
      summaryEl.hidden = true;
    }
  }

  if (!pulses.length) {
    const p = document.createElement("p");
    p.className = "muted small-note";
    p.textContent = isFiltered
      ? `No entries match these filters in the last ${state.timelineFilter.days} days.`
      : "No entries logged for this day yet.";
    list.append(p);
    return;
  }

  for (const item of pulses) {
    const row = document.createElement("div");
    row.className = item._offlineQueued ? "moment-item is-offline-queued" : "moment-item";

    const main = document.createElement("div");
    main.className = "moment-main";

    const top = document.createElement("div");
    top.className = "moment-top";

    if (isFiltered && item.local_date) {
      const dateBtn = document.createElement("button");
      dateBtn.type = "button";
      dateBtn.className = "moment-date-btn num";
      dateBtn.textContent = prettyShortDate(item.local_date);
      dateBtn.title = "Open this day's full timeline";
      dateBtn.addEventListener("click", () => {
        clearTimelineFilters({ closeBar: false });
        jumpToDateOnLog(item.local_date);
      });
      top.append(dateBtn);
    }

    const tm = document.createElement("span");
    tm.className = "moment-time";
    tm.textContent = formatClock(item.time_label) || "Logged";
    top.append(tm);

    // F1: Post-dose +Xh stamp relative to earlier took_med on same day
    const postDose = postDoseStampForPulse(item, doseLookup);
    if (postDose) {
      const pd = document.createElement("span");
      pd.className = "badge post-dose-badge num";
      pd.textContent = postDose.text;
      pd.title = `Time after ${postDose.dose.medName || "dose"} (${postDose.dose.label})`;
      top.append(pd);
    }

    if (item._offlineQueued) {
      const q = document.createElement("span");
      q.className = "badge badge-warn";
      q.textContent = "Queued Offline";
      top.append(q);
    }

    for (const mev of pulseMedEventsList(item)) {
      const b = document.createElement("span");
      b.className = medEventBadgeClass(mev.event);
      b.textContent = formatMedEventPill(mev);
      top.append(b);
    }
    main.append(top);

    // Editorial inline facet metrics (clean, scannable, zero badge clutter)
    const facetItems = [];
    if (item.focus) facetItems.push(["Focus", FOCUS_TEXT[item.focus] || String(item.focus), item.focus]);
    if (item.mood) facetItems.push(["Mood", MOOD_TEXT[item.mood] || String(item.mood), item.mood]);
    if (item.energy) facetItems.push(["Energy", ENERGY_TEXT[item.energy] || String(item.energy), item.energy]);
    if (facetItems.length) {
      const facetsEl = document.createElement("div");
      facetsEl.className = "moment-facets";
      facetItems.forEach(([label, valText, rawScore]) => {
        const pair = document.createElement("span");
        pair.className = "moment-facet-pair";
        const k = document.createElement("span");
        k.className = "muted";
        k.textContent = `${label} `;
        const v = document.createElement("strong");
        v.className = rawScore === 1 ? "facet-val facet-low" : "facet-val";
        v.textContent = valText;
        pair.append(k, v);
        facetsEl.append(pair);
      });
      main.append(facetsEl);
    }

    // Quiet muted metadata line for activity & context/feel tags per UX contract
    const metaPieces = [];
    if (item.activity) metaPieces.push(item.activity);
    for (const tag of item.tags || []) {
      metaPieces.push(tagLabelFor(tag));
    }
    if (metaPieces.length) {
      const metaEl = document.createElement("div");
      metaEl.className = "moment-meta";
      metaEl.textContent = metaPieces.join(" · ");
      main.append(metaEl);
    }

    if (item.note) {
      const note = document.createElement("p");
      note.className = "moment-note";
      note.textContent = item.note;
      main.append(note);
    }

    const actions = document.createElement("div");
    actions.className = "moment-actions";

    if (!item._offlineQueued) {
      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "btn btn-ghost btn-compact";
      editBtn.textContent = "Edit";
      editBtn.addEventListener("click", () => openEditPulseDialog(item));
      actions.append(editBtn);
    }

    const del = document.createElement("button");
    del.type = "button";
    del.className = "btn btn-icon";
    del.ariaLabel = item._offlineQueued ? "Remove queued entry" : "Remove entry";
    del.textContent = "×";
    del.addEventListener("click", async () => {
      if (item._offlineQueued) {
        await removeOfflineActions([item._clientId]);
        await updateOfflineBadge();
        renderTodayMoments();
        renderPulseMedControls();
        showToast("Removed queued entry");
        return;
      }
      state.pendingDeletes.pulses.add(item.id);
      renderTodayMoments();
      renderPulseMedControls();
      showToast("Entry removed", {
        tone: "warm",
        onUndo: () => {
          state.pendingDeletes.pulses.delete(item.id);
          renderTodayMoments();
          renderPulseMedControls();
        },
        onCommit: async () => {
          try {
            await fetch(`/api/pulses/${item.id}`, {
              method: "DELETE",
              credentials: "same-origin",
              keepalive: true,
            });
            state.pendingDeletes.pulses.delete(item.id);
            state.timelineRangePulses = null;
            await loadDashboard();
          } catch (err) {
            state.pendingDeletes.pulses.delete(item.id);
            renderTodayMoments();
            showToast(err.message || "Failed to delete entry", { tone: "danger" });
          }
        },
      });
    });

    actions.append(del);
    row.append(main, actions);
    list.append(row);
  }
}

// ── Edit Logged Pulse Modal ──────────────────────────────────────────────────
function renderEditPulseTagsRow() {
  const box = $("edit-pulse-tags-row");
  box.replaceChildren();
  for (const tag of state.userTags || []) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "chip-btn";
    b.dataset.value = tag.slug;
    b.setAttribute("aria-pressed", String(state.editPulseDraft.tags.includes(tag.slug)));
    b.textContent = tag.label;
    b.addEventListener("click", () => {
      const idx = state.editPulseDraft.tags.indexOf(tag.slug);
      if (idx >= 0) state.editPulseDraft.tags.splice(idx, 1);
      else state.editPulseDraft.tags.push(tag.slug);
      syncEditPulseUi();
    });
    box.append(b);
  }
}

function editPulseMedsList() {
  return [...activeMedications(), ...(state.editPulseDraft.extraMeds || [])];
}

function renderEditPulseMedControls() {
  renderMedControls({
    fallbackEl: $("edit-pulse-med-fallback"),
    rowsEl: $("edit-pulse-med-rows"),
    legendLabelEl: $("edit-pulse-med-legend-label"),
    hintEl: $("edit-active-med-hint"),
    medsList: editPulseMedsList(),
    draft: state.editPulseDraft,
    onChange: syncEditPulseUi,
    loggedStatusMap: null,
    isToday: false,
    idPrefix: "edit-pulse",
  });
}

function syncEditPulseUi() {
  for (const row of document.querySelectorAll("#edit-pulse-form [data-epfield]")) {
    const field = row.dataset.epfield;
    if (field === "med_event") continue;
    const cur = state.editPulseDraft[field];
    for (const btn of row.querySelectorAll("button")) {
      btn.setAttribute("aria-pressed", String(Number(btn.dataset.value) === cur));
    }
  }
  for (const btn of document.querySelectorAll("#edit-pulse-tags-row .chip-btn")) {
    btn.setAttribute("aria-pressed", String(state.editPulseDraft.tags.includes(btn.dataset.value)));
  }
  renderEditPulseMedControls();
}

function openEditPulseDialog(item) {
  state.editPulseId = item.id;
  const actives = activeMedications();
  const allMeds = state.medications || [];
  const medEventsMap = {};
  const extraMeds = [];
  let fallbackMedEvent = "";

  const existingEvents = pulseMedEventsList(item);
  if (!actives.length && existingEvents.length === 1 && !existingEvents[0].med_id && !existingEvents[0].med_name) {
    fallbackMedEvent = existingEvents[0].event;
  } else {
    existingEvents.forEach((ev, idx) => {
      let targetMed =
        (ev.med_id && actives.find((m) => m.id === ev.med_id)) ||
        (ev.med_name && actives.find((m) => medDisplayName(m).toLowerCase() === ev.med_name.toLowerCase()));
      if (!targetMed && !ev.med_id && !ev.med_name && actives.length === 1) {
        targetMed = actives[0];
      }
      if (targetMed) {
        medEventsMap[targetMed.id] = ev.event;
        return;
      }
      const pausedMed =
        (ev.med_id && allMeds.find((m) => m.id === ev.med_id)) ||
        (ev.med_name && allMeds.find((m) => medDisplayName(m).toLowerCase() === ev.med_name.toLowerCase()));
      if (pausedMed) {
        if (!extraMeds.some((m) => m.id === pausedMed.id)) {
          extraMeds.push({ ...pausedMed, _paused: true });
        }
        medEventsMap[pausedMed.id] = ev.event;
        return;
      }
      const syntheticId = `__legacy__:${idx}`;
      const inferredType =
        ev.med_type || (ev.event === "wearing_off" || ev.event === "crash" ? "stimulant" : "other");
      extraMeds.push({
        id: syntheticId,
        name: ev.med_name || "Medication",
        dose: "",
        med_type: inferredType,
        _historical: true,
        _unspecified: !ev.med_name,
      });
      medEventsMap[syntheticId] = ev.event;
    });
  }

  state.editPulseDraft = {
    focus: item.focus ?? null,
    mood: item.mood ?? null,
    energy: item.energy ?? null,
    med_event: fallbackMedEvent,
    med_events: medEventsMap,
    extraMeds,
    tags: [...(item.tags || [])],
  };
  $("edit-pulse-date").value = item.local_date || state.selectedDate || localDateIso();
  $("edit-pulse-time").value = item.time_label || "";
  $("edit-pulse-activity").value = item.activity || "";
  $("edit-pulse-note").value = item.note || "";
  $("edit-pulse-med-rows").dataset.renderSig = "";
  renderEditPulseTagsRow();
  syncEditPulseUi();
  $("edit-pulse-dialog").showModal();
}

async function submitEditPulse(e) {
  e.preventDefault();
  if (!state.editPulseId) return;
  const localDate = $("edit-pulse-date").value || state.selectedDate;
  const timeLabel = $("edit-pulse-time").value || "";
  const medPayload = buildMedPayloadFromDraft(state.editPulseDraft, editPulseMedsList());
  const body = {
    local_date: localDate,
    time_label: timeLabel,
    occurred_at: buildOccurredAtIso(localDate, timeLabel || "12:00"),
    focus: state.editPulseDraft.focus,
    mood: state.editPulseDraft.mood,
    energy: state.editPulseDraft.energy,
    med_event: medPayload.med_event,
    med_id: medPayload.med_id,
    med_name: medPayload.med_name,
    med_events: medPayload.med_events,
    tags: [...state.editPulseDraft.tags],
    activity: $("edit-pulse-activity").value.trim(),
    note: $("edit-pulse-note").value.trim(),
  };
  $("edit-pulse-save-btn").disabled = true;
  try {
    await apiJson(`/api/pulses/${state.editPulseId}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    });
    $("edit-pulse-dialog").close("");
    state.selectedDate = localDate;
    state.timelineRangePulses = null;
    showToast("Entry updated", { tone: "ok" });
    await loadDashboard();
  } catch (err) {
    showToast(err.message, { tone: "danger" });
  } finally {
    $("edit-pulse-save-btn").disabled = false;
  }
}

// ── Tab 2: Experiments & Playbook ────────────────────────────────────────────
function renderRotateReady() {
  const box = $("rotate-ready-container");
  box.replaceChildren();
  const ready = state.dashboard?.analytics?.rotate_ready || [];
  if (!ready.length) return;

  for (const exp of ready) {
    const card = document.createElement("div");
    card.className = "exp-active-card rotate-ready-card";

    const head = document.createElement("div");
    head.className = "exp-card-head";

    const h = document.createElement("h2");
    h.className = "exp-title";
    h.textContent = exp.title;

    const meta = document.createElement("div");
    meta.className = "exp-meta-row";
    const b = document.createElement("span");
    b.className = "badge badge-accent";
    b.textContent = "Shelved · Ready to Retest";
    meta.append(b);

    head.append(h, meta);

    const foot = document.createElement("div");
    foot.className = "rotate-ready-foot";

    const p = document.createElement("p");
    p.className = "exp-rule";
    p.textContent = exp.verdict_note || exp.rule_text;

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn btn-primary btn-compact";
    btn.textContent = "Run again (7 days)";
    btn.addEventListener("click", async () => {
      await apiJson(`/api/experiments/${exp.id}`, {
        method: "PATCH",
        body: JSON.stringify({ status: "active", start_date: localDateIso() }),
      });
      showToast(`Started "${exp.title}"`);
      await loadDashboard();
      switchTab("log");
    });

    foot.append(p, btn);
    card.append(head, foot);
    box.append(card);
  }
}

function renderPlaybookList() {
  const listBox = $("playbook-list");
  listBox.replaceChildren();
  const analytics = state.dashboard?.analytics;
  if (!analytics) return;

  const exps = (analytics.experiments || []).filter(
    (e) => state.playbookFilter === "all" || e.status === state.playbookFilter,
  );
  if (!exps.length) {
    const p = document.createElement("p");
    p.className = "muted small-note";
    p.textContent =
      state.playbookFilter === "all"
        ? "No experiments yet. Pick one from the deck below to start."
        : `Nothing in "${state.playbookFilter}" yet.`;
    listBox.append(p);
    return;
  }

  for (const exp of exps) {
    const card = document.createElement("div");
    card.className = "playbook-item";

    const head = document.createElement("div");
    head.className = "playbook-item-head";
    const title = document.createElement("strong");
    title.textContent = exp.title;
    const badges = document.createElement("div");
    badges.className = "exp-meta-row";
    const sb = document.createElement("span");
    sb.className = experimentStatusBadgeClass(exp.status);
    sb.textContent =
      exp.status === "active"
        ? `Testing · Day ${exp.elapsed_days}/${exp.target_days}`
        : experimentStatusLabel(exp.status);
    const eb = document.createElement("span");
    eb.className = "badge";
    eb.textContent = effortDisplay(exp.effort || exp.lift);
    badges.append(sb, eb);
    head.append(title, badges);

    const rule = document.createElement("div");
    rule.className = "muted tiny";
    rule.textContent = exp.rule_text;

    card.append(head, rule);

    if (exp.verdict_note) {
      const vn = document.createElement("div");
      vn.className = "tiny";
      vn.textContent = `Notes: ${exp.verdict_note}`;
      card.append(vn);
    }

    if (exp.impact?.sufficient) {
      const imp = document.createElement("div");
      imp.className = "tiny muted num";
      imp.textContent = `Done ${exp.impact.on_days}d · Focus ${fmtScore(exp.impact.focus_on)} vs ${fmtScore(exp.impact.focus_off)} · Mood ${fmtScore(exp.impact.mood_on)} vs ${fmtScore(exp.impact.mood_off)}`;
      card.append(imp);
    }

    const actions = document.createElement("div");
    actions.className = "playbook-actions";

    if (exp.status === "active") {
      const vBtn = document.createElement("button");
      vBtn.type = "button";
      vBtn.className = "btn btn-secondary btn-compact";
      vBtn.textContent = "Review";
      vBtn.addEventListener("click", () => openVerdictDialog(exp));
      actions.append(vBtn);
    }
    if (exp.status === "playbook") {
      const shelfBtn = document.createElement("button");
      shelfBtn.type = "button";
      shelfBtn.className = "btn btn-secondary btn-compact";
      shelfBtn.textContent = "Shelve for later";
      shelfBtn.addEventListener("click", () => quickUpdateExperiment(exp.id, { status: "shelved" }));
      actions.append(shelfBtn);
    }
    if (exp.status === "shelved" || exp.status === "archived") {
      const reBtn = document.createElement("button");
      reBtn.type = "button";
      reBtn.className = "btn btn-secondary btn-compact";
      reBtn.textContent = `Run again (${exp.target_days || 7}d)`;
      reBtn.addEventListener("click", () =>
        quickUpdateExperiment(exp.id, { status: "active", start_date: localDateIso() }),
      );
      actions.append(reBtn);
    }
    if (exp.status !== "active") {
      const editRevBtn = document.createElement("button");
      editRevBtn.type = "button";
      editRevBtn.className = "btn btn-ghost btn-compact";
      editRevBtn.textContent = "Edit review";
      editRevBtn.addEventListener("click", () => openVerdictDialog(exp));
      actions.append(editRevBtn);
    }
    if (exp.status !== "archived") {
      const archBtn = document.createElement("button");
      archBtn.type = "button";
      archBtn.className = "btn btn-ghost btn-compact";
      archBtn.textContent = "Archive";
      archBtn.addEventListener("click", () => quickUpdateExperiment(exp.id, { status: "archived" }));
      actions.append(archBtn);
    }

    const editExpBtn = document.createElement("button");
    editExpBtn.type = "button";
    editExpBtn.className = "btn btn-ghost btn-compact";
    editExpBtn.textContent = "Edit";
    editExpBtn.addEventListener("click", () => openEditExperimentDialog(exp));
    actions.append(editExpBtn);

    const delExpBtn = document.createElement("button");
    delExpBtn.type = "button";
    delExpBtn.className = "btn btn-danger-ghost btn-compact";
    delExpBtn.textContent = "Delete";
    delExpBtn.addEventListener("click", async () => {
      const ok = await confirmAction({
        title: "Delete experiment?",
        body: `Permanently delete "${exp.title}" and its daily check-ins? This cannot be undone.`,
        confirmLabel: "Delete",
        danger: true,
      });
      if (!ok) return;
      try {
        await apiJson(`/api/experiments/${exp.id}`, { method: "DELETE" });
        state.fullCatalogLoaded = false;
        showToast(`Deleted "${exp.title}"`, { tone: "warm" });
        await loadDashboard();
        await dealLabCards(false);
      } catch (err) {
        showToast(err.message, { tone: "danger" });
      }
    });
    actions.append(delExpBtn);

    card.append(actions);
    listBox.append(card);
  }
}

function openCreateExperimentDialog() {
  state.editExpId = "";
  $("custom-exp-title").textContent = "Custom experiment";
  $("custom-exp-form").reset();
  $("custom-exp-days").value = "7";
  $("save-idea-only-btn").hidden = false;
  $("custom-exp-submit-btn").textContent = "Start 7-day test";
  $("custom-exp-dialog").showModal();
}

function openEditExperimentDialog(exp) {
  state.editExpId = exp.id;
  $("custom-exp-title").textContent = "Edit experiment";
  $("custom-exp-name").value = exp.title || "";
  $("custom-exp-rule").value = exp.rule_text || "";
  $("custom-exp-goal").value = exp.goal || "custom";
  $("custom-exp-effort").value = exp.effort || exp.lift || "low";
  const td = String(exp.target_days || 7);
  $("custom-exp-days").value = [...$("custom-exp-days").options].some((o) => o.value === td) ? td : "7";
  $("save-idea-only-btn").hidden = true;
  $("custom-exp-submit-btn").textContent = "Save changes";
  $("custom-exp-dialog").showModal();
}

async function dealLabCards(advance = false) {
  if (!advance) state.labExcluded = [];
  const params = new URLSearchParams({
    goal: state.labGoal,
    effort: state.labEffort,
    count: "3",
    today: localDateIso(),
    window_days: String(state.windowDays),
  });
  if (state.labExcluded.length) params.set("exclude", state.labExcluded.join(","));
  try {
    const data = await apiJson(`/api/catalog/deal?${params.toString()}`);
    if (data.wrapped) state.labExcluded = [];
    state.labDealt = data.items || [];
    for (const item of state.labDealt) {
      if (!state.labExcluded.includes(item.key)) state.labExcluded.push(item.key);
    }
    renderDealtCards(data);
  } catch {
    const box = $("dealt-cards");
    box.replaceChildren();
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "Reconnect to load experiment options.";
    box.append(p);
  }
}

function renderDealtCards(meta) {
  const box = $("dealt-cards");
  box.replaceChildren();
  const activeCount = (state.dashboard?.analytics?.experiments || []).filter((e) => e.status === "active").length;

  if (!state.labDealt.length) {
    const card = document.createElement("div");
    card.className = "card";
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "No untried options match that filter. Try switching Area to All or add a custom experiment.";
    card.append(p);
    box.append(card);
    return;
  }

  for (const item of state.labDealt) {
    const card = document.createElement("article");
    card.className = "deal-card";

    const badges = document.createElement("div");
    badges.className = "exp-meta-row";
    const effB = document.createElement("span");
    effB.className = "badge";
    effB.textContent = effortDisplay(item.effort);
    const goalB = document.createElement("span");
    goalB.className = "badge";
    goalB.textContent = GOAL_SHORT_TEXT[item.goal] || meta.goals?.[item.goal]?.short || titleCaseLabel(item.goal);
    badges.append(effB, goalB);
    if (item.is_custom) {
      const srcB = document.createElement("span");
      srcB.className = "badge badge-accent";
      srcB.textContent = item.source === "advisor" || item.source === "research" ? "Advisor" : "Custom";
      badges.append(srcB);
    }

    const h = document.createElement("h3");
    h.textContent = item.title;

    const rule = document.createElement("p");
    rule.className = "exp-rule";
    rule.textContent = item.rule_text;

    const why = document.createElement("p");
    why.className = "deal-why";
    why.textContent = item.why_it_helps || "";

    const foot = document.createElement("div");
    foot.className = "deal-card-foot";

    const hint = document.createElement("span");
    hint.className = "muted tiny";
    const tDays = Number(item.target_days) || 7;
    hint.textContent = `${tDays}-day trial`;

    const startBtn = document.createElement("button");
    startBtn.type = "button";
    startBtn.className = "btn btn-primary btn-compact";
    startBtn.textContent = "Start 7-day test";
    startBtn.addEventListener("click", () => startCatalogExperiment(item));

    foot.append(hint, startBtn);
    card.append(badges);
    if (item.match_reason) {
      const matchRow = document.createElement("div");
      matchRow.className = "deal-match-row";
      const mb = document.createElement("span");
      mb.className = "badge badge-ok";
      mb.textContent = item.match_reason;
      matchRow.append(mb);
      card.append(matchRow);
    }
    card.append(h, rule);
    if (item.why_it_helps) card.append(why);
    card.append(foot);
    box.append(card);
  }
}

async function startCatalogExperiment(item) {
  try {
    await apiJson("/api/experiments", {
      method: "POST",
      body: JSON.stringify({
        catalog_key: item.key,
        start_date: localDateIso(),
        target_days: item.target_days || 7,
      }),
    });
    showToast(`Started "${item.title}"`);
    state.fullCatalogLoaded = false;
    await loadDashboard();
    await dealLabCards(false);
    switchTab("log");
  } catch (err) {
    showToast(err.message);
  }
}

async function loadFullCatalog() {
  if (state.fullCatalogLoaded) return;
  try {
    const data = await apiJson("/api/catalog/all");
    const box = $("full-catalog-list");
    box.replaceChildren();
    for (const item of data.items || []) {
      const row = document.createElement("div");
      row.className = "catalog-row";

      const left = document.createElement("div");
      const title = document.createElement("strong");
      title.textContent = item.title;
      const meta = document.createElement("div");
      meta.className = "muted tiny";
      const prefix = item.is_custom
        ? `[${item.source === "advisor" || item.source === "research" ? "Advisor" : "Custom"}] `
        : "";
      meta.textContent = `${prefix}${effortDisplay(item.effort)} · ${item.rule_text}`;
      left.append(title, meta);

      const right = document.createElement("div");
      right.className = "med-list-actions";
      if (item.user_status) {
        const b = document.createElement("span");
        b.className = experimentStatusBadgeClass(item.user_status);
        b.textContent = experimentStatusLabel(item.user_status);
        right.append(b);
      } else {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "btn btn-secondary btn-compact";
        btn.textContent = "Start";
        btn.addEventListener("click", () => startCatalogExperiment(item));
        right.append(btn);
      }
      if (item.is_custom && item.id) {
        if (state.pendingDeletes.ideas.has(item.id)) continue;
        const delBtn = document.createElement("button");
        delBtn.type = "button";
        delBtn.className = "btn btn-icon";
        delBtn.ariaLabel = `Remove ${item.title}`;
        delBtn.textContent = "×";
        delBtn.addEventListener("click", () => {
          state.pendingDeletes.ideas.add(item.id);
          row.remove();
          showToast(`Removed idea "${item.title}"`, {
            tone: "warm",
            onUndo: () => {
              state.pendingDeletes.ideas.delete(item.id);
              state.fullCatalogLoaded = false;
              loadFullCatalog();
            },
            onCommit: async () => {
              try {
                await fetch(`/api/catalog/ideas/${item.id}`, {
                  method: "DELETE",
                  credentials: "same-origin",
                  keepalive: true,
                });
                state.pendingDeletes.ideas.delete(item.id);
                state.fullCatalogLoaded = false;
                await loadFullCatalog();
                await dealLabCards(false);
              } catch (err) {
                state.pendingDeletes.ideas.delete(item.id);
                state.fullCatalogLoaded = false;
                await loadFullCatalog();
                showToast(err.message || "Failed to remove idea", { tone: "danger" });
              }
            },
          });
        });
        right.append(delBtn);
      }

      row.append(left, right);
      box.append(row);
    }
    state.fullCatalogLoaded = true;
  } catch {
    // ignore offline
  }
}

// ── Experiment Review Modal ──────────────────────────────────────────────────
function openVerdictDialog(exp) {
  state.verdictExpId = exp.id;
  state.verdictDraft = {
    helped: exp.verdict_helped || "",
    effort: exp.verdict_effort || "",
    status: exp.status === "shelved" || exp.status === "archived" ? exp.status : "playbook",
  };
  $("verdict-exp-name").textContent = exp.title;
  $("verdict-note").value = exp.verdict_note || "";

  const statsBox = $("verdict-stats-box");
  statsBox.replaceChildren();
  const line1 = document.createElement("div");
  line1.className = "tiny num";
  const doneN = Number(exp.cycle_done) || 0;
  const elapsedN = Number(exp.elapsed_days) || 1;
  line1.textContent = `${doneN} done ${doneN === 1 ? "day" : "days"} across ${elapsedN} ${elapsedN === 1 ? "day" : "days"} of trial.`;
  statsBox.append(line1);
  if (exp.impact?.sufficient) {
    const line2 = document.createElement("div");
    line2.className = "tiny muted num";
    line2.textContent = `Done days vs. other days — Focus: ${fmtScore(exp.impact.focus_on)} vs ${fmtScore(exp.impact.focus_off)} · Mood: ${fmtScore(exp.impact.mood_on)} vs ${fmtScore(exp.impact.mood_off)}.`;
    statsBox.append(line2);
  }

  syncVerdictUi();
  $("verdict-dialog").showModal();
}

function syncVerdictUi() {
  for (const row of document.querySelectorAll("#verdict-form [data-vfield]")) {
    const field = row.dataset.vfield;
    const cur = state.verdictDraft[field];
    for (const btn of row.querySelectorAll(".seg-btn")) {
      btn.setAttribute("aria-pressed", String(btn.dataset.value === cur));
    }
  }
}

async function submitVerdict(e) {
  e.preventDefault();
  if (!state.verdictExpId) return;
  try {
    await apiJson(`/api/experiments/${state.verdictExpId}`, {
      method: "PATCH",
      body: JSON.stringify({
        status: state.verdictDraft.status,
        verdict_helped: state.verdictDraft.helped,
        verdict_effort: state.verdictDraft.effort,
        verdict_note: $("verdict-note").value.trim(),
      }),
    });
    $("verdict-dialog").close();
    showToast("Saved");
    await loadDashboard();
  } catch (err) {
    showToast(err.message);
  }
}

async function quickUpdateExperiment(expId, updates) {
  try {
    await apiJson(`/api/experiments/${expId}`, {
      method: "PATCH",
      body: JSON.stringify(updates),
    });
    showToast("Updated");
    await loadDashboard();
  } catch (err) {
    showToast(err.message);
  }
}

// ── Tab 3: Patterns ──────────────────────────────────────────────────────────
async function jumpToDateOnLog(isoDate) {
  if (!isoDate) return;
  state.selectedDate = isoDate;
  if (hasActiveTimelineFilters()) {
    clearTimelineFilters({ closeBar: false });
  }
  switchTab("log");
  await loadDashboard();
  $("timeline-heading")?.scrollIntoView({ behavior: "smooth", block: "start" });
}

function renderCrashFingerprint(cfp) {
  const box = $("crash-fingerprint-box");
  if (!box) return;
  box.replaceChildren();
  if (!cfp?.has_signal) {
    box.hidden = true;
    return;
  }
  box.hidden = false;

  const head = document.createElement("div");
  head.className = "crash-fp-head";

  const topRow = document.createElement("div");
  topRow.className = "exp-meta-row";
  const badge = document.createElement("span");
  badge.className = "badge badge-warn";
  badge.textContent = "Crash / Wear-Off Fingerprint";
  topRow.append(badge);
  if (cfp.typical_clock_window) {
    const cw = document.createElement("span");
    cw.className = "badge num";
    cw.textContent = `Typical: ${cfp.typical_clock_window}`;
    topRow.append(cw);
  }
  if (cfp.typical_post_dose_window) {
    const pdw = document.createElement("span");
    pdw.className = "badge num";
    pdw.textContent = `${cfp.typical_post_dose_window} Post-Dose`;
    topRow.append(pdw);
  }
  const viewDropsBtn = document.createElement("button");
  viewDropsBtn.type = "button";
  viewDropsBtn.className = "inline-link-btn crash-fp-link";
  viewDropsBtn.textContent = `View ${cfp.drop_pulses} ${cfp.drop_pulses === 1 ? "entry" : "entries"} →`;
  viewDropsBtn.addEventListener("click", () => drillDownTimelineFromPatterns({ crash: true }));
  head.append(topRow, viewDropsBtn);
  box.append(head);

  if (cfp.summary) {
    const p = document.createElement("p");
    p.className = "crash-fp-summary";
    p.textContent = cfp.summary;
    box.append(p);
  }

  if (cfp.top_tags?.length) {
    const tagsWrap = document.createElement("div");
    tagsWrap.className = "crash-fp-tags-wrap";
    const lbl = document.createElement("div");
    lbl.className = "tiny muted";
    lbl.textContent = "Co-occurring tags";
    const tagsRow = document.createElement("div");
    tagsRow.className = "chip-row compact-chips";
    for (const t of cfp.top_tags) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "chip-btn chip-btn-xs num";
      btn.textContent = `${t.label} (${t.crash_pct}% vs ${t.baseline_pct}%)`;
      btn.title = `Filter timeline to crash/wear-off entries tagged "${t.label}"`;
      btn.addEventListener("click", () =>
        drillDownTimelineFromPatterns({ crash: true, tag: t.tag }),
      );
      tagsRow.append(btn);
    }
    tagsWrap.append(lbl, tagsRow);
    box.append(tagsWrap);
  }
}

function populateTrendOverlaySelect(experiments) {
  const sel = $("chart-exp-overlay-select");
  if (!sel) return;
  const eligible = (experiments || []).filter((e) => Array.isArray(e.done_dates) && e.done_dates.length > 0);
  const statusRank = { active: 0, playbook: 1, shelved: 2, archived: 3 };
  eligible.sort(
    (a, b) =>
      (statusRank[a.status] ?? 9) - (statusRank[b.status] ?? 9) ||
      (b.done_dates?.length || 0) - (a.done_dates?.length || 0),
  );

  sel.replaceChildren();
  const noneOpt = document.createElement("option");
  noneOpt.value = "";
  noneOpt.textContent = eligible.length ? "Overlay experiment…" : "No experiment check-ins yet";
  sel.append(noneOpt);

  for (const exp of eligible) {
    const opt = document.createElement("option");
    opt.value = exp.id;
    const prefix = exp.status === "active" ? "Active: " : "";
    opt.textContent = `${prefix}${exp.title} (${exp.done_dates.length}d)`;
    sel.append(opt);
  }
  sel.disabled = eligible.length === 0;

  if (state.overlayExperimentId && eligible.some((e) => e.id === state.overlayExperimentId)) {
    sel.value = state.overlayExperimentId;
  } else {
    state.overlayExperimentId = "";
    sel.value = "";
  }
}

function renderPatternsTab() {
  const analytics = state.dashboard?.analytics;
  if (!analytics) return;

  $("med-window-sub").textContent = `Last ${state.windowDays} days — comparing focus vs. mood and reported effects.`;
  $("trend-heading").textContent = `Last ${state.windowDays} Days`;

  const mw = analytics.mood_watch;
  $("mood-watch-banner").hidden = !mw?.active;
  if (mw?.active) $("mood-watch-text").textContent = mw.message;

  const energyToggle = $("chart-energy-toggle");
  if (energyToggle) {
    energyToggle.setAttribute("aria-pressed", String(state.showEnergySeries));
    energyToggle.textContent = state.showEnergySeries ? "✓ Energy line" : "+ Energy line";
  }

  renderMedComparison(analytics.med_comparison, analytics.series);

  // F2: Post-Dose Response Curve & Crash-Window Fingerprint
  renderCrashFingerprint(analytics.crash_fingerprint);
  renderPostDoseChart($("post-dose-chart-wrap"), analytics.post_dose_curve, {
    showEnergy: state.showEnergySeries,
    onSelectCrash: () => drillDownTimelineFromPatterns({ crash: true }),
  });

  // F6: Experiment overlay selector & crash markers on Trend chart
  populateTrendOverlaySelect(analytics.experiments);
  const overlayExp = state.overlayExperimentId
    ? (analytics.experiments || []).find((e) => e.id === state.overlayExperimentId) || null
    : null;
  renderTrendChart($("trend-chart-wrap"), analytics.series, state.windowDays, {
    showEnergy: state.showEnergySeries,
    onSelectDate: jumpToDateOnLog,
    overlayExperiment: overlayExp,
  });

  // Time of Day (F3 click-through)
  const todBox = $("tod-body");
  todBox.replaceChildren();
  const tod = analytics.time_of_day || {};
  const hasTod = ["morning", "afternoon", "evening"].some((k) => (tod[k]?.count || 0) > 0);
  if (!hasTod) {
    const p = document.createElement("p");
    p.className = "muted small-note";
    p.textContent = "Log entries across the day to see morning, afternoon, and evening averages.";
    todBox.append(p);
  } else {
    for (const [key, label] of [
      ["morning", "Morning"],
      ["afternoon", "Afternoon"],
      ["evening", "Evening"],
    ]) {
      const b = tod[key];
      if (!b || !b.count) continue;
      const row = document.createElement("button");
      row.type = "button";
      row.className = "signal-row signal-row-btn";
      row.title = `View ${label.toLowerCase()} entries in timeline`;
      row.addEventListener("click", () => drillDownTimelineFromPatterns({ timeOfDay: key }));
      const left = document.createElement("span");
      left.textContent = `${label} (${b.count})`;
      const rightWrap = document.createElement("span");
      rightWrap.className = "signal-row-right";
      const right = document.createElement("span");
      right.className = "muted num signal-metrics";
      right.textContent = `F ${fmtScore(b.focus)} · M ${fmtScore(b.mood)} · E ${fmtScore(b.energy)}`;
      const arrow = document.createElement("span");
      arrow.className = "signal-row-arrow";
      arrow.setAttribute("aria-hidden", "true");
      arrow.textContent = "→";
      rightWrap.append(right, arrow);
      row.append(left, rightWrap);
      todBox.append(row);
    }
  }

  // Activity breakdown (top 8 with "Show all (N)" expand toggle + F3 click-through)
  const actBox = $("activity-body");
  actBox.replaceChildren();
  const acts = analytics.activity_signals || [];
  if (!acts.length) {
    const p = document.createElement("p");
    p.className = "muted small-note";
    p.textContent = "Fill in 'Doing right now' when logging to compare focus and mood by activity.";
    actBox.append(p);
  } else {
    const visibleActs = state.showAllActivities ? acts : acts.slice(0, 8);
    for (const a of visibleActs) {
      const row = document.createElement("button");
      row.type = "button";
      row.className = "signal-row signal-row-btn";
      row.title = `View entries for "${a.activity}" in timeline`;
      row.addEventListener("click", () => drillDownTimelineFromPatterns({ activity: a.activity }));
      const left = document.createElement("span");
      left.textContent = `${a.activity} (${a.count})`;
      const rightWrap = document.createElement("span");
      rightWrap.className = "signal-row-right";
      const right = document.createElement("span");
      right.className = "muted num signal-metrics";
      right.textContent = `F ${fmtScore(a.focus)} · M ${fmtScore(a.mood)} · E ${fmtScore(a.energy)}`;
      const arrow = document.createElement("span");
      arrow.className = "signal-row-arrow";
      arrow.setAttribute("aria-hidden", "true");
      arrow.textContent = "→";
      rightWrap.append(right, arrow);
      row.append(left, rightWrap);
      actBox.append(row);
    }
    if (acts.length > 8) {
      const toggleBtn = document.createElement("button");
      toggleBtn.type = "button";
      toggleBtn.className = "btn btn-ghost btn-compact expand-list-btn";
      toggleBtn.setAttribute("aria-expanded", String(state.showAllActivities));
      toggleBtn.textContent = state.showAllActivities ? "Show top 8" : `Show all (${acts.length})`;
      toggleBtn.addEventListener("click", () => {
        state.showAllActivities = !state.showAllActivities;
        renderPatternsTab();
      });
      actBox.append(toggleBtn);
    }
  }

  // Context tag signals (top 8 with "Show all (N)" expand toggle + F3 click-through)
  const sigBox = $("signals-body");
  sigBox.replaceChildren();
  const sigs = analytics.context_signals || [];
  if (!sigs.length) {
    const p = document.createElement("p");
    p.className = "muted small-note";
    p.textContent = "Correlations appear once tags have 2+ days with and 2+ days without.";
    sigBox.append(p);
  } else {
    const visibleSigs = state.showAllSignals ? sigs : sigs.slice(0, 8);
    for (const s of visibleSigs) {
      const row = document.createElement("button");
      row.type = "button";
      row.className = "signal-row signal-row-btn";
      row.title = `View entries tagged "${s.label}" in timeline`;
      row.addEventListener("click", () => drillDownTimelineFromPatterns({ tag: s.tag }));
      const left = document.createElement("span");
      left.textContent = `${s.label} (${s.days_with}d)`;
      const rightWrap = document.createElement("span");
      rightWrap.className = "signal-row-right";
      const right = document.createElement("span");
      const parts = [];
      if (s.focus_delta != null && Math.abs(s.focus_delta) >= 0.1) {
        parts.push(`Focus ${fmtDelta(s.focus_delta)}`);
      }
      if (s.mood_delta != null && Math.abs(s.mood_delta) >= 0.1) {
        parts.push(`Mood ${fmtDelta(s.mood_delta)}`);
      }
      right.textContent = parts.join(" · ") || "Neutral";
      const mainDelta = (s.mood_delta || 0) + (s.focus_delta || 0);
      if (mainDelta > 0.15) right.className = "delta-pos num signal-metrics";
      else if (mainDelta < -0.15) right.className = "delta-neg num signal-metrics";
      else right.className = "muted num signal-metrics";
      const arrow = document.createElement("span");
      arrow.className = "signal-row-arrow";
      arrow.setAttribute("aria-hidden", "true");
      arrow.textContent = "→";
      rightWrap.append(right, arrow);
      row.append(left, rightWrap);
      sigBox.append(row);
    }
    if (sigs.length > 8) {
      const toggleBtn = document.createElement("button");
      toggleBtn.type = "button";
      toggleBtn.className = "btn btn-ghost btn-compact expand-list-btn";
      toggleBtn.setAttribute("aria-expanded", String(state.showAllSignals));
      toggleBtn.textContent = state.showAllSignals ? "Show top 8" : `Show all (${sigs.length})`;
      toggleBtn.addEventListener("click", () => {
        state.showAllSignals = !state.showAllSignals;
        renderPatternsTab();
      });
      sigBox.append(toggleBtn);
    }
  }
}

function renderMedAdherenceStrips(byMedication, series) {
  if (!Array.isArray(byMedication) || !byMedication.length || !Array.isArray(series) || !series.length) {
    return null;
  }
  const wrap = document.createElement("div");
  wrap.className = "adherence-section";

  const subH = document.createElement("div");
  subH.className = "med-subhead";
  subH.style.margin = "0.2rem 0 0";
  subH.textContent = `Adherence strips (last ${series.length}d · click any day)`;
  wrap.append(subH);

  for (const bm of byMedication) {
    const medNameLower = String(bm.med_name || "").toLowerCase();
    const row = document.createElement("div");
    row.className = "adherence-row";

    const takenCount = series.filter((pt) =>
      (pt.med_names_taken || []).some((n) => String(n).toLowerCase() === medNameLower),
    ).length;
    const pct = Math.round((100 * takenCount) / Math.max(1, series.length));

    const head = document.createElement("div");
    head.className = "adherence-head";
    const nameEl = document.createElement("strong");
    nameEl.textContent = bm.med_name;
    const statEl = document.createElement("span");
    statEl.className = "muted num";
    statEl.textContent = `${takenCount}/${series.length}d · ${pct}%`;
    head.append(nameEl, statEl);

    const strip = document.createElement("div");
    strip.className = "adherence-strip";
    strip.setAttribute("role", "group");
    strip.setAttribute("aria-label", `${bm.med_name} adherence across last ${series.length} days`);

    for (const pt of series) {
      const isTaken = (pt.med_names_taken || []).some((n) => String(n).toLowerCase() === medNameLower);
      const isSkipped =
        !isTaken &&
        (pt.skipped_med_names || []).some((n) => String(n).toLowerCase() === medNameLower);
      const cell = document.createElement("button");
      cell.type = "button";
      cell.className = `adherence-cell ${isTaken ? "is-taken" : isSkipped ? "is-skipped" : "is-empty"}`;
      const statusLbl = isTaken ? "Took" : isSkipped ? "Skipped" : "Unlogged";
      cell.title = `${prettyShortDate(pt.date)} — ${bm.med_name}: ${statusLbl}`;
      cell.setAttribute("aria-label", `${prettyShortDate(pt.date)}, ${bm.med_name}: ${statusLbl}. Open day's entries.`);
      cell.addEventListener("click", () => jumpToDateOnLog(pt.date));
      strip.append(cell);
    }

    row.append(head, strip);
    wrap.append(row);
  }
  return wrap;
}

function renderMedComparison(mc, series = []) {
  const box = $("med-compare-body");
  box.replaceChildren();
  const headingEl = $("med-compare-heading");
  const isMulti = Boolean(mc?.multi_med || (mc?.by_medication?.length || 0) >= 2);
  if (headingEl) {
    headingEl.textContent = isMulti ? "Medications & Combinations" : "Meds vs. No-Med Days";
  }

  if (!mc || (mc.med.days === 0 && mc.no_med.days === 0 && !(mc.by_medication?.length))) {
    const p = document.createElement("p");
    p.className = "muted small-note";
    p.textContent = "Log medication taps (Took / Skipped) to compare focus and mood with vs. without each medication.";
    box.append(p);
    return;
  }

  if (isMulti && mc.by_medication?.length) {
    const grid = document.createElement("div");
    grid.className = "med-grid";

    for (const bm of mc.by_medication) {
      const card = document.createElement("div");
      card.className = "stat-box";

      const head = document.createElement("div");
      head.className = "med-stat-head";
      const h = document.createElement("h3");
      h.textContent = bm.med_name;
      head.append(h);
      if (bm.med_type_label || bm.med_type) {
        const pill = document.createElement("span");
        pill.className = "badge med-type-pill";
        pill.textContent = MED_TYPE_TEXT[bm.med_type] || bm.med_type_label || titleCaseLabel(bm.med_type);
        head.append(pill);
      }
      card.append(head);

      const subParts = [`Taken ${bm.days_taken ?? bm.days}d`];
      if (bm.days_skipped) subParts.push(`Skipped ${bm.days_skipped}d`);
      else if (bm.without?.days) subParts.push(`Without ${bm.without.days}d`);
      if (bm.wearing_off_count) subParts.push(`${bm.wearing_off_count} wear-off`);
      if (bm.crash_count) subParts.push(`${bm.crash_count} crash`);
      if (bm.avg_hours_to_drop != null) subParts.push(`~${bm.avg_hours_to_drop}h duration`);
      const sub = document.createElement("p");
      sub.className = "med-stat-sub";
      sub.textContent = subParts.join(" · ");
      card.append(sub);

      const withB = bm.with || bm;
      const withoutB = bm.without || { days: 0 };
      const hasCompare = (withoutB.days || 0) > 0;

      for (const [mLabel, key] of [
        ["Focus", "focus"],
        ["Mood", "mood"],
        ["Energy", "energy"],
      ]) {
        const wVal = withB[key];
        const oVal = withoutB[key];
        const r = document.createElement("div");
        r.className = "metric-row";
        const k = document.createElement("span");
        k.className = "muted";
        k.textContent = mLabel;

        const v = document.createElement("span");
        v.className = "metric-compare";
        if (hasCompare) {
          const strong = document.createElement("strong");
          strong.textContent = fmtScore(wVal);
          const vs = document.createElement("span");
          vs.className = "muted tiny";
          vs.textContent = `vs ${fmtScore(oVal)}`;
          v.append(strong, vs);
          if (wVal != null && oVal != null) {
            const delta = Math.round((wVal - oVal) * 100) / 100;
            if (Math.abs(delta) >= 0.1) {
              const dEl = document.createElement("span");
              dEl.className = `tiny ${delta > 0 ? "delta-pos" : "delta-neg"}`;
              dEl.textContent = fmtDelta(delta);
              v.append(dEl);
            }
          }
        } else {
          const strong = document.createElement("strong");
          strong.textContent = wVal != null ? `${fmtScore(wVal)} / 3` : "—";
          v.append(strong);
        }
        r.append(k, v);
        card.append(r);
      }
      grid.append(card);
    }
    box.append(grid);

    if (mc.combinations?.length >= 2) {
      const subH = document.createElement("div");
      subH.className = "med-subhead";
      subH.textContent = "Daily combinations";
      box.append(subH);

      const comboWrap = document.createElement("div");
      comboWrap.className = "stack-xs";
      for (const combo of mc.combinations) {
        const row = document.createElement("div");
        row.className = "signal-row";
        const left = document.createElement("span");
        left.textContent = `${combo.label} (${combo.days}d)`;
        const right = document.createElement("span");
        right.className = "muted num signal-metrics";
        right.textContent = `F ${fmtScore(combo.focus)} · M ${fmtScore(combo.mood)} · E ${fmtScore(combo.energy)}`;
        row.append(left, right);
        comboWrap.append(row);
      }
      box.append(comboWrap);
    }
  } else {
    const grid = document.createElement("div");
    grid.className = "med-grid";

    for (const [label, bucket] of [
      [`Med days (${mc.med.days})`, mc.med],
      [`No-med days (${mc.no_med.days})`, mc.no_med],
    ]) {
      const card = document.createElement("div");
      card.className = "stat-box";
      const h = document.createElement("h3");
      h.textContent = label;
      card.append(h);
      for (const [mLabel, val] of [
        ["Focus", bucket.focus],
        ["Mood", bucket.mood],
        ["Energy", bucket.energy],
      ]) {
        const r = document.createElement("div");
        r.className = "metric-row";
        const k = document.createElement("span");
        k.className = "muted";
        k.textContent = mLabel;
        const v = document.createElement("strong");
        v.textContent = val != null ? `${fmtScore(val)} / 3` : "—";
        r.append(k, v);
        card.append(r);
      }
      grid.append(card);
    }
    box.append(grid);

    if (mc.by_medication?.length) {
      const perMed = document.createElement("div");
      perMed.className = "stack-xs";
      perMed.style.marginTop = "0.7rem";
      for (const bm of mc.by_medication) {
        const row = document.createElement("div");
        row.className = "signal-row";
        const left = document.createElement("span");
        const countBits = [`${bm.days_taken ?? bm.days}d`];
        if (bm.days_skipped) countBits.push(`${bm.days_skipped} skipped`);
        left.textContent = `${bm.med_name} (${countBits.join(", ")})`;
        const right = document.createElement("span");
        right.className = "muted num signal-metrics";
        right.textContent = `F ${fmtScore(bm.focus)} · M ${fmtScore(bm.mood)} · E ${fmtScore(bm.energy)}`;
        row.append(left, right);
        perMed.append(row);
      }
      box.append(perMed);
    }
  }

  // F6: Per-Medication clickable adherence strips
  const adherenceEl = renderMedAdherenceStrips(mc.by_medication, series);
  if (adherenceEl) box.append(adherenceEl);

  if (mc.top_feel_tags?.length) {
    const subH = document.createElement("div");
    subH.className = "med-subhead";
    subH.textContent = "Reported effects";
    box.append(subH);

    const wrap = document.createElement("div");
    wrap.className = "chip-row compact-chips";
    for (const t of mc.top_feel_tags) {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "chip-btn chip-btn-xs";
      b.textContent = `${t.label} (${t.count}×)`;
      b.title = `View entries tagged "${t.label}" in timeline`;
      b.addEventListener("click", () =>
        drillDownTimelineFromPatterns(t.tag === "crash" ? { crash: true } : { tag: t.tag }),
      );
      wrap.append(b);
    }
    box.append(wrap);
  }

  const insightRows = [];
  if (mc.avg_hours_to_drop != null) {
    insightRows.push({
      label: "Avg dose → wear-off / crash",
      value: `${Number(mc.avg_hours_to_drop).toFixed(1)} hrs`,
      tone: "",
    });
  }
  if (mc.med_protein_split?.sufficient) {
    const wp = mc.med_protein_split.with_protein;
    const np = mc.med_protein_split.without_protein;
    const fDiff = wp.focus != null && np.focus != null ? wp.focus - np.focus : 0;
    const mDiff = wp.mood != null && np.mood != null ? wp.mood - np.mood : 0;
    insightRows.push({
      label: `Med + protein (${wp.days}d vs ${np.days}d)`,
      value: `Focus ${fmtScore(wp.focus)} vs ${fmtScore(np.focus)} · Mood ${fmtScore(wp.mood)} vs ${fmtScore(np.mood)}`,
      tone: fDiff + mDiff > 0.2 ? "pos" : fDiff + mDiff < -0.2 ? "neg" : "",
    });
  }
  if (mc.med_caffeine_split?.sufficient) {
    const wc = mc.med_caffeine_split.with_caffeine;
    const nc = mc.med_caffeine_split.without_caffeine;
    const mDiff = wc.mood != null && nc.mood != null ? wc.mood - nc.mood : 0;
    insightRows.push({
      label: `Med + caffeine (${wc.days}d vs ${nc.days}d)`,
      value: `Mood ${fmtScore(wc.mood)} vs ${fmtScore(nc.mood)} · Energy ${fmtScore(wc.energy)} vs ${fmtScore(nc.energy)}`,
      tone: mDiff < -0.15 ? "neg" : mDiff > 0.15 ? "pos" : "",
    });
  }
  if (insightRows.length) {
    const subH = document.createElement("div");
    subH.className = "med-subhead";
    subH.textContent = "Timing & co-factor notes";
    box.append(subH);

    const list = document.createElement("div");
    list.className = "med-insights-list";
    for (const item of insightRows) {
      const r = document.createElement("div");
      r.className = "med-insight-row";
      const l = document.createElement("span");
      l.className = "med-insight-label";
      l.textContent = item.label;
      const v = document.createElement("span");
      v.className =
        item.tone === "pos"
          ? "num delta-pos"
          : item.tone === "neg"
            ? "num delta-neg"
            : "num muted";
      v.textContent = item.value;
      r.append(l, v);
      list.append(r);
    }
    box.append(list);
  }
}

// ── Tab 4: Meds, Tags & Profile ──────────────────────────────────────────────
function renderSetupTab() {
  const sugBox = $("tag-suggestions-box");
  const sugRow = $("tag-suggestions-row");
  sugRow.replaceChildren();
  if (state.tagSuggestions.length) {
    sugBox.hidden = false;
    for (const sug of state.tagSuggestions) {
      const pill = document.createElement("span");
      pill.className = "suggestion-pill";

      const addBtn = document.createElement("button");
      addBtn.type = "button";
      addBtn.className = "suggestion-add-btn";
      addBtn.textContent = `+ ${sug.label} (${sug.count}×)`;
      addBtn.title = `Seen ${sug.count} times in your ${sug.source} — click to add as 1-tap tag`;
      addBtn.addEventListener("click", async () => {
        try {
          await apiJson("/api/tags", {
            method: "POST",
            body: JSON.stringify({ label: sug.label, slug: sug.slug, category: "context" }),
          });
          showToast(`Added tag "${sug.label}"`, { tone: "ok" });
          await loadDashboard();
        } catch (err) {
          showToast(err.message, { tone: "danger" });
        }
      });

      const dismissBtn = document.createElement("button");
      dismissBtn.type = "button";
      dismissBtn.className = "suggestion-dismiss-btn";
      dismissBtn.ariaLabel = `Dismiss suggestion ${sug.label}`;
      dismissBtn.title = "Dismiss suggestion";
      dismissBtn.textContent = "×";
      dismissBtn.addEventListener("click", async () => {
        try {
          await apiJson(`/api/tags/suggestions/${encodeURIComponent(sug.slug)}/dismiss`, {
            method: "POST",
          });
          await loadDashboard();
          showToast(`Dismissed "${sug.label}"`, {
            onUndo: async () => {
              await apiJson(`/api/tags/suggestions/${encodeURIComponent(sug.slug)}/dismiss`, {
                method: "DELETE",
              });
              await loadDashboard();
            },
          });
        } catch (err) {
          showToast(err.message, { tone: "danger" });
        }
      });

      pill.append(addBtn, dismissBtn);
      sugRow.append(pill);
    }
  } else {
    sugBox.hidden = true;
  }

  const list = $("manage-tags-list");
  list.replaceChildren();
  for (const tag of state.userTags || []) {
    if (state.pendingDeletes.tags.has(tag.slug)) continue;
    const pill = document.createElement("span");
    pill.className = "removable-chip";
    const lbl = document.createElement("span");
    lbl.textContent = tag.label;
    const x = document.createElement("button");
    x.type = "button";
    x.className = "chip-x";
    x.ariaLabel = `Remove ${tag.label}`;
    x.textContent = "×";
    x.addEventListener("click", () => {
      state.pendingDeletes.tags.add(tag.slug);
      renderSetupTab();
      renderPulseTagsRow();
      showToast(`Removed tag "${tag.label}"`, {
        tone: "warm",
        onUndo: () => {
          state.pendingDeletes.tags.delete(tag.slug);
          renderSetupTab();
          renderPulseTagsRow();
        },
        onCommit: async () => {
          try {
            await fetch(`/api/tags/${encodeURIComponent(tag.slug)}`, {
              method: "DELETE",
              credentials: "same-origin",
              keepalive: true,
            });
            state.pendingDeletes.tags.delete(tag.slug);
            await loadDashboard();
          } catch (err) {
            state.pendingDeletes.tags.delete(tag.slug);
            renderSetupTab();
            renderPulseTagsRow();
            showToast(err.message || "Failed to remove tag", { tone: "danger" });
          }
        },
      });
    });
    pill.append(lbl, x);
    list.append(pill);
  }
  $("restore-tags-btn").hidden = !state.hasHiddenDefaults;

  // Medications list
  const box = $("meds-list");
  box.replaceChildren();
  const visibleMeds = (state.medications || []).filter((m) => !state.pendingDeletes.meds.has(m.id));
  if (!visibleMeds.length) {
    const p = document.createElement("p");
    p.className = "muted small-note";
    p.textContent = "No medications added yet. Add any prescription or supplement below to tag entries by name.";
    box.append(p);
    return;
  }

  for (const med of visibleMeds) {
    const isActive = Number(med.active) === 1;
    const row = document.createElement("div");
    row.className = `med-list-row ${isActive ? "" : "inactive"}`.trim();

    const info = document.createElement("div");
    const title = document.createElement("strong");
    title.textContent = medDisplayName(med);
    const meta = document.createElement("div");
    meta.className = "muted tiny";
    const typeLabel = MED_TYPE_TEXT[med.med_type] || med.med_type;
    meta.textContent = [typeLabel, isActive ? "Active" : "Paused", med.notes].filter(Boolean).join(" · ");
    info.append(title, meta);

    const actions = document.createElement("div");
    actions.className = "med-list-actions";

    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "btn btn-ghost btn-compact";
    editBtn.textContent = "Edit";
    editBtn.addEventListener("click", () => openEditMedDialog(med));

    const toggleBtn = document.createElement("button");
    toggleBtn.type = "button";
    toggleBtn.className = "btn btn-ghost btn-compact";
    toggleBtn.textContent = isActive ? "Pause" : "Resume";
    toggleBtn.addEventListener("click", async () => {
      try {
        await apiJson(`/api/medications/${med.id}`, {
          method: "PATCH",
          body: JSON.stringify({ active: !isActive }),
        });
        await loadDashboard();
      } catch (err) {
        showToast(err.message, { tone: "danger" });
      }
    });

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn btn-icon";
    delBtn.ariaLabel = `Delete ${med.name}`;
    delBtn.textContent = "×";
    delBtn.addEventListener("click", () => {
      state.pendingDeletes.meds.add(med.id);
      renderSetupTab();
      renderPulseMedControls();
      showToast(`Removed "${medDisplayName(med)}"`, {
        tone: "warm",
        onUndo: () => {
          state.pendingDeletes.meds.delete(med.id);
          renderSetupTab();
          renderPulseMedControls();
        },
        onCommit: async () => {
          try {
            await fetch(`/api/medications/${med.id}`, {
              method: "DELETE",
              credentials: "same-origin",
              keepalive: true,
            });
            state.pendingDeletes.meds.delete(med.id);
            await loadDashboard();
          } catch (err) {
            state.pendingDeletes.meds.delete(med.id);
            renderSetupTab();
            renderPulseMedControls();
            showToast(err.message || "Failed to delete medication", { tone: "danger" });
          }
        },
      });
    });

    actions.append(editBtn, toggleBtn, delBtn);
    row.append(info, actions);
    box.append(row);
  }
}

function openEditMedDialog(med) {
  state.editMedId = med.id;
  $("edit-med-name").value = med.name || "";
  $("edit-med-dose").value = med.dose || "";
  $("edit-med-type").value = normalizeMedTypeForSelect(med.med_type);
  $("edit-med-notes").value = med.notes || "";
  $("edit-med-dialog").showModal();
}

async function submitEditMed(e) {
  e.preventDefault();
  if (!state.editMedId) return;
  const name = $("edit-med-name").value.trim();
  if (!name) return;
  try {
    await apiJson(`/api/medications/${state.editMedId}`, {
      method: "PATCH",
      body: JSON.stringify({
        name,
        dose: $("edit-med-dose").value.trim(),
        med_type: $("edit-med-type").value,
        notes: $("edit-med-notes").value.trim(),
      }),
    });
    $("edit-med-dialog").close("");
    showToast(`Updated "${name}"`, { tone: "ok" });
    await loadDashboard();
  } catch (err) {
    showToast(err.message, { tone: "danger" });
  }
}

// ── Data Export (§5.10) ──────────────────────────────────────────────────────
async function downloadExport(format) {
  try {
    const resp = await fetch(`/api/export?format=${encodeURIComponent(format)}`, {
      credentials: "same-origin",
    });
    if (!resp.ok) {
      const data = await resp.json().catch(() => ({}));
      throw new Error(data.detail || `Export failed (${resp.status})`);
    }
    const blob = await resp.blob();
    const disp = resp.headers.get("Content-Disposition") || "";
    const match = disp.match(/filename="([^"]+)"/);
    const filename = match ? match[1] : `focus-export-${localDateIso()}.${format}`;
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
    showToast(err.message || "Export failed", { tone: "danger" });
  }
}

// ── Tab 5: Doctor Summary ────────────────────────────────────────────────────
async function loadDoctorSummary() {
  const target = $("summary-rendered");
  target.textContent = "Building summary...";
  try {
    const data = await apiJson(
      `/api/summary/prescriber?today=${encodeURIComponent(localDateIso())}&window_days=${state.windowDays}`,
    );
    state.summaryMarkdown = data.markdown || "";
    renderMarkdown(target, state.summaryMarkdown);
  } catch (err) {
    target.textContent = err.message;
  }
}

// ── AI Advisor: Zero-Leak Proposal Sanitizer & Streaming Ergonomics ──────────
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
  const disable = () => { autoScroll = false; };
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
        (turnEl.getBoundingClientRect().top - scrollerEl.getBoundingClientRect().top) - 12;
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

function friendlyToolLabel(step) {
  const raw = String(step?.tool || "").toLowerCase();
  const detail = String(step?.detail || "").toLowerCase();
  if (raw.includes("python") || detail.includes("python") || raw.includes("command") || raw.includes("bash") || raw.includes("shell")) {
    return "Running log analysis...";
  }
  if (raw.includes("read") || raw.includes("view") || detail.includes("focus_snapshot")) {
    return "Reading your log snapshot...";
  }
  if (raw.includes("grep") || raw.includes("search") || raw.includes("find")) {
    return "Searching logged entries...";
  }
  if (raw.includes("write") || raw.includes("edit")) {
    return "Preparing analysis script...";
  }
  return "Inspecting your focus data...";
}

function buildStepsDetails(steps, { open = false } = {}) {
  const details = document.createElement("details");
  details.className = "advisor-steps";
  details.open = Boolean(open);
  const summary = document.createElement("summary");
  summary.textContent = `Analysis steps (${steps.length})`;
  const ul = document.createElement("ul");
  for (const st of steps) {
    const li = document.createElement("li");
    const lbl = document.createElement("span");
    lbl.textContent = friendlyToolLabel(st).replace(/\.\.\.$/, "");
    const dur = document.createElement("span");
    dur.className = "num";
    dur.textContent = st.duration ? `${st.duration}s` : st.state === "DONE" ? "done" : "...";
    li.append(lbl, dur);
    ul.append(li);
  }
  details.append(summary, ul);
  return details;
}

function buildPendingProposalCard(count, titles) {
  const card = document.createElement("div");
  card.className = "proposal-card proposal-pending";
  const head = document.createElement("div");
  head.className = "proposal-pending-head";
  const dot = document.createElement("span");
  dot.className = "pulse-dot";
  dot.setAttribute("aria-hidden", "true");
  const strong = document.createElement("strong");
  strong.textContent = count > 1 ? `Preparing ${count} 1-click proposals...` : "Preparing 1-click proposal...";
  head.append(dot, strong);
  card.append(head);

  const sub = document.createElement("p");
  sub.textContent = titles?.length
    ? titles.join(" · ")
    : "Structuring action card for your review...";
  card.append(sub);
  return card;
}

function appendMalformedProposals(container, blocks) {
  for (const raw of blocks || []) {
    const details = document.createElement("details");
    details.className = "proposal-malformed";
    const summary = document.createElement("summary");
    summary.textContent = "Unparsed proposal block (click to inspect)";
    const pre = document.createElement("pre");
    const code = document.createElement("code");
    code.textContent = raw;
    pre.append(code);
    details.append(summary, pre);
    container.append(details);
  }
}

// ── AI Advisor Sidebar (Threads, SSE Streaming, Proposal Cards) ──────────────
let _advisorThreadsInFlight = null;

async function loadAdvisorThreads() {
  if (_advisorThreadsInFlight) return _advisorThreadsInFlight;
  _advisorThreadsInFlight = (async () => {
    try {
      const res = await apiJson("/api/advisor/threads");
      state.advisorThreads = res.threads || [];
      if (!state.advisorThreads.length) {
        const created = await apiJson("/api/advisor/threads", {
          method: "POST",
          body: JSON.stringify({ title: "Advisor" }),
        });
        state.advisorThreads = [created.thread];
      }
      if (!state.activeThreadId || !state.advisorThreads.some((t) => t.id === state.activeThreadId)) {
        state.activeThreadId = state.advisorThreads[0].id;
      }
      renderThreadSelect();
      await loadAdvisorThread(state.activeThreadId);
    } catch (err) {
      $("advisor-status").textContent = err.message;
    } finally {
      _advisorThreadsInFlight = null;
    }
  })();
  return _advisorThreadsInFlight;
}

function renderThreadSelect() {
  const sel = $("chat-thread-select");
  sel.replaceChildren();
  const visibleThreads = (state.advisorThreads || []).filter(
    (th) => !state.pendingDeletes.threads.has(th.id),
  );
  for (const th of visibleThreads) {
    const opt = document.createElement("option");
    opt.value = th.id;
    opt.textContent = th.title || "Advisor";
    if (th.id === state.activeThreadId) opt.selected = true;
    sel.append(opt);
  }
  $("chat-delete-thread-btn").hidden = visibleThreads.length <= 1;
}

function buildChatActionBar({ cleanMarkdown = "", model = "", retryPrompt = "" } = {}) {
  const bar = document.createElement("div");
  bar.className = "chat-actions";

  if (cleanMarkdown) {
    const copyBtn = document.createElement("button");
    copyBtn.type = "button";
    copyBtn.className = "chat-action-btn";
    copyBtn.textContent = "Copy";
    copyBtn.addEventListener("click", async () => {
      const ok = await copyTextToClipboard(cleanMarkdown);
      if (!ok) {
        showToast("Could not copy automatically", { tone: "warm" });
        return;
      }
      copyBtn.textContent = "Copied ✓";
      announceToast("Copied response to clipboard", false);
      window.setTimeout(() => {
        copyBtn.textContent = "Copy";
      }, 1600);
    });
    bar.append(copyBtn);
  }

  if (retryPrompt) {
    const retryBtn = document.createElement("button");
    retryBtn.type = "button";
    retryBtn.className = "chat-action-btn";
    retryBtn.textContent = "Retry";
    retryBtn.disabled = state.advisorStreaming;
    retryBtn.addEventListener("click", () => {
      if (!state.advisorStreaming) sendAdvisorMessage(retryPrompt);
    });
    bar.append(retryBtn);
  }

  if (model) {
    const pill = document.createElement("span");
    pill.className = "badge chat-model-pill";
    pill.textContent = model;
    bar.append(pill);
  }

  return bar;
}

function buildProposalPreview(pr) {
  const p = pr.payload || {};
  const rows = [];
  if (pr.action_type === "add_context_tag") {
    const list = Array.isArray(p.tags) ? p.tags : [p];
    const labels = list
      .map((item) =>
        typeof item === "string"
          ? item
          : `${item.label || item.tag || item.slug || pr.title} (${item.category === "feel" ? "Med effect" : "Context"})`,
      )
      .filter(Boolean);
    if (labels.length) rows.push(["Tags", labels.join(", ")]);
  } else if (pr.action_type === "add_catalog_idea" || pr.action_type === "start_experiment") {
    if (p.rule_text) rows.push(["Rule", p.rule_text]);
    const meta = [
      p.goal ? `Area: ${p.goal}` : "",
      p.effort || p.lift ? effortDisplay(p.effort || p.lift) : "",
      p.target_days ? `${p.target_days}d trial` : "7d trial",
    ].filter(Boolean);
    if (meta.length) rows.push(["Setup", meta.join(" · ")]);
    if (p.why_it_helps) rows.push(["Why", p.why_it_helps]);
  } else if (
    pr.action_type === "graduate_experiment" ||
    pr.action_type === "shelve_experiment" ||
    pr.action_type === "archive_experiment"
  ) {
    const targetExp = (state.dashboard?.analytics?.experiments || []).find((e) => e.id === p.experiment_id);
    rows.push(["Experiment", targetExp ? targetExp.title : p.experiment_id || pr.title]);
    const nextStatus =
      pr.action_type === "graduate_experiment"
        ? "Playbook"
        : pr.action_type === "shelve_experiment"
          ? "Shelved"
          : "Archived";
    rows.push(["Status", nextStatus]);
    if (p.verdict_note) rows.push(["Note", p.verdict_note]);
  }

  const wrap = document.createElement("div");
  if (rows.length) {
    const box = document.createElement("div");
    box.className = "proposal-preview";
    for (const [k, v] of rows) {
      const r = document.createElement("div");
      r.className = "proposal-preview-row";
      const ks = document.createElement("span");
      ks.className = "proposal-preview-key";
      ks.textContent = `${k}:`;
      const vs = document.createElement("span");
      vs.textContent = String(v);
      r.append(ks, vs);
      box.append(r);
    }
    wrap.append(box);
  }

  if (Object.keys(p).length > 0) {
    const details = document.createElement("details");
    details.className = "proposal-payload-details";
    const summary = document.createElement("summary");
    summary.textContent = "Inspect payload";
    const pre = document.createElement("pre");
    const code = document.createElement("code");
    code.textContent = JSON.stringify(p, null, 2);
    pre.append(code);
    details.append(summary, pre);
    wrap.append(details);
  }
  return wrap;
}

function appendProposalsWithBulkBar(container, proposals) {
  if (!proposals || !proposals.length) return;
  const pending = proposals.filter((p) => p.status !== "applied" && p.status !== "dismissed");
  if (pending.length >= 2) {
    const bar = document.createElement("div");
    bar.className = "proposal-bulk-bar";
    const lbl = document.createElement("strong");
    lbl.textContent = `${pending.length} pending proposals`;

    const btns = document.createElement("div");
    btns.className = "proposal-actions";
    btns.style.marginTop = "0";

    const applyAllBtn = document.createElement("button");
    applyAllBtn.type = "button";
    applyAllBtn.className = "btn btn-primary btn-compact";
    applyAllBtn.textContent = `Apply All (${pending.length})`;

    const dismissAllBtn = document.createElement("button");
    dismissAllBtn.type = "button";
    dismissAllBtn.className = "btn btn-ghost btn-compact";
    dismissAllBtn.textContent = "Dismiss All";

    applyAllBtn.addEventListener("click", async () => {
      applyAllBtn.disabled = true;
      dismissAllBtn.disabled = true;
      applyAllBtn.textContent = "Applying...";
      let appliedCount = 0;
      let needsDeal = false;
      try {
        for (const pr of pending) {
          await apiJson(`/api/advisor/proposals/${pr.id}/apply`, { method: "POST" });
          appliedCount += 1;
          if (pr.action_type === "add_catalog_idea") needsDeal = true;
        }
        state.fullCatalogLoaded = false;
        showToast(`Applied ${appliedCount} proposals`, { tone: "ok" });
        await loadAdvisorThread(state.activeThreadId);
        await loadDashboard();
        if (needsDeal) await dealLabCards(false);
      } catch (err) {
        showToast(err.message || "Some proposals failed to apply", { tone: "danger" });
        await loadAdvisorThread(state.activeThreadId);
        await loadDashboard();
      }
    });

    dismissAllBtn.addEventListener("click", async () => {
      applyAllBtn.disabled = true;
      dismissAllBtn.disabled = true;
      dismissAllBtn.textContent = "Dismissing...";
      try {
        for (const pr of pending) {
          await apiJson(`/api/advisor/proposals/${pr.id}/dismiss`, { method: "POST" });
        }
        showToast("Dismissed all proposals");
        await loadAdvisorThread(state.activeThreadId);
      } catch (err) {
        applyAllBtn.disabled = false;
        dismissAllBtn.disabled = false;
        dismissAllBtn.textContent = "Dismiss All";
        showToast(err.message || "Failed to dismiss proposals", { tone: "danger" });
      }
    });

    btns.append(applyAllBtn, dismissAllBtn);
    bar.append(lbl, btns);
    container.append(bar);
  }

  for (const pr of proposals) {
    container.append(buildProposalCard(pr));
  }
}

async function loadAdvisorThread(threadId) {
  state.activeThreadId = threadId;
  const res = await apiJson(`/api/advisor/threads/${threadId}`);
  const box = $("advisor-messages");
  box.replaceChildren();
  const msgs = res.messages || [];
  const proposals = res.proposals || [];
  const propsByMsg = new Map();
  for (const p of proposals) {
    const arr = propsByMsg.get(p.message_id) || [];
    arr.push(p);
    propsByMsg.set(p.message_id, arr);
  }

  if (!msgs.length) {
    const welcome = document.createElement("div");
    welcome.className = "coach-msg assistant";
    welcome.textContent =
      "Ask a question about your timestamped entries, medication timing, activities, or experiments. Analysis runs Python on your logs and can propose new context tags or Lab interventions.";
    box.append(welcome);
    return;
  }

  let lastAssistantIdx = -1;
  msgs.forEach((m, idx) => {
    if (m.role === "assistant") lastAssistantIdx = idx;
  });

  let lastUserPrompt = "";
  msgs.forEach((m, idx) => {
    const el = document.createElement("div");
    el.className = `coach-msg ${m.role}`;
    if (m.role === "assistant") {
      if (Array.isArray(m.steps) && m.steps.length) {
        el.append(buildStepsDetails(m.steps, { open: false }));
      }
      const proseEl = document.createElement("div");
      proseEl.className = "prose";
      const sanitized = sanitizeStreamingProposals(m.content || "", "focus-proposal", { isFinal: true });
      renderMarkdown(proseEl, sanitized.text);
      el.append(proseEl);
      appendMalformedProposals(el, sanitized.malformedBlocks);
      appendProposalsWithBulkBar(el, propsByMsg.get(m.id) || []);
      el.append(
        buildChatActionBar({
          cleanMarkdown: sanitized.text,
          model: m.model || "",
          retryPrompt: idx === lastAssistantIdx ? lastUserPrompt : "",
        }),
      );
    } else {
      lastUserPrompt = m.content || "";
      el.textContent = m.content;
    }
    box.append(el);
  });
  box.scrollTop = box.scrollHeight;
}

function proposalActionLabel(actionType) {
  if (actionType === "add_context_tag") return "Add tag";
  if (actionType === "add_catalog_idea") return "Add to Lab deck";
  if (actionType === "start_experiment") return "Start 7-day test";
  if (actionType === "graduate_experiment") return "Move to Playbook";
  if (actionType === "shelve_experiment") return "Shelve for later";
  if (actionType === "archive_experiment") return "Archive";
  return "Apply";
}

function buildProposalCard(pr) {
  const card = document.createElement("div");
  const isResolved = pr.status === "applied" || pr.status === "dismissed";
  card.className = isResolved ? "proposal-card is-resolved" : "proposal-card";
  const t = document.createElement("strong");
  t.textContent = pr.title;
  const s = document.createElement("div");
  s.className = "tiny muted";
  s.textContent = pr.summary || pr.payload?.rule_text || "";
  card.append(t, s);
  card.append(buildProposalPreview(pr));

  const actions = document.createElement("div");
  actions.className = "proposal-actions";
  if (pr.status === "applied") {
    const b = document.createElement("span");
    b.className = "badge badge-ok";
    b.textContent = "Applied";
    actions.append(b);
  } else if (pr.status === "dismissed") {
    const b = document.createElement("span");
    b.className = "badge";
    b.textContent = "Dismissed";
    actions.append(b);
  } else {
    const defaultLabel = proposalActionLabel(pr.action_type);
    const applyBtn = document.createElement("button");
    applyBtn.type = "button";
    applyBtn.className = "btn btn-primary btn-compact";
    applyBtn.textContent = defaultLabel;

    const skipBtn = document.createElement("button");
    skipBtn.type = "button";
    skipBtn.className = "btn btn-ghost btn-compact";
    skipBtn.textContent = "Dismiss";

    applyBtn.addEventListener("click", async () => {
      applyBtn.disabled = true;
      skipBtn.disabled = true;
      applyBtn.textContent = "Applying...";
      try {
        await apiJson(`/api/advisor/proposals/${pr.id}/apply`, { method: "POST" });
        showToast("Applied", { tone: "ok" });
        state.fullCatalogLoaded = false;
        await loadAdvisorThread(state.activeThreadId);
        await loadDashboard();
        if (pr.action_type === "add_catalog_idea") {
          await dealLabCards(false);
        }
      } catch (err) {
        applyBtn.disabled = false;
        skipBtn.disabled = false;
        applyBtn.textContent = defaultLabel;
        showToast(err.message || "Failed to apply proposal", { tone: "danger" });
      }
    });

    skipBtn.addEventListener("click", async () => {
      applyBtn.disabled = true;
      skipBtn.disabled = true;
      skipBtn.textContent = "Dismissing...";
      try {
        await apiJson(`/api/advisor/proposals/${pr.id}/dismiss`, { method: "POST" });
        await loadAdvisorThread(state.activeThreadId);
      } catch (err) {
        applyBtn.disabled = false;
        skipBtn.disabled = false;
        skipBtn.textContent = "Dismiss";
        showToast(err.message || "Failed to dismiss proposal", { tone: "danger" });
      }
    });
    actions.append(applyBtn, skipBtn);
  }
  card.append(actions);
  return card;
}

async function sendAdvisorMessage(rawText) {
  const text = String(rawText || "").trim();
  if (!text || state.advisorStreaming) return;
  if (!state.activeThreadId) {
    await loadAdvisorThreads();
  }

  state.advisorStreaming = true;
  state.advisorCancelRequested = false;
  $("chat-send-btn").disabled = true;
  $("chat-cancel-btn").disabled = false;
  $("chat-cancel-btn").hidden = false;
  $("advisor-status").textContent = "Thinking...";

  const box = $("advisor-messages");
  const userEl = document.createElement("div");
  userEl.className = "coach-msg user";
  userEl.textContent = text;
  box.append(userEl);

  // Single live assistant turn bubble (updated via 65ms throttle, never rebuilds thread)
  const botEl = document.createElement("div");
  botEl.className = "coach-msg assistant";

  const activityBar = document.createElement("div");
  activityBar.className = "chat-live-activity";
  const activityMain = document.createElement("span");
  activityMain.className = "chat-live-main";
  const activityDot = document.createElement("span");
  activityDot.className = "pulse-dot";
  activityDot.setAttribute("aria-hidden", "true");
  const activityText = document.createElement("span");
  activityText.textContent = "Thinking...";
  activityMain.append(activityDot, activityText);
  const activityTimer = document.createElement("span");
  activityTimer.className = "muted num";
  activityTimer.textContent = "0s";
  activityBar.append(activityMain, activityTimer);

  const stepsSlot = document.createElement("div");
  const proseEl = document.createElement("div");
  proseEl.className = "prose";
  const pendingSlot = document.createElement("div");
  pendingSlot.hidden = true;
  const proposalsSlot = document.createElement("div");

  botEl.append(activityBar, stepsSlot, proseEl, pendingSlot, proposalsSlot);
  box.append(botEl);

  const scroller = attachScrollYieldingAutoScroll(box);
  scroller.scrollToBottomIfActive();

  let rawAccumulated = "";
  let wireProposalState = { building: false, count: 0, titles: [] };
  let lastPendingKey = "";
  let activeSteps = [];
  let stepsDetailsEl = null;
  let hasProse = false;
  let statusLabel = "Thinking...";

  const clearPendingSlot = () => {
    pendingSlot.replaceChildren();
    pendingSlot.hidden = true;
    lastPendingKey = "";
  };

  const syncLiveBubble = () => {
    const sanitized = sanitizeStreamingProposals(rawAccumulated, "focus-proposal", { isFinal: false });
    const isBuildingProposal =
      wireProposalState.building || sanitized.buildingProposal || sanitized.pendingProposals > 0;
    const pendingCount = Math.max(wireProposalState.count || 0, sanitized.pendingProposals || 0, isBuildingProposal ? 1 : 0);
    const mergedTitles = wireProposalState.titles?.length ? wireProposalState.titles : sanitized.titles;

    if (sanitized.text) {
      if (!hasProse) {
        hasProse = true;
        if (stepsDetailsEl) stepsDetailsEl.open = false;
      }
      renderMarkdown(proseEl, sanitized.text);
    }

    if (isBuildingProposal) {
      const nextKey = `${pendingCount}|${mergedTitles.join("\0")}`;
      if (nextKey !== lastPendingKey) {
        pendingSlot.replaceChildren(buildPendingProposalCard(pendingCount, mergedTitles));
        lastPendingKey = nextKey;
      }
      pendingSlot.hidden = false;
      statusLabel = pendingCount > 1 ? "Preparing 1-click proposals..." : "Preparing 1-click proposal...";
    } else {
      clearPendingSlot();
      if (hasProse) {
        statusLabel = "Writing response...";
      }
    }

    activityText.textContent = statusLabel;
    $("advisor-status").textContent = statusLabel;
    scroller.scrollToBottomIfActive();
  };

  const turnCtl = createLiveTurnController(() => syncLiveBubble());
  turnCtl.startElapsed((sec) => {
    activityTimer.textContent = `${sec}s`;
  });

  const abortCtl = new AbortController();
  activeStreamAbort = abortCtl;

  const renderCancelled = (partialText = "") => {
    turnCtl.finish();
    activityBar.remove();
    clearPendingSlot();
    if (stepsDetailsEl) stepsDetailsEl.open = false;
    const sanitized = sanitizeStreamingProposals(partialText || rawAccumulated, "focus-proposal", { isFinal: true });
    if (sanitized.text) {
      renderMarkdown(proseEl, sanitized.text);
      const note = document.createElement("p");
      note.className = "muted tiny";
      note.textContent = "Response stopped.";
      proposalsSlot.replaceChildren(note);
    } else {
      proseEl.replaceChildren();
      const note = document.createElement("p");
      note.className = "muted";
      note.textContent = "Request stopped.";
      proseEl.append(note);
    }
    proposalsSlot.append(buildChatActionBar({ cleanMarkdown: sanitized.text, retryPrompt: text }));
    $("advisor-status").textContent = "Stopped";
    scroller.scrollToBottomIfActive();
  };

  try {
    const resp = await fetch(`/api/advisor/threads/${state.activeThreadId}/chat`, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: text, today: localDateIso(), model: "auto" }),
      signal: abortCtl.signal,
    });
    if (!resp.ok || !resp.body) {
      const data = await resp.json().catch(() => ({}));
      throw new Error(data.detail || `Advisor error (${resp.status})`);
    }
    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let finalized = false;

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const parts = buffer.split("\n\n");
      buffer = parts.pop() || "";
      for (const chunk of parts) {
        const line = chunk.trim();
        if (!line.startsWith("data:")) continue;
        let ev;
        try {
          ev = JSON.parse(line.slice(5).trim());
        } catch {
          continue;
        }
        if (ev.type === "delta" && typeof ev.content === "string") {
          rawAccumulated = ev.content;
          turnCtl.scheduleRender();
        } else if (ev.type === "proposal_building") {
          const building = Boolean(ev.building);
          wireProposalState = {
            building,
            count: building ? Number(ev.count) || 1 : 0,
            titles: building && Array.isArray(ev.titles) ? ev.titles : [],
          };
          turnCtl.scheduleRender();
        } else if (ev.type === "step" && ev.step) {
          const idx = Number(ev.step.index ?? activeSteps.length);
          const pos = activeSteps.findIndex((s) => Number(s.index) === idx);
          if (pos >= 0) activeSteps[pos] = ev.step;
          else activeSteps.push(ev.step);
          stepsDetailsEl = buildStepsDetails(activeSteps, { open: !hasProse });
          stepsSlot.replaceChildren(stepsDetailsEl);
          statusLabel = friendlyToolLabel(ev.step);
          activityText.textContent = statusLabel;
          $("advisor-status").textContent = statusLabel;
          scroller.scrollToBottomIfActive();
        } else if (ev.type === "cancelled") {
          finalized = true;
          renderCancelled(ev.content || "");
        } else if (ev.type === "error") {
          finalized = true;
          turnCtl.finish();
          activityBar.remove();
          clearPendingSlot();
          if (stepsDetailsEl) stepsDetailsEl.open = false;
          if (state.advisorCancelRequested) {
            renderCancelled("");
          } else {
            const msg = String(ev.error || "Advisor error.");
            proseEl.textContent = /status 137|sigkill/i.test(msg) ? "Request stopped." : msg;
            $("advisor-status").textContent = /status 137|sigkill/i.test(msg) ? "Stopped" : "Error";
            proposalsSlot.replaceChildren(buildChatActionBar({ retryPrompt: text }));
          }
        } else if (ev.type === "done") {
          finalized = true;
          turnCtl.finish();
          activityBar.remove();
          clearPendingSlot();
          if (stepsDetailsEl) stepsDetailsEl.open = false;

          const finalSanitized = sanitizeStreamingProposals(
            ev.message?.content || "",
            "focus-proposal",
            { isFinal: true },
          );
          renderMarkdown(proseEl, finalSanitized.text);
          proposalsSlot.replaceChildren();
          appendMalformedProposals(proposalsSlot, finalSanitized.malformedBlocks);
          appendProposalsWithBulkBar(proposalsSlot, ev.proposals || []);
          proposalsSlot.append(
            buildChatActionBar({
              cleanMarkdown: finalSanitized.text,
              model: ev.message?.model || "",
              retryPrompt: text,
            }),
          );
          $("advisor-status").textContent = `Done (${ev.duration_seconds || 0}s)`;
          scroller.scrollToBottomIfActive();
          const thRes = await apiJson("/api/advisor/threads").catch(() => null);
          if (thRes?.threads) {
            state.advisorThreads = thRes.threads;
            renderThreadSelect();
          }
        }
      }
    }

    if (!finalized) {
      if (state.advisorCancelRequested) {
        renderCancelled("");
      } else {
        turnCtl.finish();
        activityBar.remove();
        clearPendingSlot();
        if (stepsDetailsEl) stepsDetailsEl.open = false;
        syncLiveBubble();
        $("advisor-status").textContent = "Ready";
      }
    }
  } catch (err) {
    if (state.advisorCancelRequested || err?.name === "AbortError") {
      renderCancelled("");
    } else {
      turnCtl.finish();
      activityBar.remove();
      clearPendingSlot();
      proseEl.textContent = err.message || "Advisor unavailable.";
      proposalsSlot.replaceChildren(buildChatActionBar({ retryPrompt: text }));
      $("advisor-status").textContent = "Unavailable";
    }
  } finally {
    turnCtl.finish();
    scroller.detach();
    if (activeStreamAbort === abortCtl) activeStreamAbort = null;
    state.advisorStreaming = false;
    state.advisorCancelRequested = false;
    $("chat-send-btn").disabled = false;
    $("chat-cancel-btn").disabled = false;
    $("chat-cancel-btn").hidden = true;
    for (const btn of document.querySelectorAll("#advisor-messages .chat-action-btn")) {
      btn.disabled = false;
    }
  }
}

// ── HTML-Table-to-Markdown Clipboard Paste & Advisor Deep-Links ──────────────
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
        .filter((r) => r.some((c) => c.length > 0));
      if (rows.length < 2) continue;
      const cols = Math.max(...rows.map((r) => r.length));
      if (cols < 2) continue;
      const norm = rows.map((r) => {
        const padded = r.slice();
        while (padded.length < cols) padded.push("");
        return padded;
      });
      const header = "| " + norm[0].join(" | ") + " |";
      const sep = "| " + norm[0].map(() => "---").join(" | ") + " |";
      const body = norm.slice(1).map((r) => "| " + r.join(" | ") + " |");
      mdBlocks.push([header, sep, ...body].join("\n"));
    }
    return mdBlocks.join("\n\n");
  } catch {
    return "";
  }
}

function openAdvisorWithPrompt(promptText) {
  if (state.config.advisor_enabled === false) {
    showToast("AI Advisor is not enabled.", { tone: "warm" });
    return;
  }
  const clean = String(promptText || "").trim();
  if (!clean) return;
  advisorPaneCtl?.setAdvisorOpen(true);
  const input = $("advisor-input");
  if (!input) return;
  input.value = clean;
  composerCtl?.resetHeight();
  flashAutofilled([input]);
  input.focus();
  try {
    input.setSelectionRange(clean.length, clean.length);
  } catch {
    /* ignore */
  }
  showToast("Prompt ready in AI Advisor — press Enter to send", { tone: "info", durationMs: 3200 });
}

function buildMoodWatchPrompt() {
  const mw = state.dashboard?.analytics?.mood_watch;
  const meds = activeMedications().map(medDisplayName).filter(Boolean);
  const medNote = meds.length ? ` (active meds: ${meds.join(", ")})` : "";
  const msg = mw?.message ? ` "${mw.message}"` : "";
  return (
    `My 14-day mood watch flagged a lower mood stretch:${msg} ` +
    `Analyze my last ${state.windowDays} days of timestamped entries${medNote} to identify what correlates most with low-mood days ` +
    `(sleep, medication timing/wear-off, caffeine, meals, or activities) and suggest 1–2 low-effort adjustments worth testing.`
  );
}

function buildMedComparePrompt() {
  const mc = state.dashboard?.analytics?.med_comparison;
  const medNames = (mc?.by_medication?.length
    ? mc.by_medication.map((m) => m.med_name)
    : activeMedications().map(medDisplayName)
  ).filter(Boolean);
  const medPart = medNames.length ? ` (${medNames.join(", ")})` : "";
  const comboPart =
    mc?.combinations?.length >= 2
      ? ` Compare my daily medication combinations (${mc.combinations.map((c) => c.label).join(" vs. ")}).`
      : "";
  const dropPart =
    mc?.avg_hours_to_drop != null
      ? ` Average time from dose to wear-off/crash is currently ${mc.avg_hours_to_drop} hrs.`
      : "";
  return (
    `Compare my medication patterns over the last ${state.windowDays} days${medPart}.${comboPart}${dropPart} ` +
    `Break down focus, mood, energy, wear-off/crash timing, and whether protein or caffeine shifts how my medications feel.`
  );
}

function buildPostDosePrompt() {
  const cfp = state.dashboard?.analytics?.crash_fingerprint;
  const pdc = state.dashboard?.analytics?.post_dose_curve;
  const bits = [];
  if (pdc?.peak_focus_window) bits.push(`peak focus at ${pdc.peak_focus_window} post-dose`);
  if (cfp?.summary) bits.push(cfp.summary);
  const ctx = bits.length ? ` (${bits.join("; ")})` : "";
  return (
    `Analyze my post-dose response curve and crash/wear-off timing over the last ${state.windowDays} days${ctx}. ` +
    `What separates smooth post-dose afternoons from crashes or wear-off drops, and what 1 practical timing, food, or caffeine experiment should I test next?`
  );
}

function buildTagSignalsPrompt() {
  const sigs = state.dashboard?.analytics?.context_signals || [];
  const topTags = sigs
    .slice(0, 5)
    .map((s) => s.label)
    .filter(Boolean);
  const tagPart = topTags.length ? ` (especially ${topTags.join(", ")})` : "";
  return (
    `Analyze my context tag correlations over the last ${state.windowDays} days${tagPart}. ` +
    `Which habits or triggers most strongly separate my best focus/mood days from rough days, and what 1 small experiment or new tag should I try next?`
  );
}

function buildPrescriberQuestionsPrompt() {
  const analytics = state.dashboard?.analytics;
  const meds = activeMedications().map(medDisplayName).filter(Boolean);
  const medPart = meds.length ? ` while tracking ${meds.join(", ")}` : "";
  const hints = [];
  if (analytics?.mood_watch?.active) {
    hints.push(`a recent 14-day low-mood stretch (${analytics.mood_watch.heavy_days_14} low days)`);
  }
  if (analytics?.med_comparison?.avg_hours_to_drop != null) {
    hints.push(`avg ~${analytics.med_comparison.avg_hours_to_drop} hrs from dose to wear-off/crash`);
  }
  const extra = hints.length ? ` — noting ${hints.join(" and ")}` : "";
  return (
    `Based on my last ${state.windowDays} days of logs${medPart}${extra}, draft 5 concise, data-backed questions and observations ` +
    `I can bring to my next prescriber visit covering effectiveness, duration/wear-off, mood or side effects, and practical timing or dosage topics to discuss.`
  );
}

// ── Static Chip Builders & Event Wiring ──────────────────────────────────────
function buildStaticChips() {
  renderPulseTagsRow();

  const goalBox = $("lab-goal-chips");
  for (const [val, label] of GOAL_FILTERS) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "chip-btn";
    b.dataset.goal = val;
    b.setAttribute("aria-pressed", String(val === "all"));
    b.textContent = label;
    b.addEventListener("click", () => {
      state.labGoal = val;
      for (const sib of goalBox.querySelectorAll(".chip-btn")) {
        sib.setAttribute("aria-pressed", String(sib.dataset.goal === val));
      }
      dealLabCards(false);
    });
    goalBox.append(b);
  }
}

function wireEvents() {
  restoreInitialViewPrefs();
  wireDialogs();
  advisorPaneCtl = wireAdvisorSplitPane("focus", {
    canOpen: () => state.config.advisor_enabled !== false,
    onOpen: () => {
      if (state.user && !state.activeThreadId) {
        loadAdvisorThreads();
      }
    },
  });
  buildStaticChips();

  wireSharedShortcuts({
    onTabIndex: (idx) => {
      const targetTab = TAB_ORDER[idx];
      if (targetTab) switchTab(targetTab);
    },
    focusSearch: () => {
      if (state.activeTab === "log") {
        ($("nl-quicklog-input") || $("pulse-activity"))?.focus();
      } else if (state.advisorOpen && state.config.advisor_enabled !== false) {
        $("advisor-input")?.focus();
      } else {
        switchTab("log");
        ($("nl-quicklog-input") || $("pulse-activity"))?.focus();
      }
    },
  });
  window.addEventListener("hashchange", applyFromHash);

  // Tablist clicks + accessible arrow-key navigation
  const tabs = [...document.querySelectorAll('.tabs-bar [role="tab"]')];
  for (const tab of tabs) {
    tab.addEventListener("click", () => switchTab(tab.dataset.tab));
    tab.addEventListener("keydown", (e) => {
      const idx = tabs.indexOf(tab);
      let next = -1;
      if (e.key === "ArrowRight") next = (idx + 1) % tabs.length;
      else if (e.key === "ArrowLeft") next = (idx - 1 + tabs.length) % tabs.length;
      else if (e.key === "Home") next = 0;
      else if (e.key === "End") next = tabs.length - 1;
      if (next >= 0) {
        e.preventDefault();
        tabs[next].focus();
        switchTab(tabs[next].dataset.tab);
      }
    });
  }

  // Timeframe selector
  $("days-select").addEventListener("change", (e) => {
    const val = Number(e.target.value) || 30;
    state.windowDays = VALID_WINDOWS.has(val) ? val : 30;
    try { localStorage.setItem("focus.windowDays", String(state.windowDays)); } catch { /* ignore */ }
    syncViewHash({ replace: true });
    loadDashboard();
    dealLabCards(false);
  });

  // Dev login & logout
  $("dev-login-btn").addEventListener("click", async () => {
    try {
      const res = await apiJson("/api/auth/dev-login", { method: "POST" });
      state.user = res.user;
      state.suite = res.suite || null;
      await bootstrapAuthenticated();
    } catch (err) {
      showAuthGate(err.message);
    }
  });
  $("logout-btn").addEventListener("click", async () => {
    if (_activeToastDismiss) _activeToastDismiss({ commitPending: true });
    await apiJson("/api/auth/logout", { method: "POST" }).catch(() => {});
    await clearOfflineActions().catch(() => {});
    if (navigator.serviceWorker?.controller) {
      navigator.serviceWorker.controller.postMessage({ type: "CLEAR_USER_CACHES" });
    }
    state.user = null;
    state.suite = null;
    state.dashboard = null;
    state.activeThreadId = "";
    state.profileNotesDirty = false;
    state.profileNotesSaved = "";
    state.showEnergySeries = false;
    state.overlayExperimentId = "";
    state.showAllActivities = false;
    state.showAllSignals = false;
    state.timelineFilterOpen = false;
    state.timelineRangePulses = null;
    state.timelineRangeLoadedDays = 0;
    state.timelineRangeLoading = false;
    state.timelineRangeLoadingDays = 0;
    clearTimelineFilters({ closeBar: true });
    for (const s of Object.values(state.pendingDeletes)) s.clear();
    renderSuiteSwitcher(null);
    advisorPaneCtl?.setAdvisorOpen(false, { persist: false });
    $("dev-login-wrap").hidden = !state.config.dev_bypass_enabled;
    showAuthGate();
    initGoogleSignIn();
  });

  // Timeline date navigation, date-jump & multi-day search/filter bar (F3)
  $("prev-day-btn").addEventListener("click", () => {
    state.selectedDate = shiftDate(state.selectedDate, -1);
    loadDashboard();
  });
  $("next-day-btn").addEventListener("click", () => {
    if (state.selectedDate >= localDateIso()) return;
    state.selectedDate = shiftDate(state.selectedDate, 1);
    loadDashboard();
  });
  $("today-jump-btn").addEventListener("click", () => {
    state.selectedDate = localDateIso();
    loadDashboard();
  });
  $("timeline-date-jump").addEventListener("change", (e) => {
    const val = String(e.target.value || "").slice(0, 10);
    if (!/^\d{4}-\d{2}-\d{2}$/.test(val)) return;
    const today = localDateIso();
    state.selectedDate = val > today ? today : val;
    if (hasActiveTimelineFilters()) clearTimelineFilters({ closeBar: false });
    loadDashboard();
  });
  $("timeline-filter-toggle-btn").addEventListener("click", () => {
    const nextOpen = !state.timelineFilterOpen;
    setTimelineFilterOpen(nextOpen);
    if (nextOpen) {
      $("timeline-search-input")?.focus();
    }
  });
  $("timeline-search-input").addEventListener("input", (e) => {
    state.timelineFilter.query = e.target.value;
    state.timelineFilter.activity = "";
    renderTodayMoments();
  });
  $("timeline-range-select").addEventListener("change", (e) => {
    state.timelineFilter.days = Number(e.target.value) || 30;
    state.timelineRangePulses = null;
    ensureTimelineRangePulses(true);
    renderTodayMoments();
  });
  for (const btn of document.querySelectorAll("#timeline-quick-filters [data-tfilter]")) {
    btn.addEventListener("click", () => {
      const key = btn.dataset.tfilter;
      if (key === "crash") state.timelineFilter.crash = !state.timelineFilter.crash;
      else if (key === "low_focus") state.timelineFilter.lowFocus = !state.timelineFilter.lowFocus;
      else if (key === "low_mood") state.timelineFilter.lowMood = !state.timelineFilter.lowMood;
      else if (key === "morning" || key === "afternoon" || key === "evening") {
        state.timelineFilter.timeOfDay = state.timelineFilter.timeOfDay === key ? "" : key;
      }
      renderTodayMoments();
    });
  }
  $("timeline-med-filter").addEventListener("change", (e) => {
    state.timelineFilter.medKey = e.target.value;
    renderTodayMoments();
  });
  $("timeline-tag-filter").addEventListener("change", (e) => {
    state.timelineFilter.tag = e.target.value;
    renderTodayMoments();
  });
  $("timeline-filter-clear-btn").addEventListener("click", () => {
    clearTimelineFilters({ closeBar: false });
  });

  // F4: 1-tap Took all & Quick-Log Routine Presets
  renderQuickPresetsBar();
  $("took-all-meds-btn").addEventListener("click", handleTookAllMeds);
  $("pulse-save-preset-btn").addEventListener("click", openSavePresetDialog);
  $("save-preset-form").addEventListener("submit", submitSavePreset);

  // Inline quick-log facet taps + optional custom time/date backdating
  for (const row of document.querySelectorAll("#pulse-form [data-pfield]")) {
    const field = row.dataset.pfield;
    for (const btn of row.querySelectorAll("button")) {
      btn.addEventListener("click", () => {
        if (field === "med_event") {
          const v = btn.dataset.value;
          state.pulseDraft.med_event = state.pulseDraft.med_event === v ? "" : v;
        } else {
          const v = Number(btn.dataset.value);
          state.pulseDraft[field] = state.pulseDraft[field] === v ? null : v;
        }
        syncPulseFormUi();
      });
    }
  }
  $("pulse-time-toggle-btn").addEventListener("click", () => {
    setPulseCustomTimeOpen(!state.pulseDraft.customTimeOpen);
    syncPulseFormUi();
  });
  $("pulse-custom-date").addEventListener("input", syncPulseFormUi);
  $("pulse-custom-time").addEventListener("input", syncPulseFormUi);
  $("pulse-activity").addEventListener("input", syncPulseFormUi);
  $("pulse-note").addEventListener("input", syncPulseFormUi);
  $("pulse-clear-btn").addEventListener("click", resetPulseForm);
  $("pulse-form").addEventListener("submit", submitPulse);
  $("nl-quicklog-form").addEventListener("submit", (e) => {
    e.preventDefault();
    applyNaturalLanguageQuickLog($("nl-quicklog-input").value);
  });

  // Edit logged pulse modal taps
  for (const row of document.querySelectorAll("#edit-pulse-form [data-epfield]")) {
    const field = row.dataset.epfield;
    for (const btn of row.querySelectorAll("button")) {
      btn.addEventListener("click", () => {
        if (field === "med_event") {
          const v = btn.dataset.value;
          state.editPulseDraft.med_event = state.editPulseDraft.med_event === v ? "" : v;
        } else {
          const v = Number(btn.dataset.value);
          state.editPulseDraft[field] = state.editPulseDraft[field] === v ? null : v;
        }
        syncEditPulseUi();
      });
    }
  }
  $("edit-pulse-form").addEventListener("submit", submitEditPulse);

  // Edit medication modal
  $("edit-med-form").addEventListener("submit", submitEditMed);

  // Quick jump links from Log tab to Meds, Tags & Profile tab (preserves in-progress draft!)
  $("jump-tags-btn").addEventListener("click", () => switchTab("setup", "setup-tags-card"));
  $("jump-meds-btn").addEventListener("click", () => switchTab("setup", "setup-meds-card"));

  // Setup tab: tags, meds, profile, export
  $("add-tag-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const label = $("new-tag-label").value.trim();
    if (!label) return;
    try {
      await apiJson("/api/tags", {
        method: "POST",
        body: JSON.stringify({ label, category: $("new-tag-cat").value }),
      });
      $("new-tag-label").value = "";
      showToast(`Added tag "${label}"`, { tone: "ok" });
      await loadDashboard();
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    }
  });
  $("restore-tags-btn").addEventListener("click", async () => {
    await apiJson("/api/tags/restore", { method: "POST" });
    showToast("Default tags restored", { tone: "ok" });
    await loadDashboard();
  });

  $("add-med-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const name = $("new-med-name").value.trim();
    if (!name) return;
    try {
      await apiJson("/api/medications", {
        method: "POST",
        body: JSON.stringify({
          name,
          dose: $("new-med-dose").value.trim(),
          med_type: $("new-med-type").value,
          notes: $("new-med-notes").value.trim(),
        }),
      });
      $("add-med-form").reset();
      showToast(`Added "${name}"`, { tone: "ok" });
      await loadDashboard();
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    }
  });

  $("profile-notes").addEventListener("input", () => {
    state.profileNotesDirty = $("profile-notes").value !== state.profileNotesSaved;
  });

  $("settings-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const nextNotes = $("profile-notes").value.trim();
      await apiJson("/api/profile", {
        method: "PATCH",
        body: JSON.stringify({ notes: nextNotes }),
      });
      state.profileNotesSaved = nextNotes;
      state.profileNotesDirty = false;
      $("profile-notes").value = nextNotes;
      showToast("Notes saved", { tone: "ok" });
      await loadDashboard();
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    }
  });

  $("export-json-btn").addEventListener("click", () => downloadExport("json"));
  $("export-csv-btn").addEventListener("click", () => downloadExport("csv"));
  $("summary-export-json-btn").addEventListener("click", () => downloadExport("json"));
  $("summary-export-csv-btn").addEventListener("click", () => downloadExport("csv"));

  // Lab effort filter & actions
  for (const btn of document.querySelectorAll("#lab-effort-chips .chip-btn")) {
    btn.addEventListener("click", () => {
      state.labEffort = btn.dataset.effort;
      for (const sib of document.querySelectorAll("#lab-effort-chips .chip-btn")) {
        sib.setAttribute("aria-pressed", String(sib.dataset.effort === state.labEffort));
      }
      dealLabCards(false);
    });
  }
  $("deal-more-btn").addEventListener("click", () => dealLabCards(true));
  $("open-custom-exp-btn").addEventListener("click", openCreateExperimentDialog);
  $("custom-exp-dialog").addEventListener("close", () => {
    state.editExpId = "";
  });
  $("custom-exp-days").addEventListener("change", () => {
    if (!state.editExpId) {
      const days = Number($("custom-exp-days").value) || 7;
      $("custom-exp-submit-btn").textContent = `Start ${days}-day test`;
    }
  });
  $("save-idea-only-btn").addEventListener("click", async () => {
    const title = $("custom-exp-name").value.trim();
    if (!title) {
      $("custom-exp-name").focus();
      return;
    }
    try {
      await apiJson("/api/catalog/ideas", {
        method: "POST",
        body: JSON.stringify({
          title,
          rule_text: $("custom-exp-rule").value.trim() || title,
          goal: $("custom-exp-goal").value,
          effort: $("custom-exp-effort").value,
          target_days: Number($("custom-exp-days").value) || 7,
        }),
      });
      $("custom-exp-dialog").close("");
      state.fullCatalogLoaded = false;
      showToast(`Saved "${title}" to Lab deck`, { tone: "ok" });
      await dealLabCards(false);
      if ($("full-catalog-details").open) await loadFullCatalog();
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    }
  });
  $("custom-exp-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const title = $("custom-exp-name").value.trim();
    if (!title) return;
    const targetDays = Number($("custom-exp-days").value) || 7;
    try {
      if (state.editExpId) {
        await apiJson(`/api/experiments/${state.editExpId}`, {
          method: "PATCH",
          body: JSON.stringify({
            title,
            rule_text: $("custom-exp-rule").value.trim() || title,
            goal: $("custom-exp-goal").value,
            effort: $("custom-exp-effort").value,
            target_days: targetDays,
          }),
        });
        $("custom-exp-dialog").close("");
        state.editExpId = "";
        showToast(`Updated "${title}"`, { tone: "ok" });
        await loadDashboard();
        return;
      }
      await apiJson("/api/experiments", {
        method: "POST",
        body: JSON.stringify({
          title,
          rule_text: $("custom-exp-rule").value.trim() || title,
          goal: $("custom-exp-goal").value,
          effort: $("custom-exp-effort").value,
          start_date: localDateIso(),
          target_days: targetDays,
        }),
      });
      $("custom-exp-dialog").close("");
      showToast(`Started "${title}"`, { tone: "ok" });
      await loadDashboard();
      switchTab("log");
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    }
  });
  $("full-catalog-details").addEventListener("toggle", (e) => {
    if (e.target.open) loadFullCatalog();
  });

  // Review modal taps
  for (const row of document.querySelectorAll("#verdict-form [data-vfield]")) {
    const field = row.dataset.vfield;
    for (const btn of row.querySelectorAll(".seg-btn")) {
      btn.addEventListener("click", () => {
        state.verdictDraft[field] = btn.dataset.value;
        syncVerdictUi();
      });
    }
  }
  $("verdict-form").addEventListener("submit", submitVerdict);

  // Playbook filter chips
  for (const btn of document.querySelectorAll("#playbook-filter-chips .chip-btn")) {
    btn.addEventListener("click", () => {
      state.playbookFilter = btn.dataset.status;
      for (const sib of document.querySelectorAll("#playbook-filter-chips .chip-btn")) {
        sib.setAttribute("aria-pressed", String(sib.dataset.status === state.playbookFilter));
      }
      renderPlaybookList();
    });
  }

  // Patterns interactive toggles & 1-click Ask Advisor deep-links
  $("chart-energy-toggle").addEventListener("click", () => {
    state.showEnergySeries = !state.showEnergySeries;
    renderPatternsTab();
  });
  $("chart-exp-overlay-select").addEventListener("change", (e) => {
    state.overlayExperimentId = e.target.value;
    renderPatternsTab();
  });
  $("mood-watch-ask-btn").addEventListener("click", () => openAdvisorWithPrompt(buildMoodWatchPrompt()));
  $("med-compare-ask-btn").addEventListener("click", () => openAdvisorWithPrompt(buildMedComparePrompt()));
  $("post-dose-ask-btn").addEventListener("click", () => openAdvisorWithPrompt(buildPostDosePrompt()));
  $("signals-ask-btn").addEventListener("click", () => openAdvisorWithPrompt(buildTagSignalsPrompt()));

  // Doctor Summary tab actions
  $("mood-watch-summary-btn").addEventListener("click", () => switchTab("doctor"));
  $("doctor-draft-questions-btn").addEventListener("click", () =>
    openAdvisorWithPrompt(buildPrescriberQuestionsPrompt()),
  );
  $("copy-summary-btn").addEventListener("click", async () => {
    const ok = await copyTextToClipboard(state.summaryMarkdown);
    showToast(ok ? "Summary copied" : "Select and copy text manually", { tone: ok ? "ok" : "warm" });
  });
  $("print-summary-btn").addEventListener("click", () => window.print());

  // AI Advisor sidebar
  composerCtl = wireChatComposer($("advisor-form"), $("advisor-input"));
  $("advisor-input").addEventListener("paste", (e) => {
    const html = e.clipboardData?.getData("text/html") || "";
    const mdTable = htmlTableToMarkdown(html);
    if (!mdTable) return;
    e.preventDefault();
    const ta = $("advisor-input");
    const start = ta.selectionStart ?? ta.value.length;
    const end = ta.selectionEnd ?? ta.value.length;
    const before = ta.value.slice(0, start);
    const after = ta.value.slice(end);
    const prefix = before && !before.endsWith("\n") ? "\n" : "";
    ta.value = `${before}${prefix}${mdTable}${after}`;
    const caret = before.length + prefix.length + mdTable.length;
    ta.selectionStart = ta.selectionEnd = caret;
    composerCtl?.resetHeight();
    showToast("Formatted pasted table as Markdown.", { tone: "ok", durationMs: 2600 });
  });
  $("chat-close-btn").addEventListener("click", () => advisorPaneCtl?.setAdvisorOpen(false));
  $("chat-reset-btn").addEventListener("click", async () => {
    const created = await apiJson("/api/advisor/threads", {
      method: "POST",
      body: JSON.stringify({ title: "Advisor" }),
    });
    state.activeThreadId = created.thread.id;
    await loadAdvisorThreads();
  });
  $("chat-thread-select").addEventListener("change", (e) => {
    loadAdvisorThread(e.target.value);
  });
  $("chat-delete-thread-btn").addEventListener("click", async () => {
    const targetId = state.activeThreadId;
    if (!targetId) return;
    const targetThread = state.advisorThreads.find((t) => t.id === targetId);
    const nextThread = state.advisorThreads.find(
      (t) => t.id !== targetId && !state.pendingDeletes.threads.has(t.id),
    );
    state.pendingDeletes.threads.add(targetId);
    renderThreadSelect();
    if (nextThread) {
      await loadAdvisorThread(nextThread.id);
    }
    showToast(`Deleted thread "${targetThread?.title || "Advisor"}"`, {
      tone: "warm",
      onUndo: async () => {
        state.pendingDeletes.threads.delete(targetId);
        state.activeThreadId = targetId;
        renderThreadSelect();
        await loadAdvisorThread(targetId);
      },
      onCommit: async () => {
        try {
          await fetch(`/api/advisor/threads/${targetId}`, {
            method: "DELETE",
            credentials: "same-origin",
            keepalive: true,
          });
          state.pendingDeletes.threads.delete(targetId);
          state.advisorThreads = state.advisorThreads.filter((t) => t.id !== targetId);
          renderThreadSelect();
        } catch (err) {
          state.pendingDeletes.threads.delete(targetId);
          renderThreadSelect();
          showToast(err.message || "Failed to delete thread", { tone: "danger" });
        }
      },
    });
  });
  for (const chip of document.querySelectorAll("[data-quick-prompt]")) {
    chip.addEventListener("click", () => sendAdvisorMessage(chip.dataset.quickPrompt));
  }
  $("advisor-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const val = $("advisor-input").value.trim();
    if (!val) return;
    $("advisor-input").value = "";
    composerCtl.resetHeight();
    sendAdvisorMessage(val);
  });
  $("chat-cancel-btn").addEventListener("click", async () => {
    if (!state.advisorStreaming || state.advisorCancelRequested) return;
    state.advisorCancelRequested = true;
    $("chat-cancel-btn").disabled = true;
    $("advisor-status").textContent = "Stopping...";
    await apiJson("/api/advisor/cancel", { method: "POST" }).catch(() => {});
    window.setTimeout(() => {
      if (state.advisorStreaming && state.advisorCancelRequested) {
        activeStreamAbort?.abort();
      }
    }, 1500);
  });

  // Re-sync when online or tab regains focus
  window.addEventListener("online", async () => {
    const flushed = await flushOfflineQueue();
    if (flushed) await loadDashboard();
  });
  document.addEventListener("visibilitychange", async () => {
    if (document.visibilityState === "visible" && state.user) {
      renderPulseMedControls();
      const flushed = await flushOfflineQueue();
      if (flushed) await loadDashboard();
    }
  });
}

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").catch(() => {});
}

wireEvents();
checkAuthAndBoot();
