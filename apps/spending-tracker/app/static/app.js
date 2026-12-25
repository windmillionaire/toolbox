import { fmtExactUsd, fmtUsd, renderCategoryBars, renderCategoryDonut, renderMonthlyTrendChart } from "/static/charts.js?v=29";
import { renderMarkdown } from "/static/markdown.js?v=29";
import {
  checkServerAwake,
  clearOfflineActions,
  enqueueOfflineAction,
  listOfflineActions,
  removeOfflineActions,
} from "/static/offline_queue.js?v=29";

const BOOT = JSON.parse(document.getElementById("boot-config")?.textContent || "{}");

const state = {
  user: null,
  suite: null,
  activeTab: "overview",
  scope: "combined",
  timeframe: "12m",
  year: null,
  month: "",
  customFrom: "",
  customTo: "",
  trendMode: "baseline",
  selectedTrendMonth: "",
  overview: null,
  portfolio: null,
  accounts: [],
  categories: [],
  rules: [],
  imports: [],
  transactions: [],
  txTotalCount: 0,
  txSummary: null,
  selectedTxIds: new Set(),
  pendingCsvRoutes: [],
  txSort: {
    by: "date",
    dir: "desc",
  },
  txFilters: {
    search: "",
    account_id: "",
    category_id: "",
    flow_kind: "",
    date_from: "",
    date_to: "",
    min_amount: "",
    max_amount: "",
    only_one_off: false,
    month: "",
  },
  rulesUi: {
    search: "",
    scope: "",
    category: "",
    source: "",
    sortBy: "pattern",
    sortDir: "asc",
    page: 1,
    pageSize: 25,
  },
  triageExpanded: true,
  triageVisibleCount: 40,
  aiCatExpanded: true,
  advisorStreaming: false,
  activeThreadId: "",
  threads: [],
  messages: [],
  swarmRunning: false,
  swarmSuggestions: [],
  offlineMode: false,
  pendingOfflineActions: [],
};

let advisorPaneCtrl = null;
let txCategoryFilterPicker = null;
let txBulkCategoryPicker = null;
let ruleCategoryPicker = null;
let txAddCategoryPicker = null;
const VIEW_PREFS_KEY = "spending.viewPrefs";
const TAB_ORDER = ["overview", "transactions", "import", "settings"];

// ── Utilities ─────────────────────────────────────────────────────────────────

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

function llcLabel() {
  const raw = state.overview?.settings?.llc_label;
  return (typeof raw === "string" && raw.trim()) ? raw.trim() : "LLC";
}

function scopeLabel(scope) {
  return scope === "llc" ? llcLabel() : (scope === "personal" ? "Personal" : "Any");
}

const BADGE_ACRONYMS = new Set(["cc", "atm", "ach", "irs", "ai", "csv", "ytd", "fi", "usd"]);

function formatBadgeLabel(raw) {
  const s = String(raw || "").trim();
  if (!s) return "";
  return s
    .replaceAll("_", " ")
    .split(/\s+/)
    .map((word) => {
      const low = word.toLowerCase();
      if (low === "llc") return llcLabel();
      if (BADGE_ACRONYMS.has(low)) return low.toUpperCase();
      return word.charAt(0).toUpperCase() + word.slice(1).toLowerCase();
    })
    .join(" ");
}

function syncEntityLabels() {
  const lbl = llcLabel();
  const scopeBtn = $("scope-llc-btn");
  if (scopeBtn) scopeBtn.textContent = lbl;
  const splitTitle = $("split-card-title");
  if (splitTitle) splitTitle.textContent = `Personal vs. ${lbl} Breakdown`;
  const trendBtn = $("trend-entity-btn");
  if (trendBtn) trendBtn.textContent = `Personal vs. ${lbl}`;
  const qpBase = $("quick-prompt-baseline");
  if (qpBase) {
    qpBase.dataset.quickPrompt = `Break down my true baseline annual living spend (Personal vs. ${lbl}) excluding one-offs and taxes, and highlight the biggest drivers.`;
  }
  const qpRun = $("quick-prompt-runway");
  if (qpRun) {
    qpRun.textContent = `Runway & ${lbl} impact`;
    qpRun.dataset.quickPrompt = `Using my live Portfolio Planner net worth and fixed-income runway, compare my implied withdrawal rate and runway WITH vs. WITHOUT ${lbl} spend.`;
  }
  const rulesScopeOpt = $("rules-scope-llc-opt");
  if (rulesScopeOpt) rulesScopeOpt.textContent = lbl;
  const accScopeOpt = $("acc-scope-llc-opt");
  if (accScopeOpt) accScopeOpt.textContent = lbl;
  const catScopeOpt = $("cat-scope-llc-opt");
  if (catScopeOpt) catScopeOpt.textContent = lbl;
  const ruleScopeOpt = $("rule-acct-scope-llc-opt");
  if (ruleScopeOpt) ruleScopeOpt.textContent = `${lbl} Only`;
  const txAddLlcOpt = $("tx-add-scope-llc-opt");
  if (txAddLlcOpt) txAddLlcOpt.textContent = lbl;
  const bulkLlcBtn = $("tx-bulk-scope-llc-btn");
  if (bulkLlcBtn) bulkLlcBtn.textContent = lbl;
  const accSub = $("accounts-subtitle");
  if (accSub) accSub.textContent = `Default Personal vs. ${lbl} scope for each bank or card`;
  const catSub = $("categories-subtitle");
  if (catSub) catSub.textContent = `Editable broad buckets for Personal & ${lbl}`;
  const runwayAskBtn = $("portfolio-runway-ask-btn");
  if (runwayAskBtn) runwayAskBtn.textContent = `Ask Advisor: Runway & ${lbl} →`;
}

const SVG_NS = "http://www.w3.org/2000/svg";
function makeSvgIcon(kind) {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 16 16");
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "1.75");
  svg.setAttribute("stroke-linecap", "round");
  svg.setAttribute("stroke-linejoin", "round");
  svg.setAttribute("aria-hidden", "true");
  svg.classList.add("ui-icon", `ui-icon-${kind}`);
  const path = document.createElementNS(SVG_NS, "path");
  if (kind === "arrow-right") {
    path.setAttribute("d", "M3 8h10M9.5 4.5 13 8l-3.5 3.5");
  } else if (kind === "chevron-down") {
    path.setAttribute("d", "M4 6l4 4 4-4");
  } else if (kind === "chevron-up") {
    path.setAttribute("d", "M4 10l4-4 4 4");
  } else if (kind === "chevron-left") {
    path.setAttribute("d", "M10 4L6 8l4 4");
  } else if (kind === "chevron-right") {
    path.setAttribute("d", "M6 4l4 4-4 4");
  } else if (kind === "chevrons-vertical") {
    path.setAttribute("d", "M5 6l3-3 3 3M5 10l3 3 3-3");
  } else if (kind === "x") {
    path.setAttribute("d", "M4.5 4.5l7 7M11.5 4.5l-7 7");
  }
  svg.append(path);
  return svg;
}

// ── 5-Second Undo Toast (§5.4, popover="manual") ──────────────────────────────

let _activeToastDismiss = null;

function announceToast(message, hasAction = false) {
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

function showToast(message, optsOrDuration = {}) {
  const opts = typeof optsOrDuration === "number"
    ? { durationMs: optsOrDuration }
    : (optsOrDuration || {});
  const { undoLabel = "Undo", onUndo = null, durationMs = 5000, tone = "info" } = opts;

  const region = document.getElementById("toast-region");
  if (!region) return;

  // Defer if a modal dialog is open so the toast is not lost behind inertness
  const openModal = document.querySelector("dialog:modal");
  if (openModal) {
    openModal.addEventListener(
      "close",
      () => showToast(message, { undoLabel, onUndo, durationMs, tone }),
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

  const dismiss = ({ restoreFocus = false } = {}) => {
    if (closed) return;
    closed = true;
    window.clearTimeout(timer);
    const hadFocus = toast.contains(document.activeElement);
    try { toast.hidePopover?.(); } catch { /* ignore */ }
    toast.classList.remove(":popover-open");
    toast.remove();
    if (_activeToastDismiss === dismiss) _activeToastDismiss = null;
    if ((restoreFocus || hadFocus) && priorFocus?.isConnected) priorFocus.focus();
  };

  if (typeof onUndo === "function") {
    const undoBtn = document.createElement("button");
    undoBtn.type = "button";
    undoBtn.className = "toast-undo-btn";
    undoBtn.textContent = undoLabel;
    undoBtn.addEventListener("click", async () => {
      dismiss({ restoreFocus: true });
      try {
        await onUndo();
      } catch (err) {
        showToast(err.message || "Undo failed.", { tone: "danger" });
      }
    });
    toast.append(undoBtn);
  }

  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.className = "toast-close-btn";
  closeBtn.setAttribute("aria-label", "Dismiss notification");
  closeBtn.textContent = "✕";
  closeBtn.addEventListener("click", () => dismiss({ restoreFocus: true }));
  toast.append(closeBtn);

  const startTimer = () => {
    if (closed || remaining <= 0) return;
    startedAt = Date.now();
    timer = window.setTimeout(() => dismiss(), remaining);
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

async function copyTextToClipboard(text) {
  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      // fall through
    }
  }
  const ta = document.createElement("textarea");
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

// ── URL Hash State & View Prefs Persistence (§5.5) ────────────────────────────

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

function persistViewState({ replace = true } = {}) {
  const payload = {
    tab: state.activeTab !== "overview" ? state.activeTab : "",
    scope: state.scope !== "combined" ? state.scope : "",
    tf: state.timeframe !== "12m" ? state.timeframe : "",
    year: (state.timeframe === "full_year" || state.timeframe === "ytd") && state.year ? String(state.year) : "",
    month: state.timeframe === "month" && state.month ? state.month : "",
    from: state.timeframe === "custom" && state.customFrom ? state.customFrom : "",
    to: state.timeframe === "custom" && state.customTo ? state.customTo : "",
  };
  writeHashState(payload, { replace });
  try {
    localStorage.setItem(
      VIEW_PREFS_KEY,
      JSON.stringify({
        scope: state.scope,
        timeframe: state.timeframe,
        year: state.year,
        month: state.month,
        customFrom: state.customFrom,
        customTo: state.customTo,
      }),
    );
  } catch {
    // ignore storage errors
  }
}

function restoreViewStateFromUrlAndStorage() {
  try {
    const saved = JSON.parse(localStorage.getItem(VIEW_PREFS_KEY) || "{}");
    if (["combined", "personal", "llc"].includes(saved.scope)) state.scope = saved.scope;
    if (["12m", "ytd", "full_year", "month", "custom", "all"].includes(saved.timeframe)) state.timeframe = saved.timeframe;
    if (Number.isFinite(Number(saved.year)) && Number(saved.year) > 1990) state.year = Number(saved.year);
    if (typeof saved.month === "string" && /^\d{4}-\d{2}$/.test(saved.month)) state.month = saved.month;
    if (typeof saved.customFrom === "string") state.customFrom = saved.customFrom;
    if (typeof saved.customTo === "string") state.customTo = saved.customTo;
  } catch {
    // ignore
  }
  applyHashToState({ resetDefaults: false });
}

function applyHashToState({ resetDefaults = false } = {}) {
  const h = readHashState();
  if (h.tab && TAB_ORDER.includes(h.tab)) {
    state.activeTab = h.tab;
  } else if (resetDefaults) {
    state.activeTab = "overview";
  }
  if (h.scope && ["combined", "personal", "llc"].includes(h.scope)) {
    state.scope = h.scope;
  } else if (resetDefaults) {
    state.scope = "combined";
  }
  if (h.tf && ["12m", "ytd", "full_year", "month", "custom", "all"].includes(h.tf)) {
    state.timeframe = h.tf;
  } else if (resetDefaults) {
    state.timeframe = "12m";
  }
  if (h.year && /^\d{4}$/.test(h.year)) {
    state.year = Number(h.year);
  } else if (resetDefaults) {
    state.year = null;
  }
  if (h.month && /^\d{4}-\d{2}$/.test(h.month)) {
    state.month = h.month;
  } else if (resetDefaults) {
    state.month = "";
  }
  if (h.from && /^\d{4}-\d{2}-\d{2}$/.test(h.from)) {
    state.customFrom = h.from;
  } else if (resetDefaults) {
    state.customFrom = "";
  }
  if (h.to && /^\d{4}-\d{2}-\d{2}$/.test(h.to)) {
    state.customTo = h.to;
  } else if (resetDefaults) {
    state.customTo = "";
  }

  document.querySelectorAll("[data-scope]").forEach((b) => {
    b.setAttribute("aria-pressed", String(b.dataset.scope === state.scope));
  });
  const tfSel = $("timeframe-select");
  if (tfSel) tfSel.value = state.timeframe;
  if ($("custom-from-input")) $("custom-from-input").value = state.customFrom;
  if ($("custom-to-input")) $("custom-to-input").value = state.customTo;
  switchTab(state.activeTab, { updateHash: false });
}

function flashAutofilled(...elements) {
  for (const el of elements) {
    if (!el) continue;
    el.classList.remove("autofilled-flash");
    void el.offsetWidth;
    el.classList.add("autofilled-flash");
  }
}

function localIsoDate(offsetDays = 0) {
  const d = new Date();
  d.setDate(d.getDate() + offsetDays);
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

function parseSmartTxSearch(rawSearch, llcLbl = "LLC") {
  const result = {
    text: "",
    min_amount: null,
    max_amount: null,
    scope: "",
    only_one_off: false,
    only_uncategorized: false,
    tokens: [],
  };
  const raw = String(rawSearch || "").trim();
  if (!raw) return result;

  const customLlcTok = String(llcLbl || "LLC").trim().toLowerCase();
  const singleWordLlc = customLlcTok && !/\s/.test(customLlcTok) ? customLlcTok : "";
  const remaining = [];
  const parts = raw.match(/"[^"]*"|\S+/g) || [];

  for (const part of parts) {
    if (part.startsWith('"') && part.endsWith('"') && part.length >= 2) {
      remaining.push(part.slice(1, -1));
      continue;
    }
    const low = part.toLowerCase();

    const gtMatch = part.match(/^>=?\$?(\d[\d,]*(?:\.\d+)?)$/);
    if (gtMatch) {
      const val = Number(gtMatch[1].replace(/,/g, ""));
      if (Number.isFinite(val)) {
        result.min_amount = val;
        result.tokens.push(`≥$${val}`);
        continue;
      }
    }
    const ltMatch = part.match(/^<=?\$?(\d[\d,]*(?:\.\d+)?)$/);
    if (ltMatch) {
      const val = Number(ltMatch[1].replace(/,/g, ""));
      if (Number.isFinite(val)) {
        result.max_amount = val;
        result.tokens.push(`≤$${val}`);
        continue;
      }
    }
    if (low === "llc" || (singleWordLlc && low === singleWordLlc)) {
      result.scope = "llc";
      result.tokens.push(llcLbl || "LLC");
      continue;
    }
    if (low === "personal") {
      result.scope = "personal";
      result.tokens.push("Personal");
      continue;
    }
    if (low === "one-off" || low === "oneoff") {
      result.only_one_off = true;
      result.tokens.push("one-off");
      continue;
    }
    if (low === "uncategorized") {
      result.only_uncategorized = true;
      result.tokens.push("uncategorized");
      continue;
    }
    remaining.push(part);
  }

  result.text = remaining.join(" ").trim();
  return result;
}

const NL_MONTH_MAP = {
  jan: 1, january: 1,
  feb: 2, february: 2,
  mar: 3, march: 3,
  apr: 4, april: 4,
  may: 5,
  jun: 6, june: 6,
  jul: 7, july: 7,
  aug: 8, august: 8,
  sep: 9, sept: 9, september: 9,
  oct: 10, october: 10,
  nov: 11, november: 11,
  dec: 12, december: 12,
};

const NL_CATEGORY_HINTS = [
  ["groceries", /\b(grocer(?:y|ies)|supermarket|trader\s*joe|whole\s*foods|costco|market)\b/i],
  ["dining", /\b(dining|dinner|lunch|breakfast|coffee|cafe|bakery|restaurant|bar|pizza|sushi|takeout)\b/i],
  ["home", /\b(home|plumber|plumbing|electrician|handyman|yard|garden|lawn|hardware|repair|maintenance|furniture|contractor)\b/i],
  ["travel", /\b(travel|flight|airline|hotel|airbnb|uber|lyft|taxi|train|transit|parking|toll)\b/i],
  ["health", /\b(health|doctor|dentist|dental|pharmacy|medical|rx|clinic|therapy|gym)\b/i],
  ["utilities", /\b(utilit(?:y|ies)|electric|water|gas\s*bill|internet|wifi|phone\s*bill|telecom)\b/i],
  ["shopping", /\b(shopping|clothes|clothing|amazon|target|shoes|gift|gifts)\b/i],
  ["llc_software", /\b(software|saas|hosting|cloud|domain|api|subscription)\b/i],
];

function matchCategoryByText(rawText, categories, preferredScope = "") {
  const clean = String(rawText || "").trim().toLowerCase();
  if (!clean || !categories?.length) return null;

  const sorted = [...categories].sort((a, b) => {
    const aPref = preferredScope && a.entity_scope === preferredScope ? 0 : 1;
    const bPref = preferredScope && b.entity_scope === preferredScope ? 0 : 1;
    return aPref - bPref;
  });

  // 1. Exact name or slug match
  for (const c of sorted) {
    const nm = String(c.name || "").trim().toLowerCase();
    const sl = String(c.slug || "").trim().toLowerCase();
    const slPlain = sl.replace(/^llc_/, "").replace(/_/g, " ");
    if (clean === nm || clean === sl || clean === slPlain) return c;
  }

  // 2. Prefix / leading word match on category name (e.g. "Home" -> "Home & Maintenance")
  for (const c of sorted) {
    const nm = String(c.name || "").trim().toLowerCase();
    const words = nm.split(/[\s&/,+-]+/).filter((w) => w.length >= 3);
    if (words.some((w) => w === clean || (clean.length >= 4 && w.startsWith(clean)))) {
      return c;
    }
  }
  return null;
}

function parseNaturalLanguageTx(rawInput, categories = [], llcLbl = "LLC") {
  let working = String(rawInput || "").trim();
  if (!working) return null;

  const parsed = {
    tx_date: "",
    merchant_name: "",
    amount_usd: null,
    flow_kind: "expense",
    entity_scope: "",
    category_id: "",
    category_name: "",
    is_one_off: false,
    memo: "",
  };

  // 1. Extract explicit memo/note suffix or parenthetical note
  const memoNotes = [];
  working = working.replace(/\(([^)]{2,120})\)/g, (_, inner) => {
    memoNotes.push(inner.trim());
    return " ";
  });
  working = working.replace(/\b(?:memo|note)\s*:\s*([^,;]+)$/i, (_, inner) => {
    memoNotes.push(inner.trim());
    return " ";
  });

  // 2. Amount ($48.50 or leading/standalone number with optional $)
  let amtMatched = false;
  working = working.replace(/\$\s*(\d[\d,]*(?:\.\d{1,2})?)/, (_, num) => {
    const val = Number(num.replace(/,/g, ""));
    if (Number.isFinite(val) && val > 0) {
      parsed.amount_usd = Math.round(val * 100) / 100;
      amtMatched = true;
    }
    return " ";
  });
  if (!amtMatched) {
    working = working.replace(/(?:^|[\s,])(\d+(?:,\d{3})*(?:\.\d{1,2}))(?=$|[\s,])/, (_, num) => {
      const val = Number(num.replace(/,/g, ""));
      if (Number.isFinite(val) && val > 0) {
        parsed.amount_usd = Math.round(val * 100) / 100;
        amtMatched = true;
      }
      return " ";
    });
  }
  if (!amtMatched) {
    working = working.replace(/^(\d+(?:,\d{3})*)(?=\s+\S)/, (_, num) => {
      const val = Number(num.replace(/,/g, ""));
      if (Number.isFinite(val) && val > 0) {
        parsed.amount_usd = Math.round(val * 100) / 100;
        amtMatched = true;
      }
      return " ";
    });
  }

  // 3. Date (ISO YYYY-MM-DD, MM/DD/YYYY, MM/DD, today, yesterday, or Month Day)
  const isoMatch = working.match(/\b(\d{4}-\d{2}-\d{2})\b/);
  if (isoMatch) {
    parsed.tx_date = isoMatch[1];
    working = working.replace(isoMatch[0], " ");
  } else if (/\byesterday\b/i.test(working)) {
    parsed.tx_date = localIsoDate(-1);
    working = working.replace(/\byesterday\b/i, " ");
  } else if (/\btoday\b/i.test(working)) {
    parsed.tx_date = localIsoDate(0);
    working = working.replace(/\btoday\b/i, " ");
  } else {
    const slashMatch = working.match(/\b(\d{1,2})\/(\d{1,2})(?:\/(\d{2,4}))?\b/);
    if (slashMatch) {
      const mo = Number(slashMatch[1]);
      const dy = Number(slashMatch[2]);
      let yr = slashMatch[3] ? Number(slashMatch[3]) : new Date().getFullYear();
      if (yr < 100) yr += 2000;
      if (mo >= 1 && mo <= 12 && dy >= 1 && dy <= 31) {
        parsed.tx_date = `${yr}-${String(mo).padStart(2, "0")}-${String(dy).padStart(2, "0")}`;
        working = working.replace(slashMatch[0], " ");
      }
    } else {
      const monMatch = working.match(
        /\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t|tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\s+(\d{1,2})(?:,?\s*(\d{4}))?\b/i,
      );
      if (monMatch) {
        const mo = NL_MONTH_MAP[monMatch[1].toLowerCase()];
        const dy = Number(monMatch[2]);
        const yr = monMatch[3] ? Number(monMatch[3]) : new Date().getFullYear();
        if (mo && dy >= 1 && dy <= 31) {
          parsed.tx_date = `${yr}-${String(mo).padStart(2, "0")}-${String(dy).padStart(2, "0")}`;
          working = working.replace(monMatch[0], " ");
        }
      }
    }
  }

  // 4. One-off flag
  if (/\b(?:one[- ]?off|extraordinary)\b/i.test(working)) {
    parsed.is_one_off = true;
    working = working.replace(/\b(?:one[- ]?off|extraordinary)\b/gi, " ");
  }

  // 5. Scope (llc / custom llcLabel / business / personal)
  const escapedLlc = String(llcLbl || "LLC").trim().replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const llcRe = new RegExp(`\\b(?:llc|business${escapedLlc && escapedLlc.toLowerCase() !== "llc" ? `|${escapedLlc}` : ""})\\b`, "i");
  if (llcRe.test(working)) {
    parsed.entity_scope = "llc";
    working = working.replace(llcRe, " ");
  } else if (/\bpersonal\b/i.test(working)) {
    parsed.entity_scope = "personal";
    working = working.replace(/\bpersonal\b/i, " ");
  }

  // 6. Flow kind
  if (/\b(?:refund|reimbursement)\b/i.test(working)) {
    parsed.flow_kind = "refund";
    working = working.replace(/\b(?:refund|reimbursement)\b/i, " ");
  } else if (/\b(?:income|paycheck|payout|dividend)\b/i.test(working)) {
    parsed.flow_kind = "income";
    working = working.replace(/\b(?:income|paycheck|payout)\b/i, " ");
  } else if (/\b(?:estimated\s+tax|tax\s+payment|taxes|irs)\b/i.test(working)) {
    parsed.flow_kind = "tax";
    working = working.replace(/\b(?:tax\s+payment)\b/i, " ");
  } else if (/\btransfer\b/i.test(working)) {
    parsed.flow_kind = "transfer";
    working = working.replace(/\btransfer\b/i, " ");
  }

  // 7. Split comma clauses so trailing clauses like ", Home, one-off" match categories cleanly
  const rawClauses = working.split(",").map((s) => s.trim()).filter(Boolean);
  const keptClauses = [];
  let matchedCat = null;

  for (let i = 0; i < rawClauses.length; i += 1) {
    const clause = rawClauses[i];
    if (!matchedCat && parsed.flow_kind !== "tax" && parsed.flow_kind !== "transfer" && parsed.flow_kind !== "income") {
      const cat = matchCategoryByText(clause, categories, parsed.entity_scope);
      if (cat && (rawClauses.length > 1 || i > 0)) {
        matchedCat = cat;
        continue;
      }
    }
    keptClauses.push(clause);
  }

  let bodyText = keptClauses.join(" ").replace(/\s+/g, " ").trim();

  // If no comma clause matched a category, check individual trailing/keyword words
  if (!matchedCat && parsed.flow_kind !== "tax" && parsed.flow_kind !== "transfer" && parsed.flow_kind !== "income") {
    const words = bodyText.split(/\s+/).filter(Boolean);
    if (words.length >= 2) {
      const lastWord = words[words.length - 1];
      const cat = matchCategoryByText(lastWord, categories, parsed.entity_scope);
      if (cat) {
        matchedCat = cat;
        words.pop();
        bodyText = words.join(" ").trim();
      }
    }
    if (!matchedCat) {
      for (const [slugHint, reHint] of NL_CATEGORY_HINTS) {
        if (reHint.test(bodyText)) {
          const cat = categories.find((c) => {
            if (parsed.entity_scope && c.entity_scope !== parsed.entity_scope) return false;
            return c.slug === slugHint || c.slug === `llc_${slugHint}` || c.slug.includes(slugHint);
          }) || categories.find((c) => c.slug === slugHint || c.slug.includes(slugHint));
          if (cat) {
            matchedCat = cat;
            break;
          }
        }
      }
    }
  }

  if (matchedCat) {
    parsed.category_id = matchedCat.id;
    parsed.category_name = matchedCat.name;
    if (!parsed.entity_scope && matchedCat.entity_scope) {
      parsed.entity_scope = matchedCat.entity_scope;
    }
  }

  // 8. Extract payment rail word like leading/standalone "cash" into memo when other merchant words exist
  const cashMatch = bodyText.match(/\b(cash|venmo|zelle|check)\b/i);
  if (cashMatch) {
    const withoutRail = bodyText.replace(cashMatch[0], " ").replace(/\s+/g, " ").trim();
    if (withoutRail.length >= 2) {
      memoNotes.unshift(cashMatch[1].charAt(0).toUpperCase() + cashMatch[1].slice(1).toLowerCase());
      bodyText = withoutRail;
    }
  }

  // Clean stray prepositions/punctuation at edges
  bodyText = bodyText
    .replace(/^[,;\-\s]+|[,;\-\s]+$/g, "")
    .replace(/^(?:for|at|on|to|from)\s+/i, "")
    .replace(/\s+(?:for|at|on|to|from)$/i, "")
    .replace(/\s+/g, " ")
    .trim();

  if (bodyText && bodyText === bodyText.toLowerCase()) {
    bodyText = bodyText.charAt(0).toUpperCase() + bodyText.slice(1);
  }
  parsed.merchant_name = bodyText;
  parsed.memo = memoNotes.filter(Boolean).join(" · ");
  return parsed;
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

// ── Wake-Hub-Aware Offline Queue & Sync ───────────────────────────────────────

let _offlineSyncInFlight = false;

function updateOfflineUi() {
  const pendingCount = state.pendingOfflineActions.length;
  const pill = $("offline-status-pill");
  const banner = $("offline-queue-banner");
  const titleEl = $("offline-banner-title");
  const msgEl = $("offline-banner-msg");
  const syncBtn = $("offline-sync-btn");

  if (pill) {
    if (pendingCount > 0) {
      pill.textContent = `${pendingCount} Queued`;
      pill.hidden = false;
    } else if (state.offlineMode) {
      pill.textContent = "Offline";
      pill.hidden = false;
    } else {
      pill.hidden = true;
    }
  }

  if (banner) {
    if (pendingCount > 0) {
      banner.hidden = false;
      if (titleEl) {
        titleEl.textContent = `${pendingCount} manual transaction${pendingCount === 1 ? "" : "s"} queued offline`;
      }
      if (msgEl) {
        msgEl.textContent = state.offlineMode
          ? "Server is asleep or offline — queued items sync automatically as soon as it wakes."
          : "Ready to sync queued transactions to your ledger.";
      }
      if (syncBtn) syncBtn.textContent = "Sync Now";
    } else if (state.offlineMode) {
      banner.hidden = false;
      if (titleEl) titleEl.textContent = "Offline / Server Asleep";
      if (msgEl) {
        msgEl.textContent = "Showing cached data. Manual transactions will queue locally and sync on wake.";
      }
      if (syncBtn) syncBtn.textContent = "Check Connection";
    } else {
      banner.hidden = true;
    }
  }
}

async function refreshPendingOfflineActions() {
  state.pendingOfflineActions = await listOfflineActions();
  updateOfflineUi();
  return state.pendingOfflineActions;
}

async function syncOfflineQueue({ silent = false } = {}) {
  if (_offlineSyncInFlight) return 0;
  const pending = await refreshPendingOfflineActions();
  const awake = await checkServerAwake(2500);
  if (!awake) {
    state.offlineMode = true;
    updateOfflineUi();
    if (!silent) {
      showToast("Server is still waking up — queued items remain safe locally.", { tone: "warm" });
    }
    return 0;
  }

  state.offlineMode = false;
  if (!pending.length) {
    updateOfflineUi();
    if (!silent) {
      showToast("Connected to Spending Tracker.", { tone: "ok" });
      await refreshAll({ preserveTxScroll: true }).catch(() => {});
    }
    return 0;
  }

  _offlineSyncInFlight = true;
  const syncedIds = [];
  let droppedInvalid = 0;
  try {
    for (const item of pending) {
      if (item.kind !== "create_transaction") {
        syncedIds.push(item.client_id);
        continue;
      }
      const cleanBody = {};
      for (const [k, v] of Object.entries(item.payload || {})) {
        if (!k.startsWith("_")) cleanBody[k] = v;
      }
      try {
        await api("/api/transactions", { method: "POST", body: cleanBody });
        syncedIds.push(item.client_id);
      } catch (err) {
        if (err?.isOffline) {
          state.offlineMode = true;
          break;
        }
        if (err?.status === 401) {
          break;
        }
        if (err?.status && err.status >= 400 && err.status < 500) {
          // Drop permanently invalid queued payload (e.g. deleted account)
          syncedIds.push(item.client_id);
          droppedInvalid += 1;
        } else {
          break;
        }
      }
    }
    if (syncedIds.length) {
      await removeOfflineActions(syncedIds);
    }
  } finally {
    _offlineSyncInFlight = false;
  }

  await refreshPendingOfflineActions();
  const okCount = syncedIds.length - droppedInvalid;
  if (okCount > 0) {
    showToast(`Synced ${okCount} queued transaction${okCount === 1 ? "" : "s"}.`, { tone: "ok" });
    await refreshAll({ preserveTxScroll: true }).catch(() => {});
  } else if (droppedInvalid > 0) {
    showToast(`Removed ${droppedInvalid} queued item${droppedInvalid === 1 ? "" : "s"} that could no longer be applied.`, { tone: "warm" });
    renderTransactionsTable();
  }
  return okCount;
}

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

async function api(path, options = {}) {
  const opts = { credentials: "same-origin", redirect: "manual", ...options };
  if (opts.body && !(opts.body instanceof FormData) && typeof opts.body === "object") {
    opts.headers = tzHeaders({ "Content-Type": "application/json", ...(opts.headers || {}) });
    opts.body = JSON.stringify(opts.body);
  } else {
    opts.headers = tzHeaders(opts.headers || {});
  }
  let resp;
  try {
    resp = await fetch(path, opts);
  } catch (networkErr) {
    state.offlineMode = true;
    updateOfflineUi();
    const err = new Error("Offline or server asleep.");
    err.isOffline = true;
    err.cause = networkErr;
    throw err;
  }

  if (resp.type === "opaqueredirect" || resp.status === 530 || resp.status === 502) {
    state.offlineMode = true;
    updateOfflineUi();
    const err = new Error("Server is asleep or temporarily unreachable.");
    err.isOffline = true;
    err.status = resp.status;
    throw err;
  }

  if (resp.status === 401) {
    showAuthGate();
    const err = new Error("Please sign in again.");
    err.status = 401;
    throw err;
  }

  const fromOfflineCache = resp.headers.get("X-Spending-Offline-Cache") === "1";
  if (fromOfflineCache) {
    state.offlineMode = true;
    updateOfflineUi();
  } else if (resp.ok && state.offlineMode && path.startsWith("/api/")) {
    state.offlineMode = false;
    updateOfflineUi();
  }

  const text = await resp.text();
  let data = {};
  try {
    data = text ? JSON.parse(text) : {};
  } catch {
    data = { detail: text };
  }
  if (!resp.ok) {
    const err = new Error(data.detail || `Request failed (${resp.status})`);
    err.status = resp.status;
    if (resp.status === 503 && (data.offline || resp.headers.get("X-Spending-Offline-Cache") === "miss")) {
      err.isOffline = true;
      state.offlineMode = true;
      updateOfflineUi();
    }
    throw err;
  }
  return data;
}

// Mandatory Safari fallback for light-dismiss <dialog closedby="any"> (§5.3)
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

function wireLightDismissDialogs() {
  for (const dialog of document.querySelectorAll("dialog")) {
    dialog.querySelectorAll(".dialog-close-btn").forEach((btn) => {
      btn.addEventListener("click", () => dialog.close(""));
    });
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
  okBtn.classList.toggle("btn-danger-solid", Boolean(danger));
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

function wirePopoverFallbacks(btnId, popId, alignRight = false) {
  const btn = document.getElementById(btnId);
  const pop = document.getElementById(popId);
  if (!btn || !pop || pop.dataset.popFallbackWired === "1") return;
  pop.dataset.popFallbackWired = "1";

  const positionFallback = () => {
    const r = btn.getBoundingClientRect();
    const popW = Math.min(280, window.innerWidth - 16);
    const rawLeft = alignRight ? r.right - popW : r.left;
    const left = Math.max(8, Math.min(rawLeft, window.innerWidth - popW - 8));
    const top = Math.min(r.bottom + 6, window.innerHeight - 140);
    pop.style.setProperty("--suite-pop-top", `${Math.round(top)}px`);
    pop.style.setProperty("--suite-pop-left", `${Math.round(left)}px`);
  };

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

// ── Suite Switcher (Allowlist-Aware, Native Popover + Fallbacks) ──────────────

function initSuiteSwitcherFallbacks() {
  const btn = document.getElementById("suite-switcher-btn");
  const pop = document.getElementById("suite-switcher-popover");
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

function closeSuiteSwitcherPopover() {
  const pop = document.getElementById("suite-switcher-popover");
  if (!pop) return;
  if (typeof pop.hidePopover === "function") {
    try {
      if (pop.matches(":popover-open")) pop.hidePopover();
    } catch {
      /* ignore */
    }
  }
  pop.classList.remove(":popover-open");
  const btn = document.getElementById("suite-switcher-btn");
  if (btn && !Object.hasOwn(HTMLElement.prototype, "popover")) {
    btn.setAttribute("aria-expanded", "false");
  }
}

function updateSuiteAccountUser(label = "") {
  const el = document.getElementById("suite-account-user");
  if (!el) return;
  const text = String(label || "").trim();
  el.textContent = text;
  el.hidden = !text;
}

function renderSuiteSwitcher(suite, { allowMobileMenu = Boolean(state.user) } = {}) {
  const btn = document.getElementById("suite-switcher-btn");
  const appsSection = document.getElementById("suite-apps-section");
  const list = document.getElementById("suite-app-list");
  const footer = document.getElementById("suite-popover-footer");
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

// ── Auth ──────────────────────────────────────────────────────────────────────

const _darkSchemeMedia = window.matchMedia("(prefers-color-scheme: dark)");

function renderGoogleSignInButton(slotEl, options = {}) {
  if (!slotEl || !window.google?.accounts?.id) return;
  slotEl.replaceChildren();
  window.google.accounts.id.renderButton(slotEl, {
    type: "standard",
    size: "large",
    shape: "pill",
    text: "signin_with",
    width: 300,
    ...options,
    theme: _darkSchemeMedia.matches ? "filled_black" : "outline",
  });
}

function mountGoogleSignInButton(slotEl, options = {}) {
  renderGoogleSignInButton(slotEl, options);
  if (slotEl.dataset.gsiThemeBound === "1") return;
  slotEl.dataset.gsiThemeBound = "1";
  _darkSchemeMedia.addEventListener("change", () => {
    if (slotEl.isConnected && !slotEl.closest("[hidden]")) {
      renderGoogleSignInButton(slotEl, options);
    }
  });
}

function showAuthGate(errorText = "") {
  closeSuiteSwitcherPopover();
  updateSuiteAccountUser("");
  clearDupScanPoll({ resetCount: true });
  state.user = null;
  state.suite = null;
  renderSuiteSwitcher(null, { allowMobileMenu: false });
  $("app-shell").hidden = true;
  $("auth-view").hidden = false;
  const errEl = $("auth-error");
  if (errorText) {
    errEl.textContent = errorText;
    errEl.hidden = false;
  } else {
    errEl.hidden = true;
  }
  $("dev-login-wrap").hidden = !BOOT.dev_bypass_enabled;
  if (BOOT.google_oauth_client_id) {
    initGoogleButton();
  }
}

function initGoogleButton() {
  const slot = $("google-signin-slot");
  const tryRender = () => {
    if (!window.google?.accounts?.id) return false;
    window.google.accounts.id.initialize({
      client_id: BOOT.google_oauth_client_id,
      callback: async (response) => {
        try {
          await api("/api/auth/google", { method: "POST", body: { credential: response.credential } });
          await bootAuthenticated();
        } catch (err) {
          showAuthGate(err.message);
        }
      },
    });
    mountGoogleSignInButton(slot, { width: 300 });
    return true;
  };
  if (!tryRender()) {
    let attempts = 0;
    const iv = setInterval(() => {
      attempts += 1;
      if (tryRender() || attempts > 30) clearInterval(iv);
    }, 200);
  }
}

async function bootAuthenticated() {
  try {
    const me = await api("/api/me");
    state.user = me.user;
    state.suite = me.suite || null;
  } catch (err) {
    showAuthGate(err?.isOffline ? "Server is asleep or offline — reconnect to sign in." : "");
    return;
  }
  $("auth-view").hidden = true;
  $("app-shell").hidden = false;
  $("user-pill").textContent = state.user.email;
  updateSuiteAccountUser(state.user.email);
  renderSuiteSwitcher(state.suite);
  await refreshPendingOfflineActions();
  await Promise.all([refreshAll(), refreshPortfolioContext(), loadAdvisorThread()]);
  if (state.pendingOfflineActions.length) {
    syncOfflineQueue({ silent: true });
  }
}

// ── Data Loading ──────────────────────────────────────────────────────────────

function buildOverviewParams() {
  const params = new URLSearchParams({
    scope: state.scope,
    timeframe: state.timeframe,
  });
  if (state.timeframe === "full_year" || state.timeframe === "ytd") {
    if (state.year) params.set("year", String(state.year));
  }
  if (state.timeframe === "month" && state.month) {
    params.set("month", state.month);
  }
  if (state.timeframe === "custom") {
    if (state.customFrom) params.set("date_from", state.customFrom);
    if (state.customTo) params.set("date_to", state.customTo);
  }
  return params;
}

async function refreshAll({ preserveTxScroll = false } = {}) {
  const params = buildOverviewParams();
  const [ov, rulesRes, impRes] = await Promise.all([
    api(`/api/overview?${params.toString()}`),
    api("/api/rules").catch((err) => {
      if (err?.isOffline) return { rules: state.rules };
      throw err;
    }),
    api("/api/imports").catch((err) => {
      if (err?.isOffline) return { imports: state.imports };
      throw err;
    }),
  ]);
  state.overview = ov;
  state.accounts = ov.accounts || [];
  state.categories = ov.categories_master || [];
  state.rules = rulesRes.rules || [];
  state.imports = impRes.imports || [];
  state.swarmSuggestions = ov.ai_suggestions || [];

  syncTimeframeControls();
  syncEntityLabels();
  renderOverview();
  renderAiCategorizeCard();
  renderTriageCard();
  renderSettingsTab();
  if (!state.advisorStreaming && state.threads.length) {
    renderAdvisorSidebar();
  }
  await refreshTransactions({ preserveScroll: preserveTxScroll });
}

function buildTransactionFilterParams({ includePaging = true, append = false } = {}) {
  const smart = parseSmartTxSearch(state.txFilters.search, llcLabel());
  const effectiveScope = smart.scope || state.scope;
  const params = new URLSearchParams({
    scope: effectiveScope,
    sort_by: state.txSort.by,
    sort_dir: state.txSort.dir,
  });
  if (includePaging) {
    params.set("limit", "500");
    params.set("offset", append ? String(state.transactions.length) : "0");
  }
  const localMonth = monthDateBounds(state.txFilters.month);
  if (state.txFilters.date_from || state.txFilters.date_to) {
    if (state.txFilters.date_from) params.set("date_from", state.txFilters.date_from);
    if (state.txFilters.date_to) params.set("date_to", state.txFilters.date_to);
  } else if (localMonth) {
    params.set("date_from", localMonth.date_from);
    params.set("date_to", localMonth.date_to);
  } else if (state.overview?.date_from && state.timeframe !== "all") {
    params.set("date_from", state.overview.date_from);
    params.set("date_to", state.overview.date_to);
  }
  if (smart.text) params.set("search", smart.text);
  if (state.txFilters.account_id) params.set("account_id", state.txFilters.account_id);
  if (state.txFilters.category_id) params.set("category_id", state.txFilters.category_id);
  if (state.txFilters.flow_kind) params.set("flow_kind", state.txFilters.flow_kind);
  if (state.txFilters.only_one_off || smart.only_one_off) params.set("only_one_off", "true");
  if (smart.only_uncategorized) params.set("only_uncategorized", "true");

  const minAmt = state.txFilters.min_amount !== "" && !Number.isNaN(Number(state.txFilters.min_amount))
    ? Number(state.txFilters.min_amount)
    : smart.min_amount;
  const maxAmt = state.txFilters.max_amount !== "" && !Number.isNaN(Number(state.txFilters.max_amount))
    ? Number(state.txFilters.max_amount)
    : smart.max_amount;
  if (minAmt !== null && Number.isFinite(minAmt)) {
    params.set("min_amount", String(minAmt));
  }
  if (maxAmt !== null && Number.isFinite(maxAmt)) {
    params.set("max_amount", String(maxAmt));
  }
  return params;
}

function monthDateBounds(ym) {
  if (!ym || ym.length !== 7) return null;
  const [y, m] = ym.split("-").map(Number);
  if (!y || !m) return null;
  const lastDay = new Date(y, m, 0).getDate();
  const mm = String(m).padStart(2, "0");
  return {
    date_from: `${y}-${mm}-01`,
    date_to: `${y}-${mm}-${String(lastDay).padStart(2, "0")}`,
  };
}

async function refreshTransactions({ preserveScroll = false, append = false } = {}) {
  const wrapper = $("tx-table-wrapper");
  const prevScroll = (preserveScroll || append) && wrapper ? wrapper.scrollTop : 0;
  if (!append) {
    state.selectedTxIds.clear();
  }
  const params = buildTransactionFilterParams({ includePaging: true, append });
  const res = await api(`/api/transactions?${params.toString()}`);
  const fetched = res.transactions || [];
  state.transactions = append ? [...state.transactions, ...fetched] : fetched;
  state.txTotalCount = Number(res.total_count ?? state.transactions.length);
  state.txSummary = res.summary || null;
  renderTransactionsTable();
  if ((preserveScroll || append) && wrapper) {
    wrapper.scrollTop = prevScroll;
  }
}

async function downloadExport(format = "csv") {
  try {
    let params;
    if (format === "csv") {
      params = buildTransactionFilterParams({ includePaging: false });
      params.set("format", "csv");
    } else if (format === "tax_csv") {
      params = new URLSearchParams({ format: "tax_csv", timeframe: state.timeframe });
      if ((state.timeframe === "full_year" || state.timeframe === "ytd") && state.year) {
        params.set("year", String(state.year));
      }
      if (state.timeframe === "month" && state.month) {
        params.set("month", state.month);
      }
      if (state.timeframe === "custom") {
        if (state.customFrom) params.set("date_from", state.customFrom);
        if (state.customTo) params.set("date_to", state.customTo);
      }
    } else {
      params = new URLSearchParams({ format: "json" });
    }
    const resp = await fetch(`/api/export?${params.toString()}`, {
      credentials: "same-origin",
      headers: tzHeaders(),
    });
    if (resp.status === 401) {
      showAuthGate();
      return;
    }
    if (!resp.ok) throw new Error(`Export failed (${resp.status})`);
    const blob = await resp.blob();
    const disp = resp.headers.get("Content-Disposition") || "";
    const match = disp.match(/filename="([^"]+)"/);
    const filename = match ? match[1] : `spending-export.${format === "json" ? "json" : "csv"}`;
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.append(a);
    a.click();
    a.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    showToast(`Downloaded ${filename}.`, { tone: "ok" });
  } catch (err) {
    showToast(err.message || "Export failed.", { tone: "danger" });
  }
}

async function refreshPortfolioContext() {
  try {
    const res = await api("/api/portfolio-context");
    state.portfolio = res.portfolio;
  } catch {
    state.portfolio = { configured: false, connected: false, found: false };
  }
  renderPortfolioBridge();
}

// ── Topbar & Timeframe Sync ───────────────────────────────────────────────────

function syncTimeframeControls() {
  const ov = state.overview;
  if (!ov) return;
  const years = ov.available_years || [];
  const months = ov.available_months || [];

  const yearSel = $("year-select");
  yearSel.replaceChildren();
  for (const y of years) {
    const opt = document.createElement("option");
    opt.value = String(y);
    opt.textContent = String(y);
    yearSel.append(opt);
  }
  if (years.length && (!state.year || !years.includes(state.year))) {
    state.year = years[0];
  }
  if (state.year) yearSel.value = String(state.year);
  yearSel.hidden = !(state.timeframe === "full_year" || state.timeframe === "ytd") || !years.length;

  const monthSel = $("month-select");
  monthSel.replaceChildren();
  for (const m of months) {
    const opt = document.createElement("option");
    opt.value = m;
    opt.textContent = m;
    monthSel.append(opt);
  }
  if (months.length && (!state.month || !months.includes(state.month))) {
    state.month = months[0];
  }
  if (state.month) monthSel.value = state.month;
  monthSel.hidden = state.timeframe !== "month" || !months.length;

  const isCustom = state.timeframe === "custom";
  const fromIn = $("custom-from-input");
  const toIn = $("custom-to-input");
  if (fromIn) {
    fromIn.hidden = !isCustom;
    if (isCustom && !fromIn.value && ov.date_from) fromIn.value = ov.date_from;
  }
  if (toIn) {
    toIn.hidden = !isCustom;
    if (isCustom && !toIn.value && ov.date_to) toIn.value = ov.date_to;
  }
  const tfSel = $("timeframe-select");
  if (tfSel && tfSel.value !== state.timeframe) tfSel.value = state.timeframe;

  $("sample-banner").hidden = !ov.is_sample_data;
  const spendPill = $("topbar-spend-pill");
  spendPill.textContent = `${fmtUsd(ov.kpis?.baseline_spend_usd || 0)} Base`;
  spendPill.title = `${fmtUsd(ov.kpis?.baseline_spend_usd || 0)} Baseline Spend · ${ov.timeframe_label}`;

  const scopeTitle = state.scope === "combined" ? `Combined (Personal + ${llcLabel()})` : scopeLabel(state.scope);
  const winCap = $("overview-window-caption");
  if (winCap) {
    winCap.textContent = `${scopeTitle} · ${ov.timeframe_label} (${ov.date_from || "—"} to ${ov.date_to || "—"})`;
  }
  const printMeta = $("print-summary-meta");
  if (printMeta) {
    printMeta.textContent = `${scopeTitle} · ${ov.timeframe_label} (${ov.date_from || "—"} to ${ov.date_to || "—"}) · Printed ${new Date().toLocaleDateString("en-US")}`;
  }

  const triageTotal = Math.max(Number(ov.triage?.total_count || 0), state.swarmSuggestions.length);
  const badge = $("badge-triage");
  badge.textContent = String(triageTotal);
  badge.hidden = triageTotal === 0;
}

// ── Tab 1: Overview ───────────────────────────────────────────────────────────

function renderOverview() {
  const ov = state.overview;
  if (!ov) return;
  const hasData = (ov.total_all_transactions || 0) > 0;
  $("empty-onboarding-card").hidden = hasData;

  const k = ov.kpis || {};
  const kpiGrid = $("overview-kpis");
  kpiGrid.replaceChildren();

  const lbl = llcLabel();
  const cards = [
    {
      label: "Baseline Spend",
      value: fmtUsd(k.baseline_spend_usd),
      sub: `${fmtUsd(k.monthly_baseline_avg_usd)}/mo · ${fmtUsd(k.annualized_baseline_usd)}/yr annualized`,
    },
    {
      label: "Total Spend (incl. One-offs)",
      value: fmtUsd(k.total_spend_usd),
      sub: k.one_off_spend_usd > 0
        ? `Includes ${fmtUsd(k.one_off_spend_usd)} flagged one-offs`
        : "No one-offs flagged in window",
    },
    {
      label: (k.tax_refunds_usd || 0) > 0 ? "Taxes Paid (Net)" : "Taxes Paid (Separate)",
      value: fmtUsd(k.taxes_usd),
      sub: (k.tax_refunds_usd || 0) > 0
        ? `Paid ${fmtUsd(k.taxes_paid_gross_usd)} · Refunds ${fmtUsd(k.tax_refunds_usd)}`
        : "Federal/state taxes excluded from living spend",
    },
    {
      label: "Net Brokerage Draw",
      value: fmtUsd(k.net_schwab_draw_usd, true),
      sub: (() => {
        if ((k.schwab_draws_llc_usd || 0) > 0) {
          const parts = [
            `Personal ${fmtUsd(k.schwab_draws_personal_usd || 0)}`,
            `${lbl} ${fmtUsd(k.schwab_draws_llc_usd || 0)}`,
          ];
          if ((k.schwab_contributions_usd || 0) > 0) {
            parts.push(`Back ${fmtUsd(k.schwab_contributions_usd)}`);
          }
          return parts.join(" · ");
        }
        return `From brokerage ${fmtUsd(k.schwab_draws_usd)} · Back ${fmtUsd(k.schwab_contributions_usd)}`;
      })(),
    },
    {
      label: `Net ${lbl} Funding`,
      value: fmtUsd(k.net_llc_funding_usd, true),
      sub: (() => {
        const parts = [];
        if ((k.llc_from_brokerage_usd || 0) !== 0) {
          parts.push(`Brokerage ${fmtUsd(k.llc_from_brokerage_usd)}`);
        }
        if ((k.llc_from_personal_usd || 0) !== 0) {
          parts.push(`Personal ${fmtUsd(k.llc_from_personal_usd)}`);
        }
        return parts.length ? parts.join(" · ") : `Brokerage & Personal transfers into ${lbl}`;
      })(),
    },
  ];

  for (const c of cards) {
    const el = document.createElement("div");
    el.className = "kpi-card";
    const lbl = document.createElement("div");
    lbl.className = "kpi-label";
    lbl.textContent = c.label;
    const val = document.createElement("div");
    val.className = "kpi-val num";
    val.textContent = c.value;
    const sub = document.createElement("div");
    sub.className = "kpi-sub";
    sub.textContent = c.sub;
    el.append(lbl, val, sub);
    kpiGrid.append(el);
  }

  // Personal vs LLC side-by-side split card (when viewing Combined and there is data)
  const splitCard = $("entity-split-card");
  const showSplit = hasData && state.scope === "combined";
  splitCard.hidden = !showSplit;
  if (showSplit) {
    const sp = ov.entity_split || {};
    const grid = $("entity-split-grid");
    grid.replaceChildren();
    for (const [key, title, badgeClass] of [
      ["personal", "Personal Living", "pill-accent"],
      ["llc", lbl, "pill-llc"],
    ]) {
      const d = sp[key] || {};
      const box = document.createElement("div");
      box.className = "split-box";
      const head = document.createElement("div");
      head.className = "row-between";
      const h3 = document.createElement("strong");
      h3.textContent = title;
      const badge = document.createElement("span");
      badge.className = `pill ${badgeClass} num`;
      badge.textContent = `${fmtUsd(d.total_usd || 0)} Total`;
      head.append(h3, badge);

      const line1 = document.createElement("div");
      line1.className = "muted num";
      line1.style.fontSize = "0.85rem";
      const ann = ov.active_months ? (Number(d.baseline_usd || 0) / ov.active_months) * 12 : 0;
      line1.textContent = `Baseline: ${fmtUsd(d.baseline_usd || 0)} (~${fmtUsd(ann)}/yr) · One-offs: ${fmtUsd(d.one_off_usd || 0)}`;

      const line2 = document.createElement("div");
      line2.className = "muted num";
      line2.style.fontSize = "0.82rem";
      line2.textContent = `Taxes: ${fmtUsd(d.tax_usd || 0)} · Income: ${fmtUsd(d.income_usd || 0)}`;

      box.append(head, line1, line2);
      grid.append(box);
    }
  }

  renderPortfolioRunwayStrip();

  const onSelectCategory = (catId) => {
    state.txFilters.category_id = catId;
    txCategoryFilterPicker?.setValue(catId);
    switchTab("transactions");
    refreshTransactions();
  };
  renderCategoryBars($("category-bars-container"), ov.categories || [], onSelectCategory, lbl);
  renderCategoryDonut(
    $("category-donut-container"),
    ov.categories || [],
    Number(k.total_spend_usd || 0),
    onSelectCategory,
    lbl,
  );
  renderMonthlyTrendSection();
  renderTopMerchants(ov, lbl);
  renderRecurringCharges(ov, lbl);
}

function renderPortfolioRunwayStrip() {
  const strip = $("portfolio-runway-strip");
  const grid = $("portfolio-runway-grid");
  if (!strip || !grid) return;

  const p = state.portfolio;
  const ov = state.overview;
  const hasData = (ov?.total_all_transactions || 0) > 0;
  const totInv = Number(p?.total_investable_usd || 0);
  if (!p?.found || !hasData || totInv <= 0) {
    strip.hidden = true;
    grid.replaceChildren();
    return;
  }

  strip.hidden = false;
  const coreInv = Number(p.core_investable_usd || totInv);
  const fiCash = Number(p.fixed_income_and_cash_usd || 0);
  const life = p.life_context || {};
  const otherInc = Number(life.other_annual_income_usd || 0);
  const targetSpend = Number(life.annual_spending_usd || 0);

  const activeM = Math.max(1, Number(ov.active_months || 1));
  const pSplit = ov.entity_split?.personal || {};
  const lSplit = ov.entity_split?.llc || {};
  const k = ov.kpis || {};
  const lbl = llcLabel();

  const annPersonalBase = (Number(pSplit.baseline_usd || 0) / activeM) * 12;
  const annLlcTotal = (Number(lSplit.total_usd || 0) / activeM) * 12;
  const annCombinedBase = annPersonalBase + annLlcTotal;
  const annActiveBase = Number(k.annualized_baseline_usd || 0);
  const annActiveTotal = Number(k.annualized_total_usd || 0);

  // Active view withdrawal rate & runway (mirrors app/prompts.py:131-166)
  const netDrawActive = Math.max(0, annActiveBase - otherInc);
  const netDrawExLlc = Math.max(0, annPersonalBase - otherInc);
  const netDrawWithLlc = Math.max(0, annCombinedBase - otherInc);

  const wrActiveTot = (netDrawActive / totInv) * 100;
  const wrActiveCore = coreInv > 0 ? (netDrawActive / coreInv) * 100 : 0;
  const wrExLlcTot = (netDrawExLlc / totInv) * 100;
  const wrWithLlcTot = (netDrawWithLlc / totInv) * 100;

  const runwayActiveYrs = (netDrawActive > 0 && fiCash > 0) ? (fiCash / netDrawActive) : null;
  const runwayExLlcYrs = (netDrawExLlc > 0 && fiCash > 0) ? (fiCash / netDrawExLlc) : null;

  const metaEl = $("portfolio-runway-meta");
  if (metaEl) {
    metaEl.textContent = `${fmtUsd(totInv)} Investable · As of ${p.as_of_date || "Latest"}`;
  }
  const samplePill = $("portfolio-runway-sample-pill");
  if (samplePill) samplePill.hidden = !p.is_sample_portfolio;

  const showLlcDelta = state.scope === "combined" && annLlcTotal > 0;
  const wrTone = wrActiveTot > 5.0 ? "text-danger" : (wrActiveTot > 4.0 ? "text-warm" : "text-ok");

  const stats = [
    {
      label: showLlcDelta
        ? `Implied Withdrawal Rate (incl. ${lbl})`
        : `Implied Withdrawal Rate (${scopeLabel(state.scope)})`,
      value: `${wrActiveTot.toFixed(2)}%`,
      valClass: wrTone,
      sub: (() => {
        const parts = [`${wrActiveCore.toFixed(2)}% of Core`];
        if (showLlcDelta) {
          parts.push(`ex-${lbl}: ${wrExLlcTot.toFixed(2)}%`);
        } else if (state.scope === "personal" && annLlcTotal > 0) {
          parts.push(`w/ ${lbl}: ${wrWithLlcTot.toFixed(2)}%`);
        }
        if (otherInc > 0) parts.push(`net of ${fmtUsd(otherInc)}/yr income`);
        return parts.join(" · ");
      })(),
    },
    {
      label: "FI + Cash Runway",
      value: runwayActiveYrs !== null
        ? `${runwayActiveYrs.toFixed(1)} yrs`
        : (netDrawActive <= 0 ? "Covered" : "—"),
      valClass: runwayActiveYrs !== null && runwayActiveYrs >= 5 ? "text-ok" : "",
      sub: (() => {
        const parts = [`${fmtUsd(fiCash)} FI + cash sleeve`];
        if (showLlcDelta && runwayExLlcYrs !== null) {
          parts.push(`ex-${lbl}: ${runwayExLlcYrs.toFixed(1)} yrs`);
        }
        return parts.join(" · ");
      })(),
    },
  ];

  if (targetSpend > 0) {
    const diff = annActiveBase - targetSpend;
    const diffPct = (diff / targetSpend) * 100;
    const over = diff > 0;
    const sign = over ? "+" : "";
    stats.push({
      label: "vs. Portfolio Target Spend",
      value: `${fmtUsd(diff, true)}/yr`,
      valueNote: `(${sign}${diffPct.toFixed(1)}%)`,
      valClass: over ? (diffPct >= 10 ? "text-warm" : "") : "text-ok",
      sub: (() => {
        const parts = [`Pace ${fmtUsd(annActiveBase)}/yr vs ${fmtUsd(targetSpend)}/yr target`];
        if (Number(k.one_off_spend_usd || 0) > 0) {
          parts.push(`${fmtUsd(annActiveTotal)}/yr w/ one-offs`);
        }
        return parts.join(" · ");
      })(),
    });
  } else {
    stats.push({
      label: "Annualized Net Draw",
      value: `${fmtUsd(netDrawActive)}/yr`,
      valClass: "",
      sub: Number(k.one_off_spend_usd || 0) > 0
        ? `Baseline pace (${fmtUsd(annActiveTotal)}/yr incl. one-offs)`
        : `Annualized from ${ov.timeframe_label}`,
    });
  }

  grid.replaceChildren();
  for (const s of stats) {
    const box = document.createElement("div");
    box.className = "runway-stat";
    const lab = document.createElement("div");
    lab.className = "runway-label";
    lab.textContent = s.label;
    const val = document.createElement("div");
    val.className = `runway-val num${s.valClass ? ` ${s.valClass}` : ""}`;
    val.textContent = s.value;
    if (s.valueNote) {
      const noteSpan = document.createElement("span");
      noteSpan.className = "runway-pct";
      noteSpan.textContent = ` ${s.valueNote}`;
      val.append(noteSpan);
    }
    const sub = document.createElement("div");
    sub.className = "runway-sub num";
    sub.textContent = s.sub;
    box.append(lab, val, sub);
    grid.append(box);
  }
}

function renderTopMerchants(ov, lbl) {
  const list = $("top-merchants-list");
  const cap = $("top-merchants-caption");
  if (!list) return;
  list.replaceChildren();

  const items = ov?.top_merchants || [];
  if (cap) {
    cap.textContent = items.length
      ? `Top ${items.length} merchants in ${ov.timeframe_label} · Click any row for YTD & full history`
      : "Highest spend in active window · Click any merchant for full history";
  }

  if (!items.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "No merchant spending in this timeframe yet.";
    list.append(p);
    return;
  }

  for (const m of items.slice(0, 12)) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "merchant-row";
    btn.title = `Inspect all transactions for ${m.merchant_name}`;
    btn.addEventListener("click", () => {
      openMerchantDrilldown({
        merchant_key: m.merchant_key,
        merchant_name: m.merchant_name,
        entity_scope: m.entity_scope,
      });
    });

    const main = document.createElement("div");
    main.className = "merchant-row-main";
    const titleRow = document.createElement("div");
    titleRow.className = "merchant-row-title";
    const nameEl = document.createElement("strong");
    nameEl.textContent = m.merchant_name || m.merchant_key;
    titleRow.append(nameEl);
    if (m.entity_scope === "llc") {
      const tag = document.createElement("span");
      tag.className = "pill pill-llc";
      tag.textContent = lbl;
      titleRow.append(tag);
    }

    const avgUsd = m.tx_count > 0 ? Number(m.total_usd || 0) / m.tx_count : 0;
    const sub = document.createElement("div");
    sub.className = "merchant-row-sub num";
    sub.textContent = `${m.category_name || "Uncategorized"} · ${m.tx_count} charge${m.tx_count === 1 ? "" : "s"} · avg ${fmtUsd(avgUsd)}`;
    main.append(titleRow, sub);

    const right = document.createElement("div");
    right.className = "merchant-row-right num";
    const amt = document.createElement("div");
    amt.className = "merchant-row-amt";
    amt.textContent = fmtUsd(m.total_usd);
    right.append(amt);

    btn.append(main, right);
    list.append(btn);
  }
}

function renderRecurringCharges(ov, lbl) {
  const list = $("recurring-charges-list");
  const pill = $("recurring-summary-pill");
  const cap = $("recurring-caption");
  if (!list) return;
  list.replaceChildren();

  const rec = ov?.recurring || { items: [], count: 0, monthly_run_rate_usd: 0, annual_run_rate_usd: 0, price_creep_count: 0 };
  const items = rec.items || [];

  if (pill) {
    if (items.length > 0) {
      pill.hidden = false;
      pill.textContent = `${fmtUsd(rec.monthly_run_rate_usd)}/mo · ${fmtUsd(rec.annual_run_rate_usd)}/yr`;
    } else {
      pill.hidden = true;
    }
  }
  if (cap) {
    const creepPart = rec.price_creep_count > 0
      ? ` · ${rec.price_creep_count} price hike${rec.price_creep_count === 1 ? "" : "s"} detected`
      : "";
    cap.textContent = items.length
      ? `${rec.count} recurring bill${rec.count === 1 ? "" : "s"} detected from cadence${creepPart} · Click to drill in`
      : "Monthly, quarterly, and annual charges appear automatically once 2+ cycles are imported.";
  }

  if (!items.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "No recurring subscriptions or fixed bills detected yet.";
    list.append(p);
    return;
  }

  const cadenceLabels = {
    monthly: ["Monthly", "mo"],
    quarterly: ["Quarterly", "qtr"],
    annual: ["Annual", "yr"],
  };

  for (const item of items.slice(0, 15)) {
    const [cadLabel, cadUnit] = cadenceLabels[item.cadence] || ["Recurring", "mo"];
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "merchant-row recurring-row";
    btn.title = `Inspect recurring history for ${item.merchant_name}`;
    btn.addEventListener("click", () => {
      openMerchantDrilldown({
        merchant_key: item.merchant_key,
        merchant_name: item.merchant_name,
        entity_scope: item.entity_scope,
        category_id: item.category_id,
      });
    });

    const main = document.createElement("div");
    main.className = "merchant-row-main";

    const titleRow = document.createElement("div");
    titleRow.className = "merchant-row-title";
    const nameEl = document.createElement("strong");
    nameEl.textContent = item.merchant_name || item.merchant_key;
    const cadPill = document.createElement("span");
    cadPill.className = "pill";
    cadPill.textContent = cadLabel;
    titleRow.append(nameEl, cadPill);
    if (item.entity_scope === "llc") {
      const tag = document.createElement("span");
      tag.className = "pill pill-llc";
      tag.textContent = lbl;
      titleRow.append(tag);
    }
    if (item.price_creep) {
      const creep = document.createElement("span");
      creep.className = "pill pill-warm num";
      creep.textContent = `+${fmtUsd(item.price_creep_monthly_usd)}/mo`;
      creep.title = `Latest ${fmtExactUsd(item.latest_amount_usd)} vs prior median ${fmtExactUsd(item.median_amount_usd)} (+${Number(item.delta_pct || 0).toFixed(0)}%)`;
      titleRow.append(creep);
    }

    const sub = document.createElement("div");
    sub.className = "merchant-row-sub num";
    sub.textContent = `${item.category_name || "Uncategorized"} · Next est. ${item.next_expected_date} · ${item.occurrences} charges`;
    main.append(titleRow, sub);

    const right = document.createElement("div");
    right.className = "merchant-row-right num";
    const amt = document.createElement("div");
    amt.className = "merchant-row-amt";
    amt.textContent = `${fmtExactUsd(item.latest_amount_usd)}/${cadUnit}`;
    const ann = document.createElement("div");
    ann.className = "merchant-row-meta";
    ann.textContent = `${fmtUsd(item.annual_equivalent_usd)}/yr`;
    right.append(amt, ann);

    btn.append(main, right);
    list.append(btn);
  }
}

function formatMonthLabel(ym) {
  if (!ym || ym.length < 7) return ym || "";
  const [y, m] = ym.split("-").map(Number);
  if (!y || !m) return ym;
  return new Date(y, m - 1, 1).toLocaleDateString("en-US", { month: "long", year: "numeric" });
}

async function jumpToMonthTransactions(ym, categoryId = "") {
  // Keep Overview's global timeframe (e.g. Trailing 12M) intact; apply month locally to Transactions!
  state.txFilters.month = ym;
  state.txFilters.date_from = "";
  state.txFilters.date_to = "";
  if ($("tx-date-from")) $("tx-date-from").value = "";
  if ($("tx-date-to")) $("tx-date-to").value = "";
  state.txFilters.category_id = categoryId;
  txCategoryFilterPicker?.setValue(categoryId);
  state.txFilters.flow_kind = "expense";
  $("tx-flow-filter").value = "expense";
  state.txSort = { by: "amount", dir: "desc" };
  switchTab("transactions");
  await refreshTransactions();
}

function renderMonthlyTrendSection() {
  const ov = state.overview;
  if (!ov) return;
  const series = ov.monthly_trend || [];
  const lbl = llcLabel();

  if (state.selectedTrendMonth && !series.some((m) => m.month === state.selectedTrendMonth)) {
    state.selectedTrendMonth = "";
  }

  renderMonthlyTrendChart($("monthly-trend-container"), series, state.trendMode, {
    llcLabel: lbl,
    selectedMonth: state.selectedTrendMonth,
    onSelectMonth: (ym) => {
      state.selectedTrendMonth = state.selectedTrendMonth === ym ? "" : ym;
      renderMonthlyTrendSection();
    },
  });

  const panel = $("monthly-drilldown");
  const entry = series.find((m) => m.month === state.selectedTrendMonth);
  if (!entry) {
    panel.hidden = true;
    panel.replaceChildren();
    return;
  }

  panel.hidden = false;
  panel.replaceChildren();

  const head = document.createElement("div");
  head.className = "month-drilldown-head";

  const left = document.createElement("div");
  const titleRow = document.createElement("div");
  titleRow.className = "row-inline";
  const title = document.createElement("strong");
  title.style.fontSize = "0.96rem";
  title.textContent = `${formatMonthLabel(entry.month)} — Top Categories`;
  const totalPill = document.createElement("span");
  totalPill.className = "pill pill-accent num";
  totalPill.textContent = `${fmtUsd(entry.total_usd)} Spend`;
  titleRow.append(title, totalPill);

  const metaParts = [];
  if (state.scope === "combined") {
    metaParts.push(`Personal ${fmtUsd(entry.personal_usd)}`);
    if (entry.llc_usd > 0) metaParts.push(`${lbl} ${fmtUsd(entry.llc_usd)}`);
  }
  if (entry.one_off_usd > 0) metaParts.push(`One-offs ${fmtUsd(entry.one_off_usd)}`);
  if (entry.tax_usd > 0) metaParts.push(`Taxes ${fmtUsd(entry.tax_usd)}`);
  const meta = document.createElement("div");
  meta.className = "muted num";
  meta.style.fontSize = "0.8rem";
  meta.textContent = `${metaParts.join(" · ")}${metaParts.length ? " · " : ""}Click a category to inspect its rows`;
  left.append(titleRow, meta);

  const actions = document.createElement("div");
  actions.className = "row-inline";
  const inspectBtn = document.createElement("button");
  inspectBtn.type = "button";
  inspectBtn.className = "btn btn-sm";
  inspectBtn.textContent = `View ${formatMonthLabel(entry.month)} Expenses`;
  inspectBtn.addEventListener("click", () => jumpToMonthTransactions(entry.month));

  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.className = "btn btn-ghost btn-sm";
  closeBtn.setAttribute("aria-label", "Close monthly category breakdown");
  closeBtn.append(makeSvgIcon("x"));
  closeBtn.addEventListener("click", () => {
    state.selectedTrendMonth = "";
    renderMonthlyTrendSection();
  });

  actions.append(inspectBtn, closeBtn);
  head.append(left, actions);

  const barsWrap = document.createElement("div");
  renderCategoryBars(
    barsWrap,
    entry.top_categories || [],
    (catId) => jumpToMonthTransactions(entry.month, catId),
    lbl,
  );

  panel.append(head, barsWrap);
}

// ── Lightweight Searchable Category Picker (type + ↑↓ + Enter) ────────────────

let activePickerSession = null;
let sharedPickerMenu = null;
let pickerOptionSeq = 0;

function ensurePickerMenu(anchorInput) {
  if (!sharedPickerMenu) {
    sharedPickerMenu = document.createElement("div");
    sharedPickerMenu.id = "cat-picker-menu";
    sharedPickerMenu.className = "cat-picker-menu";
    sharedPickerMenu.setAttribute("role", "listbox");
    sharedPickerMenu.hidden = true;
    // Prevent blur before option click fires
    sharedPickerMenu.addEventListener("mousedown", (e) => e.preventDefault());
  }
  const host = anchorInput.closest("dialog[open]") || document.body;
  if (sharedPickerMenu.parentNode !== host) {
    host.append(sharedPickerMenu);
  }
  return sharedPickerMenu;
}

function closeActivePicker({ restoreLabel = true } = {}) {
  if (!activePickerSession) return;
  const { input, getSelectedLabel } = activePickerSession;
  input.setAttribute("aria-expanded", "false");
  input.removeAttribute("aria-activedescendant");
  if (restoreLabel) {
    input.value = getSelectedLabel();
  }
  if (sharedPickerMenu) {
    sharedPickerMenu.hidden = true;
    sharedPickerMenu.replaceChildren();
  }
  activePickerSession = null;
}

function positionPickerMenu(input, menu) {
  const rect = input.getBoundingClientRect();
  const estHeight = Math.min(260, menu.scrollHeight || 220);
  const spaceBelow = window.innerHeight - rect.bottom - 12;
  const openUp = spaceBelow < Math.min(estHeight, 180) && rect.top > spaceBelow;
  const width = Math.max(235, rect.width);
  const left = Math.max(8, Math.min(rect.left, window.innerWidth - width - 8));

  menu.style.width = `${width}px`;
  menu.style.left = `${left}px`;
  if (openUp) {
    menu.style.top = "auto";
    menu.style.bottom = `${Math.max(8, window.innerHeight - rect.top + 4)}px`;
  } else {
    menu.style.bottom = "auto";
    menu.style.top = `${Math.min(window.innerHeight - 40, rect.bottom + 4)}px`;
  }
}

function buildCategoryPickerOptions(entityScope, { valueKey = "id", includeBlank = false, includeFlows = false } = {}) {
  const opts = [];
  if (includeBlank) {
    opts.push({
      value: "",
      label: "Uncategorized",
      tag: "",
      color: "var(--muted)",
      keywords: "uncategorized none blank clear",
    });
  }
  const personal = state.categories.filter((c) => c.entity_scope === "personal");
  const llc = state.categories.filter((c) => c.entity_scope === "llc");
  const toOpt = (c) => ({
    value: valueKey === "slug" ? c.slug : c.id,
    label: c.name,
    tag: scopeLabel(c.entity_scope),
    color: c.color || "var(--accent)",
    keywords: `${c.name} ${c.slug} ${c.entity_scope} ${scopeLabel(c.entity_scope)}`.toLowerCase(),
  });
  const flows = includeFlows
    ? [
        { value: "__flow:tax", label: "Tax Payment", tag: "Flow", color: "var(--warm)", keywords: "tax payment irs property state federal flow" },
        { value: "__flow:transfer", label: "Transfer (Excluded)", tag: "Flow", color: "var(--muted)", keywords: "transfer xfer excluded cc payment schwab internal flow" },
        { value: "__flow:income", label: "Income", tag: "Flow", color: "var(--ok)", keywords: "income payroll deposit revenue flow" },
      ]
    : [];

  if (entityScope === "llc") {
    opts.push(...llc.map(toOpt), ...flows, ...personal.map(toOpt));
  } else {
    opts.push(...personal.map(toOpt), ...flows, ...llc.map(toOpt));
  }
  return opts;
}

function createCategoryPicker({
  options,
  value = "",
  ariaLabel = "Select category",
  extraClass = "",
  onChange = null,
}) {
  const wrap = document.createElement("div");
  wrap.className = `cat-picker ${extraClass}`.trim();

  const dot = document.createElement("span");
  dot.className = "cat-picker-dot";

  const input = disableAutofill(document.createElement("input"));
  input.type = "text";
  input.className = "cat-picker-input";
  input.setAttribute("role", "combobox");
  input.setAttribute("aria-autocomplete", "list");
  input.setAttribute("aria-expanded", "false");
  input.setAttribute("aria-label", ariaLabel);
  input.spellcheck = false;
  input.placeholder = "Type to search...";

  const caret = document.createElement("span");
  caret.className = "cat-picker-caret";
  caret.setAttribute("aria-hidden", "true");
  caret.append(makeSvgIcon("chevron-down"));

  let currentValue = value;
  let filtered = options;
  let activeIdx = 0;
  let dirtyQuery = false;

  const findOpt = (val) => options.find((o) => o.value === val) || options[0] || { value: "", label: "", color: "var(--muted)" };
  const syncVisual = () => {
    const opt = findOpt(currentValue);
    input.value = opt.label;
    dot.style.background = opt.color || "var(--muted)";
    wrap.dataset.value = currentValue;
  };
  syncVisual();

  const filterOptions = (query) => {
    const q = query.trim().toLowerCase();
    if (!q) return options;
    const tokens = q.split(/\s+/).filter(Boolean);
    const matches = options.filter((o) => tokens.every((tok) => o.keywords.includes(tok) || o.label.toLowerCase().includes(tok)));
    // Prefer label prefix matches over substring matches
    matches.sort((a, b) => {
      const aPre = a.label.toLowerCase().startsWith(q) ? 0 : 1;
      const bPre = b.label.toLowerCase().startsWith(q) ? 0 : 1;
      return aPre - bPre;
    });
    return matches;
  };

  const commitOption = (opt, { trigger = true } = {}) => {
    const prev = currentValue;
    currentValue = opt.value;
    dirtyQuery = false;
    syncVisual();
    closeActivePicker({ restoreLabel: false });
    if (trigger && (currentValue !== prev || onChange)) {
      onChange?.(currentValue, opt, currentValue !== prev);
    }
  };

  const renderMenu = (query = "") => {
    const menu = ensurePickerMenu(input);
    filtered = filterOptions(query);
    if (!filtered.length) {
      activeIdx = -1;
    } else if (!query.trim()) {
      const selIdx = filtered.findIndex((o) => o.value === currentValue);
      activeIdx = selIdx >= 0 ? selIdx : 0;
    } else {
      activeIdx = 0;
    }

    menu.replaceChildren();
    if (!filtered.length) {
      const empty = document.createElement("div");
      empty.className = "cat-picker-empty";
      empty.textContent = `No match for "${query.trim()}"`;
      menu.append(empty);
    } else {
      filtered.forEach((opt, idx) => {
        const row = document.createElement("div");
        const optId = `cat-opt-${++pickerOptionSeq}`;
        row.id = optId;
        row.setAttribute("role", "option");
        row.setAttribute("aria-selected", String(opt.value === currentValue));
        row.className = `cat-picker-option${idx === activeIdx ? " is-active" : ""}${opt.value === currentValue ? " is-selected" : ""}`;

        const left = document.createElement("span");
        left.className = "cat-picker-option-left";
        const sw = document.createElement("span");
        sw.className = "swatch";
        sw.style.background = opt.color || "var(--muted)";
        const lbl = document.createElement("span");
        lbl.className = "cat-picker-option-label";
        lbl.textContent = opt.label;
        left.append(sw, lbl);

        row.append(left);
        if (opt.tag) {
          const tag = document.createElement("span");
          tag.className = "cat-picker-option-tag";
          tag.textContent = opt.tag;
          row.append(tag);
        }
        row.addEventListener("mouseenter", () => setActiveIdx(idx));
        row.addEventListener("click", () => commitOption(opt));
        menu.append(row);
      });
    }

    menu.hidden = false;
    input.setAttribute("aria-expanded", "true");
    if (activeIdx >= 0 && menu.children[activeIdx]) {
      input.setAttribute("aria-activedescendant", menu.children[activeIdx].id);
    } else {
      input.removeAttribute("aria-activedescendant");
    }
    positionPickerMenu(input, menu);
    if (activeIdx >= 0 && menu.children[activeIdx]) {
      menu.children[activeIdx].scrollIntoView({ block: "nearest" });
    }
  };

  const setActiveIdx = (nextIdx) => {
    if (!sharedPickerMenu || !filtered.length) return;
    activeIdx = ((nextIdx % filtered.length) + filtered.length) % filtered.length;
    [...sharedPickerMenu.children].forEach((el, idx) => {
      el.classList.toggle("is-active", idx === activeIdx);
    });
    const activeEl = sharedPickerMenu.children[activeIdx];
    if (activeEl) {
      input.setAttribute("aria-activedescendant", activeEl.id);
      activeEl.scrollIntoView({ block: "nearest" });
    }
  };

  const openPicker = (query = "") => {
    if (activePickerSession && activePickerSession.input !== input) {
      closeActivePicker({ restoreLabel: true });
    }
    activePickerSession = {
      input,
      getSelectedLabel: () => findOpt(currentValue).label,
      reposition: () => sharedPickerMenu && !sharedPickerMenu.hidden && positionPickerMenu(input, sharedPickerMenu),
    };
    renderMenu(query);
  };

  input.addEventListener("focus", () => {
    dirtyQuery = false;
    input.select();
    openPicker("");
  });

  input.addEventListener("click", () => {
    if (!activePickerSession || activePickerSession.input !== input) {
      dirtyQuery = false;
      input.select();
      openPicker("");
    }
  });

  input.addEventListener("input", () => {
    dirtyQuery = true;
    openPicker(input.value);
  });

  input.addEventListener("keydown", (e) => {
    const isOpen = activePickerSession && activePickerSession.input === input && sharedPickerMenu && !sharedPickerMenu.hidden;
    if (e.key === "ArrowDown") {
      e.preventDefault();
      if (!isOpen) openPicker("");
      else setActiveIdx(activeIdx + 1);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      if (!isOpen) openPicker("");
      else setActiveIdx(activeIdx - 1);
    } else if (e.key === "Enter") {
      if (isOpen && activeIdx >= 0 && filtered[activeIdx]) {
        e.preventDefault();
        e.stopPropagation();
        commitOption(filtered[activeIdx]);
      } else if (!isOpen) {
        e.preventDefault();
        openPicker("");
      }
    } else if (e.key === "Escape") {
      if (isOpen) {
        // Capture Esc so the parent <dialog> does NOT accidentally close!
        e.preventDefault();
        e.stopPropagation();
        dirtyQuery = false;
        closeActivePicker({ restoreLabel: true });
      }
    } else if (e.key === "Tab") {
      if (isOpen && dirtyQuery && activeIdx >= 0 && filtered[activeIdx]) {
        commitOption(filtered[activeIdx]);
      } else if (isOpen) {
        closeActivePicker({ restoreLabel: true });
      }
    }
  });

  input.addEventListener("blur", () => {
    if (activePickerSession && activePickerSession.input === input) {
      dirtyQuery = false;
      closeActivePicker({ restoreLabel: true });
    }
  });

  wrap.append(dot, input, caret);
  wrap.getValue = () => currentValue;
  wrap.setValue = (val) => {
    currentValue = val;
    syncVisual();
  };
  return wrap;
}

window.addEventListener("scroll", () => activePickerSession?.reposition(), true);
window.addEventListener("resize", () => activePickerSession?.reposition());

// ── Tab 2: Quick Triage & Transactions Ledger ─────────────────────────────────

let _dupScanPollTimer = null;
let _dupScanPollCount = 0;
const MAX_DUP_SCAN_POLLS = 6;

function clearDupScanPoll({ resetCount = false } = {}) {
  if (_dupScanPollTimer !== null) {
    clearTimeout(_dupScanPollTimer);
    _dupScanPollTimer = null;
  }
  if (resetCount) _dupScanPollCount = 0;
}

function updateDupScanNote(triage) {
  const noteEl = $("triage-dup-scan-note");
  if (!noteEl) return;
  const scanning = Boolean(triage?.duplicates_scanning);
  const pending = Number(triage?.duplicates_pending_review || 0);
  if (!scanning || !triage || triage.total_count === 0) {
    noteEl.hidden = true;
    noteEl.textContent = "";
    return;
  }
  noteEl.textContent =
    pending > 0
      ? `Screening ${pending} potential duplicate${pending === 1 ? "" : "s"} with Helium…`
      : "Screening potential duplicates with Helium…";
  noteEl.hidden = false;
}

function scheduleDupScanPoll() {
  if (!state.user || $("app-shell")?.hidden) return;
  if (_dupScanPollCount >= MAX_DUP_SCAN_POLLS) return;
  if (_dupScanPollTimer !== null) return;
  _dupScanPollCount += 1;
  _dupScanPollTimer = setTimeout(async () => {
    _dupScanPollTimer = null;
    if (!state.user || $("app-shell")?.hidden) return;
    try {
      const ov = await api(`/api/overview?${buildOverviewParams().toString()}`);
      if (!state.user || $("app-shell")?.hidden) return;
      const prevDupIds = JSON.stringify((state.overview?.triage?.duplicates || []).map((d) => d.id));
      state.overview = ov;
      state.accounts = ov.accounts || [];
      state.categories = ov.categories_master || [];
      state.swarmSuggestions = ov.ai_suggestions || [];
      const nextDupIds = JSON.stringify((ov?.triage?.duplicates || []).map((d) => d.id));
      const editingTriageInput = Boolean(
        document.activeElement && $("triage-list")?.contains(document.activeElement)
      );
      if (editingTriageInput && prevDupIds === nextDupIds) {
        updateDupScanNote(ov?.triage);
        if (ov?.triage?.duplicates_scanning) {
          scheduleDupScanPoll();
        } else {
          clearDupScanPoll({ resetCount: true });
        }
        return;
      }
      renderTriageCard();
    } catch {
      // Quietly ignore transient background poll failures
    }
  }, 2500);
}

function renderTriageCard() {
  const triage = state.overview?.triage;
  const card = $("triage-card");
  const aiHeaderBtn = $("tx-ai-categorize-btn");
  const isScanning = Boolean(triage?.duplicates_scanning);
  clearDupScanPoll({ resetCount: !isScanning });
  updateDupScanNote(triage);

  if (!triage || triage.total_count === 0) {
    card.hidden = true;
    aiHeaderBtn.hidden = true;
    if (isScanning) scheduleDupScanPoll();
    return;
  }
  card.hidden = false;
  const uncatCnt = triage.uncategorized_total_count || 0;
  const opCnt = triage.opaque_pending_count || 0;
  const dupItems = triage.duplicates || [];
  const dupCnt = dupItems.length;
  aiHeaderBtn.hidden = uncatCnt === 0;
  $("run-ai-categorize-btn").hidden = uncatCnt === 0;
  $("dismiss-opaque-btn").hidden = opCnt === 0;

  const summaryParts = [];
  if (uncatCnt > 0 || (opCnt === 0 && dupCnt === 0)) summaryParts.push(`${uncatCnt} Uncategorized`);
  if (opCnt > 0) summaryParts.push(`${opCnt} Opaque ≥ ${fmtUsd(triage.opaque_threshold_usd)}`);
  if (dupCnt > 0) summaryParts.push(`${dupCnt} Duplicate${dupCnt === 1 ? "" : "s"}`);
  $("triage-summary-pill").textContent = summaryParts.join(" · ");
  $("triage-body").hidden = !state.triageExpanded;
  $("toggle-triage-body-btn").textContent = state.triageExpanded ? "Collapse" : "Expand";
  $("toggle-triage-body-btn").setAttribute("aria-expanded", String(state.triageExpanded));

  // S4: Manual-vs-CSV collisions & duplicate-charge alerts
  const dupSection = $("triage-duplicates-section");
  const dupList = $("triage-duplicates-list");
  if (dupSection && dupList) {
    dupList.replaceChildren();
    dupSection.hidden = dupCnt === 0;
    for (const dup of dupItems) {
      const row = document.createElement("div");
      row.className = "triage-dup-row";

      const info = document.createElement("div");
      info.className = "triage-dup-info";

      const head = document.createElement("div");
      head.className = "row-inline";
      const titleEl = document.createElement("strong");
      titleEl.textContent = dup.merchant_name || "Duplicate candidate";
      const badge = document.createElement("span");
      badge.className = `pill ${dup.kind === "manual_vs_csv" ? "pill-warm" : "pill-danger"}`;
      badge.textContent = dup.kind === "manual_vs_csv" ? "Manual vs CSV" : "Double Charge";
      const amtBadge = document.createElement("span");
      amtBadge.className = "num strong";
      amtBadge.textContent = fmtExactUsd(dup.amount_usd);
      head.append(titleEl, badge, amtBadge);

      const pairBox = document.createElement("div");
      pairBox.className = "triage-dup-pair";
      const addSide = (tagText, txObj) => {
        if (!txObj) return;
        const side = document.createElement("div");
        side.className = "triage-dup-side";
        const tg = document.createElement("span");
        tg.className = "triage-dup-tag";
        tg.textContent = tagText;
        const det = document.createElement("span");
        det.className = "tx-raw";
        const memoSuffix = txObj.memo ? ` · Memo: "${txObj.memo}"` : "";
        det.textContent = `${txObj.tx_date} · ${txObj.account_name || ""} · ${txObj.raw_description || txObj.merchant_name}${memoSuffix}`;
        side.append(tg, det);
        pairBox.append(side);
      };

      if (dup.kind === "manual_vs_csv") {
        addSide("Manual", dup.manual_tx);
        addSide("Imported", dup.imported_tx);
      } else {
        addSide("Charge 1", dup.first_tx);
        addSide("Charge 2", dup.second_tx);
      }
      info.append(head, pairBox);
      if (dup.ai_reason) {
        const aiNote = document.createElement("div");
        aiNote.className = "triage-dup-reason";
        aiNote.textContent = `Helium: ${dup.ai_reason}`;
        info.append(aiNote);
      }

      const actions = document.createElement("div");
      actions.className = "triage-dup-actions";

      if (dup.kind === "manual_vs_csv" && dup.manual_tx && dup.imported_tx) {
        const mergeBtn = document.createElement("button");
        mergeBtn.type = "button";
        mergeBtn.className = "btn btn-primary btn-sm";
        mergeBtn.textContent = "Merge Memo & Remove Manual Dupe";
        mergeBtn.addEventListener("click", async () => {
          const mTx = dup.manual_tx;
          const iTx = dup.imported_tx;
          const prevImported = {
            memo: iTx.memo || "",
            category_id: iTx.category_id || null,
            is_one_off: Boolean(iTx.is_one_off),
            triage_reviewed: Boolean(iTx.triage_reviewed),
          };
          const mMemo = (mTx.memo || "").trim();
          const iMemo = (iTx.memo || "").trim();
          let mergedMemo = iMemo;
          if (mMemo && !iMemo.toLowerCase().includes(mMemo.toLowerCase())) {
            mergedMemo = iMemo ? `${iMemo} · ${mMemo}` : mMemo;
          }
          const patch = {
            memo: mergedMemo,
            triage_reviewed: true,
          };
          if (!iTx.category_id && mTx.category_id) patch.category_id = mTx.category_id;
          if (mTx.is_one_off && !iTx.is_one_off) patch.is_one_off = true;
          try {
            await api(`/api/transactions/${iTx.id}`, { method: "PATCH", body: patch });
            await api(`/api/transactions/${mTx.id}`, { method: "DELETE" });
            await refreshAll({ preserveTxScroll: true });
            showToast("Merged note into imported row and removed manual duplicate.", {
              tone: "ok",
              onUndo: async () => {
                await api(`/api/transactions/${iTx.id}`, { method: "PATCH", body: prevImported });
                await api("/api/transactions", {
                  method: "POST",
                  body: {
                    account_id: mTx.account_id,
                    tx_date: mTx.tx_date,
                    merchant_name: mTx.merchant_name,
                    raw_description: mTx.raw_description || mTx.merchant_name,
                    amount_usd: mTx.amount_usd,
                    flow_kind: mTx.flow_kind || "expense",
                    entity_scope: mTx.entity_scope || "personal",
                    category_id: mTx.category_id || null,
                    is_one_off: Boolean(mTx.is_one_off),
                    memo: mTx.memo || "",
                  },
                });
                await refreshAll({ preserveTxScroll: true });
                showToast("Restored manual transaction.");
              },
            });
          } catch (err) {
            showToast(err.message, { tone: "danger" });
          }
        });
        actions.append(mergeBtn);
      } else if (dup.kind === "double_charge" && dup.second_tx) {
        const removeBtn = document.createElement("button");
        removeBtn.type = "button";
        removeBtn.className = "btn btn-danger btn-sm";
        removeBtn.textContent = "Remove Duplicate";
        removeBtn.addEventListener("click", async () => {
          const ok = await confirmAction({
            title: "Remove duplicate charge?",
            body: `Delete the second charge for ${dup.merchant_name} (${fmtExactUsd(dup.second_tx.amount_usd)} on ${dup.second_tx.tx_date})?`,
            confirmLabel: "Delete Duplicate",
            danger: true,
          });
          if (!ok) return;
          try {
            await api(`/api/transactions/${dup.second_tx.id}`, { method: "DELETE" });
            await refreshAll({ preserveTxScroll: true });
            showToast("Removed duplicate transaction.", { tone: "ok" });
          } catch (err) {
            showToast(err.message, { tone: "danger" });
          }
        });
        actions.append(removeBtn);
      }

      const dismissBtn = document.createElement("button");
      dismissBtn.type = "button";
      dismissBtn.className = "btn btn-ghost btn-sm";
      dismissBtn.textContent = "Dismiss";
      dismissBtn.addEventListener("click", async () => {
        try {
          await api("/api/triage/dismiss", {
            method: "POST",
            body: { tx_ids: dup.tx_ids, pair_key: dup.id, kind: dup.kind },
          });
          await refreshAll({ preserveTxScroll: true });
          showToast("Dismissed duplicate alert.");
        } catch (err) {
          showToast(err.message, { tone: "danger" });
        }
      });
      actions.append(dismissBtn);

      row.append(info, actions);
      dupList.append(row);
    }
  }

  const list = $("triage-list");
  list.replaceChildren();
  const allTriageItems = triage.items || [];
  const visibleTriageItems = allTriageItems.slice(0, state.triageVisibleCount);
  for (const tx of visibleTriageItems) {
    const row = document.createElement("div");
    row.className = "triage-row";

    const info = document.createElement("div");
    const top = document.createElement("div");
    top.className = "row-inline";
    const strong = document.createElement("strong");
    strong.textContent = tx.merchant_name || tx.raw_description;
    const reason = document.createElement("span");
    reason.className = "pill pill-warm";
    reason.textContent = tx.triage_reason === "opaque_large" ? "Opaque" : "Uncategorized";
    top.append(strong, reason);
    const sub = document.createElement("div");
    sub.className = "tx-raw";
    sub.textContent = `${tx.tx_date} · ${tx.account_name} · ${tx.raw_description}`;
    info.append(top, sub);

    const amt = document.createElement("div");
    amt.className = "num strong";
    amt.textContent = fmtExactUsd(tx.amount_usd);

    const catPicker = createCategoryPicker({
      options: buildCategoryPickerOptions(tx.entity_scope, { valueKey: "id", includeBlank: true }),
      value: tx.category_id || "",
      ariaLabel: `Category for ${tx.merchant_name}`,
    });

    const memoIn = disableAutofill(document.createElement("input"));
    memoIn.className = "tx-memo-input";
    memoIn.value = tx.memo || "";
    memoIn.placeholder = tx.is_opaque ? "Quick note (Enter to save)..." : "Optional memo (Enter to save)...";
    memoIn.setAttribute("aria-label", `Memo for ${tx.merchant_name}`);

    const actions = document.createElement("div");
    actions.className = "row-inline";
    const saveBtn = document.createElement("button");
    saveBtn.type = "button";
    saveBtn.className = "btn btn-primary btn-sm";
    saveBtn.textContent = "Save";
    const doSave = async () => {
      try {
        const prevSnap = {
          category_id: tx.category_id || null,
          memo: tx.memo || "",
          triage_reviewed: Boolean(tx.triage_reviewed),
        };
        await api(`/api/transactions/${tx.id}`, {
          method: "PATCH",
          body: {
            category_id: catPicker.getValue() || null,
            memo: memoIn.value,
            triage_reviewed: true,
          },
        });
        await refreshAll();
        showToast("Saved triage item.", {
          tone: "ok",
          onUndo: async () => {
            await api(`/api/transactions/${tx.id}`, { method: "PATCH", body: prevSnap });
            await refreshAll();
            showToast("Reverted triage edit.");
          },
        });
      } catch (err) {
        showToast(err.message, { tone: "danger" });
      }
    };
    saveBtn.addEventListener("click", doSave);
    memoIn.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.isComposing && e.keyCode !== 229) {
        e.preventDefault();
        doSave();
      }
    });

    const ruleBtn = document.createElement("button");
    ruleBtn.type = "button";
    ruleBtn.className = "btn btn-sm";
    ruleBtn.title = "Save category and create a reusable merchant rule";
    ruleBtn.textContent = "+ Rule";
    ruleBtn.addEventListener("click", async () => {
      try {
        const res = await api(`/api/transactions/${tx.id}`, {
          method: "PATCH",
          body: {
            category_id: catPicker.getValue() || null,
            memo: memoIn.value,
            triage_reviewed: true,
            save_as_rule: true,
          },
        });
        showToast(`Saved rule (updated ${res.reapplied_count || 0} matching rows).`, { tone: "ok" });
        await refreshAll();
      } catch (err) {
        showToast(err.message, { tone: "danger" });
      }
    });

    const dismissBtn = document.createElement("button");
    dismissBtn.type = "button";
    dismissBtn.className = "btn btn-ghost btn-sm";
    dismissBtn.textContent = "OK";
    dismissBtn.title = "Mark reviewed";
    dismissBtn.addEventListener("click", async () => {
      try {
        await api("/api/triage/dismiss", { method: "POST", body: { tx_ids: [tx.id] } });
        await refreshAll();
        showToast("Marked item reviewed.", {
          onUndo: async () => {
            await api(`/api/transactions/${tx.id}`, { method: "PATCH", body: { triage_reviewed: false } });
            await refreshAll();
          },
        });
      } catch (err) {
        showToast(err.message, { tone: "danger" });
      }
    });

    actions.append(saveBtn, ruleBtn, dismissBtn);
    row.append(info, amt, catPicker, memoIn, actions);
    list.append(row);
  }

  const triagePager = $("triage-load-more-bar");
  if (triagePager) {
    const remaining = Math.max(0, allTriageItems.length - visibleTriageItems.length);
    triagePager.hidden = remaining === 0;
    if (remaining > 0) {
      const totalLabel = triage.total_count > allTriageItems.length
        ? `${visibleTriageItems.length} of ${triage.total_count} items shown`
        : `${visibleTriageItems.length} of ${allTriageItems.length} items shown`;
      $("triage-load-more-info").textContent = totalLabel;
      $("triage-load-more-btn").textContent = `Load ${Math.min(40, remaining)} more`;
    }
  }

  if (isScanning) {
    scheduleDupScanPoll();
  }
}

function syncTxSortHeaders() {
  const table = $("tx-table");
  if (!table) return;
  table.querySelectorAll("thead th .sort-btn").forEach((btn) => {
    const col = btn.dataset.sort;
    const th = btn.closest("th");
    const active = col === state.txSort.by;
    btn.classList.toggle("is-sorted", active);
    if (th) {
      th.setAttribute("aria-sort", active ? (state.txSort.dir === "asc" ? "ascending" : "descending") : "none");
    }
    btn.querySelector("svg")?.remove();
    const iconKind = active
      ? (state.txSort.dir === "asc" ? "chevron-up" : "chevron-down")
      : "chevrons-vertical";
    btn.append(makeSvgIcon(iconKind));
  });
}

function getTxSortLabel() {
  const { by, dir } = state.txSort;
  if (by === "amount") return dir === "desc" ? "Largest Outflows" : "Largest Inflows";
  if (by === "date") return dir === "desc" ? "Newest First" : "Oldest First";
  if (by === "merchant") return dir === "asc" ? "Merchant A–Z" : "Merchant Z–A";
  if (by === "account") return dir === "asc" ? "Account A–Z" : "Account Z–A";
  if (by === "category") return dir === "asc" ? "Category A–Z" : "Category Z–A";
  if (by === "flow") return dir === "asc" ? "Flow A–Z" : "Flow Z–A";
  return "";
}

function buildTxCategoryFilterOptions() {
  const opts = [
    { value: "", label: "All Categories", tag: "", color: "var(--muted)", keywords: "all categories clear reset" },
    { value: "__uncategorized__", label: "Uncategorized Only", tag: "Filter", color: "var(--warm)", keywords: "uncategorized none missing blank" },
  ];
  for (const c of state.categories) {
    opts.push({
      value: c.id,
      label: c.name,
      tag: scopeLabel(c.entity_scope),
      color: c.color || "var(--accent)",
      keywords: `${c.name} ${c.slug} ${c.entity_scope} ${scopeLabel(c.entity_scope)}`.toLowerCase(),
    });
  }
  return opts;
}

function syncTxCategoryFilterPicker() {
  const slot = $("tx-category-filter-slot");
  if (!slot) return;
  txCategoryFilterPicker = createCategoryPicker({
    options: buildTxCategoryFilterOptions(),
    value: state.txFilters.category_id || "",
    ariaLabel: "Filter by category",
    onChange: (newVal) => {
      state.txFilters.category_id = newVal;
      refreshTransactions();
    },
  });
  slot.replaceChildren(txCategoryFilterPicker);
}

function syncTxBulkCategoryPicker() {
  const slot = $("tx-bulk-cat-slot");
  if (!slot) return;
  const prev = txBulkCategoryPicker?.getValue?.() || "";
  txBulkCategoryPicker = createCategoryPicker({
    options: buildCategoryPickerOptions(state.scope === "llc" ? "llc" : "personal", { valueKey: "id", includeBlank: true }),
    value: prev,
    ariaLabel: "Bulk category",
  });
  slot.replaceChildren(txBulkCategoryPicker);
}

function syncTxBulkBar() {
  const bar = $("tx-bulk-bar");
  const selectAll = $("tx-select-all");
  const count = state.selectedTxIds.size;
  if (bar) {
    bar.hidden = count === 0;
    $("tx-bulk-count").textContent = `${count} selected`;
    const totalEl = $("tx-bulk-total");
    if (totalEl) {
      if (count > 0) {
        let outflows = 0;
        let inflows = 0;
        for (const tx of state.transactions || []) {
          if (!state.selectedTxIds.has(tx.id)) continue;
          const amt = Number(tx.amount_usd || 0);
          if (amt < 0) outflows += -amt;
          else if (amt > 0) inflows += amt;
        }
        totalEl.hidden = false;
        if (outflows > 0 && inflows === 0) {
          totalEl.textContent = `${fmtExactUsd(outflows)} Total`;
        } else if (inflows > 0 && outflows === 0) {
          totalEl.textContent = `+${fmtExactUsd(inflows)} Inflow`;
        } else {
          const netSpend = outflows - inflows;
          totalEl.textContent = `Net ${fmtExactUsd(netSpend)} (${fmtExactUsd(outflows)} Out · +${fmtExactUsd(inflows)} In)`;
        }
      } else {
        totalEl.hidden = true;
        totalEl.textContent = "";
      }
    }
  }
  if (selectAll) {
    const visibleIds = (state.transactions || []).map((t) => t.id);
    const allChecked = visibleIds.length > 0 && visibleIds.every((id) => state.selectedTxIds.has(id));
    selectAll.checked = allChecked;
    selectAll.indeterminate = count > 0 && !allChecked;
  }
}

async function runBulkTxUpdate(patch, label) {
  const ids = [...state.selectedTxIds];
  if (!ids.length) return;
  try {
    const res = await api("/api/transactions/bulk-update", {
      method: "POST",
      body: { tx_ids: ids, ...patch },
    });
    state.selectedTxIds.clear();
    await refreshAll({ preserveTxScroll: true });
    showToast(`${label} (${res.updated_count} transaction${res.updated_count === 1 ? "" : "s"}).`, { tone: "ok" });
  } catch (err) {
    showToast(err.message, { tone: "danger" });
  }
}

function renderTransactionsTable() {
  syncTxSortHeaders();

  // Sync filter dropdowns & searchable category pickers
  const acctSel = $("tx-account-filter");
  const curAcct = state.txFilters.account_id;
  acctSel.replaceChildren(new Option("All Accounts", ""));
  for (const a of state.accounts) {
    acctSel.append(new Option(`${a.name} (${scopeLabel(a.entity_scope)})`, a.id));
  }
  acctSel.value = curAcct;

  syncTxCategoryFilterPicker();
  syncTxBulkCategoryPicker();

  const tbody = $("tx-tbody");
  tbody.replaceChildren();
  const rows = state.transactions || [];
  const total = state.txTotalCount || rows.length;
  const countStr = total > rows.length
    ? `Showing ${rows.length.toLocaleString()} of ${total.toLocaleString()} transactions`
    : `Showing ${rows.length.toLocaleString()} transaction${rows.length === 1 ? "" : "s"}`;
  const sortSuffix = state.txSort.by !== "date" || state.txSort.dir !== "desc"
    ? ` · Sorted by ${getTxSortLabel()}`
    : "";
  const windowLabel = (state.txFilters.date_from || state.txFilters.date_to)
    ? `${state.txFilters.date_from || "…"} to ${state.txFilters.date_to || "…"}`
    : (state.txFilters.month ? formatMonthLabel(state.txFilters.month) : (state.overview?.timeframe_label || ""));
  const smartInfo = parseSmartTxSearch(state.txFilters.search, llcLabel());
  const smartSuffix = smartInfo.tokens.length ? ` · Smart: ${smartInfo.tokens.join(", ")}` : "";
  const queuedTxs = (state.pendingOfflineActions || []).filter((a) => a.kind === "create_transaction");
  const queuedSuffix = queuedTxs.length ? ` · +${queuedTxs.length} queued offline` : "";
  $("tx-count-caption").textContent = `${countStr} (${windowLabel})${sortSuffix}${smartSuffix}${queuedSuffix}`;

  // S2: Live filtered ledger totals strip (accurate across all matched rows, beyond 500-row page cap)
  const totalsStrip = $("tx-totals-strip");
  if (totalsStrip) {
    totalsStrip.replaceChildren();
    const s = state.txSummary;
    if (s && s.total_count > 0) {
      totalsStrip.hidden = false;
      const addChip = (label, value, extraClass = "") => {
        const chip = document.createElement("span");
        chip.className = `tx-total-chip${extraClass ? ` ${extraClass}` : ""}`;
        const lab = document.createElement("span");
        lab.className = "tx-total-chip-label";
        lab.textContent = label;
        const val = document.createElement("span");
        val.textContent = value;
        chip.append(lab, val);
        totalsStrip.append(chip);
      };
      const fk = state.txFilters.flow_kind;
      if (fk === "tax" || fk === "transfer" || fk === "income") {
        if (s.outflows_usd > 0) addChip("Outflows", fmtExactUsd(s.outflows_usd));
        if (s.inflows_usd > 0) addChip("Inflows", `+${fmtExactUsd(s.inflows_usd)}`, "tx-total-chip-inflow");
        if (s.outflows_usd > 0 && s.inflows_usd > 0) {
          addChip("Net", fmtExactUsd(s.net_cashflow_usd, true));
        }
      } else {
        addChip("Net Spend", fmtExactUsd(s.net_spend_usd));
        if (s.expense_count > 0) addChip("Avg", fmtExactUsd(s.avg_expense_usd));
        if (s.inflows_usd > 0) addChip("Inflows", `+${fmtExactUsd(s.inflows_usd)}`, "tx-total-chip-inflow");
      }
    } else {
      totalsStrip.hidden = true;
    }
  }

  const monthChip = $("tx-month-chip");
  if (monthChip) {
    if (state.txFilters.month) {
      monthChip.hidden = false;
      const monthLabel = document.createElement("span");
      monthLabel.textContent = formatMonthLabel(state.txFilters.month);
      monthChip.replaceChildren(monthLabel, makeSvgIcon("x"));
    } else {
      monthChip.hidden = true;
    }
  }

  const loadMoreBar = $("tx-load-more-bar");
  if (loadMoreBar) {
    const remaining = Math.max(0, total - rows.length);
    loadMoreBar.hidden = remaining === 0;
    if (remaining > 0) {
      $("tx-load-more-info").textContent = `${remaining.toLocaleString()} more transaction${remaining === 1 ? "" : "s"} in this view`;
      $("tx-load-more-btn").textContent = `Load ${Math.min(500, remaining)} more`;
    }
  }

  // Render optimistic queued offline manual transactions at top of ledger
  for (const qItem of queuedTxs) {
    const p = qItem.payload || {};
    const tr = document.createElement("tr");
    tr.className = "tx-row-queued";

    const tdSel = document.createElement("td");
    tdSel.className = "col-sel";
    tdSel.dataset.label = "Select";
    tdSel.textContent = "⏳";

    const tdDate = document.createElement("td");
    tdDate.dataset.label = "Date";
    tdDate.className = "num tx-date-td";
    tdDate.textContent = p.tx_date || "";

    const tdMerch = document.createElement("td");
    tdMerch.dataset.label = "Merchant";
    const mBox = document.createElement("div");
    mBox.className = "tx-merchant-cell";
    const mHead = document.createElement("div");
    mHead.className = "tx-merch-head";
    const mTitle = document.createElement("span");
    mTitle.className = "tx-merch-name";
    mTitle.textContent = p.merchant_name || "Queued transaction";
    const badge = document.createElement("span");
    badge.className = "pill pill-queued";
    badge.textContent = "Queued Offline";
    mHead.append(mTitle, badge);
    mBox.append(mHead);
    if (p.memo) {
      const mNote = document.createElement("span");
      mNote.className = "tx-raw";
      mNote.textContent = p.memo;
      mBox.append(mNote);
    }
    tdMerch.append(mBox);

    const tdAcct = document.createElement("td");
    tdAcct.dataset.label = "Account";
    tdAcct.textContent = p._account_name || "Account";

    const tdCat = document.createElement("td");
    tdCat.dataset.label = "Category";
    tdCat.textContent = p._category_name || "Uncategorized";

    const tdFlow = document.createElement("td");
    tdFlow.dataset.label = "Flow & Scope";
    const fMeta = [formatBadgeLabel(p.flow_kind || "expense"), scopeLabel(p.entity_scope || "personal")];
    if (p.is_one_off) fMeta.push("One-off");
    tdFlow.textContent = fMeta.join(" · ");

    const tdAmt = document.createElement("td");
    tdAmt.dataset.label = "Amount";
    tdAmt.className = `num col-amt ${Number(p.amount_usd || 0) >= 0 ? "amt-pos" : "amt-neg"}`;
    tdAmt.textContent = fmtExactUsd(p.amount_usd || 0, true);

    const tdAct = document.createElement("td");
    tdAct.dataset.label = "Actions";
    const rmBtn = document.createElement("button");
    rmBtn.type = "button";
    rmBtn.className = "btn btn-ghost btn-sm text-danger";
    rmBtn.textContent = "Remove";
    rmBtn.addEventListener("click", async () => {
      await removeOfflineActions([qItem.client_id]);
      await refreshPendingOfflineActions();
      renderTransactionsTable();
      showToast("Removed queued transaction.");
    });
    tdAct.append(rmBtn);

    tr.append(tdSel, tdDate, tdMerch, tdAcct, tdCat, tdFlow, tdAmt, tdAct);
    tbody.append(tr);
  }

  if (!rows.length && !queuedTxs.length) {
    syncTxBulkBar();
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 8;
    td.className = "muted";
    td.textContent = "No transactions match the current filters.";
    tr.append(td);
    tbody.append(tr);
    return;
  }

  for (const tx of rows) {
    const tr = document.createElement("tr");

    // Bulk select checkbox
    const tdSel = document.createElement("td");
    tdSel.dataset.label = "Select";
    tdSel.className = "col-sel";
    const rowChk = document.createElement("input");
    rowChk.type = "checkbox";
    rowChk.checked = state.selectedTxIds.has(tx.id);
    rowChk.setAttribute("aria-label", `Select ${tx.merchant_name || tx.raw_description}`);
    rowChk.addEventListener("change", () => {
      if (rowChk.checked) state.selectedTxIds.add(tx.id);
      else state.selectedTxIds.delete(tx.id);
      syncTxBulkBar();
    });
    tdSel.append(rowChk);

    // Date
    const tdDate = document.createElement("td");
    tdDate.dataset.label = "Date";
    tdDate.className = "num tx-date-td";
    tdDate.textContent = tx.tx_date;

    // Merchant & expandable inline memo
    const tdMerch = document.createElement("td");
    tdMerch.dataset.label = "Merchant";
    const mBox = document.createElement("div");
    mBox.className = "tx-merchant-cell";

    const mHead = document.createElement("div");
    mHead.className = "tx-merch-head";
    const mTitle = document.createElement("button");
    mTitle.type = "button";
    mTitle.className = "tx-merch-name tx-merch-btn";
    mTitle.textContent = tx.merchant_name || tx.raw_description;
    mTitle.title = `Inspect full history for ${tx.merchant_name || tx.raw_description}`;
    mTitle.addEventListener("click", () => openMerchantDrilldown(tx));

    const noteBtn = document.createElement("button");
    noteBtn.type = "button";
    noteBtn.className = "tx-note-trigger";
    noteBtn.textContent = "+ Note";
    noteBtn.hidden = Boolean(tx.memo);

    mHead.append(mTitle, noteBtn);

    const mRaw = document.createElement("span");
    mRaw.className = "tx-raw";
    mRaw.textContent = tx.raw_description;
    mRaw.title = tx.raw_description;

    const memoIn = disableAutofill(document.createElement("input"));
    memoIn.className = "tx-memo-input";
    memoIn.value = tx.memo || "";
    memoIn.placeholder = "Add note...";
    memoIn.hidden = !tx.memo;
    memoIn.setAttribute("aria-label", `Memo for ${tx.merchant_name}`);

    noteBtn.addEventListener("click", () => {
      memoIn.hidden = false;
      noteBtn.hidden = true;
      memoIn.focus();
    });
    memoIn.addEventListener("blur", () => {
      if (!memoIn.value.trim()) {
        memoIn.hidden = true;
        noteBtn.hidden = false;
      }
    });
    memoIn.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        memoIn.blur();
      } else if (e.key === "Escape") {
        memoIn.value = tx.memo || "";
        memoIn.blur();
      }
    });
    memoIn.addEventListener("change", async () => {
      const prevMemo = tx.memo || "";
      const nextMemo = memoIn.value;
      try {
        await api(`/api/transactions/${tx.id}`, { method: "PATCH", body: { memo: nextMemo } });
        tx.memo = nextMemo;
        showToast(nextMemo.trim() ? "Note saved." : "Note cleared.", {
          onUndo: async () => {
            await api(`/api/transactions/${tx.id}`, { method: "PATCH", body: { memo: prevMemo } });
            await refreshAll({ preserveTxScroll: true });
            showToast("Restored previous note.");
          },
        });
      } catch (err) {
        showToast(err.message, { tone: "danger" });
      }
    });
    mBox.append(mHead, mRaw, memoIn);
    tdMerch.append(mBox);

    // Account
    const tdAcct = document.createElement("td");
    tdAcct.dataset.label = "Account";
    tdAcct.className = "tx-acct-td";
    tdAcct.textContent = tx.account_name;

    // Category
    const tdCat = document.createElement("td");
    tdCat.dataset.label = "Category";
    if (tx.flow_kind === "expense" || tx.flow_kind === "refund") {
      const picker = createCategoryPicker({
        options: buildCategoryPickerOptions(tx.entity_scope, { valueKey: "id", includeBlank: true }),
        value: tx.category_id || "",
        ariaLabel: `Category for ${tx.merchant_name}`,
        onChange: async (newVal, opt, changed) => {
          if (!changed) return;
          const prevCat = tx.category_id || null;
          const prevScope = tx.entity_scope;
          try {
            await api(`/api/transactions/${tx.id}`, {
              method: "PATCH",
              body: { category_id: newVal || null },
            });
            await refreshAll({ preserveTxScroll: true });
            showToast(`Category set to ${opt?.label || "Uncategorized"}.`, {
              onUndo: async () => {
                await api(`/api/transactions/${tx.id}`, {
                  method: "PATCH",
                  body: { category_id: prevCat, entity_scope: prevScope },
                });
                await refreshAll({ preserveTxScroll: true });
                showToast("Reverted category change.");
              },
            });
          } catch (err) {
            showToast(err.message, { tone: "danger" });
          }
        },
      });
      tdCat.append(picker);
    } else {
      const badge = document.createElement("span");
      badge.className = "pill muted";
      badge.textContent = formatBadgeLabel(tx.transfer_subtype || tx.flow_kind);
      tdCat.append(badge);
    }

    // Flow & Scope + One-off toggle (single compact row)
    const tdFlow = document.createElement("td");
    tdFlow.dataset.label = "Flow & Scope";
    const flowWrap = document.createElement("div");
    flowWrap.className = "tx-flow-row";

    const flowSel = document.createElement("select");
    flowSel.className = "inline-select";
    flowSel.setAttribute("aria-label", `Flow kind for ${tx.merchant_name}`);
    for (const [val, lbl] of [
      ["expense", "Expense"],
      ["tax", "Tax"],
      ["transfer", "Transfer"],
      ["income", "Income"],
      ["refund", "Refund"],
    ]) {
      const opt = new Option(lbl, val);
      if (tx.flow_kind === val) opt.selected = true;
      flowSel.append(opt);
    }
    flowSel.addEventListener("change", async () => {
      const prevFlow = tx.flow_kind;
      const prevCat = tx.category_id || null;
      const nextFlow = flowSel.value;
      try {
        await api(`/api/transactions/${tx.id}`, { method: "PATCH", body: { flow_kind: nextFlow } });
        await refreshAll({ preserveTxScroll: true });
        showToast(`Flow changed to ${nextFlow}.`, {
          onUndo: async () => {
            await api(`/api/transactions/${tx.id}`, {
              method: "PATCH",
              body: { flow_kind: prevFlow, category_id: prevCat },
            });
            await refreshAll({ preserveTxScroll: true });
          },
        });
      } catch (err) {
        showToast(err.message, { tone: "danger" });
      }
    });

    const scopeBtn = document.createElement("button");
    scopeBtn.type = "button";
    scopeBtn.className = `pill ${tx.entity_scope === "llc" ? "pill-llc" : ""}`;
    scopeBtn.style.cursor = "pointer";
    scopeBtn.title = `Click to toggle Personal vs. ${llcLabel()}`;
    scopeBtn.textContent = scopeLabel(tx.entity_scope);
    scopeBtn.addEventListener("click", async () => {
      const prevScope = tx.entity_scope;
      const prevCat = tx.category_id || null;
      const next = tx.entity_scope === "llc" ? "personal" : "llc";
      try {
        await api(`/api/transactions/${tx.id}`, { method: "PATCH", body: { entity_scope: next } });
        await refreshAll({ preserveTxScroll: true });
        showToast(`Moved to ${scopeLabel(next)}.`, {
          onUndo: async () => {
            await api(`/api/transactions/${tx.id}`, {
              method: "PATCH",
              body: { entity_scope: prevScope, category_id: prevCat },
            });
            await refreshAll({ preserveTxScroll: true });
          },
        });
      } catch (err) {
        showToast(err.message, { tone: "danger" });
      }
    });

    const oneOffBtn = document.createElement("button");
    oneOffBtn.type = "button";
    oneOffBtn.className = `pill ${tx.is_one_off ? "pill-warm" : "pill-toggle"}`;
    oneOffBtn.setAttribute("aria-pressed", String(Boolean(tx.is_one_off)));
    oneOffBtn.style.cursor = "pointer";
    oneOffBtn.title = "Flag as One-off / Extraordinary expense";
    oneOffBtn.textContent = tx.is_one_off ? "One-off ✓" : "One-off";
    oneOffBtn.addEventListener("click", async () => {
      const prevOneOff = Boolean(tx.is_one_off);
      try {
        await api(`/api/transactions/${tx.id}`, { method: "PATCH", body: { is_one_off: !prevOneOff } });
        await refreshAll({ preserveTxScroll: true });
        showToast(!prevOneOff ? "Flagged as one-off." : "Cleared one-off flag.", {
          onUndo: async () => {
            await api(`/api/transactions/${tx.id}`, { method: "PATCH", body: { is_one_off: prevOneOff } });
            await refreshAll({ preserveTxScroll: true });
          },
        });
      } catch (err) {
        showToast(err.message, { tone: "danger" });
      }
    });

    flowWrap.append(flowSel, scopeBtn, oneOffBtn);
    tdFlow.append(flowWrap);

    // Amount
    const tdAmt = document.createElement("td");
    tdAmt.dataset.label = "Amount";
    tdAmt.className = `num strong tx-amt-td ${tx.amount_usd > 0 ? "text-ok" : ""}`;
    tdAmt.textContent = fmtExactUsd(tx.amount_usd, tx.amount_usd > 0);

    // Actions (single compact row)
    const tdAct = document.createElement("td");
    tdAct.dataset.label = "Actions";
    const actWrap = document.createElement("div");
    actWrap.className = "tx-act-row";
    const ruleBtn = document.createElement("button");
    ruleBtn.type = "button";
    ruleBtn.className = "btn btn-sm";
    ruleBtn.title = "Save merchant rule from this row";
    ruleBtn.textContent = "Rule";
    ruleBtn.addEventListener("click", () => openRuleDialogFromTx(tx));

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn btn-ghost btn-sm text-danger tx-del-btn";
    delBtn.title = "Delete transaction";
    delBtn.setAttribute("aria-label", `Delete ${tx.merchant_name}`);
    delBtn.append(makeSvgIcon("x"));
    delBtn.addEventListener("click", async () => {
      const ok = await confirmAction({
        title: "Delete transaction?",
        body: `Delete "${tx.merchant_name || tx.raw_description}" (${fmtExactUsd(tx.amount_usd)}) on ${tx.tx_date}?`,
        confirmLabel: "Delete",
        danger: true,
      });
      if (!ok) return;
      const snapshot = {
        account_id: tx.account_id,
        tx_date: tx.tx_date,
        merchant_name: tx.merchant_name || tx.raw_description,
        raw_description: tx.raw_description || tx.merchant_name,
        amount_usd: Number(tx.amount_usd),
        flow_kind: tx.flow_kind,
        entity_scope: tx.entity_scope,
        category_id: tx.category_id || null,
        is_one_off: Boolean(tx.is_one_off),
        memo: tx.memo || "",
      };
      try {
        await api(`/api/transactions/${tx.id}`, { method: "DELETE" });
        state.selectedTxIds.delete(tx.id);
        await refreshAll({ preserveTxScroll: true });
        showToast(`Deleted "${snapshot.merchant_name}".`, {
          tone: "warm",
          onUndo: async () => {
            await api("/api/transactions", { method: "POST", body: snapshot });
            await refreshAll({ preserveTxScroll: true });
            showToast(`Restored "${snapshot.merchant_name}".`, { tone: "ok" });
          },
        });
      } catch (err) {
        showToast(err.message, { tone: "danger" });
      }
    });
    actWrap.append(ruleBtn, delBtn);
    tdAct.append(actWrap);

    tr.append(tdSel, tdDate, tdMerch, tdAcct, tdCat, tdFlow, tdAmt, tdAct);
    tbody.append(tr);
  }
  syncTxBulkBar();
}

// ── Tab 3: Import, Rules, Categories, Portfolio Bridge & Settings ─────────────

function renderSettingsTab() {
  // Hide individual quick-add presets once that account already exists
  const existingNames = new Set(state.accounts.map((a) => a.name.trim().toLowerCase()));
  const presetNames = {
    chase_personal_checking: "chase personal checking",
    chase_cc: "chase credit card",
    chase_llc_checking: "chase llc checking",
    schwab_checking: "schwab checking",
  };
  let anyPresetVisible = false;
  document.querySelectorAll("[data-preset]").forEach((btn) => {
    const nm = presetNames[btn.dataset.preset] || "";
    const exists = existingNames.has(nm);
    btn.hidden = exists;
    if (!exists) anyPresetVisible = true;
  });
  $("quick-presets-bar").hidden = !anyPresetVisible;

  const impSel = $("import-account-select");
  const prevVal = impSel.value;
  impSel.replaceChildren();
  if (!state.accounts.length) {
    impSel.append(new Option("Add an account first...", ""));
  } else {
    for (const a of state.accounts) {
      impSel.append(new Option(`${a.name} (${scopeLabel(a.entity_scope)} · ${a.account_type})`, a.id));
    }
    if (prevVal && state.accounts.some((a) => a.id === prevVal)) impSel.value = prevVal;
  }

  // Accounts list
  const accList = $("accounts-list");
  accList.replaceChildren();
  if (!state.accounts.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "No accounts yet. Use the quick-add presets above or click + Add Account.";
    accList.append(p);
  } else {
    for (const a of state.accounts) {
      const item = document.createElement("div");
      item.className = "list-item";
      const left = document.createElement("div");
      left.className = "list-item-main";
      const top = document.createElement("div");
      top.className = "list-item-top";
      const nm = document.createElement("strong");
      nm.className = "list-item-title";
      nm.textContent = a.name;
      nm.title = a.name;
      const pill = document.createElement("span");
      pill.className = `pill ${a.entity_scope === "llc" ? "pill-llc" : ""}`;
      pill.textContent = scopeLabel(a.entity_scope);
      top.append(nm, pill);
      const sub = document.createElement("div");
      sub.className = "muted list-item-sub";
      sub.textContent = `${a.institution} · ${a.account_type.replace("_", " ")} · ${a.tx_count || 0} txs` +
        (a.last_tx_date ? ` (${a.first_tx_date} to ${a.last_tx_date})` : "");
      left.append(top, sub);

      const actBtns = document.createElement("div");
      actBtns.className = "list-item-actions";
      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "btn btn-sm";
      editBtn.textContent = "Edit";
      editBtn.addEventListener("click", () => openAccountDialog(a));

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn btn-ghost btn-sm text-danger";
      delBtn.textContent = "Delete";
      delBtn.addEventListener("click", async () => {
        const ok = await confirmAction({
          title: `Delete "${a.name}"?`,
          body: `This permanently removes "${a.name}" and all ${a.tx_count || 0} of its transactions.`,
          confirmLabel: "Delete Account",
          danger: true,
        });
        if (!ok) return;
        try {
          await api(`/api/accounts/${a.id}`, { method: "DELETE" });
          showToast(`Deleted account "${a.name}".`, { tone: "warm" });
          await refreshAll();
        } catch (err) {
          showToast(err.message, { tone: "danger" });
        }
      });
      actBtns.append(editBtn, delBtn);
      item.append(left, actBtns);
      accList.append(item);
    }
  }

  // Imports list
  const impList = $("imports-list");
  impList.replaceChildren();
  if (!state.imports.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "No CSV imports yet.";
    impList.append(p);
  } else {
    for (const imp of state.imports.slice(0, 12)) {
      const item = document.createElement("div");
      item.className = "list-item";
      const left = document.createElement("div");
      left.className = "list-item-main";
      const nm = document.createElement("strong");
      nm.className = "list-item-title";
      nm.textContent = imp.filename;
      nm.title = imp.filename;
      const sub = document.createElement("div");
      sub.className = "muted list-item-sub";
      sub.textContent = `${imp.account_name} · +${imp.rows_inserted} new, ${imp.rows_duplicate} dupes · ${imp.date_min || "—"} to ${imp.date_max || "—"}`;
      left.append(nm, sub);

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn btn-ghost btn-sm text-danger";
      delBtn.textContent = "Undo";
      delBtn.addEventListener("click", async () => {
        const ok = await confirmAction({
          title: "Undo CSV import?",
          body: `Remove "${imp.filename}" and its ${imp.rows_inserted} imported transaction(s)?`,
          confirmLabel: "Undo Import",
          danger: true,
        });
        if (!ok) return;
        try {
          await api(`/api/imports/${imp.id}`, { method: "DELETE" });
          showToast(`Undid import "${imp.filename}".`, { tone: "warm" });
          await refreshAll();
        } catch (err) {
          showToast(err.message, { tone: "danger" });
        }
      });
      item.append(left, delBtn);
      impList.append(item);
    }
  }

  // Categories grid
  const catList = $("categories-manager-list");
  catList.replaceChildren();
  for (const c of state.categories) {
    const item = document.createElement("div");
    item.className = "cat-chip-item";
    const left = document.createElement("div");
    left.className = "cat-chip-left";
    const sw = document.createElement("span");
    sw.className = "swatch";
    sw.style.background = c.color || "#64748b";
    const nm = document.createElement("span");
    nm.className = "cat-chip-name";
    nm.textContent = c.name;
    nm.title = c.name;
    const sc = document.createElement("span");
    sc.className = `pill cat-chip-scope ${c.entity_scope === "llc" ? "pill-llc" : ""}`;
    sc.textContent = scopeLabel(c.entity_scope);
    left.append(sw, nm, sc);

    const catActs = document.createElement("div");
    catActs.className = "cat-chip-actions";

    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "btn btn-ghost btn-sm cat-chip-edit-btn";
    editBtn.textContent = "Edit";
    editBtn.title = `Edit category "${c.name}"`;
    editBtn.addEventListener("click", () => openCategoryDialog(c));

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn btn-ghost btn-sm text-danger tx-del-btn cat-chip-del-btn";
    delBtn.title = `Delete category "${c.name}"`;
    delBtn.setAttribute("aria-label", `Delete category ${c.name}`);
    delBtn.append(makeSvgIcon("x"));
    delBtn.addEventListener("click", () => openDeleteCategoryDialog(c));
    catActs.append(editBtn, delBtn);
    item.append(left, catActs);
    catList.append(item);
  }

  // Rules table (searchable, sortable, paginated)
  renderRulesManager();

  // Settings form
  const st = state.overview?.settings || {};
  $("llc-label-input").value = st.llc_label || "LLC";
  $("opaque-threshold-input").value = String(st.opaque_threshold_usd ?? 250);
  $("life-notes-input").value = st.life_notes || "";
}

function syncRuleSortHeaders() {
  const table = $("rules-table");
  if (!table) return;
  table.querySelectorAll("thead th .sort-btn").forEach((btn) => {
    const col = btn.dataset.ruleSort;
    const th = btn.closest("th");
    const active = col === state.rulesUi.sortBy;
    btn.classList.toggle("is-sorted", active);
    if (th) {
      th.setAttribute("aria-sort", active ? (state.rulesUi.sortDir === "asc" ? "ascending" : "descending") : "none");
    }
    btn.querySelector("svg")?.remove();
    const iconKind = active
      ? (state.rulesUi.sortDir === "asc" ? "chevron-up" : "chevron-down")
      : "chevrons-vertical";
    btn.append(makeSvgIcon(iconKind));
  });
}

function mountRuleCategoryPicker(entityScope = "personal", value = "") {
  const slot = $("rule-category-picker-slot");
  if (!slot) return;
  const opts = [
    { value: "", label: "(None)", tag: "", color: "var(--muted)", keywords: "none blank clear flow" },
    ...buildCategoryPickerOptions(entityScope === "llc" ? "llc" : "personal", { valueKey: "id", includeBlank: false }),
  ];
  ruleCategoryPicker = createCategoryPicker({
    options: opts,
    value: value || "",
    ariaLabel: "Rule target category",
  });
  slot.replaceChildren(ruleCategoryPicker);
}

function openAccountDialog(acc = null) {
  $("acc-id-input").value = acc?.id || "";
  $("account-dialog-title").textContent = acc ? "Edit Account" : "Add Account";
  $("acc-submit-btn").textContent = acc ? "Update Account" : "Save Account";
  $("acc-name-input").value = acc?.name || "";
  $("acc-inst-input").value = acc?.institution || "Chase";
  $("acc-mask-input").value = acc?.account_mask || "";
  $("acc-type-input").value = acc?.account_type || "checking";
  $("acc-scope-input").value = acc?.entity_scope || "personal";
  $("account-dialog").showModal();
}

function openCategoryDialog(cat = null) {
  $("cat-id-input").value = cat?.id || "";
  $("category-dialog-title").textContent = cat ? "Edit Category" : "Add Category";
  $("cat-submit-btn").textContent = cat ? "Save Category" : "Create Category";
  $("cat-name-input").value = cat?.name || "";
  $("cat-scope-input").value = cat?.entity_scope || "personal";
  $("cat-color-input").value = cat?.color || "#7d2e5c";
  $("category-dialog").showModal();
}

function openDeleteCategoryDialog(cat) {
  $("delete-cat-id-input").value = cat.id;
  $("delete-cat-title").textContent = `Delete "${cat.name}"?`;
  $("delete-cat-body").textContent = "Choose whether to leave matching transactions Uncategorized or move them to another category.";
  const sel = $("delete-cat-reassign-select");
  sel.replaceChildren(new Option("Leave as Uncategorized", ""));
  for (const other of state.categories) {
    if (other.id === cat.id) continue;
    sel.append(new Option(`${other.name} (${scopeLabel(other.entity_scope)})`, other.id));
  }
  sel.value = "";
  $("delete-category-dialog").showModal();
}

function applyExtractedTxToForm(fields, { statusEl = null, sourceLabel = "Quick-Add" } = {}) {
  if (!fields) return 0;
  const flashed = [];
  const summaryParts = [];

  if (fields.tx_date && /^\d{4}-\d{2}-\d{2}$/.test(fields.tx_date)) {
    const el = $("tx-add-date");
    el.value = fields.tx_date;
    flashed.push(el);
    summaryParts.push(fields.tx_date);
  }
  if (fields.merchant_name) {
    const el = $("tx-add-merchant");
    el.value = fields.merchant_name;
    flashed.push(el);
    summaryParts.push(fields.merchant_name);
  }
  if (fields.amount_usd !== null && fields.amount_usd !== undefined && Number(fields.amount_usd) > 0) {
    const el = $("tx-add-amount");
    el.value = Number(fields.amount_usd).toFixed(2);
    flashed.push(el);
    summaryParts.push(fmtExactUsd(fields.amount_usd));
  }
  if (fields.flow_kind && ["expense", "tax", "refund", "income", "transfer"].includes(fields.flow_kind)) {
    const el = $("tx-add-flow");
    if (el.value !== fields.flow_kind) {
      el.value = fields.flow_kind;
      flashed.push(el);
    }
  }
  if (fields.entity_scope && ["personal", "llc"].includes(fields.entity_scope)) {
    const scopeEl = $("tx-add-scope");
    if (scopeEl.value !== fields.entity_scope) {
      scopeEl.value = fields.entity_scope;
      flashed.push(scopeEl);
      const acctEl = $("tx-add-account");
      const curAcct = state.accounts.find((a) => a.id === acctEl?.value);
      if (acctEl && curAcct && curAcct.entity_scope !== fields.entity_scope) {
        const matchAcct = state.accounts.find((a) => a.entity_scope === fields.entity_scope);
        if (matchAcct) {
          acctEl.value = matchAcct.id;
          flashed.push(acctEl);
        }
      }
      const slot = $("tx-add-cat-slot");
      txAddCategoryPicker = createCategoryPicker({
        options: buildCategoryPickerOptions(fields.entity_scope, { valueKey: "id", includeBlank: true }),
        value: "",
        ariaLabel: "Manual transaction category",
      });
      slot.replaceChildren(txAddCategoryPicker);
    }
  }

  // Resolve category by id or slug
  let catId = fields.category_id || "";
  let catName = fields.category_name || "";
  if (!catId && fields.category_slug) {
    const found = state.categories.find((c) => c.slug === fields.category_slug);
    if (found) {
      catId = found.id;
      catName = found.name;
    }
  }
  if (catId && txAddCategoryPicker) {
    txAddCategoryPicker.setValue(catId);
    const pickerInput = txAddCategoryPicker.querySelector("input");
    if (pickerInput) flashed.push(pickerInput);
    if (catName) summaryParts.push(catName);
  }

  if (fields.memo) {
    const el = $("tx-add-memo");
    el.value = fields.memo;
    flashed.push(el);
  }
  if (typeof fields.is_one_off === "boolean") {
    const el = $("tx-add-oneoff");
    if (fields.is_one_off) {
      el.checked = true;
      summaryParts.push("One-off");
    }
  }

  flashAutofilled(...flashed);
  if (statusEl) {
    statusEl.hidden = false;
    statusEl.textContent = summaryParts.length
      ? `${sourceLabel}: ${summaryParts.join(" · ")}`
      : `${sourceLabel} complete — check details below.`;
  }
  return flashed.length;
}

async function extractReceiptFile(file) {
  if (!file) return;
  const dz = $("tx-receipt-dropzone");
  const statusEl = $("tx-receipt-status");
  const nlStatus = $("tx-nl-status");

  const allowedExt = /\.(png|jpe?g|webp|gif|heic|heif|pdf)$/i;
  const isSupported =
    (file.type && (file.type.startsWith("image/") || file.type === "application/pdf")) ||
    allowedExt.test(file.name || "");
  if (!isSupported) {
    if (statusEl) statusEl.textContent = "Unsupported file — paste or drop a PNG, JPEG, WebP, GIF, HEIC, or PDF receipt.";
    showToast("Unsupported receipt file type.", { tone: "warm" });
    return;
  }
  if (!navigator.onLine) {
    if (statusEl) statusEl.textContent = "Offline — receipt scan requires a connection. Use Quick-Add above instead.";
    showToast("Offline — use Quick-Add above for instant offline capture.", { tone: "warm" });
    return;
  }

  dz?.classList.add("is-loading");
  if (statusEl) statusEl.textContent = "Scanning receipt with Gemini Helium…";
  try {
    const fd = new FormData();
    fd.append("file", file, file.name || "receipt.png");
    fd.append("scope", $("tx-add-scope").value || "personal");
    const res = await api("/api/transactions/extract-receipt", {
      method: "POST",
      body: fd,
    });
    const extracted = res.extracted || {};
    applyExtractedTxToForm(extracted, { statusEl: nlStatus, sourceLabel: "Receipt auto-filled" });
    if (statusEl) statusEl.textContent = `Scanned ${file.name || "receipt"} (${res.model || "gemini-helium"}) — review fields below.`;
    showToast("Receipt scanned — review and click Add Transaction.", { tone: "ok" });
  } catch (err) {
    const msg = err?.isOffline
      ? "Server asleep or offline — use Quick-Add above instead."
      : (err.message || "Could not extract receipt.");
    if (statusEl) statusEl.textContent = msg;
    showToast(msg, { tone: "warm" });
  } finally {
    dz?.classList.remove("is-loading");
    const fileIn = $("tx-receipt-file-input");
    if (fileIn) fileIn.value = "";
  }
}

function openAddTransactionDialog() {
  if (!state.accounts.length) {
    showToast("Add an account first before entering a manual transaction.", { tone: "warm" });
    switchTab("import");
    return;
  }
  const acctSel = $("tx-add-account");
  acctSel.replaceChildren();
  for (const a of state.accounts) {
    acctSel.append(new Option(`${a.name} (${scopeLabel(a.entity_scope)})`, a.id));
  }
  const firstAcct = state.accounts[0];
  $("tx-add-date").value = localIsoDate(0);
  $("tx-add-merchant").value = "";
  $("tx-add-amount").value = "";
  $("tx-add-flow").value = "expense";
  $("tx-add-scope").value = firstAcct?.entity_scope || "personal";
  $("tx-add-memo").value = "";
  $("tx-add-oneoff").checked = false;
  if ($("tx-nl-input")) $("tx-nl-input").value = "";
  if ($("tx-nl-status")) {
    $("tx-nl-status").textContent = "";
    $("tx-nl-status").hidden = true;
  }
  if ($("tx-receipt-status")) {
    $("tx-receipt-status").textContent = "Click to browse · PNG, JPG, WebP, HEIC, PDF";
  }
  if ($("tx-receipt-file-input")) $("tx-receipt-file-input").value = "";

  const slot = $("tx-add-cat-slot");
  txAddCategoryPicker = createCategoryPicker({
    options: buildCategoryPickerOptions($("tx-add-scope").value, { valueKey: "id", includeBlank: true }),
    value: "",
    ariaLabel: "Manual transaction category",
  });
  slot.replaceChildren(txAddCategoryPicker);
  $("transaction-dialog").showModal();
  $("tx-nl-input")?.focus();
}

function openRuleDialogFromRule(r) {
  $("rule-id-input").value = r.id || "";
  $("rule-dialog-title").textContent = "Edit Merchant Rule";
  $("rule-pattern-input").value = r.pattern || "";
  $("rule-clean-input").value = r.clean_merchant || "";
  $("rule-acct-scope-input").value = r.account_scope || "any";
  $("rule-flow-input").value = r.flow_kind || "expense";
  mountRuleCategoryPicker(r.account_scope || "personal", r.category_id || "");
  $("rule-dialog").showModal();
}

function renderRulesManager() {
  syncRuleSortHeaders();

  const ui = state.rulesUi;
  const allRules = state.rules || [];
  $("rules-count-pill").textContent = `${allRules.length.toLocaleString()} Rule${allRules.length === 1 ? "" : "s"}`;

  // Sync category filter dropdown without clobbering current selection
  const catSel = $("rules-category-filter");
  const curCat = ui.category;
  catSel.replaceChildren(
    new Option("All Categories", ""),
    new Option("Flow-only (Transfer / Tax / Income)", "__flow_only__"),
  );
  for (const c of state.categories) {
    catSel.append(new Option(`${c.name} (${scopeLabel(c.entity_scope)})`, c.id));
  }
  catSel.value = curCat;

  const hasFilters = Boolean(ui.search.trim() || ui.scope || ui.category || ui.source);
  $("rules-reset-btn").hidden = !hasFilters;

  // Filter
  const q = ui.search.trim().toLowerCase();
  const filtered = allRules.filter((r) => {
    if (ui.scope && (r.account_scope || "any") !== ui.scope) return false;
    if (ui.source && (r.source || "") !== ui.source) return false;
    if (ui.category === "__flow_only__") {
      if (r.category_id) return false;
    } else if (ui.category && r.category_id !== ui.category) {
      return false;
    }
    if (q) {
      const hay = `${r.pattern || ""} ${r.clean_merchant || ""} ${r.category_name || ""} ${r.flow_kind || ""}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  // Sort
  const dirMul = ui.sortDir === "desc" ? -1 : 1;
  const getTargetLabel = (r) => (r.category_name || r.flow_kind || "Rule").toLowerCase();
  filtered.sort((a, b) => {
    let va = "";
    let vb = "";
    if (ui.sortBy === "category") {
      va = getTargetLabel(a);
      vb = getTargetLabel(b);
    } else if (ui.sortBy === "scope") {
      va = (a.account_scope || "any").toLowerCase();
      vb = (b.account_scope || "any").toLowerCase();
    } else if (ui.sortBy === "source") {
      va = (a.source || "").toLowerCase();
      vb = (b.source || "").toLowerCase();
    } else if (ui.sortBy === "created_at") {
      va = a.created_at || "";
      vb = b.created_at || "";
    } else {
      va = (a.pattern || "").toLowerCase();
      vb = (b.pattern || "").toLowerCase();
    }
    if (va < vb) return -1 * dirMul;
    if (va > vb) return 1 * dirMul;
    return (a.pattern || "").localeCompare(b.pattern || "");
  });

  const emptyEl = $("rules-empty-msg");
  const wrapEl = $("rules-table-wrapper");
  const pagerEl = $("rules-pagination");
  const tbody = $("rules-tbody");
  tbody.replaceChildren();

  if (!allRules.length) {
    emptyEl.textContent = "No custom merchant rules yet. Rules are created automatically when you run AI Categorize or click '+ Add Rule'.";
    emptyEl.hidden = false;
    wrapEl.hidden = true;
    pagerEl.hidden = true;
    return;
  }

  if (!filtered.length) {
    emptyEl.textContent = "No rules match your current search or filters.";
    emptyEl.hidden = false;
    wrapEl.hidden = true;
    pagerEl.hidden = true;
    return;
  }

  emptyEl.hidden = true;
  wrapEl.hidden = false;

  // Paginate (cursor window)
  const pageSize = Math.max(10, Number(ui.pageSize) || 25);
  const totalPages = Math.max(1, Math.ceil(filtered.length / pageSize));
  if (ui.page > totalPages) ui.page = totalPages;
  if (ui.page < 1) ui.page = 1;
  const startIdx = (ui.page - 1) * pageSize;
  const endIdx = Math.min(filtered.length, startIdx + pageSize);
  const slice = filtered.slice(startIdx, endIdx);

  for (const r of slice) {
    const tr = document.createElement("tr");

    // Pattern & clean name
    const tdPat = document.createElement("td");
    tdPat.dataset.label = "Pattern";
    const pCell = document.createElement("div");
    pCell.className = "rule-pat-cell";
    const code = document.createElement("code");
    code.textContent = r.pattern;
    pCell.append(code);
    if (r.clean_merchant && r.clean_merchant.toLowerCase() !== (r.pattern || "").toLowerCase()) {
      const cl = document.createElement("span");
      cl.className = "rule-clean-name";
      cl.textContent = r.clean_merchant;
      pCell.append(cl);
    }
    tdPat.append(pCell);

    // Maps To
    const tdMap = document.createElement("td");
    tdMap.dataset.label = "Maps To";
    const mCell = document.createElement("div");
    mCell.className = "rule-map-cell";
    const pill = document.createElement("span");
    pill.className = "pill";
    if (r.category_color) {
      const dot = document.createElement("span");
      dot.className = "badge-dot";
      dot.style.background = r.category_color;
      pill.append(dot);
    }
    const pillLabel = document.createElement("span");
    pillLabel.textContent = r.category_name || formatBadgeLabel(r.flow_kind) || "Rule";
    pill.append(pillLabel);
    mCell.append(makeSvgIcon("arrow-right"), pill);
    tdMap.append(mCell);

    // Scope
    const tdScope = document.createElement("td");
    tdScope.dataset.label = "Scope";
    const scPill = document.createElement("span");
    const scVal = r.account_scope || "any";
    scPill.className = `pill ${scVal === "llc" ? "pill-llc" : ""}`;
    scPill.textContent = scopeLabel(scVal);
    tdScope.append(scPill);

    // Source
    const tdSrc = document.createElement("td");
    tdSrc.dataset.label = "Source";
    tdSrc.className = "muted";
    tdSrc.style.fontSize = "0.78rem";
    tdSrc.textContent = r.source === "user" ? "Manual" : formatBadgeLabel(r.source || "ai");

    // Added date
    const tdDate = document.createElement("td");
    tdDate.dataset.label = "Added";
    tdDate.className = "num tx-date-td";
    tdDate.textContent = (r.created_at || "").slice(0, 10) || "—";

    // Actions
    const tdAct = document.createElement("td");
    tdAct.className = "col-act";
    tdAct.dataset.label = "Actions";
    const actWrap = document.createElement("div");
    actWrap.className = "tx-act-row";
    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "btn btn-sm";
    editBtn.textContent = "Edit";
    editBtn.addEventListener("click", () => openRuleDialogFromRule(r));

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn btn-ghost btn-sm text-danger tx-del-btn";
    delBtn.title = `Delete rule "${r.pattern}"`;
    delBtn.setAttribute("aria-label", `Delete rule ${r.pattern}`);
    delBtn.append(makeSvgIcon("x"));
    delBtn.addEventListener("click", async () => {
      const ruleSnapshot = {
        pattern: r.pattern,
        match_type: r.match_type || "contains",
        account_scope: r.account_scope || "any",
        clean_merchant: r.clean_merchant || "",
        category_id: r.category_id || null,
        flow_kind: r.flow_kind || "",
        entity_scope: r.entity_scope || "",
        is_one_off: r.is_one_off ?? null,
        priority: r.priority ?? 100,
        apply_to_existing: false,
      };
      try {
        await api(`/api/rules/${r.id}`, { method: "DELETE" });
        await refreshAll();
        showToast(`Deleted rule "${r.pattern}".`, {
          tone: "warm",
          onUndo: async () => {
            await api("/api/rules", { method: "POST", body: ruleSnapshot });
            await refreshAll();
            showToast(`Restored rule "${r.pattern}".`, { tone: "ok" });
          },
        });
      } catch (err) {
        showToast(err.message, { tone: "danger" });
      }
    });
    actWrap.append(editBtn, delBtn);
    tdAct.append(actWrap);

    tr.append(tdPat, tdMap, tdScope, tdSrc, tdDate, tdAct);
    tbody.append(tr);
  }

  // Update pagination bar
  pagerEl.hidden = false;
  const filterNote = filtered.length < allRules.length ? ` (filtered from ${allRules.length.toLocaleString()})` : "";
  $("rules-page-info").textContent = `Showing ${(startIdx + 1).toLocaleString()}–${endIdx.toLocaleString()} of ${filtered.length.toLocaleString()} rules${filterNote}`;
  $("rules-page-num").textContent = `${ui.page} / ${totalPages}`;
  $("rules-page-size").value = String(pageSize);

  const prevBtn = $("rules-prev-btn");
  prevBtn.replaceChildren(makeSvgIcon("chevron-left"), document.createTextNode("Prev"));
  prevBtn.disabled = ui.page <= 1;

  const nextBtn = $("rules-next-btn");
  nextBtn.replaceChildren(document.createTextNode("Next"), makeSvgIcon("chevron-right"));
  nextBtn.disabled = ui.page >= totalPages;
}

function renderPortfolioBridge() {
  const pill = $("portfolio-pill");
  const card = $("portfolio-bridge-card");
  card.replaceChildren();
  const portfolioApp = (state.suite?.suite_apps || []).find((a) => a.key === "portfolio");
  const portfolioUrl = portfolioApp?.url || "";
  if (portfolioUrl) {
    pill.setAttribute("href", portfolioUrl);
    pill.title = "Open Portfolio Planner";
  } else {
    pill.removeAttribute("href");
    pill.removeAttribute("title");
  }

  const p = state.portfolio;
  if (!p || !p.configured) {
    pill.hidden = true;
    const div = document.createElement("p");
    div.className = "muted";
    div.textContent = "Portfolio Planner bridge is not configured on this server.";
    card.append(div);
    renderPortfolioRunwayStrip();
    return;
  }

  pill.hidden = false;
  if (!p.found) {
    pill.className = "pill muted portfolio-pill-link";
    pill.textContent = p.connected ? "Portfolio: No User Data" : "Portfolio: Offline";
    const div = document.createElement("p");
    div.className = "muted";
    div.textContent = p.reason || "No Portfolio Planner summary found for your email.";
    card.append(div);
    renderPortfolioRunwayStrip();
    return;
  }

  pill.className = "pill pill-ok num portfolio-pill-link";
  pill.textContent = `Portfolio: ${fmtUsd(p.total_investable_usd)}`;

  const life = p.life_context || {};
  const box = document.createElement("div");
  box.className = "callout";
  const rows = [
    `Connected (as of ${p.as_of_date || "latest"})${p.is_sample_portfolio ? " · Sample Portfolio" : ""}`,
    `Investable Portfolio: ${fmtUsd(p.total_investable_usd)} (Core: ${fmtUsd(p.core_investable_usd)} · Legacy: ${fmtUsd(p.legacy_value_usd)})`,
    `Fixed-Income + Cash Sleeve: ${fmtUsd(p.fixed_income_and_cash_usd)}`,
    `Combined Net Worth (incl. outside equity): ${fmtUsd(life.combined_net_worth_usd)}`,
  ];
  for (const r of rows) {
    const line = document.createElement("div");
    line.className = "num";
    line.textContent = r;
    box.append(line);
  }
  card.append(box);
  renderPortfolioRunwayStrip();
}

// ── CSV Upload Handler & Multi-Bank Auto-Account Detection (S5) ───────────────

const CSV_DIALECT_LABELS = {
  chase_credit_card: "Chase Credit Card",
  chase_checking: "Chase Checking",
  schwab_checking: "Schwab Checking",
  schwab_brokerage_cash: "Schwab Brokerage",
  generic_csv: "Generic CSV",
};

function parseCsvLineQuick(line) {
  const cells = [];
  let cur = "";
  let inQuotes = false;
  for (let i = 0; i < line.length; i += 1) {
    const ch = line[i];
    if (ch === '"') {
      if (inQuotes && line[i + 1] === '"') {
        cur += '"';
        i += 1;
      } else {
        inQuotes = !inQuotes;
      }
    } else if (ch === "," && !inQuotes) {
      cells.push(cur);
      cur = "";
    } else {
      cur += ch;
    }
  }
  cells.push(cur);
  return cells;
}

function normCsvHeader(cell) {
  return String(cell || "").replace(/^\ufeff/, "").trim().toLowerCase().replace(/\s+/g, " ");
}

function extractMaskDigits(str) {
  const digits = String(str || "").replace(/\D/g, "");
  return digits.length >= 4 ? digits.slice(-4) : "";
}

function textContainsMask(haystack, mask4) {
  if (!mask4 || !haystack) return false;
  const escaped = mask4.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  // Match 4-digit mask preceded by start, non-digit, or X/x/* mask prefix (e.g. Chase4120, XXXX3055, ...3055)
  const rx = new RegExp(`(?:^|[^0-9]|[xX*]{2,}|chase)${escaped}(?:[^0-9]|$)`, "i");
  return rx.test(haystack);
}

async function inspectCsvFileHeader(file) {
  let snippet = "";
  try {
    snippet = await file.slice(0, 4096).text();
  } catch {
    snippet = "";
  }
  const lines = snippet.replace(/^\ufeff/, "").split(/\r?\n/).filter((l) => l.trim());
  let headerIdx = -1;
  let dialect = "";

  const hasAll = (set, req) => req.every((c) => set.has(c));
  const hasAny = (set, opts) => opts.some((c) => set.has(c));

  for (let i = 0; i < Math.min(15, lines.length); i += 1) {
    const cols = new Set(parseCsvLineQuick(lines[i]).map(normCsvHeader).filter(Boolean));
    if (!cols.size) continue;
    if (hasAll(cols, ["transaction date", "post date", "description", "amount"])) {
      headerIdx = i;
      dialect = "chase_credit_card";
      break;
    }
    if (hasAll(cols, ["details", "posting date", "description", "amount"]) || hasAll(cols, ["posting date", "description", "debit", "credit"])) {
      headerIdx = i;
      dialect = "chase_checking";
      break;
    }
    if (hasAll(cols, ["date", "description", "withdrawal", "deposit"])) {
      headerIdx = i;
      dialect = "schwab_checking";
      break;
    }
    if (hasAll(cols, ["date", "action", "description", "amount"]) && (cols.has("symbol") || cols.has("fees & comm"))) {
      headerIdx = i;
      dialect = "schwab_brokerage_cash";
      break;
    }
    const hasDate = hasAny(cols, ["date", "tx date", "transaction date", "posting date", "post date"]);
    const hasDesc = hasAny(cols, ["description", "merchant", "payee", "name", "memo", "details"]);
    const hasAmt = cols.has("amount") || hasAll(cols, ["debit", "credit"]) || hasAll(cols, ["withdrawal", "deposit"]);
    if (hasDate && hasDesc && hasAmt) {
      headerIdx = i;
      dialect = "generic_csv";
      break;
    }
  }

  const preamble = headerIdx > 0 ? lines.slice(0, headerIdx).join(" ") : "";
  return { file, name: file.name || "import.csv", dialect, preamble };
}

function isAccountCompatibleWithDialect(acc, dialect) {
  if (!dialect || dialect === "generic_csv") return true;
  const instLow = String(acc.institution || "").toLowerCase();
  const nameLow = String(acc.name || "").toLowerCase();
  const acctType = String(acc.account_type || "checking");
  const isSchwab = instLow.includes("schwab") || nameLow.includes("schwab");
  const isChase = instLow.includes("chase") || nameLow.includes("chase");

  if (dialect === "chase_credit_card") return !isSchwab && acctType === "credit_card";
  if (dialect === "chase_checking") return !isSchwab && acctType !== "credit_card";
  if (dialect.startsWith("schwab_")) return !isChase && acctType !== "credit_card";
  return true;
}

function matchAccountForCsv(info, accounts, fallbackAccountId) {
  if (!accounts.length) {
    return { accountId: "", confident: false, reason: "No Accounts Configured", compatibleCount: 0 };
  }
  const fnameLow = info.name.toLowerCase();
  const searchText = `${info.name} ${info.preamble}`;
  const compatible = accounts.filter((a) => isAccountCompatibleWithDialect(a, info.dialect));

  if (!compatible.length) {
    return {
      accountId: fallbackAccountId || accounts[0].id,
      confident: false,
      reason: info.dialect ? `No Matching ${CSV_DIALECT_LABELS[info.dialect] || info.dialect}` : "Select Account",
      compatibleCount: 0,
    };
  }

  const scored = compatible.map((acc) => {
    let score = 10;
    const reasons = [];
    const instLow = String(acc.institution || "").toLowerCase();
    const nameLow = String(acc.name || "").toLowerCase();
    const mask4 = extractMaskDigits(acc.account_mask);

    if (mask4 && textContainsMask(searchText, mask4)) {
      score += 60;
      reasons.push(`Matched ****${mask4}`);
    }
    if (info.dialect === "chase_credit_card" && (instLow.includes("chase") || nameLow.includes("chase"))) {
      score += 18;
    } else if (info.dialect === "chase_checking" && (instLow.includes("chase") || nameLow.includes("chase")) && acc.account_type === "checking") {
      score += 18;
    } else if (info.dialect === "schwab_checking" && (instLow.includes("schwab") || nameLow.includes("schwab")) && acc.account_type === "checking") {
      score += 18;
    } else if (info.dialect === "schwab_brokerage_cash") {
      if (acc.account_type === "brokerage_cash") score += 28;
      if (instLow.includes("schwab") || nameLow.includes("schwab")) score += 12;
    }
    if (/\b(llc|business|biz)\b/i.test(fnameLow) && acc.entity_scope === "llc") {
      score += 14;
      reasons.push(`${llcLabel()} Filename`);
    } else if (/\bpersonal\b/i.test(fnameLow) && acc.entity_scope === "personal") {
      score += 10;
      reasons.push("Personal Filename");
    }
    if (acc.id === fallbackAccountId) {
      score += 2;
    }
    return { acc, score, maskMatched: reasons.some((r) => r.startsWith("Matched")), reason: reasons[0] || "" };
  });

  scored.sort((a, b) => b.score - a.score);
  const top = scored[0];
  const runnerUp = scored[1];
  const uniqueCompatible = compatible.length === 1;
  const clearLead = !runnerUp || (top.score - runnerUp.score >= 10);
  const confident = Boolean(top.maskMatched || uniqueCompatible || (info.dialect === "generic_csv" && top.acc.id === fallbackAccountId) || clearLead);

  let reason = top.reason;
  if (!reason) {
    if (uniqueCompatible && info.dialect && info.dialect !== "generic_csv") {
      reason = `Auto-Matched ${CSV_DIALECT_LABELS[info.dialect]}`;
    } else if (info.dialect === "generic_csv") {
      reason = "Selected Account";
    } else if (!confident) {
      reason = "Confirm Account";
    } else {
      reason = `Matched ${CSV_DIALECT_LABELS[info.dialect] || "CSV"}`;
    }
  }
  return {
    accountId: top.acc.id,
    confident,
    reason,
    compatibleCount: compatible.length,
  };
}

function renderCsvRoutingPanel() {
  const panel = $("csv-routing-panel");
  const list = $("csv-routing-list");
  const titleEl = $("csv-routing-title");
  const importBtn = $("csv-routing-import-btn");
  if (!panel || !list) return;

  const routes = state.pendingCsvRoutes || [];
  if (!routes.length) {
    panel.hidden = true;
    list.replaceChildren();
    return;
  }

  panel.hidden = false;
  const uniqueAccounts = new Set(routes.map((r) => r.accountId).filter(Boolean));
  if (titleEl) {
    titleEl.textContent = `Route ${routes.length} CSV file${routes.length === 1 ? "" : "s"} across ${uniqueAccounts.size} account${uniqueAccounts.size === 1 ? "" : "s"}`;
  }
  if (importBtn) {
    importBtn.textContent = `Import ${routes.length} File${routes.length === 1 ? "" : "s"}`;
    importBtn.disabled = routes.some((r) => !r.accountId);
  }

  list.replaceChildren();
  routes.forEach((route, idx) => {
    const row = document.createElement("div");
    row.className = "csv-routing-row";

    const fBox = document.createElement("div");
    fBox.className = "csv-routing-file";
    const nameEl = document.createElement("div");
    nameEl.className = "csv-routing-name";
    nameEl.textContent = route.name;
    nameEl.title = route.name;

    const badges = document.createElement("div");
    badges.className = "row-inline";
    if (route.dialect) {
      const dPill = document.createElement("span");
      dPill.className = "pill";
      dPill.textContent = CSV_DIALECT_LABELS[route.dialect] || route.dialect;
      badges.append(dPill);
    }
    const rPill = document.createElement("span");
    rPill.className = `pill ${route.confident ? "pill-ok" : "pill-warm"}`;
    rPill.textContent = route.reason || "Select Account";
    badges.append(rPill);
    fBox.append(nameEl, badges);

    const ctrls = document.createElement("div");
    ctrls.className = "csv-routing-controls";
    const sel = document.createElement("select");
    sel.className = "select-sm";
    sel.setAttribute("aria-label", `Target account for ${route.name}`);
    for (const acc of state.accounts) {
      const maskPart = acc.account_mask ? ` ${acc.account_mask}` : "";
      const opt = new Option(`${acc.name}${maskPart} (${scopeLabel(acc.entity_scope)})`, acc.id);
      if (acc.id === route.accountId) opt.selected = true;
      sel.append(opt);
    }
    sel.addEventListener("change", () => {
      route.accountId = sel.value;
      route.confident = isAccountCompatibleWithDialect(
        state.accounts.find((a) => a.id === sel.value) || {},
        route.dialect,
      );
      route.reason = route.confident ? "Selected Manually" : "Format Mismatch";
      renderCsvRoutingPanel();
    });

    const rmBtn = document.createElement("button");
    rmBtn.type = "button";
    rmBtn.className = "btn btn-ghost btn-sm";
    rmBtn.setAttribute("aria-label", `Remove ${route.name} from import queue`);
    rmBtn.textContent = "✕";
    rmBtn.addEventListener("click", () => {
      state.pendingCsvRoutes.splice(idx, 1);
      renderCsvRoutingPanel();
    });

    ctrls.append(sel, rmBtn);
    row.append(fBox, ctrls);
    list.append(row);
  });
}

function renderImportSummaryBanner(summary, accountCount = 1) {
  const banner = $("import-result-banner");
  if (!banner) return;
  banner.hidden = false;
  banner.replaceChildren();
  const strong = document.createElement("strong");
  const acctPart = accountCount > 1 ? ` across ${accountCount} accounts` : "";
  const xferPart = summary.matched_transfer_pairs > 0
    ? ` · Auto-matched ${summary.matched_transfer_pairs} cross-account transfer pair(s)`
    : "";
  strong.textContent = `Imported ${summary.rows_inserted} new transactions${acctPart} (${summary.rows_duplicate} duplicates skipped, ${summary.rows_skipped} non-cash rows skipped)${xferPart}.`;
  banner.append(strong);
  if (summary.uncategorized_merchant_groups > 0) {
    const row = document.createElement("div");
    row.className = "row-inline";
    const txt = document.createElement("span");
    txt.textContent = `${summary.uncategorized_merchant_groups} unrecognized merchant group(s) ready for parallel Helium categorization.`;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn btn-primary btn-sm";
    btn.textContent = "Run AI Categorize Unknowns";
    btn.addEventListener("click", () => launchInlineCategorizer({ autoStart: true }));
    row.append(txt, btn);
    banner.append(row);
  }
}

async function uploadCsvBatchesByAccount(batches) {
  const banner = $("import-result-banner");
  const totalFiles = batches.reduce((acc, b) => acc + b.files.length, 0);
  banner.hidden = false;
  banner.textContent = `Importing ${totalFiles} CSV file(s) across ${batches.length} account(s)...`;

  const agg = {
    files_processed: 0,
    rows_inserted: 0,
    rows_duplicate: 0,
    rows_skipped: 0,
    matched_transfer_pairs: 0,
    uncategorized_merchant_groups: 0,
  };
  const errors = [];

  for (const batch of batches) {
    const fd = new FormData();
    fd.append("account_id", batch.accountId);
    for (const f of batch.files) fd.append("files", f);
    try {
      const res = await api("/api/imports/csv", { method: "POST", body: fd });
      const s = res.summary || {};
      agg.files_processed += Number(s.files_processed || batch.files.length);
      agg.rows_inserted += Number(s.rows_inserted || 0);
      agg.rows_duplicate += Number(s.rows_duplicate || 0);
      agg.rows_skipped += Number(s.rows_skipped || 0);
      agg.matched_transfer_pairs += Number(s.matched_transfer_pairs || 0);
      agg.uncategorized_merchant_groups = Number(s.uncategorized_merchant_groups || 0);
    } catch (err) {
      const acc = state.accounts.find((a) => a.id === batch.accountId);
      errors.push(`${acc?.name || "Account"}: ${err.message}`);
    }
  }

  if (errors.length && agg.files_processed === 0) {
    banner.textContent = `Import error: ${errors.join(" | ")}`;
    showToast(errors[0], { tone: "danger" });
  } else {
    renderImportSummaryBanner(agg, batches.length);
    if (errors.length) {
      const errNote = document.createElement("div");
      errNote.className = "text-danger";
      errNote.textContent = `Some files failed: ${errors.join(" | ")}`;
      banner.append(errNote);
    }
    showToast(`Imported ${agg.rows_inserted} new transactions.`, { tone: errors.length ? "warm" : "ok" });
    await refreshAll();
  }
}

async function executeRoutedCsvImport() {
  const routes = state.pendingCsvRoutes || [];
  if (!routes.length) return;
  const byAccount = new Map();
  for (const r of routes) {
    if (!r.accountId) continue;
    if (!byAccount.has(r.accountId)) byAccount.set(r.accountId, []);
    byAccount.get(r.accountId).push(r.file);
  }
  const batches = [...byAccount.entries()].map(([accountId, files]) => ({ accountId, files }));
  state.pendingCsvRoutes = [];
  renderCsvRoutingPanel();
  await uploadCsvBatchesByAccount(batches);
}

async function handleCsvUpload(fileList) {
  const files = Array.from(fileList || []);
  if (!files.length) return;
  if (!state.accounts.length) {
    showToast("Add an account first before importing CSVs.", { tone: "warm" });
    $("csv-file-input").value = "";
    return;
  }

  const acctSelect = $("import-account-select");
  const currentAcctId = acctSelect.value || state.accounts[0]?.id || "";

  try {
    const inspected = await Promise.all(files.map(inspectCsvFileHeader));
    const routed = inspected.map((info) => {
      const match = matchAccountForCsv(info, state.accounts, currentAcctId);
      return { ...info, ...match };
    });

    const distinctTargets = new Set(routed.map((r) => r.accountId).filter(Boolean));
    const allConfident = routed.every((r) => r.confident);

    // Mixed multi-bank batch OR uncertain format/account conflict -> show 1-click routed mapping strip
    if (distinctTargets.size > 1 || !allConfident) {
      state.pendingCsvRoutes = routed;
      renderCsvRoutingPanel();
      showToast(
        distinctTargets.size > 1
          ? `Detected ${distinctTargets.size} accounts across ${files.length} files — click Import to upload.`
          : "Confirm the target account below before importing.",
        { tone: "ok" },
      );
      return;
    }

    // Unambiguous single-account match: auto-select dropdown if switched and upload directly
    const targetId = [...distinctTargets][0] || currentAcctId;
    if (targetId && targetId !== currentAcctId) {
      acctSelect.value = targetId;
      const targetAcc = state.accounts.find((a) => a.id === targetId);
      if (targetAcc) {
        showToast(`Auto-selected ${targetAcc.name} (${routed[0].reason || "matched CSV"}).`);
      }
    }
    state.pendingCsvRoutes = [];
    renderCsvRoutingPanel();
    await uploadCsvBatchesByAccount([{ accountId: targetId, files }]);
  } finally {
    $("csv-file-input").value = "";
  }
}

// ── Persistent Inline AI Categorizer Review Panel ─────────────────────────────

function renderAiCategorizeCard() {
  const card = $("ai-categorize-card");
  const uncatCnt = state.overview?.triage?.uncategorized_total_count || 0;
  const savedCnt = state.swarmSuggestions.length;
  const shouldShow = state.swarmRunning || savedCnt > 0;
  card.hidden = !shouldShow;
  if (!shouldShow) return;

  const aiCountPill = $("ai-cat-count-pill");
  aiCountPill.className = `pill ${state.swarmRunning ? "pill-warm" : "pill-accent"}`;
  if (state.swarmRunning) {
    const dot = document.createElement("span");
    dot.className = "badge-dot";
    const lblSpan = document.createElement("span");
    lblSpan.textContent = "Workers Running…";
    aiCountPill.replaceChildren(dot, lblSpan);
  } else {
    aiCountPill.textContent = `${savedCnt} Saved Suggestion${savedCnt === 1 ? "" : "s"}`;
  }
  $("categorize-results-wrap").classList.toggle("is-busy", state.swarmRunning);
  $("cat-start-swarm-btn").textContent = savedCnt > 0 ? "Re-run on Unknowns" : "Run AI Categorize";
  $("cat-start-swarm-btn").hidden = state.swarmRunning || uncatCnt === 0;
  $("cat-cancel-swarm-btn").hidden = !state.swarmRunning;
  $("cat-clear-all-btn").hidden = state.swarmRunning || savedCnt === 0;

  $("ai-cat-body").hidden = !state.aiCatExpanded;
  $("toggle-ai-cat-body-btn").textContent = state.aiCatExpanded ? "Collapse" : "Expand";
  $("toggle-ai-cat-body-btn").setAttribute("aria-expanded", String(state.aiCatExpanded));

  renderCategorizeSuggestions();
}

async function launchInlineCategorizer({ autoStart = false } = {}) {
  switchTab("import");
  state.aiCatExpanded = true;
  const card = $("ai-categorize-card");
  card.hidden = false;
  $("ai-cat-body").hidden = false;
  $("toggle-ai-cat-body-btn").textContent = "Collapse";
  $("toggle-ai-cat-body-btn").setAttribute("aria-expanded", "true");
  card.scrollIntoView({ behavior: "smooth", block: "start" });

  if (state.swarmRunning) {
    showToast("AI categorization workers are already running — watch the progress bar above.");
    return;
  }

  // Always auto-run if requested or if no saved suggestions exist yet; if saved suggestions exist,
  // check whether new uncategorized merchant groups arrived and run automatically if so.
  if (!autoStart && state.swarmSuggestions.length > 0) {
    try {
      const info = await api("/api/categorize/unknowns");
      if (info.total_groups <= state.swarmSuggestions.length) {
        renderAiCategorizeCard();
        showToast("Showing your saved AI suggestions — click 'Re-run on Unknowns' to refresh.");
        return;
      }
    } catch {
      // fall through and run swarm
    }
  }

  await startCategorizeSwarm();
}

async function startCategorizeSwarm() {
  if (state.swarmRunning) return;
  state.swarmRunning = true;
  state.aiCatExpanded = true;
  const card = $("ai-categorize-card");
  card.hidden = false;
  $("ai-cat-body").hidden = false;
  $("cat-start-swarm-btn").hidden = true;
  $("cat-cancel-swarm-btn").hidden = false;
  $("cat-clear-all-btn").hidden = true;
  const aiCountPill = $("ai-cat-count-pill");
  aiCountPill.className = "pill pill-warm";
  const runDot = document.createElement("span");
  runDot.className = "badge-dot";
  const runLabel = document.createElement("span");
  runLabel.textContent = "Workers Running…";
  aiCountPill.replaceChildren(runDot, runLabel);

  const progress = $("categorize-progress-box");
  progress.hidden = false;
  progress.textContent = "Checking unrecognized merchants and launching parallel Helium workers...";

  let completedChunks = 0;
  let totalChunks = 1;
  let webLookups = 0;

  try {
    const info = await api("/api/categorize/unknowns");
    if (info.total_groups === 0) {
      progress.textContent = "All expense transactions are already categorized!";
      return;
    }
    progress.textContent =
      `Found ${info.total_groups} unrecognized merchant group(s) across ${info.total_transactions} transactions. ` +
      `Dispatching ${info.planned_chunks} chunk(s) across up to ${info.max_workers} parallel ${info.model} workers...`;

    const resp = await fetch("/api/categorize/swarm", {
      method: "POST",
      credentials: "same-origin",
      headers: tzHeaders(),
    });
    if (!resp.ok) throw new Error(`Swarm failed (${resp.status})`);
    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buf = "";

    const processBlock = (rawBlock) => {
      let evType = "message";
      let dataStr = "";
      for (const line of rawBlock.split(/\r?\n/)) {
        if (line.startsWith("event:")) evType = line.slice(6).trim();
        else if (line.startsWith("data:")) dataStr += line.slice(5).trim();
      }
      if (!dataStr) return;
      const payload = JSON.parse(dataStr);
      if (evType === "swarm_start") {
        totalChunks = payload.total_chunks;
        progress.textContent = `Swarm active: ${payload.max_workers} parallel ${payload.model} worker(s) processing ${payload.total_merchants} merchants in ${totalChunks} chunk(s)...`;
      } else if (evType === "chunk_step") {
        webLookups += 1;
        progress.textContent = `Workers running (${completedChunks}/${totalChunks} chunks done · ${webLookups} web lookups · checking: ${payload.detail || "merchant"})...`;
      } else if (evType === "chunk_done") {
        completedChunks += 1;
        progress.textContent = `Workers running: ${completedChunks}/${totalChunks} chunks done (${payload.classified_count} classified in chunk ${payload.chunk_index + 1})...`;
      } else if (evType === "chunk_error") {
        completedChunks += 1;
        progress.textContent = `Worker ${payload.chunk_index + 1} error: ${payload.error} (${completedChunks}/${totalChunks})`;
      } else if (evType === "error") {
        progress.textContent = `Error: ${payload.error}`;
      } else if (evType === "done") {
        state.swarmSuggestions = payload.suggestions || [];
        const errSuffix = (payload.errors || []).length ? ` (${payload.errors.length} worker warning(s))` : "";
        progress.textContent = `Saved in ${payload.duration_seconds}s using ${payload.model}: ${state.swarmSuggestions.length} suggestion(s) ready to review${errSuffix}.`;
      }
    };

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      const parts = buf.split(/\r?\n\r?\n/);
      buf = parts.pop() || "";
      for (const rawBlock of parts) processBlock(rawBlock);
    }
    if (buf.trim()) processBlock(buf);
  } catch (err) {
    progress.textContent = `Swarm interrupted: ${err.message}`;
  } finally {
    state.swarmRunning = false;
    renderAiCategorizeCard();
    await refreshAll();
  }
}

function renderCategorizeSuggestions() {
  const wrap = $("categorize-results-wrap");
  const tbody = $("categorize-results-tbody");
  const filterIn = $("cat-filter-input");
  const prevFilter = filterIn ? filterIn.value : "";
  tbody.replaceChildren();
  if (!state.swarmSuggestions.length) {
    wrap.hidden = true;
    return;
  }
  wrap.hidden = false;

  state.swarmSuggestions.forEach((s, idx) => {
    const tr = document.createElement("tr");
    tr.dataset.idx = String(idx);
    tr.dataset.search = `${s.clean_name} ${s.sample_description} ${s.rule_pattern} ${s.reason || ""} ${s.entity_scope}`.toLowerCase();
    if (prevFilter.trim() && !tr.dataset.search.includes(prevFilter.trim().toLowerCase())) {
      tr.hidden = true;
    }

    const tdChk = document.createElement("td");
    tdChk.className = "cell-apply";
    const chk = document.createElement("input");
    chk.type = "checkbox";
    chk.className = "cat-row-check";
    chk.checked = s.confidence !== "low";
    chk.setAttribute("aria-label", `Apply suggestion for ${s.clean_name}`);
    chk.addEventListener("change", updateCatSelectionCount);
    tdChk.append(chk);

    const tdMerch = document.createElement("td");
    const mBox = document.createElement("div");
    mBox.className = "cat-merchant-cell";
    const mTop = document.createElement("div");
    mTop.className = "row-inline";
    const nm = document.createElement("strong");
    nm.textContent = s.clean_name;
    const inspectBtn = document.createElement("button");
    inspectBtn.type = "button";
    inspectBtn.className = "cat-inspect-btn";
    inspectBtn.title = "Inspect and optionally edit the exact transactions in this group";
    inspectBtn.textContent = `Inspect ${s.tx_count} row${s.tx_count === 1 ? "" : "s"}`;
    inspectBtn.addEventListener("click", () => openInspectRowsDialog(s));
    mTop.append(nm, inspectBtn);
    const sub = document.createElement("div");
    sub.className = "tx-raw";
    sub.textContent = `${s.tx_count} tx · ${fmtUsd(s.total_usd)} · ${s.sample_description}`;
    mBox.append(mTop, sub);
    tdMerch.append(mBox);

    const tdScope = document.createElement("td");
    const sp = document.createElement("span");
    sp.className = `pill ${s.entity_scope === "llc" ? "pill-llc" : ""}`;
    sp.textContent = scopeLabel(s.entity_scope);
    tdScope.append(sp);

    const tdCat = document.createElement("td");
    const initVal = ["transfer", "tax", "income"].includes(s.flow_kind)
      ? `__flow:${s.flow_kind}`
      : (s.category_slug || "");
    const picker = createCategoryPicker({
      options: buildCategoryPickerOptions(s.entity_scope, { valueKey: "slug", includeFlows: true }),
      value: initVal,
      ariaLabel: `Category or flow for ${s.clean_name}`,
      extraClass: "cat-row-slug",
      onChange: (_val, _opt, changed) => {
        if (changed && !chk.checked) {
          chk.checked = true;
          updateCatSelectionCount();
        }
      },
    });
    tdCat.append(picker);

    const tdRule = document.createElement("td");
    const ruleWrap = document.createElement("label");
    ruleWrap.className = "cat-rule-cell";
    const hasSafeRule = Boolean((s.rule_pattern || "").trim());
    const ruleChk = document.createElement("input");
    ruleChk.type = "checkbox";
    ruleChk.className = "cat-row-saverule";
    ruleChk.checked = hasSafeRule && Boolean(s.save_rule);
    ruleChk.disabled = !hasSafeRule;
    const patSpan = document.createElement("span");
    patSpan.className = hasSafeRule ? "tx-raw" : "muted";
    patSpan.style.fontSize = hasSafeRule ? "" : "0.76rem";
    patSpan.textContent = hasSafeRule ? s.rule_pattern : "One-time only (opaque)";
    ruleWrap.append(ruleChk, patSpan);
    tdRule.append(ruleWrap);

    const tdConf = document.createElement("td");
    const confBox = document.createElement("div");
    confBox.className = "cat-conf-cell";
    const confHead = document.createElement("div");
    confHead.className = "cat-conf-head";
    const confPill = document.createElement("span");
    confPill.className = `pill ${s.confidence === "high" ? "pill-ok" : s.confidence === "low" ? "pill-warm" : ""}`;
    confPill.textContent = formatBadgeLabel(s.confidence || "medium");
    confHead.append(confPill);
    if (s.id) {
      const disBtn = document.createElement("button");
      disBtn.type = "button";
      disBtn.className = "btn btn-ghost btn-sm muted";
      disBtn.style.padding = "0.1rem 0.35rem";
      disBtn.title = "Dismiss this suggestion";
      disBtn.textContent = "✕";
      disBtn.addEventListener("click", async () => {
        await api(`/api/categorize/suggestions/${s.id}`, { method: "DELETE" });
        state.swarmSuggestions = state.swarmSuggestions.filter((x) => x.id !== s.id);
        renderAiCategorizeCard();
      });
      confHead.append(disBtn);
    }
    const rsn = document.createElement("div");
    rsn.className = "muted";
    rsn.style.fontSize = "0.78rem";
    rsn.textContent = s.reason || "";
    confBox.append(confHead, rsn);
    tdConf.append(confBox);

    tr.append(tdChk, tdMerch, tdScope, tdCat, tdRule, tdConf);
    tbody.append(tr);
  });
  updateCatSelectionCount();
}

function updateCatSelectionCount() {
  const checked = document.querySelectorAll(".cat-row-check:checked").length;
  $("cat-selection-count").textContent = `${checked} of ${state.swarmSuggestions.length} selected`;
  $("cat-apply-btn").disabled = checked === 0;
}

async function applyCategorizeSuggestions() {
  const items = [];
  for (const tr of $("categorize-results-tbody").querySelectorAll("tr")) {
    const idx = Number(tr.dataset.idx);
    const s = state.swarmSuggestions[idx];
    if (!tr.querySelector(".cat-row-check")?.checked) continue;
    const pickerEl = tr.querySelector(".cat-row-slug");
    const val = pickerEl?.getValue ? pickerEl.getValue() : (pickerEl?.dataset?.value || "");
    let flowKind = "expense";
    let catSlug = val;
    if (val.startsWith("__flow:")) {
      flowKind = val.slice(7);
      catSlug = "";
    }
    items.push({
      merchant_key: s.merchant_key,
      clean_name: s.clean_name,
      flow_kind: flowKind,
      category_slug: catSlug,
      entity_scope: s.entity_scope,
      rule_pattern: s.rule_pattern,
      save_rule: Boolean(tr.querySelector(".cat-row-saverule")?.checked),
    });
  }
  if (!items.length) return;
  try {
    const res = await api("/api/categorize/apply", { method: "POST", body: { items } });
    const remaining = Math.max(0, state.swarmSuggestions.length - items.length);
    const remTxt = remaining > 0 ? ` (${remaining} left saved for later)` : "";
    showToast(`Applied ${res.transactions_updated} transactions and saved ${res.rules_saved} rules${remTxt}.`);
    await refreshAll();
  } catch (err) {
    showToast(err.message);
  }
}

// ── Modal: Inspect Exact Matching Rows & Merchant Drill-Down (S1) ─────────────

let inspectDirty = false;
let inspectRuleSampleTx = null;

function renderInspectDialogRows(rows, tbody, statusEl, emptyText) {
  tbody.replaceChildren();
  if (!rows.length) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 6;
    td.className = "muted";
    td.textContent = emptyText;
    tr.append(td);
    tbody.append(tr);
    return;
  }

  for (const tx of rows) {
    const tr = document.createElement("tr");

    const tdDate = document.createElement("td");
    tdDate.dataset.label = "Date";
    tdDate.className = "num tx-date-td";
    tdDate.textContent = tx.tx_date;

    const tdAcct = document.createElement("td");
    tdAcct.dataset.label = "Account";
    tdAcct.textContent = tx.account_name;

    const tdDesc = document.createElement("td");
    tdDesc.dataset.label = "Description";
    const dBox = document.createElement("div");
    dBox.className = "tx-merchant-cell";
    const rawSpan = document.createElement("span");
    rawSpan.className = "tx-raw";
    rawSpan.textContent = tx.raw_description;
    const memoIn = disableAutofill(document.createElement("input"));
    memoIn.className = "tx-memo-input";
    memoIn.value = tx.memo || "";
    memoIn.placeholder = "Add note...";
    memoIn.setAttribute("aria-label", `Memo for ${tx.raw_description}`);
    memoIn.addEventListener("change", async () => {
      try {
        await api(`/api/transactions/${tx.id}`, { method: "PATCH", body: { memo: memoIn.value } });
        inspectDirty = true;
        statusEl.textContent = "Saved note.";
      } catch (err) {
        showToast(err.message);
      }
    });
    dBox.append(rawSpan, memoIn);
    tdDesc.append(dBox);

    const tdCat = document.createElement("td");
    tdCat.dataset.label = "Category";
    const picker = createCategoryPicker({
      options: buildCategoryPickerOptions(tx.entity_scope, { valueKey: "id", includeBlank: true }),
      value: tx.category_id || "",
      ariaLabel: `Category for ${tx.raw_description}`,
      onChange: async (newVal, _opt, changed) => {
        if (!changed) return;
        try {
          await api(`/api/transactions/${tx.id}`, {
            method: "PATCH",
            body: { category_id: newVal || null },
          });
          inspectDirty = true;
          statusEl.textContent = "Saved category.";
        } catch (err) {
          showToast(err.message);
        }
      },
    });
    tdCat.append(picker);

    const tdFlow = document.createElement("td");
    tdFlow.dataset.label = "Flow";
    const fWrap = document.createElement("div");
    fWrap.className = "tx-flow-row";
    const flowSel = document.createElement("select");
    flowSel.className = "inline-select";
    flowSel.setAttribute("aria-label", `Flow for ${tx.raw_description}`);
    for (const [val, lbl] of [
      ["expense", "Expense"],
      ["tax", "Tax"],
      ["transfer", "Transfer"],
      ["income", "Income"],
      ["refund", "Refund"],
    ]) {
      const opt = new Option(lbl, val);
      if (tx.flow_kind === val) opt.selected = true;
      flowSel.append(opt);
    }
    flowSel.addEventListener("change", async () => {
      try {
        await api(`/api/transactions/${tx.id}`, { method: "PATCH", body: { flow_kind: flowSel.value } });
        inspectDirty = true;
        statusEl.textContent = `Updated flow to ${flowSel.value}.`;
      } catch (err) {
        showToast(err.message);
      }
    });

    const oneOffBtn = document.createElement("button");
    oneOffBtn.type = "button";
    oneOffBtn.className = `pill ${tx.is_one_off ? "pill-warm" : "pill-toggle"}`;
    oneOffBtn.setAttribute("aria-pressed", String(Boolean(tx.is_one_off)));
    oneOffBtn.style.cursor = "pointer";
    oneOffBtn.textContent = tx.is_one_off ? "One-off ✓" : "One-off";
    oneOffBtn.addEventListener("click", async () => {
      tx.is_one_off = !tx.is_one_off;
      oneOffBtn.className = `pill ${tx.is_one_off ? "pill-warm" : "pill-toggle"}`;
      oneOffBtn.setAttribute("aria-pressed", String(Boolean(tx.is_one_off)));
      oneOffBtn.textContent = tx.is_one_off ? "One-off ✓" : "One-off";
      await api(`/api/transactions/${tx.id}`, { method: "PATCH", body: { is_one_off: tx.is_one_off } });
      inspectDirty = true;
      statusEl.textContent = tx.is_one_off ? "Flagged as one-off." : "Cleared one-off flag.";
    });

    fWrap.append(flowSel, oneOffBtn);
    tdFlow.append(fWrap);

    const tdAmt = document.createElement("td");
    tdAmt.dataset.label = "Amount";
    tdAmt.className = `num strong ${tx.amount_usd > 0 ? "text-ok" : ""}`;
    tdAmt.textContent = fmtExactUsd(tx.amount_usd, tx.amount_usd > 0);

    tr.append(tdDate, tdAcct, tdDesc, tdCat, tdFlow, tdAmt);
    tbody.append(tr);
  }
}

async function openMerchantDrilldown(merchantRef) {
  const dialog = $("inspect-rows-dialog");
  const tbody = $("inspect-rows-tbody");
  const statusEl = $("inspect-rows-status");
  const statsEl = $("inspect-merchant-stats");
  const ruleBtn = $("inspect-rows-rule-btn");
  inspectDirty = false;
  inspectRuleSampleTx = null;

  const mkey = merchantRef.merchant_key || merchantRef.merchant_name || "";
  const displayName = merchantRef.merchant_name || mkey || "Merchant";

  $("inspect-rows-title").textContent = displayName;
  $("inspect-rows-pill").textContent = "Loading…";
  $("inspect-rows-sub").textContent = `All-time charge history for "${mkey}" — edits save immediately.`;
  if (statsEl) {
    statsEl.hidden = true;
    statsEl.replaceChildren();
  }
  if (ruleBtn) ruleBtn.hidden = true;
  statusEl.textContent = "Loading full merchant history...";
  tbody.replaceChildren();
  dialog.showModal();

  try {
    const params = new URLSearchParams({
      scope: "combined",
      merchant_key: mkey,
      limit: "500",
    });
    const res = await api(`/api/transactions?${params.toString()}`);
    const rows = res.transactions || [];
    const totalCount = Number(res.total_count ?? rows.length);
    const summary = res.summary || null;

    const ov = state.overview || {};
    const winFrom = ov.date_from || "";
    const winTo = ov.date_to || "";
    const anchorYear = (winTo || rows[0]?.tx_date || localIsoDate(0)).slice(0, 4);

    const hasExpenseRows = summary
      ? (summary.expense_count > 0 || rows.some((r) => r.flow_kind === "refund"))
      : rows.some((r) => r.flow_kind === "expense" || r.flow_kind === "refund");

    const spendVal = (r) => {
      const fk = r.flow_kind || "expense";
      const amt = Number(r.amount_usd || 0);
      if (hasExpenseRows) {
        return (fk === "expense" || fk === "refund") ? -amt : 0;
      }
      return Math.abs(amt);
    };

    const ytdTotal = rows
      .filter((r) => String(r.tx_date || "").startsWith(anchorYear))
      .reduce((acc, r) => acc + spendVal(r), 0);
    const windowTotal = rows
      .filter((r) => (!winFrom || r.tx_date >= winFrom) && (!winTo || r.tx_date <= winTo))
      .reduce((acc, r) => acc + spendVal(r), 0);
    const allTimeTotal = summary && hasExpenseRows
      ? Number(summary.net_spend_usd || 0)
      : rows.reduce((acc, r) => acc + spendVal(r), 0);
    const avgTicket = summary && summary.expense_count > 0
      ? Number(summary.avg_expense_usd || 0)
      : (rows.length ? rows.reduce((acc, r) => acc + Math.abs(Number(r.amount_usd || 0)), 0) / rows.length : 0);

    $("inspect-rows-pill").textContent = `${totalCount} Tx · ${fmtUsd(allTimeTotal)} All-Time`;

    if (statsEl && rows.length) {
      statsEl.hidden = false;
      statsEl.replaceChildren();
      const boxes = [
        { label: `Active Window (${ov.timeframe_label || "Window"})`, value: fmtExactUsd(windowTotal) },
        { label: `YTD ${anchorYear}`, value: fmtExactUsd(ytdTotal) },
        { label: "All-Time Total", value: fmtExactUsd(allTimeTotal) },
        { label: "Avg Ticket", value: fmtExactUsd(avgTicket) },
      ];
      for (const b of boxes) {
        const div = document.createElement("div");
        div.className = "inspect-stat-box";
        const lab = document.createElement("div");
        lab.className = "inspect-stat-label";
        lab.textContent = b.label;
        const val = document.createElement("div");
        val.className = "inspect-stat-val num";
        val.textContent = b.value;
        div.append(lab, val);
        statsEl.append(div);
      }
    }

    inspectRuleSampleTx = rows[0] || {
      merchant_key: mkey,
      merchant_name: displayName,
      entity_scope: merchantRef.entity_scope || "personal",
      category_id: merchantRef.category_id || "",
      flow_kind: merchantRef.flow_kind || "expense",
    };
    if (ruleBtn) ruleBtn.hidden = !mkey;

    statusEl.textContent = rows.length
      ? `Showing ${rows.length}${totalCount > rows.length ? ` of ${totalCount}` : ""} charges — edit any row inline or create a rule.`
      : "No transactions found for this merchant.";
    renderInspectDialogRows(rows, tbody, statusEl, "No transactions found for this merchant.");
  } catch (err) {
    statusEl.textContent = `Failed to load merchant history: ${err.message}`;
  }
}

async function openInspectRowsDialog(suggestion) {
  const dialog = $("inspect-rows-dialog");
  const tbody = $("inspect-rows-tbody");
  const statusEl = $("inspect-rows-status");
  const statsEl = $("inspect-merchant-stats");
  const ruleBtn = $("inspect-rows-rule-btn");
  inspectDirty = false;
  inspectRuleSampleTx = null;

  $("inspect-rows-title").textContent = suggestion.clean_name || suggestion.merchant_key;
  $("inspect-rows-pill").textContent = `${suggestion.tx_count} Tx · ${fmtUsd(suggestion.total_usd)}`;
  $("inspect-rows-sub").textContent = `Exact uncategorized rows matching "${suggestion.merchant_key}" (${scopeLabel(suggestion.entity_scope)}) — changes save immediately.`;
  if (statsEl) {
    statsEl.hidden = true;
    statsEl.replaceChildren();
  }
  if (ruleBtn) ruleBtn.hidden = true;
  statusEl.textContent = "Loading exact rows...";
  tbody.replaceChildren();
  dialog.showModal();

  try {
    const params = new URLSearchParams({
      scope: suggestion.entity_scope || "combined",
      merchant_key: suggestion.merchant_key,
      only_uncategorized: "true",
      limit: "200",
    });
    const res = await api(`/api/transactions?${params.toString()}`);
    const rows = res.transactions || [];
    const totalExact = rows.reduce((acc, r) => acc + Math.abs(Number(r.amount_usd || 0)), 0);
    $("inspect-rows-pill").textContent = `${rows.length} Tx · ${fmtUsd(totalExact)}`;
    statusEl.textContent = rows.length ? "Edit any row individually below, or click Done to return." : "All rows in this group are already categorized!";
    renderInspectDialogRows(rows, tbody, statusEl, "No remaining uncategorized rows in this group.");
  } catch (err) {
    statusEl.textContent = `Failed to load rows: ${err.message}`;
  }
}

// ── Modals: Account, Category, Rule ───────────────────────────────────────────

function openRuleDialogFromTx(tx) {
  $("rule-id-input").value = "";
  $("rule-dialog-title").textContent = "Add Merchant Rule";
  $("rule-pattern-input").value = tx ? (tx.merchant_key || tx.merchant_name || "") : "";
  $("rule-clean-input").value = tx ? (tx.merchant_name || "") : "";
  $("rule-acct-scope-input").value = tx ? (tx.entity_scope || "any") : "any";
  $("rule-flow-input").value = tx ? (tx.flow_kind || "expense") : "expense";
  mountRuleCategoryPicker(tx?.entity_scope || "personal", tx?.category_id || "");
  $("rule-dialog").showModal();
}

// ── AI Finance Advisor Split-Pane & Zero-Leak Streaming ───────────────────────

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
  const tool = String(step?.tool || "").toLowerCase();
  const detail = String(step?.detail || "").toLowerCase();
  if (tool.includes("command") || tool.includes("shell") || tool.includes("bash") || detail.includes("python")) {
    return "Running financial calculation...";
  }
  if (tool.includes("read") || tool.includes("view") || detail.includes("transactions.csv") || detail.includes("spending_state")) {
    return "Checking transaction ledger...";
  }
  if (tool.includes("grep") || tool.includes("find") || tool.includes("list")) {
    return "Searching spending data...";
  }
  if (tool.includes("search") || tool.includes("web") || tool.includes("url")) {
    return "Looking up external context...";
  }
  return "Analyzing workspace data...";
}

function renderPendingProposalCard(container, { count = 1, titles = [] } = {}) {
  container.replaceChildren();
  if (!count) return;
  const card = document.createElement("div");
  card.className = "proposal-card proposal-pending";
  const head = document.createElement("div");
  head.className = "proposal-pending-head";
  const dot = document.createElement("span");
  dot.className = "pulse-dot";
  dot.setAttribute("aria-hidden", "true");
  const titleEl = document.createElement("strong");
  titleEl.textContent = count > 1 ? `Preparing ${count} 1-click proposals...` : "Preparing 1-click proposal...";
  head.append(dot, titleEl);
  card.append(head);
  if (titles.length) {
    const p = document.createElement("p");
    p.textContent = titles.join(" · ");
    card.append(p);
  }
  container.append(card);
}

function appendMalformedProposalDetails(container, blocks) {
  for (const rawBlock of blocks || []) {
    const details = document.createElement("details");
    details.className = "proposal-malformed";
    const summary = document.createElement("summary");
    summary.textContent = "Unparsed proposal block (click to inspect)";
    const pre = document.createElement("pre");
    pre.textContent = rawBlock;
    details.append(summary, pre);
    container.append(details);
  }
}

async function loadAdvisorThread(threadId = "") {
  try {
    const q = threadId ? `?thread_id=${encodeURIComponent(threadId)}` : "";
    const res = await api(`/api/chat/thread${q}`);
    state.activeThreadId = res.thread.id;
    state.threads = res.threads || [];
    state.messages = res.messages || [];
    renderAdvisorSidebar();
  } catch {
    // ignore before login
  }
}

function buildProposalPreview(prop) {
  const p = prop.payload || {};
  const rows = [];
  const addRow = (label, value, { code = false, color = "" } = {}) => {
    if (value === undefined || value === null || value === "") return;
    rows.push({ label, value: String(value), code, color });
  };
  const catName = (slug) => {
    if (!slug) return "";
    const found = state.categories.find((c) => c.slug === slug || c.name.toLowerCase() === String(slug).toLowerCase());
    return found ? found.name : slug;
  };

  if (prop.proposal_type === "create_category") {
    addRow("Name", p.name, { color: p.color || "" });
    addRow("Scope", scopeLabel(p.entity_scope || "personal"));
    const moveCount = (p.tx_ids?.length || 0) + (p.merchant_keys?.length || 0);
    if (moveCount > 0) {
      addRow("Moves", `${p.tx_ids?.length || 0} tx(s)${p.merchant_keys?.length ? ` + ${p.merchant_keys.length} merchant key(s)` : ""}`);
    }
  } else if (prop.proposal_type === "rename_category") {
    addRow("From", catName(p.category_slug || p.old_name));
    addRow("To", p.new_name || p.name, { color: p.color || "" });
  } else if (prop.proposal_type === "create_rule") {
    addRow("Pattern", p.pattern, { code: true });
    addRow("Clean Name", p.clean_merchant);
    addRow("Maps To", catName(p.category_slug) || p.flow_kind || "expense");
    addRow("Scope", scopeLabel(p.account_scope || "any"));
    addRow("Apply Existing", p.apply_to_existing === false ? "No" : "Yes");
  } else if (prop.proposal_type === "recategorize_transactions") {
    const targets = [];
    if (p.tx_ids?.length) targets.push(`${p.tx_ids.length} transaction(s)`);
    if (p.merchant_keys?.length) targets.push(`${p.merchant_keys.length} merchant key(s)`);
    addRow("Targets", targets.join(" + ") || "Selected rows");
    if (p.category_slug) addRow("Category", catName(p.category_slug));
    if (p.flow_kind) addRow("Flow", p.flow_kind);
    if (p.entity_scope) addRow("Scope", scopeLabel(p.entity_scope));
    if (p.is_one_off !== null && p.is_one_off !== undefined) addRow("One-off", p.is_one_off ? "Yes" : "No");
    if (p.memo) addRow("Memo", p.memo);
  } else if (prop.proposal_type === "flag_one_offs") {
    addRow("Transactions", `${(p.tx_ids || []).length} row(s)`);
    addRow("One-off", p.is_one_off === false ? "Clear flag" : "Flag as one-off");
    if (p.memo) addRow("Memo", p.memo);
  } else if (prop.proposal_type === "update_life_notes") {
    addRow("Mode", p.mode === "replace" ? "Replace notes" : "Append to notes");
    addRow("Notes", String(p.notes || "").slice(0, 180) + (String(p.notes || "").length > 180 ? "…" : ""));
  }

  if (!rows.length) return null;
  const box = document.createElement("div");
  box.className = "proposal-preview";
  for (const r of rows) {
    const kv = document.createElement("div");
    kv.className = "proposal-kv";
    const lbl = document.createElement("span");
    lbl.className = "proposal-kv-label";
    lbl.textContent = `${r.label}:`;
    kv.append(lbl);
    if (r.color) {
      const sw = document.createElement("span");
      sw.className = "swatch";
      sw.style.background = r.color;
      kv.append(sw);
    }
    if (r.code) {
      const codeEl = document.createElement("code");
      codeEl.textContent = r.value;
      kv.append(codeEl);
    } else {
      const val = document.createElement("span");
      val.textContent = r.value;
      kv.append(val);
    }
    box.append(kv);
  }
  return box;
}

function renderAdvisorSidebar() {
  const sel = $("chat-thread-select");
  sel.replaceChildren();
  for (const t of state.threads) {
    const opt = new Option(`${t.title} (${t.message_count || 0})`, t.id);
    if (t.id === state.activeThreadId) opt.selected = true;
    sel.append(opt);
  }
  $("chat-delete-thread-btn").hidden = state.threads.length <= 1;

  const box = $("advisor-messages");
  box.replaceChildren();
  if (!state.messages.length) {
    const welcome = document.createElement("div");
    welcome.className = "muted";
    welcome.style.fontSize = "0.85rem";
    welcome.textContent = `Ask anything about your Personal or ${llcLabel()} spending, specific merchants, or life-planning scenarios using live Portfolio Planner context.`;
    box.append(welcome);
    return;
  }

  let lastAssistantIdx = -1;
  state.messages.forEach((m, idx) => {
    if (m.role === "assistant") lastAssistantIdx = idx;
  });

  state.messages.forEach((msg, idx) => {
    let prevUserText = "";
    if (msg.role === "assistant") {
      for (let j = idx - 1; j >= 0; j -= 1) {
        if (state.messages[j].role === "user") {
          prevUserText = state.messages[j].content || "";
          break;
        }
      }
    }
    box.append(buildMessageNode(msg, { isLatestAssistant: idx === lastAssistantIdx, retryPrompt: prevUserText }));
  });
  box.scrollTop = box.scrollHeight;
}

function buildMessageNode(msg, { isLatestAssistant = false, retryPrompt = "" } = {}) {
  const wrap = document.createElement("div");
  wrap.className = `chat-msg ${msg.role}`;

  if (msg.steps && msg.steps.length) {
    const details = document.createElement("details");
    details.className = "chat-steps-details";
    const summary = document.createElement("summary");
    summary.textContent = `Used ${msg.steps.length} tool step${msg.steps.length === 1 ? "" : "s"}`;
    const stepsEl = document.createElement("div");
    stepsEl.className = "chat-steps";
    for (const s of msg.steps) {
      const chip = document.createElement("span");
      chip.className = "step-chip";
      chip.textContent = s.detail ? `${s.tool}: ${s.detail.slice(0, 48)}` : s.tool;
      stepsEl.append(chip);
    }
    details.append(summary, stepsEl);
    wrap.append(details);
  }

  const body = document.createElement("div");
  let cleanMarkdown = msg.content || "";
  let malformedBlocks = [];
  if (msg.role === "assistant") {
    const sanitized = sanitizeStreamingProposals(msg.content || "", "spending-proposal", { isFinal: true });
    cleanMarkdown = sanitized.text;
    renderMarkdown(body, cleanMarkdown);
    malformedBlocks = sanitized.malformedBlocks;
  } else {
    body.textContent = msg.content || "";
  }
  wrap.append(body);
  if (malformedBlocks.length) {
    appendMalformedProposalDetails(wrap, malformedBlocks);
  }

  const proposals = msg.proposals || [];
  const pendingProps = proposals.filter((p) => p.status === "pending");
  if (pendingProps.length >= 2) {
    const bulkBar = document.createElement("div");
    bulkBar.className = "proposal-bulk-bar";
    const lbl = document.createElement("strong");
    lbl.textContent = `${pendingProps.length} pending actions`;
    const btnGroup = document.createElement("div");
    btnGroup.className = "row-inline";

    const applyAllBtn = document.createElement("button");
    applyAllBtn.type = "button";
    applyAllBtn.className = "btn btn-primary btn-sm";
    applyAllBtn.textContent = "Apply All";
    const dismissAllBtn = document.createElement("button");
    dismissAllBtn.type = "button";
    dismissAllBtn.className = "btn btn-ghost btn-sm";
    dismissAllBtn.textContent = "Dismiss All";

    applyAllBtn.addEventListener("click", async () => {
      applyAllBtn.disabled = true;
      dismissAllBtn.disabled = true;
      applyAllBtn.textContent = "Applying...";
      let applied = 0;
      try {
        for (const p of pendingProps) {
          await api(`/api/chat/proposals/${p.id}/apply`, { method: "POST" });
          applied += 1;
        }
        showToast(`Applied ${applied} proposals.`, { tone: "ok" });
        await Promise.all([refreshAll(), loadAdvisorThread(state.activeThreadId)]);
      } catch (err) {
        showToast(`Applied ${applied}/${pendingProps.length} — ${err.message}`, { tone: "danger" });
        await Promise.all([refreshAll(), loadAdvisorThread(state.activeThreadId)]);
      }
    });

    dismissAllBtn.addEventListener("click", async () => {
      applyAllBtn.disabled = true;
      dismissAllBtn.disabled = true;
      dismissAllBtn.textContent = "Dismissing...";
      try {
        for (const p of pendingProps) {
          await api(`/api/chat/proposals/${p.id}/dismiss`, { method: "POST" });
        }
        showToast(`Dismissed ${pendingProps.length} proposals.`);
        await loadAdvisorThread(state.activeThreadId);
      } catch (err) {
        applyAllBtn.disabled = false;
        dismissAllBtn.disabled = false;
        dismissAllBtn.textContent = "Dismiss All";
        showToast(err.message, { tone: "danger" });
      }
    });

    btnGroup.append(applyAllBtn, dismissAllBtn);
    bulkBar.append(lbl, btnGroup);
    wrap.append(bulkBar);
  }

  for (const prop of proposals) {
    const card = document.createElement("div");
    card.className = `proposal-card ${prop.status}`;
    const title = document.createElement("strong");
    title.textContent = prop.title;
    const sum = document.createElement("div");
    sum.className = "muted";
    sum.style.fontSize = "0.8rem";
    sum.textContent = prop.summary || prop.proposal_type;
    const previewEl = buildProposalPreview(prop);
    const foot = document.createElement("div");
    foot.className = "row-inline";

    if (prop.status === "pending") {
      const applyBtn = document.createElement("button");
      applyBtn.type = "button";
      applyBtn.className = "btn btn-primary btn-sm";
      applyBtn.textContent = "Apply";
      const disBtn = document.createElement("button");
      disBtn.type = "button";
      disBtn.className = "btn btn-ghost btn-sm";
      disBtn.textContent = "Dismiss";

      applyBtn.addEventListener("click", async () => {
        applyBtn.disabled = true;
        disBtn.disabled = true;
        applyBtn.textContent = "Applying...";
        try {
          const res = await api(`/api/chat/proposals/${prop.id}/apply`, { method: "POST" });
          showToast(res.detail || "Proposal applied.", { tone: "ok" });
          await Promise.all([refreshAll(), loadAdvisorThread(state.activeThreadId)]);
        } catch (err) {
          applyBtn.disabled = false;
          disBtn.disabled = false;
          applyBtn.textContent = "Apply";
          showToast(err.message, { tone: "danger" });
        }
      });
      disBtn.addEventListener("click", async () => {
        applyBtn.disabled = true;
        disBtn.disabled = true;
        disBtn.textContent = "Dismissing...";
        try {
          await api(`/api/chat/proposals/${prop.id}/dismiss`, { method: "POST" });
          await loadAdvisorThread(state.activeThreadId);
        } catch (err) {
          applyBtn.disabled = false;
          disBtn.disabled = false;
          disBtn.textContent = "Dismiss";
          showToast(err.message, { tone: "danger" });
        }
      });
      foot.append(applyBtn, disBtn);
    } else {
      const st = document.createElement("span");
      st.className = `pill ${prop.status === "applied" ? "pill-ok" : ""}`;
      st.textContent = prop.status === "applied" ? "Applied ✓" : "Dismissed";
      foot.append(st);
    }
    card.append(title, sum);
    if (previewEl) card.append(previewEl);
    card.append(foot);
    wrap.append(card);
  }

  // Finalized assistant action bar (§5.7): Copy, Retry, Active Model Pill
  if (msg.role === "assistant") {
    const actionsBar = document.createElement("div");
    actionsBar.className = "chat-actions";

    const copyBtn = document.createElement("button");
    copyBtn.type = "button";
    copyBtn.className = "chat-action-btn";
    copyBtn.textContent = "Copy";
    copyBtn.addEventListener("click", async () => {
      await copyTextToClipboard(cleanMarkdown);
      copyBtn.textContent = "Copied ✓";
      announceToast("Copied response to clipboard", false);
      window.setTimeout(() => { copyBtn.textContent = "Copy"; }, 1600);
    });
    actionsBar.append(copyBtn);

    if (isLatestAssistant && retryPrompt) {
      const retryBtn = document.createElement("button");
      retryBtn.type = "button";
      retryBtn.className = "chat-action-btn";
      retryBtn.textContent = "Retry";
      retryBtn.disabled = state.advisorStreaming;
      retryBtn.addEventListener("click", () => sendAdvisorMessage(retryPrompt));
      actionsBar.append(retryBtn);
    }

    const modelName = msg.context?.model || "";
    if (modelName) {
      const mPill = document.createElement("span");
      mPill.className = "pill chat-model-pill";
      mPill.textContent = modelName;
      actionsBar.append(mPill);
    }
    wrap.append(actionsBar);
  }

  return wrap;
}

async function sendAdvisorMessage(text) {
  const clean = text.trim();
  if (!clean || state.advisorStreaming) return;
  advisorPaneCtrl?.setAdvisorOpen(true);

  state.advisorStreaming = true;
  $("chat-send-btn").disabled = true;
  $("chat-cancel-btn").hidden = false;
  $("advisor-status").textContent = "Thinking...";

  const box = $("advisor-messages");
  if (!state.messages.length && box.children.length === 1 && box.firstElementChild?.classList.contains("muted")) {
    box.replaceChildren();
  }
  box.append(buildMessageNode({ role: "user", content: clean }));

  const liveNode = document.createElement("div");
  liveNode.className = "chat-msg assistant";

  const activityBar = document.createElement("div");
  activityBar.className = "chat-live-activity";
  const activityMain = document.createElement("span");
  activityMain.className = "chat-live-main";
  const pulseDot = document.createElement("span");
  pulseDot.className = "pulse-dot";
  pulseDot.setAttribute("aria-hidden", "true");
  const activityLabel = document.createElement("span");
  activityLabel.textContent = "Thinking...";
  activityMain.append(pulseDot, activityLabel);
  const elapsedEl = document.createElement("span");
  elapsedEl.className = "muted num";
  elapsedEl.textContent = "0s";
  activityBar.append(activityMain, elapsedEl);

  const stepsDetails = document.createElement("details");
  stepsDetails.className = "chat-steps-details";
  stepsDetails.open = true;
  stepsDetails.hidden = true;
  const stepsSummary = document.createElement("summary");
  stepsSummary.textContent = "Working...";
  const liveSteps = document.createElement("div");
  liveSteps.className = "chat-steps";
  stepsDetails.append(stepsSummary, liveSteps);

  const liveBody = document.createElement("div");
  const livePending = document.createElement("div");

  liveNode.append(activityBar, stepsDetails, liveBody, livePending);
  box.append(liveNode);

  const scroller = attachScrollYieldingAutoScroll(box);
  scroller.scrollToBottomIfActive();

  const stepMap = new Map();
  let latestRawText = "";
  let backendProposalState = null;
  let proseStarted = false;
  let currentActivityText = "Thinking...";

  const renderLiveBubble = () => {
    const sanitized = sanitizeStreamingProposals(latestRawText, "spending-proposal", { isFinal: false });
    if (sanitized.text) {
      if (!proseStarted) {
        proseStarted = true;
        stepsDetails.open = false;
      }
      renderMarkdown(liveBody, sanitized.text);
    }

    const propCount = Math.max(
      sanitized.pendingProposals,
      backendProposalState?.count || 0,
      (sanitized.buildingProposal || backendProposalState?.building) ? 1 : 0,
    );
    const propTitles = sanitized.titles.length
      ? sanitized.titles
      : (backendProposalState?.titles || []);

    if (propCount > 0) {
      currentActivityText = propCount > 1
        ? `Preparing ${propCount} 1-click proposals...`
        : "Preparing 1-click proposal...";
      renderPendingProposalCard(livePending, { count: propCount, titles: propTitles });
    } else {
      livePending.replaceChildren();
    }

    activityLabel.textContent = currentActivityText;
    $("advisor-status").textContent = currentActivityText;
    scroller.scrollToBottomIfActive();
  };

  const turnCtrl = createLiveTurnController(() => renderLiveBubble());
  turnCtrl.startElapsed((sec) => {
    elapsedEl.textContent = `${sec}s`;
  });

  const upsertStepChip = (step) => {
    const key = step.index !== undefined && step.index !== null
      ? `idx:${step.index}`
      : `${step.tool}:${step.detail || ""}`;
    let chip = stepMap.get(key);
    const label = step.detail ? `${step.tool}: ${step.detail.slice(0, 42)}` : step.tool;
    if (!chip) {
      chip = document.createElement("span");
      chip.className = "step-chip";
      stepMap.set(key, chip);
      liveSteps.append(chip);
    }
    chip.textContent = step.state === "DONE" ? `${label} ✓` : label;
    stepsDetails.hidden = false;
    stepsSummary.textContent = `Running workspace tools (${stepMap.size})`;
  };

  let finishedCleanly = false;
  const appendRetryAction = () => {
    if (liveNode.querySelector(".chat-actions")) return;
    const actionsBar = document.createElement("div");
    actionsBar.className = "chat-actions";
    const retryBtn = document.createElement("button");
    retryBtn.type = "button";
    retryBtn.className = "chat-action-btn";
    retryBtn.textContent = "Retry";
    retryBtn.addEventListener("click", () => sendAdvisorMessage(clean));
    actionsBar.append(retryBtn);
    liveNode.append(actionsBar);
  };

  const processBlock = async (blk) => {
    let evType = "message";
    let dataStr = "";
    for (const line of blk.split(/\r?\n/)) {
      if (line.startsWith("event:")) evType = line.slice(6).trim();
      else if (line.startsWith("data:")) dataStr += line.slice(5).trim();
    }
    if (!dataStr) return;
    const payload = JSON.parse(dataStr);
    if (evType === "meta") {
      if (payload.thread_id) state.activeThreadId = payload.thread_id;
      if (payload.model && $("advisor-subhead")) {
        $("advisor-subhead").textContent = `${payload.model} · Spending + Portfolio context`;
      }
    } else if (evType === "step" && payload.step) {
      upsertStepChip(payload.step);
      if (!proseStarted) {
        currentActivityText = friendlyToolLabel(payload.step);
        activityLabel.textContent = currentActivityText;
        $("advisor-status").textContent = currentActivityText;
      }
      scroller.scrollToBottomIfActive();
    } else if (evType === "proposal_building") {
      backendProposalState = payload;
      turnCtrl.scheduleRender();
    } else if (evType === "delta" && typeof payload.content === "string") {
      latestRawText = payload.content;
      if (!backendProposalState?.building) {
        currentActivityText = "Writing response...";
      }
      turnCtrl.scheduleRender();
    } else if (evType === "error") {
      turnCtrl.finish();
      activityBar.hidden = true;
      livePending.replaceChildren();
      liveBody.className = "text-danger";
      liveBody.textContent = payload.error || "Advisor error";
      appendRetryAction();
      finishedCleanly = true;
    } else if (evType === "done") {
      turnCtrl.finish();
      stepsDetails.open = false;
      finishedCleanly = true;
      await loadAdvisorThread(state.activeThreadId);
    }
  };

  try {
    const resp = await fetch("/api/chat/stream", {
      method: "POST",
      credentials: "same-origin",
      headers: tzHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({
        message: clean,
        thread_id: state.activeThreadId,
        scope: state.scope,
        timeframe: state.timeframe,
        year: state.year,
        month: state.month,
        context: { active_tab: state.activeTab },
      }),
    });
    if (!resp.ok) throw new Error(`Advisor error (${resp.status})`);

    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buf = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      const blocks = buf.split(/\r?\n\r?\n/);
      buf = blocks.pop() || "";
      for (const blk of blocks) {
        await processBlock(blk);
      }
    }
    if (buf.trim()) {
      await processBlock(buf);
    }
    if (!finishedCleanly) {
      renderLiveBubble();
      activityBar.hidden = true;
    }
  } catch (err) {
    activityBar.hidden = true;
    livePending.replaceChildren();
    liveBody.className = "text-danger";
    liveBody.textContent = err.message;
    appendRetryAction();
  } finally {
    turnCtrl.finish();
    scroller.detach();
    state.advisorStreaming = false;
    $("chat-send-btn").disabled = false;
    $("chat-cancel-btn").hidden = true;
    $("advisor-status").textContent = "Ready";
  }
}

// ── Navigation & Events ───────────────────────────────────────────────────────

function switchTab(tabName, { updateHash = true } = {}) {
  state.activeTab = tabName;
  for (const btn of document.querySelectorAll('[role="tab"]')) {
    const selected = btn.dataset.tab === tabName;
    btn.setAttribute("aria-selected", String(selected));
    if (selected) {
      btn.scrollIntoView({ block: "nearest", inline: "nearest" });
    }
  }
  for (const panel of document.querySelectorAll('[role="tabpanel"]')) {
    panel.hidden = panel.id !== `panel-${tabName}`;
  }
  if (updateHash) {
    persistViewState({ replace: false });
  }
}

function wireSharedShortcuts({ onTabIndex, focusSearch }) {
  const pop = document.getElementById("shortcuts-popover");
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
    if (/^[1-4]$/.test(e.key) && typeof onTabIndex === "function") {
      e.preventDefault();
      onTabIndex(Number(e.key) - 1);
    }
  });
}

function buildViewAdvisorPrompt(viewKind = "overview") {
  const ov = state.overview || {};
  const lbl = llcLabel();
  const scopeStr = state.scope === "combined" ? `Combined (Personal + ${lbl})` : scopeLabel(state.scope);
  const tfStr = ov.timeframe_label
    ? `${ov.timeframe_label} (${ov.date_from || "—"} to ${ov.date_to || "—"})`
    : state.timeframe;

  if (viewKind === "transactions") {
    const f = state.txFilters;
    const smart = parseSmartTxSearch(f.search, lbl);
    const activeScope = smart.scope ? scopeLabel(smart.scope) : scopeStr;
    const parts = [`Scope: ${activeScope}`, `Window: ${f.date_from || f.date_to ? `${f.date_from || "…"} to ${f.date_to || "…"}` : (f.month ? formatMonthLabel(f.month) : tfStr)}`];
    if (f.account_id) {
      const acc = state.accounts.find((a) => a.id === f.account_id);
      if (acc) parts.push(`Account: ${acc.name}`);
    }
    if (f.category_id) {
      const cat = state.categories.find((c) => c.id === f.category_id);
      if (cat) parts.push(`Category: ${cat.name}`);
    }
    if (f.flow_kind) parts.push(`Flow: ${f.flow_kind}`);
    if (smart.text) parts.push(`Search: "${smart.text}"`);
    const minA = f.min_amount !== "" ? f.min_amount : (smart.min_amount ?? "");
    const maxA = f.max_amount !== "" ? f.max_amount : (smart.max_amount ?? "");
    if (minA !== "") parts.push(`Min: $${minA}`);
    if (maxA !== "") parts.push(`Max: $${maxA}`);
    if (f.only_one_off || smart.only_one_off) parts.push("One-offs only");
    if (smart.only_uncategorized) parts.push("Uncategorized only");
    parts.push(`${state.txTotalCount || state.transactions.length} matching transactions`);

    return `Analyze the transactions in my current view (${parts.join(" · ")}). Highlight top merchants, recurring patterns, anomalies, and any items that should be recategorized or flagged as one-offs.`;
  }

  const k = ov.kpis || {};
  return `Analyze my Overview spending view (Scope: ${scopeStr} · Window: ${tfStr} · Baseline spend ${fmtUsd(k.baseline_spend_usd || 0)}, Total spend ${fmtUsd(k.total_spend_usd || 0)}, One-offs ${fmtUsd(k.one_off_spend_usd || 0)}, Taxes ${fmtUsd(k.taxes_usd || 0)}). What are the main drivers, unexpected spikes, and best levers to optimize?`;
}

function openAdvisorWithPrefill(promptText) {
  advisorPaneCtrl?.setAdvisorOpen(true);
  const input = $("advisor-input");
  if (!input) return;
  input.value = promptText;
  input.dispatchEvent(new Event("input", { bubbles: true }));
  input.focus();
  const len = input.value.length;
  input.setSelectionRange(len, len);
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
  textarea.addEventListener("paste", (e) => {
    const html = e.clipboardData?.getData("text/html") || "";
    const mdTable = htmlTableToMarkdown(html);
    if (!mdTable) return;
    e.preventDefault();
    const start = textarea.selectionStart ?? textarea.value.length;
    const end = textarea.selectionEnd ?? textarea.value.length;
    const prefix = start > 0 && !textarea.value.slice(0, start).endsWith("\n") ? "\n" : "";
    const insert = `${prefix}${mdTable}\n`;
    textarea.value = textarea.value.slice(0, start) + insert + textarea.value.slice(end);
    const pos = start + insert.length;
    textarea.selectionStart = textarea.selectionEnd = pos;
    textarea.dispatchEvent(new Event("input", { bubbles: true }));
    showToast("Formatted pasted table as Markdown.", { tone: "ok" });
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

function wireAdvisorSplitPane(appPrefix) {
  const layout = document.getElementById("workspace-layout");
  const resizer = document.getElementById("advisor-resizer");
  const toggleBtn = document.getElementById("toggle-advisor-btn");
  const menuAdvisorBtn = document.getElementById("suite-advisor-btn");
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
    const next = Boolean(open);
    layout.classList.toggle("advisor-collapsed", !next);
    if (toggleBtn) toggleBtn.setAttribute("aria-expanded", next ? "true" : "false");
    if (menuAdvisorBtn) menuAdvisorBtn.setAttribute("aria-expanded", next ? "true" : "false");
    syncScrim(next);
    if (persist && !isMobile()) {
      try { localStorage.setItem(OPEN_KEY, next ? "1" : "0"); } catch { /* ignore */ }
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
  menuAdvisorBtn?.addEventListener("click", () => {
    closeSuiteSwitcherPopover();
    setAdvisorOpen(layout.classList.contains("advisor-collapsed"));
  });
  scrim?.addEventListener("click", () => setAdvisorOpen(false, { persist: false }));

  document.addEventListener("keydown", (e) => {
    if ($("app-shell")?.hidden) return;
    if (document.querySelector("dialog:modal")) return;
    if ((e.metaKey || e.ctrlKey) && !e.altKey && e.key === ".") {
      e.preventDefault();
      setAdvisorOpen(layout.classList.contains("advisor-collapsed"));
      return;
    }
    if (e.key === "Escape" && isMobile() && !layout.classList.contains("advisor-collapsed")) {
      setAdvisorOpen(false, { persist: false });
      const returnFocusEl = toggleBtn && toggleBtn.offsetParent !== null ? toggleBtn : document.getElementById("suite-switcher-btn");
      returnFocusEl?.focus();
      return;
    }
    if (!e.metaKey && !e.ctrlKey && !e.altKey && e.key.toLowerCase() === "a" && !isTypingTarget(e.target)) {
      e.preventDefault();
      setAdvisorOpen(layout.classList.contains("advisor-collapsed"));
    }
  });

  return { setAdvisorOpen, applyWidth, resetWidth };
}

function wireEvents() {
  wireLightDismissDialogs();
  wirePopoverFallbacks("shortcuts-btn", "shortcuts-popover", true);
  advisorPaneCtrl = wireAdvisorSplitPane("spending");
  restoreViewStateFromUrlAndStorage();

  window.addEventListener("hashchange", () => {
    const prevScope = state.scope;
    const prevTf = state.timeframe;
    const prevYear = state.year;
    const prevMonth = state.month;
    const prevFrom = state.customFrom;
    const prevTo = state.customTo;
    applyHashToState({ resetDefaults: true });
    if (
      state.user &&
      (
        prevScope !== state.scope ||
        prevTf !== state.timeframe ||
        prevYear !== state.year ||
        prevMonth !== state.month ||
        prevFrom !== state.customFrom ||
        prevTo !== state.customTo
      )
    ) {
      refreshAll();
    }
  });

  wireSharedShortcuts({
    onTabIndex: (idx) => {
      const target = TAB_ORDER[idx];
      if (target) switchTab(target);
    },
    focusSearch: () => {
      if (state.activeTab === "settings") {
        $("rules-search")?.focus();
      } else {
        if (state.activeTab !== "transactions") switchTab("transactions");
        $("tx-search")?.focus();
      }
    },
  });

  $("dev-login-btn").addEventListener("click", async () => {
    try {
      await api("/api/auth/dev-login", { method: "POST", body: { email: BOOT.dev_bypass_email } });
      await bootAuthenticated();
    } catch (err) {
      showAuthGate(err.message);
    }
  });

  const handleLogout = async () => {
    closeSuiteSwitcherPopover();
    await api("/api/auth/logout", { method: "POST" }).catch(() => {});
    await clearOfflineActions();
    state.pendingOfflineActions = [];
    state.offlineMode = false;
    updateOfflineUi();
    if (navigator.serviceWorker?.controller) {
      navigator.serviceWorker.controller.postMessage({ type: "CLEAR_USER_CACHES" });
    }
    if ("caches" in window) {
      caches.keys().then((keys) =>
        Promise.all(
          keys
            .filter((k) => k.startsWith("spending-tracker-data-"))
            .map((k) => caches.delete(k)),
        ),
      ).catch(() => {});
    }
    showAuthGate();
  };
  $("logout-btn").addEventListener("click", handleLogout);
  $("suite-logout-btn")?.addEventListener("click", handleLogout);

  $("offline-sync-btn")?.addEventListener("click", () => {
    syncOfflineQueue({ silent: false });
  });

  $("overview-ask-advisor-btn")?.addEventListener("click", () => {
    openAdvisorWithPrefill(buildViewAdvisorPrompt("overview"));
  });

  $("portfolio-runway-ask-btn")?.addEventListener("click", () => {
    openAdvisorWithPrefill(
      `Using my live Portfolio Planner net worth and fixed-income runway, compare my implied withdrawal rate and runway WITH vs. WITHOUT ${llcLabel()} spend.`,
    );
  });

  $("tx-ask-advisor-btn")?.addEventListener("click", () => {
    openAdvisorWithPrefill(buildViewAdvisorPrompt("transactions"));
  });

  window.addEventListener("online", () => {
    if (state.user) syncOfflineQueue({ silent: true });
  });
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") {
      syncTimezoneCookie();
      if (state.user && (state.offlineMode || state.pendingOfflineActions.length)) {
        syncOfflineQueue({ silent: true });
      }
    }
  });

  // Tabs (with keyboard Left/Right arrow navigation)
  const tabs = [...document.querySelectorAll('[role="tab"]')];
  tabs.forEach((btn, idx) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    btn.addEventListener("keydown", (e) => {
      if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
        e.preventDefault();
        const next = tabs[(idx + (e.key === "ArrowRight" ? 1 : -1) + tabs.length) % tabs.length];
        next.focus();
        switchTab(next.dataset.tab);
      }
    });
  });

  document.querySelectorAll("[data-jump-tab]").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.jumpTab));
  });

  // Scope & Timeframe controls
  document.querySelectorAll("[data-scope]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      state.scope = btn.dataset.scope;
      document.querySelectorAll("[data-scope]").forEach((b) => b.setAttribute("aria-pressed", String(b === btn)));
      persistViewState({ replace: true });
      await refreshAll();
    });
  });

  $("timeframe-select").addEventListener("change", async (e) => {
    state.timeframe = e.target.value;
    state.txFilters.month = "";
    persistViewState({ replace: true });
    await refreshAll();
  });
  $("year-select").addEventListener("change", async (e) => {
    state.year = Number(e.target.value);
    state.txFilters.month = "";
    persistViewState({ replace: true });
    await refreshAll();
  });
  $("month-select").addEventListener("change", async (e) => {
    state.month = e.target.value;
    state.txFilters.month = "";
    persistViewState({ replace: true });
    await refreshAll();
  });
  $("custom-from-input").addEventListener("change", async (e) => {
    state.customFrom = e.target.value;
    persistViewState({ replace: true });
    if (state.timeframe === "custom") await refreshAll();
  });
  $("custom-to-input").addEventListener("change", async (e) => {
    state.customTo = e.target.value;
    persistViewState({ replace: true });
    if (state.timeframe === "custom") await refreshAll();
  });

  // Overview export & print actions
  $("overview-export-tax-btn").addEventListener("click", () => downloadExport("tax_csv"));
  $("overview-print-btn").addEventListener("click", () => window.print());
  $("settings-export-json-btn").addEventListener("click", () => downloadExport("json"));
  $("settings-export-csv-btn").addEventListener("click", () => downloadExport("csv"));
  $("settings-export-tax-btn").addEventListener("click", () => downloadExport("tax_csv"));
  $("tx-export-csv-btn").addEventListener("click", () => downloadExport("csv"));

  document.querySelectorAll("[data-trend-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.trendMode = btn.dataset.trendMode;
      document.querySelectorAll("[data-trend-mode]").forEach((b) => b.setAttribute("aria-pressed", String(b === btn)));
      renderMonthlyTrendSection();
    });
  });

  // Quick Triage & Transactions filters
  $("toggle-triage-body-btn").addEventListener("click", () => {
    state.triageExpanded = !state.triageExpanded;
    renderTriageCard();
  });
  $("triage-load-more-btn").addEventListener("click", () => {
    state.triageVisibleCount += 40;
    renderTriageCard();
  });
  $("dismiss-opaque-btn").addEventListener("click", async () => {
    const res = await api("/api/triage/dismiss", { method: "POST", body: { tx_ids: [] } });
    showToast(`Dismissed ${res.dismissed_count} opaque items.`);
    await refreshAll();
  });
  const runMatchTransfers = async () => {
    try {
      const res = await api("/api/transfers/reconcile", { method: "POST" });
      if (res.pairs_newly_matched > 0 || res.reclassified_count > 0) {
        const parts = [];
        if (res.pairs_newly_matched > 0) parts.push(`matched ${res.pairs_newly_matched} cross-account pair(s)`);
        if (res.reclassified_count > 0) parts.push(`reclassified ${res.reclassified_count} brokerage/transfer row(s)`);
        showToast(`Updated: ${parts.join(" & ")}.`);
        await refreshAll();
      } else {
        showToast(`All ${res.total_pairs_found} cross-account transfer pair(s) are already matched.`);
      }
    } catch (err) {
      showToast(err.message);
    }
  };
  $("match-transfers-btn").addEventListener("click", runMatchTransfers);
  $("import-match-transfers-btn").addEventListener("click", runMatchTransfers);
  $("run-ai-categorize-btn").addEventListener("click", () => launchInlineCategorizer({ autoStart: false }));
  $("tx-ai-categorize-btn").addEventListener("click", () => launchInlineCategorizer({ autoStart: false }));
  $("cat-start-swarm-btn").addEventListener("click", startCategorizeSwarm);
  $("cat-cancel-swarm-btn").addEventListener("click", async () => {
    await api("/api/categorize/cancel", { method: "POST" });
    showToast("Stopped categorization workers.");
  });
  $("cat-clear-all-btn").addEventListener("click", async () => {
    const ok = await confirmAction({
      title: "Clear saved AI suggestions?",
      body: "This removes all pending AI categorization suggestions. You can re-run AI Categorize anytime.",
      confirmLabel: "Clear All",
      danger: true,
    });
    if (!ok) return;
    await api("/api/categorize/suggestions/clear", { method: "POST" });
    state.swarmSuggestions = [];
    $("categorize-progress-box").hidden = true;
    renderAiCategorizeCard();
    showToast("Cleared saved AI suggestions.");
  });
  $("toggle-ai-cat-body-btn").addEventListener("click", () => {
    state.aiCatExpanded = !state.aiCatExpanded;
    renderAiCategorizeCard();
  });
  $("cat-apply-btn").addEventListener("click", applyCategorizeSuggestions);
  $("cat-select-all-btn").addEventListener("click", () => {
    document.querySelectorAll(".cat-row-check").forEach((c) => { c.checked = true; });
    updateCatSelectionCount();
  });
  $("cat-select-high-btn").addEventListener("click", () => {
    document.querySelectorAll("#categorize-results-tbody tr").forEach((tr) => {
      const s = state.swarmSuggestions[Number(tr.dataset.idx)];
      tr.querySelector(".cat-row-check").checked = s && s.confidence !== "low";
    });
    updateCatSelectionCount();
  });
  $("cat-select-none-btn").addEventListener("click", () => {
    document.querySelectorAll(".cat-row-check").forEach((c) => { c.checked = false; });
    updateCatSelectionCount();
  });
  $("cat-filter-input").addEventListener("input", (e) => {
    const q = e.target.value.trim().toLowerCase();
    for (const tr of $("categorize-results-tbody").querySelectorAll("tr")) {
      tr.hidden = Boolean(q) && !(tr.dataset.search || "").includes(q);
    }
  });

  let searchTimer = null;
  $("tx-search").addEventListener("input", (e) => {
    state.txFilters.search = e.target.value;
    clearTimeout(searchTimer);
    searchTimer = setTimeout(refreshTransactions, 200);
  });
  $("tx-account-filter").addEventListener("change", (e) => {
    state.txFilters.account_id = e.target.value;
    refreshTransactions();
  });
  $("tx-flow-filter").addEventListener("change", (e) => {
    state.txFilters.flow_kind = e.target.value;
    refreshTransactions();
  });
  $("tx-date-from").addEventListener("change", (e) => {
    state.txFilters.date_from = e.target.value;
    refreshTransactions();
  });
  $("tx-date-to").addEventListener("change", (e) => {
    state.txFilters.date_to = e.target.value;
    refreshTransactions();
  });
  let amtTimer = null;
  const onAmountFilterInput = () => {
    state.txFilters.min_amount = $("tx-min-amt").value.trim();
    state.txFilters.max_amount = $("tx-max-amt").value.trim();
    clearTimeout(amtTimer);
    amtTimer = setTimeout(refreshTransactions, 220);
  };
  $("tx-min-amt").addEventListener("input", onAmountFilterInput);
  $("tx-max-amt").addEventListener("input", onAmountFilterInput);
  $("tx-oneoff-only").addEventListener("change", (e) => {
    state.txFilters.only_one_off = e.target.checked;
    refreshTransactions();
  });
  $("tx-reset-filters-btn").addEventListener("click", () => {
    state.txFilters = {
      search: "",
      account_id: "",
      category_id: "",
      flow_kind: "",
      date_from: "",
      date_to: "",
      min_amount: "",
      max_amount: "",
      only_one_off: false,
      month: "",
    };
    state.txSort = { by: "date", dir: "desc" };
    $("tx-search").value = "";
    $("tx-account-filter").value = "";
    txCategoryFilterPicker?.setValue("");
    $("tx-flow-filter").value = "";
    $("tx-date-from").value = "";
    $("tx-date-to").value = "";
    $("tx-min-amt").value = "";
    $("tx-max-amt").value = "";
    $("tx-oneoff-only").checked = false;
    refreshTransactions();
  });

  // Bulk Transactions Selection & Action Bar
  $("tx-select-all").addEventListener("change", (e) => {
    if (e.target.checked) {
      for (const tx of state.transactions || []) state.selectedTxIds.add(tx.id);
    } else {
      state.selectedTxIds.clear();
    }
    renderTransactionsTable();
  });
  $("tx-bulk-apply-cat-btn").addEventListener("click", () => {
    const catId = txBulkCategoryPicker?.getValue?.() || "";
    runBulkTxUpdate({ category_id: catId || null, triage_reviewed: true }, "Updated category");
  });
  $("tx-bulk-scope-personal-btn").addEventListener("click", () => {
    runBulkTxUpdate({ entity_scope: "personal" }, "Moved to Personal");
  });
  $("tx-bulk-scope-llc-btn").addEventListener("click", () => {
    runBulkTxUpdate({ entity_scope: "llc" }, `Moved to ${llcLabel()}`);
  });
  $("tx-bulk-oneoff-on-btn").addEventListener("click", () => {
    runBulkTxUpdate({ is_one_off: true }, "Flagged as one-off");
  });
  $("tx-bulk-oneoff-off-btn").addEventListener("click", () => {
    runBulkTxUpdate({ is_one_off: false }, "Cleared one-off flag");
  });
  $("tx-bulk-ignore-btn").addEventListener("click", () => {
    runBulkTxUpdate({ flow_kind: "transfer", triage_reviewed: true }, "Marked as Transfer");
  });
  $("tx-bulk-clear-btn").addEventListener("click", () => {
    state.selectedTxIds.clear();
    renderTransactionsTable();
  });

  // Manual Transaction Entry Modal + NL Quick-Add + Receipt Screenshot Auto-Fill
  $("open-add-tx-btn").addEventListener("click", openAddTransactionDialog);

  const runNlQuickAdd = () => {
    const raw = $("tx-nl-input")?.value.trim() || "";
    if (!raw) return;
    const parsed = parseNaturalLanguageTx(raw, state.categories, llcLabel());
    const count = applyExtractedTxToForm(parsed, {
      statusEl: $("tx-nl-status"),
      sourceLabel: "Quick-Add filled",
    });
    if (count > 0) {
      $("tx-add-merchant")?.focus();
    } else {
      showToast("Couldn't parse amount or merchant — edit fields directly below.", { tone: "warm" });
    }
  };
  $("tx-nl-parse-btn")?.addEventListener("click", runNlQuickAdd);
  $("tx-nl-input")?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      if (e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      runNlQuickAdd();
    }
  });

  const receiptDz = $("tx-receipt-dropzone");
  const receiptIn = $("tx-receipt-file-input");
  receiptDz?.addEventListener("click", () => receiptIn?.click());
  receiptDz?.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      receiptIn?.click();
    }
  });
  receiptDz?.addEventListener("dragover", (e) => {
    e.preventDefault();
    receiptDz.classList.add("dragover");
  });
  receiptDz?.addEventListener("dragleave", () => receiptDz.classList.remove("dragover"));
  receiptDz?.addEventListener("drop", (e) => {
    e.preventDefault();
    receiptDz.classList.remove("dragover");
    const file = e.dataTransfer?.files?.[0];
    if (file) extractReceiptFile(file);
  });
  receiptIn?.addEventListener("change", () => {
    const file = receiptIn.files?.[0];
    if (file) extractReceiptFile(file);
  });

  document.addEventListener("paste", (e) => {
    const dlg = $("transaction-dialog");
    if (!dlg || !dlg.open) return;
    const items = Array.from(e.clipboardData?.items || []);
    for (const item of items) {
      if (item.kind === "file") {
        const f = item.getAsFile();
        if (f && (f.type.startsWith("image/") || f.type === "application/pdf")) {
          e.preventDefault();
          const ext = (f.type.split("/")[1] || "png").replace("jpeg", "jpg");
          const named = f.name && f.name !== "image.png"
            ? f
            : new File([f], `receipt_${Date.now()}.${ext}`, { type: f.type });
          extractReceiptFile(named);
          return;
        }
      }
    }
  });

  $("tx-add-account").addEventListener("change", (e) => {
    const acc = state.accounts.find((a) => a.id === e.target.value);
    if (acc) {
      $("tx-add-scope").value = acc.entity_scope || "personal";
      const slot = $("tx-add-cat-slot");
      txAddCategoryPicker = createCategoryPicker({
        options: buildCategoryPickerOptions($("tx-add-scope").value, { valueKey: "id", includeBlank: true }),
        value: "",
        ariaLabel: "Manual transaction category",
      });
      slot.replaceChildren(txAddCategoryPicker);
    }
  });
  $("tx-add-scope").addEventListener("change", () => {
    const slot = $("tx-add-cat-slot");
    txAddCategoryPicker = createCategoryPicker({
      options: buildCategoryPickerOptions($("tx-add-scope").value, { valueKey: "id", includeBlank: true }),
      value: "",
      ariaLabel: "Manual transaction category",
    });
    slot.replaceChildren(txAddCategoryPicker);
  });
  $("transaction-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const rawAmt = Math.abs(Number($("tx-add-amount").value || 0));
    if (!Number.isFinite(rawAmt) || rawAmt <= 0) {
      showToast("Enter a positive amount.", { tone: "warm" });
      return;
    }
    const fkind = $("tx-add-flow").value;
    const signedAmt = (fkind === "income" || fkind === "refund") ? rawAmt : -rawAmt;
    const accountId = $("tx-add-account").value;
    const categoryId = txAddCategoryPicker?.getValue?.() || null;
    const txPayload = {
      account_id: accountId,
      tx_date: $("tx-add-date").value,
      merchant_name: $("tx-add-merchant").value,
      amount_usd: signedAmt,
      flow_kind: fkind,
      entity_scope: $("tx-add-scope").value,
      category_id: categoryId,
      is_one_off: $("tx-add-oneoff").checked,
      memo: $("tx-add-memo").value,
    };

    const enqueueLocally = async () => {
      const acc = state.accounts.find((a) => a.id === accountId);
      const cat = state.categories.find((c) => c.id === categoryId);
      await enqueueOfflineAction("create_transaction", {
        ...txPayload,
        _account_name: acc?.name || "Account",
        _category_name: cat?.name || "",
      });
      state.offlineMode = true;
      await refreshPendingOfflineActions();
      $("transaction-dialog").close();
      renderTransactionsTable();
      showToast("Queued offline — will sync automatically when server wakes.", { tone: "warm" });
    };

    if (!navigator.onLine) {
      await enqueueLocally();
      return;
    }

    try {
      await api("/api/transactions", {
        method: "POST",
        body: txPayload,
      });
      $("transaction-dialog").close();
      showToast("Manual transaction added.", { tone: "ok" });
      await refreshAll({ preserveTxScroll: true });
    } catch (err) {
      if (err?.isOffline || !navigator.onLine) {
        await enqueueLocally();
        return;
      }
      showToast(err.message, { tone: "danger" });
    }
  });
  $("tx-month-chip").addEventListener("click", () => {
    state.txFilters.month = "";
    refreshTransactions();
  });
  $("tx-load-more-btn").addEventListener("click", () => {
    refreshTransactions({ append: true });
  });
  document.querySelectorAll("#tx-table thead .sort-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const col = btn.dataset.sort;
      if (!col) return;
      if (state.txSort.by === col) {
        state.txSort.dir = state.txSort.dir === "desc" ? "asc" : "desc";
      } else {
        state.txSort.by = col;
        state.txSort.dir = (col === "date" || col === "amount") ? "desc" : "asc";
      }
      refreshTransactions();
    });
  });

  // Dropzone & CSV upload
  const dz = $("csv-dropzone");
  const fileIn = $("csv-file-input");
  dz.addEventListener("click", () => fileIn.click());
  dz.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      fileIn.click();
    }
  });
  dz.addEventListener("dragover", (e) => {
    e.preventDefault();
    dz.classList.add("dragover");
  });
  dz.addEventListener("dragleave", () => dz.classList.remove("dragover"));
  dz.addEventListener("drop", (e) => {
    e.preventDefault();
    dz.classList.remove("dragover");
    handleCsvUpload(e.dataTransfer.files);
  });
  fileIn.addEventListener("change", () => handleCsvUpload(fileIn.files));
  $("csv-routing-cancel-btn")?.addEventListener("click", () => {
    state.pendingCsvRoutes = [];
    renderCsvRoutingPanel();
  });
  $("csv-routing-import-btn")?.addEventListener("click", executeRoutedCsvImport);

  // Quick account presets
  const PRESETS = {
    chase_personal_checking: { name: "Chase Personal Checking", institution: "Chase", account_type: "checking", entity_scope: "personal" },
    chase_cc: { name: "Chase Credit Card", institution: "Chase", account_type: "credit_card", entity_scope: "personal" },
    chase_llc_checking: { name: "Chase LLC Checking", institution: "Chase", account_type: "checking", entity_scope: "llc" },
    schwab_checking: { name: "Schwab Checking", institution: "Schwab", account_type: "checking", entity_scope: "personal" },
  };
  document.querySelectorAll("[data-preset]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const p = PRESETS[btn.dataset.preset];
      if (!p) return;
      await api("/api/accounts", { method: "POST", body: p });
      showToast(`Added ${p.name}.`);
      await refreshAll();
    });
  });

  // Modals: Inspect Rows, Account, Category, Rule
  $("inspect-rows-rule-btn")?.addEventListener("click", () => {
    const sample = inspectRuleSampleTx;
    $("inspect-rows-dialog").close();
    if (sample) openRuleDialogFromTx(sample);
  });
  $("inspect-rows-dialog").addEventListener("close", async () => {
    closeActivePicker({ restoreLabel: true });
    if (inspectDirty) {
      inspectDirty = false;
      await refreshAll();
    }
  });
  $("open-add-account-btn").addEventListener("click", () => openAccountDialog(null));
  $("account-dialog").addEventListener("close", () => {
    $("acc-id-input").value = "";
  });
  $("account-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const accId = $("acc-id-input").value.trim();
    const payload = {
      name: $("acc-name-input").value,
      institution: $("acc-inst-input").value,
      account_mask: $("acc-mask-input").value,
      account_type: $("acc-type-input").value,
      entity_scope: $("acc-scope-input").value,
    };
    try {
      if (accId) {
        await api(`/api/accounts/${encodeURIComponent(accId)}`, { method: "PATCH", body: payload });
      } else {
        await api("/api/accounts", { method: "POST", body: payload });
      }
      $("acc-id-input").value = "";
      $("account-dialog").close();
      $("account-form").reset();
      showToast(accId ? "Account updated." : "Account created.", { tone: "ok" });
      await refreshAll();
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    }
  });

  $("open-add-category-btn").addEventListener("click", () => openCategoryDialog(null));
  $("category-dialog").addEventListener("close", () => {
    $("cat-id-input").value = "";
  });
  $("category-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const catId = $("cat-id-input").value.trim();
    const payload = {
      name: $("cat-name-input").value,
      entity_scope: $("cat-scope-input").value,
      color: $("cat-color-input").value,
    };
    try {
      if (catId) {
        await api(`/api/categories/${encodeURIComponent(catId)}`, { method: "PATCH", body: payload });
      } else {
        await api("/api/categories", { method: "POST", body: payload });
      }
      $("cat-id-input").value = "";
      $("category-dialog").close();
      $("category-form").reset();
      showToast(catId ? "Category updated." : "Category created.", { tone: "ok" });
      await refreshAll();
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    }
  });

  $("delete-category-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const catId = $("delete-cat-id-input").value.trim();
    const reassignId = $("delete-cat-reassign-select").value.trim();
    if (!catId) return;
    try {
      const q = reassignId ? `?reassign_to_id=${encodeURIComponent(reassignId)}` : "";
      await api(`/api/categories/${encodeURIComponent(catId)}${q}`, { method: "DELETE" });
      $("delete-category-dialog").close();
      showToast(reassignId ? "Category deleted and transactions reassigned." : "Category deleted.", { tone: "warm" });
      await refreshAll();
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    }
  });

  $("open-add-rule-btn").addEventListener("click", () => openRuleDialogFromTx(null));
  $("rule-dialog").addEventListener("close", () => {
    closeActivePicker({ restoreLabel: true });
    $("rule-id-input").value = "";
  });
  $("rule-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const ruleId = $("rule-id-input").value.trim();
    const payload = {
      pattern: $("rule-pattern-input").value,
      clean_merchant: $("rule-clean-input").value,
      account_scope: $("rule-acct-scope-input").value,
      flow_kind: $("rule-flow-input").value,
      category_id: ruleCategoryPicker?.getValue?.() || null,
      apply_to_existing: $("rule-apply-existing").checked,
    };
    try {
      const res = ruleId
        ? await api(`/api/rules/${encodeURIComponent(ruleId)}`, { method: "PATCH", body: payload })
        : await api("/api/rules", { method: "POST", body: payload });
      $("rule-id-input").value = "";
      $("rule-dialog").close();
      showToast(`${ruleId ? "Rule updated" : "Rule saved"} (updated ${res.reapplied_count || 0} rows).`, { tone: "ok" });
      await refreshAll();
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    }
  });

  $("reapply-rules-btn").addEventListener("click", async () => {
    const res = await api("/api/rules/reapply", { method: "POST" });
    showToast(`Re-applied rules to ${res.reapplied_count} unlocked transactions.`);
    await refreshAll();
  });

  // Merchant Rules search, filters, sorting, and pagination
  $("rules-search").addEventListener("input", (e) => {
    state.rulesUi.search = e.target.value;
    state.rulesUi.page = 1;
    renderRulesManager();
  });
  $("rules-scope-filter").addEventListener("change", (e) => {
    state.rulesUi.scope = e.target.value;
    state.rulesUi.page = 1;
    renderRulesManager();
  });
  $("rules-category-filter").addEventListener("change", (e) => {
    state.rulesUi.category = e.target.value;
    state.rulesUi.page = 1;
    renderRulesManager();
  });
  $("rules-source-filter").addEventListener("change", (e) => {
    state.rulesUi.source = e.target.value;
    state.rulesUi.page = 1;
    renderRulesManager();
  });
  $("rules-reset-btn").addEventListener("click", () => {
    state.rulesUi.search = "";
    state.rulesUi.scope = "";
    state.rulesUi.category = "";
    state.rulesUi.source = "";
    state.rulesUi.page = 1;
    $("rules-search").value = "";
    $("rules-scope-filter").value = "";
    $("rules-category-filter").value = "";
    $("rules-source-filter").value = "";
    renderRulesManager();
  });
  document.querySelectorAll("#rules-table thead .sort-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const col = btn.dataset.ruleSort;
      if (!col) return;
      if (state.rulesUi.sortBy === col) {
        state.rulesUi.sortDir = state.rulesUi.sortDir === "asc" ? "desc" : "asc";
      } else {
        state.rulesUi.sortBy = col;
        state.rulesUi.sortDir = col === "created_at" ? "desc" : "asc";
      }
      state.rulesUi.page = 1;
      renderRulesManager();
    });
  });
  $("rules-page-size").addEventListener("change", (e) => {
    state.rulesUi.pageSize = Number(e.target.value) || 25;
    state.rulesUi.page = 1;
    renderRulesManager();
  });
  $("rules-prev-btn").addEventListener("click", () => {
    if (state.rulesUi.page > 1) {
      state.rulesUi.page -= 1;
      renderRulesManager();
      $("rules-table-wrapper").scrollTop = 0;
    }
  });
  $("rules-next-btn").addEventListener("click", () => {
    state.rulesUi.page += 1;
    renderRulesManager();
    $("rules-table-wrapper").scrollTop = 0;
  });

  // Settings & Portfolio refresh
  $("refresh-portfolio-btn").addEventListener("click", async () => {
    await refreshPortfolioContext();
    showToast("Portfolio context refreshed.");
  });
  $("settings-form").addEventListener("input", () => {
    $("settings-save-status").textContent = "";
  });
  $("settings-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("/api/settings", {
        method: "PATCH",
        body: {
          llc_label: $("llc-label-input").value,
          opaque_threshold_usd: Number($("opaque-threshold-input").value || 250),
          life_notes: $("life-notes-input").value,
        },
      });
      $("settings-save-status").textContent = "Saved";
      showToast("Settings saved.");
      await refreshAll();
    } catch (err) {
      showToast(err.message);
    }
  });

  // Demo seed & Clear
  const seedDemo = async () => {
    try {
      await api("/api/demo/seed", { method: "POST" });
      showToast("Loaded 6-month Personal + LLC sample workspace.");
      await refreshAll();
    } catch (err) {
      showToast(err.message);
    }
  };
  $("seed-demo-btn").addEventListener("click", seedDemo);
  $("settings-seed-demo-btn").addEventListener("click", seedDemo);
  $("clear-sample-btn").addEventListener("click", async () => {
    await api("/api/data/clear", { method: "POST", body: { scope: "sample" } });
    showToast("Sample data cleared.");
    await refreshAll();
  });
  $("clear-all-data-btn").addEventListener("click", async () => {
    const ok = await confirmAction({
      title: "Clear ALL workspace data?",
      body: "This permanently deletes ALL accounts, transactions, imports, and custom merchant rules in your workspace.",
      confirmLabel: "Clear Everything",
      danger: true,
    });
    if (!ok) return;
    await api("/api/data/clear", { method: "POST", body: { scope: "all" } });
    showToast("All workspace data cleared.", { tone: "warm" });
    await refreshAll();
  });

  // Advisor split-pane controls (toggle & shortcuts handled by wireAdvisorSplitPane)
  $("chat-close-btn").addEventListener("click", () => advisorPaneCtrl?.setAdvisorOpen(false));
  $("chat-reset-btn").addEventListener("click", async () => {
    const res = await api("/api/chat/reset", { method: "POST" });
    state.activeThreadId = res.thread.id;
    state.threads = res.threads || [];
    state.messages = [];
    renderAdvisorSidebar();
  });
  $("chat-thread-select").addEventListener("change", (e) => loadAdvisorThread(e.target.value));
  $("chat-delete-thread-btn").addEventListener("click", async () => {
    const ok = await confirmAction({
      title: "Delete advisor thread?",
      body: "Remove this saved conversation and its pending proposals?",
      confirmLabel: "Delete Thread",
      danger: true,
    });
    if (!ok) return;
    const res = await api(`/api/chat/threads/${state.activeThreadId}`, { method: "DELETE" });
    state.activeThreadId = res.thread.id;
    state.threads = res.threads || [];
    state.messages = res.messages || [];
    renderAdvisorSidebar();
  });
  $("chat-cancel-btn").addEventListener("click", async () => {
    await api("/api/chat/cancel", { method: "POST" });
    showToast("Cancelled advisor turn.");
  });
  $("advisor-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const input = $("advisor-input");
    const txt = input.value;
    input.value = "";
    input.style.height = "";
    sendAdvisorMessage(txt);
  });
  wireChatComposer($("advisor-form"), $("advisor-input"));
  document.querySelectorAll("[data-quick-prompt]").forEach((btn) => {
    btn.addEventListener("click", () => sendAdvisorMessage(btn.dataset.quickPrompt));
  });
}

// ── Boot ──────────────────────────────────────────────────────────────────────

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").catch(() => {});
}

syncTimezoneCookie();
wireEvents();
bootAuthenticated();
