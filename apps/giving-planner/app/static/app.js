import {
  fmtCompactUsd,
  fmtExactUsd,
  fmtUsd,
  renderCauseAllocationBars,
  renderCauseDonut,
  renderMonthlyFlowChart,
  renderOrg990MiniChart,
} from "./charts.js?v=9";
import { renderMarkdown } from "./markdown.js?v=9";

const LS_PREFIX = "giving.";
const PROPS_FENCE = "giving-proposal";
const darkMedia = window.matchMedia("(prefers-color-scheme: dark)");
const mobileMedia = window.matchMedia("(max-width: 960px)");

const QUICK_PROMPTS = [
  "Look at the organizations I've donated to, tailor my cause buckets & target weights (pruning unused defaults if appropriate), and assign every unassigned organization to the right cause bucket.",
  "Audit my overdue or unreviewed organizations using Form 990 reserves and independent charity evaluations (GiveWell, GWWC, Charity Navigator). Flag any orgs I should reconsider.",
  "Compare my largest legacy recipient against 3 higher-leverage alternatives in the same cause area and propose candidates.",
  "Draft a DAF grant slate to close my underweight cause gaps and deploy idle DAF cash.",
];

const state = {
  boot: {},
  user: null,
  suite: null,
  overview: null,
  grants: [],
  contributions: [],
  activeTab: "overview",
  ledgerSubview: "grants",
  timeframe: "12m",
  year: "",
  channel: "all",
  customFrom: "",
  customTo: "",
  orgFilter: "all",
  orgCauseFilter: "",
  orgSearch: "",
  ledgerSearch: "",
  advisorOpen: false,
  advisorThreads: [],
  activeThreadId: "",
  activeThread: null,
  streaming: false,
  activeOrgId: "",
  editingGrantId: "",
  editingContribId: "",
  editingSlateId: "",
  pendingImportFiles: [],
  pendingImportPreviews: [],
  pendingDeletes: new Map(),
  deferredToasts: [],
};

let _advisorThreadsInFlight = null;
let _gsiRendered = false;
let _userScrolledUp = false;
let _lastUserPrompt = "";

const $ = (id) => document.getElementById(id);

function applyNoAutofill(el) {
  if (!el) return el;
  el.setAttribute("autocomplete", "off");
  el.setAttribute("data-1p-ignore", "true");
  el.setAttribute("data-lpignore", "true");
  el.setAttribute("data-bwignore", "true");
  el.setAttribute("data-form-type", "other");
  return el;
}

function lsGet(key, fallback = null) {
  try {
    const v = window.localStorage.getItem(`${LS_PREFIX}${key}`);
    return v === null ? fallback : v;
  } catch {
    return fallback;
  }
}

function lsSet(key, value) {
  try {
    window.localStorage.setItem(`${LS_PREFIX}${key}`, String(value));
  } catch {
    // ignore
  }
}

function announce(text) {
  if (typeof document.ariaNotify === "function") {
    try {
      document.ariaNotify(text);
      return;
    } catch {
      // fallback to live region
    }
  }
  const el = $("live-announcer");
  if (!el) return;
  el.textContent = "";
  window.setTimeout(() => {
    el.textContent = text;
  }, 20);
}

// ── API Helper ───────────────────────────────────────────────────────────────

async function apiFetch(url, opts = {}) {
  const fetchOpts = { credentials: "same-origin", ...opts };
  if (fetchOpts.body && !(fetchOpts.body instanceof FormData) && typeof fetchOpts.body === "object") {
    fetchOpts.headers = { "Content-Type": "application/json", ...(fetchOpts.headers || {}) };
    fetchOpts.body = JSON.stringify(fetchOpts.body);
  }
  const resp = await fetch(url, fetchOpts);
  if (resp.status === 401) {
    showAuthGate();
    throw new Error("Session expired. Please sign in again.");
  }
  let data = null;
  const ct = resp.headers.get("content-type") || "";
  if (ct.includes("application/json")) {
    data = await resp.json();
  } else {
    data = await resp.text();
  }
  if (!resp.ok) {
    const detail = (data && typeof data === "object" && data.detail) || `Request failed (${resp.status})`;
    throw new Error(String(detail));
  }
  return data;
}

// ── Native-Popup-Free Confirm Dialog & 5s Undo Toasts ────────────────────────

function attachSafariDialogBackdropFallback(dialog) {
  if (!dialog || "closedBy" in HTMLDialogElement.prototype) return;
  dialog.addEventListener("click", (event) => {
    if (event.target !== dialog) return;
    const rect = dialog.getBoundingClientRect();
    const inside =
      rect.top <= event.clientY &&
      event.clientY <= rect.top + rect.height &&
      rect.left <= event.clientX &&
      event.clientX <= rect.left + rect.width;
    if (!inside) dialog.close();
  });
}

function openModal(dialog) {
  if (!dialog) return;
  dialog.returnValue = "";
  if (!dialog.open) dialog.showModal();
}

function confirmAction({ title = "Confirm Action", message, confirmLabel = "Confirm", danger = true }) {
  const dlg = $("confirm-dialog");
  $("confirm-title").textContent = title;
  $("confirm-message").textContent = message;
  const okBtn = $("confirm-ok-btn");
  const cancelBtn = $("confirm-cancel-btn");
  okBtn.textContent = confirmLabel;
  okBtn.className = danger ? "btn btn-danger btn-sm" : "btn btn-primary btn-sm";
  dlg.returnValue = "";

  return new Promise((resolve) => {
    const cleanup = () => {
      okBtn.removeEventListener("click", onOk);
      cancelBtn.removeEventListener("click", onCancel);
      dlg.removeEventListener("close", onClose);
    };
    const onOk = () => {
      dlg.close("ok");
    };
    const onCancel = () => {
      dlg.close("cancel");
    };
    const onClose = () => {
      const ok = dlg.returnValue === "ok";
      dlg.returnValue = "";
      cleanup();
      flushDeferredToasts();
      resolve(ok);
    };
    okBtn.addEventListener("click", onOk);
    cancelBtn.addEventListener("click", onCancel);
    dlg.addEventListener("close", onClose);
    dlg.showModal();
    cancelBtn.focus();
  });
}

function flushDeferredToasts() {
  if (document.querySelector("dialog:modal")) return;
  const queued = state.deferredToasts.splice(0, state.deferredToasts.length);
  for (const args of queued) showToast(args);
}

function showToast({ message, tone = "normal", durationMs = 4500, undoAction = null, onExpire = null }) {
  if (document.querySelector("dialog:modal")) {
    state.deferredToasts.push({ message, tone, durationMs, undoAction, onExpire });
    return;
  }
  const region = $("toast-region");
  const toast = document.createElement("div");
  toast.className = `toast-item${tone === "danger" ? " toast-danger" : ""}`;
  toast.setAttribute("popover", "manual");

  const span = document.createElement("span");
  span.textContent = message;
  const actions = document.createElement("div");
  actions.className = "row-inline";
  actions.style.flexWrap = "nowrap";

  let settled = false;
  let timer = null;
  let remaining = durationMs;
  let startedAt = Date.now();

  const closeToast = (runExpire = false) => {
    if (settled) return;
    settled = true;
    window.clearTimeout(timer);
    try {
      if (typeof toast.hidePopover === "function") toast.hidePopover();
    } catch {
      // ignore
    }
    toast.remove();
    if (runExpire && typeof onExpire === "function") onExpire();
  };

  if (undoAction) {
    const uBtn = document.createElement("button");
    uBtn.type = "button";
    uBtn.className = "btn btn-primary btn-sm";
    uBtn.textContent = "Undo";
    uBtn.addEventListener("click", () => {
      closeToast(false);
      undoAction();
    });
    actions.append(uBtn);
  }

  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.className = "btn-icon";
  closeBtn.setAttribute("aria-label", "Dismiss notification");
  closeBtn.textContent = "✕";
  closeBtn.addEventListener("click", () => closeToast(true));
  actions.append(closeBtn);

  toast.append(span, actions);
  region.append(toast);

  if (Object.hasOwn(HTMLElement.prototype, "popover") && typeof toast.showPopover === "function") {
    try {
      toast.showPopover();
    } catch {
      // fallback visible
    }
  } else {
    toast.classList.add(":popover-open");
  }

  const startTimer = () => {
    startedAt = Date.now();
    timer = window.setTimeout(() => closeToast(true), remaining);
  };
  const pauseTimer = () => {
    window.clearTimeout(timer);
    remaining = Math.max(400, remaining - (Date.now() - startedAt));
  };
  toast.addEventListener("mouseenter", pauseTimer);
  toast.addEventListener("mouseleave", startTimer);
  toast.addEventListener("focusin", pauseTimer);
  toast.addEventListener("focusout", startTimer);
  startTimer();

  announce(undoAction ? `${message}. Actions available.` : message);
}

function scheduleUndoableDelete(key, { label, url, onOptimisticRemove, onRestore }) {
  // Flush any prior pending delete with same key immediately
  if (state.pendingDeletes.has(key)) {
    const prev = state.pendingDeletes.get(key);
    state.pendingDeletes.delete(key);
    prev.commit();
  }
  onOptimisticRemove();

  const commit = () => {
    if (!state.pendingDeletes.has(key)) return;
    state.pendingDeletes.delete(key);
    fetch(url, { method: "DELETE", credentials: "same-origin", keepalive: true }).catch(() => {});
  };

  state.pendingDeletes.set(key, { commit });
  showToast({
    message: `Deleted ${label}.`,
    durationMs: 5000,
    undoAction: () => {
      state.pendingDeletes.delete(key);
      onRestore();
    },
    onExpire: commit,
  });
}

function flushAllPendingDeletes() {
  const entries = [...state.pendingDeletes.values()];
  state.pendingDeletes.clear();
  for (const entry of entries) entry.commit();
}

// ── Auth & Live Dark-Mode Google Sign-In ─────────────────────────────────────

function initGoogleSignIn() {
  const cid = state.boot.google_oauth_client_id;
  const slot = $("google-signin-slot");
  if (!slot) return;
  slot.replaceChildren();
  if (!cid) return;
  if (!window.google?.accounts?.id) {
    window.setTimeout(initGoogleSignIn, 250);
    return;
  }
  if (!_gsiRendered) {
    window.google.accounts.id.initialize({
      client_id: cid,
      callback: async (response) => {
        try {
          $("auth-error").hidden = true;
          const data = await apiFetch("/api/auth/google", {
            method: "POST",
            body: { credential: response.credential },
          });
          await onAuthenticated(data);
        } catch (err) {
          $("auth-error").textContent = err.message;
          $("auth-error").hidden = false;
        }
      },
    });
    _gsiRendered = true;
  }
  window.google.accounts.id.renderButton(slot, {
    theme: darkMedia.matches ? "filled_black" : "outline",
    size: "large",
    width: 320,
    text: "signin_with",
  });
}

darkMedia.addEventListener("change", () => {
  if (!$("auth-view").hidden) initGoogleSignIn();
  if (state.suite) renderSuiteSwitcher();
});

function showAuthGate() {
  flushAllPendingDeletes();
  state.user = null;
  state.suite = null;
  $("app-shell").hidden = true;
  $("auth-view").hidden = false;
  $("dev-login-wrap").hidden = !state.boot.dev_bypass_enabled;
  initGoogleSignIn();
}

async function onAuthenticated(authData) {
  state.user = authData.user;
  state.suite = authData.suite || null;
  $("auth-view").hidden = true;
  $("app-shell").hidden = false;
  $("user-pill").textContent = state.user.email;
  const acctEl = $("suite-account-user");
  if (acctEl) {
    acctEl.textContent = state.user.email;
    acctEl.hidden = false;
  }
  renderSuiteSwitcher();
  applyHashState({ resetDefaults: false });
  restoreAdvisorState();
  await refreshAll();
}

// ── Suite Switcher (Allowlist-Aware + Firefox Fallback) ──────────────────────

function renderSuiteSwitcher() {
  const btn = $("suite-switcher-btn");
  const list = $("suite-app-list");
  const footer = $("suite-popover-footer");
  const apps = state.suite?.suite_apps || [];
  const wakeOrigin = state.suite?.wake_origin || "";

  // Always show on mobile so Advisor & Sign Out live in popover, or on desktop when suite apps exist
  btn.hidden = !mobileMedia.matches && apps.length === 0 && !wakeOrigin;

  list.replaceChildren();
  const isDark = darkMedia.matches;
  for (const app of apps) {
    const li = document.createElement("li");
    const a = document.createElement("a");
    a.className = "suite-app-link";
    a.href = app.url;
    if (app.current) a.setAttribute("aria-current", "page");
    const dot = document.createElement("span");
    dot.className = "suite-dot";
    dot.style.background = isDark ? app.color_dark : app.color_light;
    const lbl = document.createElement("span");
    lbl.textContent = app.name;
    a.append(dot, lbl);
    li.append(a);
    list.append(li);
  }
  $("suite-apps-section").hidden = apps.length === 0;

  footer.replaceChildren();
  if (wakeOrigin) {
    const hub = document.createElement("a");
    hub.className = "suite-app-link";
    hub.href = wakeOrigin;
    hub.textContent = "Wake Hub ↗";
    footer.append(hub);
    if (state.suite?.is_admin) {
      const adm = document.createElement("a");
      adm.className = "suite-app-link";
      adm.href = `${wakeOrigin}/admin`;
      adm.textContent = "Manage Allowlists ↗";
      footer.append(adm);
    }
    footer.hidden = false;
  } else {
    footer.hidden = true;
  }
}

function wirePopoverPositionFallback(btnId, popId) {
  const btn = $(btnId);
  const pop = $(popId);
  if (!btn || !pop) return;

  const updatePos = () => {
    const r = btn.getBoundingClientRect();
    const popW = pop.offsetWidth || 240;
    const left = Math.max(8, Math.min(window.innerWidth - popW - 8, r.left));
    pop.style.setProperty("--suite-pop-top", `${Math.round(r.bottom + 6)}px`);
    pop.style.setProperty("--suite-pop-left", `${Math.round(left)}px`);
  };

  if (!Object.hasOwn(HTMLElement.prototype, "popover")) {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const open = pop.classList.toggle(":popover-open");
      if (open) updatePos();
    });
    document.addEventListener("click", (e) => {
      if (!pop.contains(e.target) && e.target !== btn) pop.classList.remove(":popover-open");
    });
  } else {
    pop.addEventListener("toggle", (e) => {
      if (e.newState === "open") updatePos();
    });
  }
  window.addEventListener("resize", () => {
    if (pop.matches(":popover-open") || pop.classList.contains(":popover-open")) updatePos();
  });
}

// ── URL Hash State & Tabs ────────────────────────────────────────────────────

function syncHashState() {
  const params = new URLSearchParams();
  if (state.activeTab !== "overview") params.set("tab", state.activeTab);
  if (state.timeframe !== "12m") params.set("tf", state.timeframe);
  if (state.timeframe === "full_year" && state.year) params.set("yr", state.year);
  if (state.channel !== "all") params.set("ch", state.channel);
  const s = params.toString();
  const next = s ? `#${s}` : "#";
  if (window.location.hash !== next) {
    window.history.replaceState(null, "", next === "#" ? window.location.pathname : next);
  }
}

function applyHashState({ resetDefaults = true } = {}) {
  const raw = window.location.hash.replace(/^#/, "");
  const params = new URLSearchParams(raw);
  if (resetDefaults) {
    state.activeTab = "overview";
    state.timeframe = "12m";
    state.year = "";
    state.channel = "all";
  }
  const t = params.get("tab");
  if (t && ["overview", "orgs", "ledger", "thesis"].includes(t)) state.activeTab = t;
  const tf = params.get("tf");
  if (tf && ["12m", "ytd", "full_year", "3y", "all", "custom"].includes(tf)) state.timeframe = tf;
  if (params.get("yr")) state.year = params.get("yr");
  const ch = params.get("ch");
  if (ch && ["all", "daf", "direct"].includes(ch)) state.channel = ch;

  $("timeframe-select").value = state.timeframe;
  updateTimeframeInputsVisibility();
  updateChannelButtons();
  switchTab(state.activeTab, { updateHash: false });
}

function switchTab(tabKey, { updateHash = true } = {}) {
  state.activeTab = tabKey;
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    const active = btn.dataset.tab === tabKey;
    btn.setAttribute("aria-selected", active ? "true" : "false");
    if (active && mobileMedia.matches) {
      btn.scrollIntoView({ inline: "center", block: "nearest", behavior: "smooth" });
    }
  });
  ["overview", "orgs", "ledger", "thesis"].forEach((k) => {
    $(`panel-${k}`).hidden = k !== tabKey;
  });
  if (updateHash) syncHashState();
}

function switchLedgerSubview(subKey) {
  state.ledgerSubview = subKey;
  document.querySelectorAll("#ledger-subview-segmented button").forEach((b) => {
    b.setAttribute("aria-pressed", b.dataset.subview === subKey ? "true" : "false");
  });
  ["grants", "contributions", "slates", "checkpoints"].forEach((k) => {
    $(`subview-${k}`).hidden = k !== subKey;
  });
  $("new-slate-btn").hidden = subKey !== "slates";
}

function updateTimeframeInputsVisibility() {
  $("year-select").hidden = state.timeframe !== "full_year";
  const isCustom = state.timeframe === "custom";
  $("custom-from-input").hidden = !isCustom;
  $("custom-to-input").hidden = !isCustom;
}

function updateChannelButtons() {
  document.querySelectorAll("#channel-segmented button").forEach((b) => {
    b.setAttribute("aria-pressed", b.dataset.channel === state.channel ? "true" : "false");
  });
}

// ── Data Loading & Rendering ─────────────────────────────────────────────────

async function refreshAll() {
  const qs = new URLSearchParams({ timeframe: state.timeframe, channel: state.channel });
  if (state.timeframe === "full_year" && state.year) qs.set("year", state.year);
  if (state.timeframe === "custom" && state.customFrom && state.customTo) {
    qs.set("custom_from", state.customFrom);
    qs.set("custom_to", state.customTo);
  }
  const [overview, grants, contributions] = await Promise.all([
    apiFetch(`/api/overview?${qs.toString()}`),
    apiFetch("/api/grants"),
    apiFetch("/api/contributions"),
  ]);
  state.overview = overview;
  state.grants = grants;
  state.contributions = contributions;

  renderTopbarAndYears();
  renderOverview();
  renderOrgsTable();
  renderLedgerTables();
  renderSlates();
  renderThesisSettings();
  populateDatalistsAndSelects();
}

function renderTopbarAndYears() {
  const ov = state.overview;
  if (!ov) return;
  const kpis = ov.kpis || {};
  $("topbar-granted-pill").textContent = `${fmtUsd(kpis.total_granted_usd)} · ${ov.timeframe_label}`;
  $("sample-banner").hidden = !ov.is_sample_data;

  // Populate calendar years dropdown
  const yrSel = $("year-select");
  yrSel.replaceChildren();
  for (const yr of ov.available_years || []) {
    const opt = document.createElement("option");
    opt.value = String(yr);
    opt.textContent = String(yr);
    yrSel.append(opt);
  }
  if (!state.year && ov.available_years?.length) state.year = String(ov.available_years[0]);
  yrSel.value = state.year;

  // Optional Portfolio bridge pill
  const pb = ov.portfolio_bridge || {};
  const pp = $("portfolio-pill");
  if (pb.found && pb.giving_pct_of_portfolio !== null) {
    pp.textContent = `${pb.giving_pct_of_portfolio.toFixed(2)}% of Portfolio`;
    pp.title = `Investable: ${fmtUsd(pb.total_investable_usd)} · Taxable: ${fmtUsd(pb.taxable_usd)}`;
    pp.hidden = false;
  } else {
    pp.hidden = true;
  }

  // Tab counters
  const attnCount = Number(kpis.overdue_orgs_count || 0) + Number(kpis.unreviewed_active_count || 0);
  const orgBadge = $("orgs-attention-badge");
  orgBadge.textContent = String(attnCount);
  orgBadge.hidden = attnCount === 0;

  const draftSlates = (ov.slates || []).filter((s) => s.status === "draft").length;
  const slBadge = $("slates-count-badge");
  slBadge.textContent = String(draftSlates);
  slBadge.hidden = draftSlates === 0;
}

function renderOverview() {
  const ov = state.overview;
  if (!ov) return;
  const kpis = ov.kpis || {};
  const hasAny =
    (ov.organizations?.length || 0) > 0 ||
    state.grants.length > 0 ||
    state.contributions.length > 0;
  $("empty-state-card").hidden = hasAny;

  const grid = $("kpi-grid");
  grid.replaceChildren();

  const targetNote =
    kpis.annual_target_usd > 0
      ? `Annualized ${fmtUsd(kpis.annualized_granted_usd)} vs ${fmtUsd(kpis.annual_target_usd)} target`
      : `${kpis.org_count_granted || 0} orgs · ${kpis.grant_count || 0} grants · top-3 ${kpis.top3_concentration_pct || 0}%`;

  const taxSub =
    kpis.avoided_gain_usd > 0
      ? `Est. tax leverage ${fmtUsd(kpis.est_total_tax_leverage_usd)} (${fmtUsd(kpis.avoided_gain_usd)} gain avoided)`
      : `Est. deduction value ${fmtUsd(kpis.est_deduction_savings_usd)} · ${kpis.contrib_count || 0} transfer(s)`;

  const dafVal = kpis.daf_balance_usd !== null && kpis.daf_balance_usd !== undefined ? fmtUsd(kpis.daf_balance_usd) : "—";
  const payoutStr =
    kpis.payout_ratio_pct !== null && kpis.payout_ratio_pct !== undefined
      ? `Payout ratio ${kpis.payout_ratio_pct.toFixed(0)}%`
      : "Import Positions CSV or log balance";
  const dafSub = kpis.daf_balance_as_of ? `As of ${kpis.daf_balance_as_of} · ${payoutStr}` : payoutStr;

  const auditTotal = Number(kpis.total_active_orgs || 0);
  const auditFresh = Number(kpis.reviewed_active_count || 0);
  const auditDue = Number(kpis.overdue_orgs_count || 0) + Number(kpis.unreviewed_active_count || 0);

  const cards = [
    { label: `Granted (${ov.timeframe_label})`, value: fmtUsd(kpis.total_granted_usd), sub: targetNote },
    { label: "DAF Contributed (FMV)", value: fmtUsd(kpis.total_contributed_usd), sub: taxSub },
    { label: "DAF Balance & Pacing", value: dafVal, sub: dafSub },
    {
      label: "Audit Freshness",
      value: auditTotal ? `${auditFresh} / ${auditTotal} Fresh` : "No Orgs",
      sub: auditDue > 0 ? `${auditDue} active org(s) due or unreviewed` : "All active recipients up to date",
    },
  ];

  for (const c of cards) {
    const el = document.createElement("div");
    el.className = "kpi-card";
    const lbl = document.createElement("div");
    lbl.className = "kpi-label";
    lbl.textContent = c.label;
    const val = document.createElement("div");
    val.className = "kpi-value num";
    val.textContent = c.value;
    const sub = document.createElement("div");
    sub.className = "kpi-sub";
    sub.textContent = c.sub;
    el.append(lbl, val, sub);
    grid.append(el);
  }

  $("cause-alloc-sub").textContent =
    ov.target_pct_sum && Math.abs(ov.target_pct_sum - 100) > 0.5
      ? `Cause targets currently sum to ${ov.target_pct_sum.toFixed(1)}% (adjust in Thesis & Settings).`
      : "Vertical ticks mark target weights. Click any cause to filter your organizations.";

  renderCauseAllocationBars($("cause-bars-host"), ov.cause_allocation, (causeId) => {
    state.orgCauseFilter = causeId;
    $("org-cause-filter").value = causeId;
    switchTab("orgs");
    renderOrgsTable();
  });

  renderCauseDonut($("cause-donut-host"), ov.cause_allocation);

  // Latest DAF holdings from Schwab Positions CSV
  const holdings = kpis.daf_holdings || [];
  const hSection = $("daf-holdings-section");
  const hList = $("daf-holdings-list");
  hList.replaceChildren();
  if (holdings.length) {
    hSection.hidden = false;
    for (const h of holdings) {
      const row = document.createElement("div");
      row.className = "holding-row";
      const left = document.createElement("div");
      left.innerHTML = `<span class="strong">${escapeHtml(h.symbol)}</span> <span class="muted">${escapeHtml(h.description || "")}</span>`;
      const right = document.createElement("div");
      right.className = "num strong";
      right.textContent = fmtExactUsd(h.market_value_usd);
      row.append(left, right);
      hList.append(row);
    }
  } else {
    hSection.hidden = true;
  }

  renderMonthlyFlowChart($("monthly-flow-host"), ov.monthly_trend, {
    undatedCount: kpis.estimated_date_contribs,
    undatedUsd: kpis.estimated_date_contribs_usd,
    onFixDates: () => {
      switchTab("ledger");
      switchLedgerSubview("contributions");
    },
  });

  // Attention Radar
  const attnHost = $("attention-list");
  attnHost.replaceChildren();
  const items = ov.attention_items || [];
  if (!items.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "All active recipients are freshly audited with healthy 990 signals.";
    attnHost.append(p);
  } else {
    for (const item of items) {
      const row = document.createElement("div");
      row.className = "attention-row";
      const left = document.createElement("div");
      const title = document.createElement("div");
      title.className = "row-inline";
      const pill = document.createElement("span");
      pill.className = `pill ${item.severity === "danger" ? "pill-danger" : "pill-warn"}`;
      pill.textContent = item.severity === "danger" ? "Action" : "Review";
      const nm = document.createElement("strong");
      nm.textContent = item.org_name;
      title.append(pill, nm);
      const flags = document.createElement("div");
      flags.className = "meta-inline";
      flags.textContent = (item.flags || []).join(" · ");
      left.append(title, flags);

      row.append(left);
      if (item.org_id) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "btn btn-sm";
        btn.textContent = "Inspect";
        btn.addEventListener("click", () => openOrgModal(item.org_id));
        row.append(btn);
      } else if (item.kind === "estimated_dates") {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "btn btn-sm";
        btn.textContent = "Fix Dates";
        btn.addEventListener("click", () => {
          switchTab("ledger");
          switchLedgerSubview("contributions");
        });
        row.append(btn);
      }
      attnHost.append(row);
    }
  }
}

function verdictPillClass(verdict) {
  if (verdict === "core") return "pill-accent";
  if (verdict === "keep") return "pill-ok";
  if (verdict === "watch") return "pill-warn";
  if (verdict === "trim" || verdict === "sunset") return "pill-danger";
  return "pill-muted";
}

function verdictLabel(verdict) {
  return {
    core: "Core",
    keep: "Keep",
    watch: "Watch",
    trim: "Trim",
    sunset: "Sunset",
    unreviewed: "Unreviewed",
  }[verdict] || "Unreviewed";
}

function renderOrgsTable() {
  const tbody = $("orgs-tbody");
  tbody.replaceChildren();
  const orgs = state.overview?.organizations || [];
  const unassignedCount = orgs.filter((o) => !o.cause_bucket_id && o.status !== "sunset").length;
  const autoAssignBtn = $("auto-assign-causes-btn");
  if (autoAssignBtn) {
    autoAssignBtn.hidden = unassignedCount === 0;
    autoAssignBtn.textContent = `Categorize ${unassignedCount} Unassigned with AI`;
  }
  const q = state.orgSearch.trim().toLowerCase();

  const filtered = orgs.filter((o) => {
    if (state.orgFilter === "needs_audit" && !["overdue", "unreviewed", "due_soon"].includes(o.freshness)) return false;
    if (state.orgFilter === "active" && o.status !== "active") return false;
    if (state.orgFilter === "candidate" && o.status !== "candidate") return false;
    if (state.orgFilter === "watch_sunset" && !["watch", "trim", "sunset"].includes(o.verdict)) return false;
    if (state.orgCauseFilter === "unassigned" && o.cause_bucket_id) return false;
    if (state.orgCauseFilter && state.orgCauseFilter !== "unassigned" && o.cause_bucket_id !== state.orgCauseFilter) return false;
    if (q) {
      const hay = `${o.name} ${o.ein || ""} ${o.ein_formatted || ""} ${o.cause_name || ""} ${o.city || ""}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  if (!filtered.length) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 7;
    td.className = "muted";
    td.textContent = orgs.length ? "No organizations match the current filter." : "No organizations yet. Import your Schwab Grant History CSV or add one manually.";
    tr.append(td);
    tbody.append(tr);
    return;
  }

  for (const o of filtered) {
    const tr = document.createElement("tr");

    // Th: Organization
    const th = document.createElement("th");
    th.scope = "row";
    const nmLink = document.createElement("button");
    nmLink.type = "button";
    nmLink.className = "btn-ghost";
    nmLink.style.cssText = "border:none;background:none;padding:0;font:inherit;font-weight:600;color:var(--text);cursor:pointer;text-align:left;";
    nmLink.textContent = o.name;
    nmLink.addEventListener("click", () => openOrgModal(o.id));
    const sub = document.createElement("div");
    sub.className = "meta-inline num";
    const loc = [o.city, o.state].filter(Boolean).join(", ");
    sub.textContent = [o.ein_formatted ? `EIN ${o.ein_formatted}` : "No EIN", loc].filter(Boolean).join(" · ");
    th.append(nmLink, sub);

    // Cause
    const tdCause = document.createElement("td");
    tdCause.dataset.label = "Cause";
    if (o.cause_name) {
      const wrap = document.createElement("span");
      wrap.className = "swatch-label";
      const sw = document.createElement("span");
      sw.className = "swatch";
      sw.style.background = o.cause_color || "var(--accent)";
      const sp = document.createElement("span");
      sp.textContent = o.cause_name;
      wrap.append(sw, sp);
      tdCause.append(wrap);
    } else {
      tdCause.innerHTML = `<span class="muted">Unassigned</span>`;
    }

    // Trailing 12M
    const tdAmt = document.createElement("td");
    tdAmt.dataset.label = "Trailing 12M";
    tdAmt.className = "num";
    const aMain = document.createElement("div");
    aMain.className = "strong";
    aMain.textContent = fmtUsd(o.trailing_12m_usd);
    const aSub = document.createElement("div");
    aSub.className = "meta-inline";
    aSub.textContent = `All-time ${fmtUsd(o.all_time_granted_usd)}`;
    tdAmt.append(aMain, aSub);

    // Cadence
    const tdCad = document.createElement("td");
    tdCad.dataset.label = "Cadence";
    tdCad.innerHTML = `<div>${escapeHtml(o.cadence_label || "—")}</div><div class="meta-inline num">${o.last_grant_date ? `Last ${escapeHtml(o.last_grant_date)}` : "No grants yet"}</div>`;

    // 990 Snapshot
    const td990 = document.createElement("td");
    td990.dataset.label = "Form 990";
    if (o.latest_990) {
      const f = o.latest_990;
      const line1 = document.createElement("div");
      line1.className = "num";
      line1.textContent = `FY${f.tax_year}: ${fmtCompactUsd(f.total_revenue_usd)} rev`;
      const line2 = document.createElement("div");
      line2.className = "meta-inline num";
      const parts = [];
      if (f.months_reserves !== null && f.months_reserves !== undefined) {
        parts.push(`${f.months_reserves} mo reserves`);
      }
      if (o.program_expense_pct !== null && o.program_expense_pct !== undefined) {
        parts.push(`${o.program_expense_pct}% prog`);
      }
      line2.textContent = parts.join(" · ") || `Form ${f.form_type}`;
      td990.append(line1, line2);
      if (f.months_reserves !== null && Number(f.months_reserves) >= 36) {
        const flag = document.createElement("span");
        flag.className = "pill pill-warn";
        flag.style.marginTop = "0.2rem";
        flag.textContent = "High Reserves";
        td990.append(flag);
      }
    } else {
      const eBtn = document.createElement("button");
      eBtn.type = "button";
      eBtn.className = "btn btn-sm";
      eBtn.textContent = "Lookup 990";
      eBtn.addEventListener("click", () => enrichSingleOrg(o.id, eBtn));
      td990.append(eBtn);
    }

    // Verdict & Audit
    const tdAud = document.createElement("td");
    tdAud.dataset.label = "Verdict";
    const rowTop = document.createElement("div");
    rowTop.className = "row-inline";
    const vPill = document.createElement("span");
    vPill.className = `pill ${verdictPillClass(o.verdict)}`;
    vPill.textContent = verdictLabel(o.verdict);
    rowTop.append(vPill);
    if (o.avg_score !== null && o.avg_score !== undefined) {
      const sPill = document.createElement("span");
      sPill.className = "pill pill-muted num";
      sPill.textContent = `${o.avg_score.toFixed(1)}/5`;
      rowTop.append(sPill);
    }
    const fSub = document.createElement("div");
    fSub.className = "meta-inline";
    if (o.freshness === "overdue") {
      fSub.classList.add("text-warm");
      fSub.textContent = `Overdue · reviewed ${o.last_reviewed_at}`;
    } else if (o.last_reviewed_at) {
      fSub.textContent = `Reviewed ${o.last_reviewed_at}`;
    } else {
      fSub.textContent = o.status === "candidate" ? "Candidate org" : "Never audited";
    }
    tdAud.append(rowTop, fSub);

    // Actions
    const tdAct = document.createElement("td");
    tdAct.dataset.label = "Actions";
    tdAct.className = "num";
    const acts = document.createElement("div");
    acts.className = "row-actions";
    const auditBtn = document.createElement("button");
    auditBtn.type = "button";
    auditBtn.className = "btn btn-sm";
    auditBtn.textContent = "Audit";
    auditBtn.addEventListener("click", () => openOrgModal(o.id));
    const aiBtn = document.createElement("button");
    aiBtn.type = "button";
    aiBtn.className = "btn btn-sm";
    aiBtn.textContent = "AI Check";
    aiBtn.addEventListener("click", () => promptOrgAiAudit(o));
    acts.append(auditBtn, aiBtn);
    tdAct.append(acts);

    tr.append(th, tdCause, tdAmt, tdCad, td990, tdAud, tdAct);
    tbody.append(tr);
  }
}

function renderLedgerTables() {
  const q = state.ledgerSearch.trim().toLowerCase();

  // Grants Ledger
  const gBody = $("grants-tbody");
  gBody.replaceChildren();
  const filteredGrants = state.grants.filter((g) => {
    if (!q) return true;
    return `${g.org_name} ${g.cause_name || ""} ${g.designation || ""} ${g.memo || ""} ${g.grant_date}`.toLowerCase().includes(q);
  });

  if (!filteredGrants.length) {
    const tr = document.createElement("tr");
    tr.innerHTML = `<td colspan="6" class="muted">No grants recorded yet. Drop your Schwab Grant History CSV above or click "+ Grant".</td>`;
    gBody.append(tr);
  } else {
    for (const g of filteredGrants.slice(0, 250)) {
      const tr = document.createElement("tr");
      const th = document.createElement("th");
      th.scope = "row";
      th.className = "num";
      th.textContent = g.grant_date;

      const tdOrg = document.createElement("td");
      tdOrg.dataset.label = "Organization";
      const oBtn = document.createElement("button");
      oBtn.type = "button";
      oBtn.style.cssText = "border:none;background:none;padding:0;font:inherit;font-weight:600;color:var(--text);cursor:pointer;text-align:left;";
      oBtn.textContent = g.org_name;
      oBtn.addEventListener("click", () => openOrgModal(g.org_id));
      tdOrg.append(oBtn);
      if (g.designation || g.memo) {
        const m = document.createElement("div");
        m.className = "meta-inline";
        m.textContent = [g.designation, g.memo].filter(Boolean).join(" · ");
        tdOrg.append(m);
      }

      const tdCause = document.createElement("td");
      tdCause.dataset.label = "Cause";
      tdCause.textContent = g.cause_name || "Unassigned";

      const tdCh = document.createElement("td");
      tdCh.dataset.label = "Channel";
      const chLbl = { daf: "DAF", direct: "Direct", employer_match: "Match" }[g.channel] || g.channel;
      const stLbl = g.status ? g.status.charAt(0).toUpperCase() + g.status.slice(1) : "Approved";
      tdCh.innerHTML = `<span class="badge">${escapeHtml(chLbl)}</span> <span class="meta-inline">${escapeHtml(stLbl)}</span>`;

      const tdAmt = document.createElement("td");
      tdAmt.dataset.label = "Amount";
      tdAmt.className = "num strong";
      tdAmt.textContent = fmtExactUsd(g.amount_usd);

      const tdAct = document.createElement("td");
      tdAct.dataset.label = "Actions";
      tdAct.className = "num";
      const acts = document.createElement("div");
      acts.className = "row-actions";
      const edBtn = document.createElement("button");
      edBtn.type = "button";
      edBtn.className = "btn btn-sm";
      edBtn.textContent = "Edit";
      edBtn.addEventListener("click", () => openGrantModal(g));
      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn-icon";
      delBtn.setAttribute("aria-label", `Delete grant to ${g.org_name}`);
      delBtn.textContent = "×";
      delBtn.addEventListener("click", () => {
        const snapshot = [...state.grants];
        scheduleUndoableDelete(`grant:${g.id}`, {
          label: `${fmtUsd(g.amount_usd)} grant to ${g.org_name}`,
          url: `/api/grants/${g.id}`,
          onOptimisticRemove: () => {
            state.grants = state.grants.filter((x) => x.id !== g.id);
            renderLedgerTables();
          },
          onRestore: () => {
            state.grants = snapshot;
            renderLedgerTables();
          },
        });
      });
      acts.append(edBtn, delBtn);
      tdAct.append(acts);

      tr.append(th, tdOrg, tdCause, tdCh, tdAmt, tdAct);
      gBody.append(tr);
    }
  }

  // Contributions Ledger
  const cBody = $("contributions-tbody");
  cBody.replaceChildren();
  const filteredContribs = state.contributions.filter((c) => {
    if (!q) return true;
    return `${c.symbol || ""} ${c.asset_description || ""} ${c.contrib_date} ${c.memo || ""}`.toLowerCase().includes(q);
  });

  if (!filteredContribs.length) {
    const tr = document.createElement("tr");
    tr.innerHTML = `<td colspan="6" class="muted">No DAF contributions logged yet. Drop your Schwab Contribution History CSV above or click "+ DAF Transfer".</td>`;
    cBody.append(tr);
  } else {
    for (const c of filteredContribs) {
      const tr = document.createElement("tr");
      const th = document.createElement("th");
      th.scope = "row";
      th.className = "num";
      if (c.date_estimated) {
        const wrap = document.createElement("div");
        wrap.className = "row-inline";
        wrap.style.flexWrap = "nowrap";
        const dIn = applyNoAutofill(document.createElement("input"));
        dIn.type = "date";
        dIn.className = "select-sm num";
        dIn.value = c.contrib_date;
        dIn.setAttribute("aria-label", `Set exact transfer date for ${c.symbol || "contribution"}`);
        dIn.title = "Schwab exported 01/01/2001 placeholder date — pick exact date to save immediately";
        dIn.addEventListener("change", async () => {
          if (!dIn.value) return;
          await apiFetch(`/api/contributions/${c.id}`, {
            method: "PATCH",
            body: { contrib_date: dIn.value, date_estimated: false },
          });
          showToast({ message: `Updated contribution date to ${dIn.value}.` });
          await refreshAll();
        });
        const badge = document.createElement("span");
        badge.className = "pill pill-warn";
        badge.textContent = "Est.";
        wrap.append(dIn, badge);
        th.append(wrap);
      } else {
        th.textContent = c.contrib_date;
      }

      const tdAsset = document.createElement("td");
      tdAsset.dataset.label = "Asset";
      const sym = c.symbol || (c.asset_kind === "cash" ? "CASH" : "Security");
      tdAsset.innerHTML = `<div class="strong">${escapeHtml(sym)}</div><div class="meta-inline">${escapeHtml(c.asset_description || c.asset_source || c.asset_kind)}</div>`;

      const tdSh = document.createElement("td");
      tdSh.dataset.label = "Shares";
      tdSh.className = "num";
      tdSh.textContent = c.shares !== null && c.shares !== undefined ? Number(c.shares).toLocaleString("en-US", { maximumFractionDigits: 4 }) : "—";

      const tdFmv = document.createElement("td");
      tdFmv.dataset.label = "FMV";
      tdFmv.className = "num strong";
      tdFmv.textContent = fmtExactUsd(c.fmv_usd);

      const tdBasis = document.createElement("td");
      tdBasis.dataset.label = "Basis / Gain";
      tdBasis.className = "num";
      if (c.cost_basis_usd !== null && c.cost_basis_usd !== undefined) {
        tdBasis.innerHTML = `<div>${fmtUsd(c.cost_basis_usd)} basis</div><div class="meta-inline text-ok">+${fmtUsd(c.avoided_gain_usd)} avoided</div>`;
      } else {
        tdBasis.innerHTML = `<span class="muted">Basis not set</span>`;
      }

      const tdAct = document.createElement("td");
      tdAct.dataset.label = "Actions";
      tdAct.className = "num";
      const acts = document.createElement("div");
      acts.className = "row-actions";
      const edBtn = document.createElement("button");
      edBtn.type = "button";
      edBtn.className = "btn btn-sm";
      edBtn.textContent = "Edit";
      edBtn.addEventListener("click", () => openContribModal(c));
      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn-icon";
      delBtn.setAttribute("aria-label", "Delete contribution");
      delBtn.textContent = "×";
      delBtn.addEventListener("click", () => {
        const snapshot = [...state.contributions];
        scheduleUndoableDelete(`contrib:${c.id}`, {
          label: `${fmtUsd(c.fmv_usd)} ${sym} contribution`,
          url: `/api/contributions/${c.id}`,
          onOptimisticRemove: () => {
            state.contributions = state.contributions.filter((x) => x.id !== c.id);
            renderLedgerTables();
          },
          onRestore: () => {
            state.contributions = snapshot;
            renderLedgerTables();
          },
        });
      });
      acts.append(edBtn, delBtn);
      tdAct.append(acts);

      tr.append(th, tdAsset, tdSh, tdFmv, tdBasis, tdAct);
      cBody.append(tr);
    }
  }

  // DAF Checkpoints Ledger
  const ckBody = $("checkpoints-tbody");
  ckBody.replaceChildren();
  const ckpts = state.overview?.checkpoints || [];
  if (!ckpts.length) {
    const tr = document.createElement("tr");
    tr.innerHTML = `<td colspan="5" class="muted">No balance snapshots yet. Drop a Schwab DAF Positions CSV or click "+ Balance".</td>`;
    ckBody.append(tr);
  } else {
    for (const ck of ckpts) {
      const tr = document.createElement("tr");
      const th = document.createElement("th");
      th.scope = "row";
      th.className = "num";
      th.textContent = ck.as_of_date;

      const tdSrc = document.createElement("td");
      tdSrc.dataset.label = "Source";
      tdSrc.innerHTML = `<span class="badge">${ck.source === "csv" ? "Positions CSV" : "Manual"}</span>`;

      const tdNote = document.createElement("td");
      tdNote.dataset.label = "Holdings";
      const hSummary = (ck.holdings || []).map((h) => `${h.symbol}: ${fmtUsd(h.market_value_usd)}`).join(" · ");
      tdNote.textContent = hSummary || ck.notes || "—";

      const tdBal = document.createElement("td");
      tdBal.dataset.label = "Balance";
      tdBal.className = "num strong";
      tdBal.textContent = fmtExactUsd(ck.balance_usd);

      const tdAct = document.createElement("td");
      tdAct.dataset.label = "Actions";
      tdAct.className = "num";
      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn-icon";
      delBtn.setAttribute("aria-label", "Delete balance checkpoint");
      delBtn.textContent = "×";
      delBtn.addEventListener("click", async () => {
        const ok = await confirmAction({
          title: "Delete Checkpoint",
          message: `Remove the ${ck.as_of_date} DAF balance snapshot (${fmtExactUsd(ck.balance_usd)})?`,
          confirmLabel: "Delete",
        });
        if (!ok) return;
        await apiFetch(`/api/daf-checkpoints/${ck.id}`, { method: "DELETE" });
        await refreshAll();
      });
      tdAct.append(delBtn);
      tr.append(th, tdSrc, tdNote, tdBal, tdAct);
      ckBody.append(tr);
    }
  }
}

function renderSlates() {
  const host = $("slates-list");
  host.replaceChildren();
  const slates = state.overview?.slates || [];
  if (!slates.length) {
    const div = document.createElement("div");
    div.className = "card";
    div.innerHTML = `<p class="muted">No Grant Slates yet. Click "+ New Grant Slate" or ask the AI Giving Advisor to draft a balanced DAF grant batch.</p>`;
    host.append(div);
    return;
  }

  for (const s of slates) {
    const card = document.createElement("div");
    card.className = "slate-card";

    const head = document.createElement("div");
    head.className = "card-head";
    const left = document.createElement("div");
    left.innerHTML = `
      <div class="row-inline">
        <strong>${escapeHtml(s.title)}</strong>
        <span class="pill ${s.status === "executed" ? "pill-ok" : "pill-accent"}">${s.status === "executed" ? "Executed" : "Draft"}</span>
        <span class="pill pill-muted num">${fmtUsd(s.total_planned_usd)} planned${s.target_budget_usd ? ` / ${fmtUsd(s.target_budget_usd)} budget` : ""}</span>
      </div>
      ${s.notes ? `<div class="meta-inline">${escapeHtml(s.notes)}</div>` : ""}
    `;
    const acts = document.createElement("div");
    acts.className = "row-inline";
    if (s.status !== "executed") {
      const execBtn = document.createElement("button");
      execBtn.type = "button";
      execBtn.className = "btn btn-primary btn-sm";
      execBtn.textContent = "Record All as Grants";
      execBtn.addEventListener("click", async () => {
        const ok = await confirmAction({
          title: "Record Slate as Grants",
          message: `Record all remaining items in "${s.title}" (${fmtUsd(s.total_planned_usd)}) into your Grants Ledger?`,
          confirmLabel: "Record Grants",
          danger: false,
        });
        if (!ok) return;
        await apiFetch(`/api/slates/${s.id}/execute`, { method: "POST", body: { channel: "daf" } });
        showToast({ message: `Recorded grants from "${s.title}".` });
        await refreshAll();
      });
      const edBtn = document.createElement("button");
      edBtn.type = "button";
      edBtn.className = "btn btn-sm";
      edBtn.textContent = "Edit";
      edBtn.addEventListener("click", () => openSlateModal(s));
      acts.append(edBtn, execBtn);
    }
    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn-icon";
    delBtn.setAttribute("aria-label", `Delete slate ${s.title}`);
    delBtn.textContent = "×";
    delBtn.addEventListener("click", async () => {
      const ok = await confirmAction({
        title: "Delete Grant Slate",
        message: `Delete grant slate "${s.title}"? (Already recorded grants remain in your ledger.)`,
        confirmLabel: "Delete",
      });
      if (!ok) return;
      await apiFetch(`/api/slates/${s.id}`, { method: "DELETE" });
      await refreshAll();
    });
    acts.append(delBtn);
    head.append(left, acts);
    card.append(head);

    if (s.items?.length) {
      const ul = document.createElement("div");
      ul.style.cssText = "display:flex;flex-direction:column;gap:0.35rem;";
      for (const it of s.items) {
        const row = document.createElement("div");
        row.className = "holding-row";
        row.innerHTML = `
          <div>
            <span class="strong">${escapeHtml(it.org_name)}</span>
            ${it.cause_name ? `<span class="meta-inline"> · ${escapeHtml(it.cause_name)}</span>` : ""}
            ${it.rationale ? `<div class="meta-inline">${escapeHtml(it.rationale)}</div>` : ""}
          </div>
          <div class="row-inline num">
            ${it.submitted_grant_id ? `<span class="pill pill-ok">Recorded</span>` : ""}
            <strong>${fmtUsd(it.amount_usd)}</strong>
          </div>
        `;
        ul.append(row);
      }
      card.append(ul);
    }
    host.append(card);
  }
}

function renderThesisSettings() {
  const s = state.overview?.settings;
  if (!s) return;
  $("set-daf-provider").value = s.daf_provider || "";
  $("set-annual-target").value = s.annual_giving_target_usd || "";
  $("set-review-cadence").value = s.review_cadence_months || 12;
  $("set-marginal-rate").value = s.marginal_fed_state_rate_pct ?? 37;
  $("set-ltcg-rate").value = s.ltcg_rate_pct ?? 23.8;
  $("set-thesis-notes").value = s.thesis_notes || "";

  const causes = state.overview?.causes || [];
  const sum = causes.reduce((acc, c) => acc + Number(c.target_pct || 0), 0);
  const note = $("cause-target-sum-note");
  note.textContent = `Target total: ${sum.toFixed(1)}%${Math.abs(sum - 100) > 0.5 ? " (adjust so targets add up to 100%)" : " ✓"}`;
  note.className = Math.abs(sum - 100) > 0.5 ? "card-sub text-warm" : "card-sub text-ok";

  const host = $("causes-editor-list");
  host.replaceChildren();
  for (const c of causes) {
    const row = document.createElement("div");
    row.className = "cause-edit-row";

    const nameIn = applyNoAutofill(document.createElement("input"));
    nameIn.type = "text";
    nameIn.className = "cause-name-in";
    nameIn.value = c.name;
    nameIn.setAttribute("aria-label", `Cause name for ${c.name}`);

    const pctIn = applyNoAutofill(document.createElement("input"));
    pctIn.type = "number";
    pctIn.min = "0";
    pctIn.max = "100";
    pctIn.step = "1";
    pctIn.value = String(c.target_pct ?? 0);
    pctIn.className = "cause-pct-in num";
    pctIn.style.textAlign = "right";
    pctIn.setAttribute("aria-label", `Target percent for ${c.name}`);

    const pctLbl = document.createElement("span");
    pctLbl.className = "muted";
    pctLbl.textContent = "%";

    const saveBtn = document.createElement("button");
    saveBtn.type = "button";
    saveBtn.className = "btn btn-sm";
    saveBtn.textContent = "Save";
    saveBtn.addEventListener("click", async () => {
      await apiFetch(`/api/causes/${c.id}`, {
        method: "PATCH",
        body: { name: nameIn.value.trim(), target_pct: Number(pctIn.value || 0) },
      });
      showToast({ message: `Saved cause "${nameIn.value.trim()}".` });
      await refreshAll();
    });

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn-icon";
    delBtn.setAttribute("aria-label", `Delete cause ${c.name}`);
    delBtn.textContent = "×";
    delBtn.addEventListener("click", async () => {
      const ok = await confirmAction({
        title: "Delete Cause Bucket",
        message: `Delete "${c.name}"? Organizations in this bucket will become Unassigned.`,
        confirmLabel: "Delete",
      });
      if (!ok) return;
      await apiFetch(`/api/causes/${c.id}`, { method: "DELETE" });
      await refreshAll();
    });

    const sw = document.createElement("span");
    sw.className = "swatch";
    sw.style.background = c.color || "var(--accent)";
    sw.style.marginTop = "0";

    row.append(sw, nameIn, pctIn, pctLbl, saveBtn, delBtn);
    host.append(row);
  }
}

function populateDatalistsAndSelects() {
  const causes = state.overview?.causes || [];
  const orgs = state.overview?.organizations || [];

  const cf = $("org-cause-filter");
  const curCf = cf.value;
  cf.replaceChildren(new Option("All Causes", ""), new Option("Unassigned", "unassigned"));
  for (const c of causes) cf.append(new Option(c.name, c.id));
  cf.value = curCf;

  const orgCause = $("org-ed-cause");
  orgCause.replaceChildren(new Option("— Unassigned —", ""));
  for (const c of causes) orgCause.append(new Option(c.name, c.id));

  const dl = $("orgs-datalist");
  dl.replaceChildren();
  for (const o of orgs) {
    const opt = document.createElement("option");
    opt.value = o.name;
    dl.append(opt);
  }
}

// ── Multi-File Schwab CSV Dropzone Preview & Commit ──────────────────────────

async function previewCsvFiles(fileList, columnMap = null) {
  const files = Array.from(fileList || []).filter((f) => f && f.size > 0);
  if (!files.length) return;
  state.pendingImportFiles = files;
  const fd = new FormData();
  for (const f of files) fd.append("files", f);
  if (columnMap) fd.append("column_map", JSON.stringify(columnMap));

  const host = $("import-preview-host");
  host.hidden = false;
  host.innerHTML = `<p class="muted">Inspecting ${files.length} CSV file(s) locally…</p>`;
  try {
    const res = await apiFetch("/api/import/preview", { method: "POST", body: fd });
    state.pendingImportPreviews = res.files || [];
    renderImportPreview();
  } catch (err) {
    host.innerHTML = `<p class="text-danger">${escapeHtml(err.message)}</p>`;
  }
}

function renderImportPreview() {
  const host = $("import-preview-host");
  host.replaceChildren();
  const previews = state.pendingImportPreviews;
  if (!previews.length) {
    host.hidden = true;
    return;
  }
  host.hidden = false;

  const stack = document.createElement("div");
  stack.style.cssText = "display:flex;flex-direction:column;gap:0.65rem;";
  let anyCommitable = false;

  previews.forEach((p) => {
    const card = document.createElement("div");
    card.className = "preview-file-card";

    if (p.error) {
      card.innerHTML = `<div class="strong">${escapeHtml(p.filename)}</div><div class="text-danger">${escapeHtml(p.error)}</div>`;
      stack.append(card);
      return;
    }

    const fmtBadge = `<span class="pill pill-accent">${escapeHtml(p.detected_format)}</span>`;
    const stats = [];
    if (p.new_grants_count || p.duplicate_grants_count) {
      stats.push(`${p.new_grants_count} new grant(s) (${p.duplicate_grants_count} dup skipped)`);
    }
    if (p.backfill_dates_count) {
      stats.push(`${p.backfill_dates_count} exact date(s) will backfill existing DAF rows`);
    }
    if (p.new_contributions_count || p.duplicate_contributions_count) {
      stats.push(`${p.new_contributions_count} new contribution(s) (${p.duplicate_contributions_count} dup skipped)`);
    }
    if (p.checkpoint) {
      stats.push(`DAF balance snapshot ${fmtExactUsd(p.checkpoint.balance_usd)} as of ${p.checkpoint.as_of_date}`);
    }
    if (!p.needs_mapping && (p.new_grants_count > 0 || p.new_contributions_count > 0 || p.backfill_dates_count > 0 || p.checkpoint)) {
      anyCommitable = true;
    }

    const header = document.createElement("div");
    header.className = "row-inline";
    header.innerHTML = `<strong>${escapeHtml(p.filename)}</strong> ${fmtBadge} <span class="meta-inline">${escapeHtml(stats.join(" · ") || "No new rows detected")}</span>`;
    card.append(header);

    if (p.discovered_orgs?.length) {
      const orgsDiv = document.createElement("div");
      orgsDiv.className = "meta-inline";
      orgsDiv.textContent = `New organizations discovered (${p.discovered_orgs.length}): ${p.discovered_orgs.slice(0, 8).join(", ")}${p.discovered_orgs.length > 8 ? "…" : ""}`;
      card.append(orgsDiv);
    }

    for (const w of p.warnings || []) {
      const wd = document.createElement("div");
      wd.className = "meta-inline text-warm";
      wd.textContent = w;
      card.append(wd);
    }

    // Fallback interactive column mapper when dialect is unrecognized
    if (p.needs_mapping && p.headers?.length) {
      const mapWrap = document.createElement("div");
      mapWrap.className = "form-grid";
      const makeSel = (labelTxt, idKey) => {
        const f = document.createElement("div");
        f.className = "field";
        const l = document.createElement("label");
        l.textContent = labelTxt;
        const s = document.createElement("select");
        s.dataset.mapKey = idKey;
        s.append(new Option("— Skip —", ""));
        for (const h of p.headers) s.append(new Option(h, h));
        f.append(l, s);
        return f;
      };
      mapWrap.append(
        makeSel("Date Column", "date"),
        makeSel("Charity / Organization Column", "organization"),
        makeSel("Amount Column", "amount"),
        makeSel("EIN Column (optional)", "ein"),
      );
      const applyMapBtn = document.createElement("button");
      applyMapBtn.type = "button";
      applyMapBtn.className = "btn btn-sm";
      applyMapBtn.textContent = "Preview with Column Map";
      applyMapBtn.addEventListener("click", () => {
        const cmap = { entry_kind: "grant" };
        mapWrap.querySelectorAll("select").forEach((s) => {
          if (s.value) cmap[s.dataset.mapKey] = s.value;
        });
        previewCsvFiles(state.pendingImportFiles, cmap);
      });
      card.append(mapWrap, applyMapBtn);
    }

    stack.append(card);
  });

  const bar = document.createElement("div");
  bar.className = "row-inline";
  bar.style.justifyContent = "flex-end";

  const cancelBtn = document.createElement("button");
  cancelBtn.type = "button";
  cancelBtn.className = "btn btn-sm";
  cancelBtn.textContent = "Cancel";
  cancelBtn.addEventListener("click", () => {
    state.pendingImportFiles = [];
    state.pendingImportPreviews = [];
    host.hidden = true;
    $("csv-file-input").value = "";
  });

  const commitBtn = document.createElement("button");
  commitBtn.type = "button";
  commitBtn.className = "btn btn-primary btn-sm";
  commitBtn.textContent = "Import Selected Files";
  commitBtn.disabled = !anyCommitable;
  commitBtn.addEventListener("click", async () => {
    commitBtn.disabled = true;
    commitBtn.textContent = "Importing…";
    try {
      const fd = new FormData();
      for (const f of state.pendingImportFiles) fd.append("files", f);
      const res = await apiFetch("/api/import/commit", { method: "POST", body: fd });
      const totG = (res.files || []).reduce((s, r) => s + (r.grants_inserted || 0), 0);
      const totC = (res.files || []).reduce((s, r) => s + (r.contributions_inserted || 0), 0);
      const totBf = (res.files || []).reduce((s, r) => s + (r.dates_backfilled || 0), 0);
      const ckptCnt = (res.files || []).filter((r) => r.checkpoint_saved).length;
      const parts = [];
      if (totG) parts.push(`${totG} grant(s)`);
      if (totC) parts.push(`${totC} contribution(s)`);
      if (totBf) parts.push(`${totBf} date(s) backfilled`);
      if (ckptCnt) parts.push(`${ckptCnt} balance snapshot`);
      showToast({ message: `Imported ${parts.join(", ") || "files"} successfully.` });
      state.pendingImportFiles = [];
      state.pendingImportPreviews = [];
      host.hidden = true;
      $("csv-file-input").value = "";
      await refreshAll();
    } catch (err) {
      showToast({ message: err.message, tone: "danger" });
      commitBtn.disabled = false;
      commitBtn.textContent = "Import Selected Files";
    }
  });

  bar.append(cancelBtn, commitBtn);
  stack.append(bar);
  host.append(stack);
}

// ── Organization Detail Modal, ProPublica 990 Lookup & Audits ────────────────

async function openOrgModal(orgId) {
  state.activeOrgId = orgId;
  const org = await apiFetch(`/api/orgs/${orgId}`);
  populateOrgModal(org);
  openModal($("org-modal"));
}

function populateOrgModal(org) {
  $("org-modal-title").textContent = org.name;
  const loc = [org.city, org.state].filter(Boolean).join(", ");
  $("org-modal-sub").textContent = [
    org.ein_formatted ? `EIN ${org.ein_formatted}` : "No EIN linked yet",
    loc,
    org.ntee_code ? `NTEE ${org.ntee_code}` : "",
    `${(org.grants || []).length} grant(s) logged`,
  ].filter(Boolean).join(" · ");

  $("org-ed-name").value = org.name || "";
  $("org-ed-ein").value = org.ein_formatted || org.ein || "";
  $("org-ed-cause").value = org.cause_bucket_id || "";
  $("org-ed-status").value = org.status || "active";
  $("org-ed-website").value = org.website || "";
  $("propublica-picker").hidden = true;

  // 990 summary & mini chart
  const latest = org.latest_990;
  const pdfLink = $("org-990-pdf-link");
  if (latest) {
    const parts = [
      `FY${latest.tax_year} Form ${latest.form_type}`,
      `Rev ${fmtCompactUsd(latest.total_revenue_usd)}`,
      `Exp ${fmtCompactUsd(latest.total_expenses_usd)}`,
      `Net Assets ${fmtCompactUsd(latest.net_assets_end_usd)}`,
    ];
    if (latest.months_reserves !== null && latest.months_reserves !== undefined) {
      parts.push(`${latest.months_reserves} mo reserves`);
    }
    $("org-990-summary").textContent = parts.join(" · ");
    if (latest.pdf_url) {
      pdfLink.href = latest.pdf_url;
      pdfLink.hidden = false;
    } else {
      pdfLink.hidden = true;
    }
  } else {
    $("org-990-summary").textContent = "Not synced yet. Search ProPublica or enter a 9-digit EIN and click Fetch 990.";
    pdfLink.hidden = true;
  }
  renderOrg990MiniChart($("org-990-chart-host"), org.filings_990 || []);

  // Pre-fill latest audit values if present
  const la = org.latest_audit || {};
  $("audit-verdict").value = org.verdict && org.verdict !== "unreviewed" ? org.verdict : "keep";
  $("audit-evidence").value = la.score_evidence ?? "";
  $("audit-cost-eff").value = la.score_cost_effectiveness ?? "";
  $("audit-room").value = la.score_room_for_funding ?? "";
  $("audit-transparency").value = la.score_transparency ?? "";
  $("audit-alignment").value = la.score_alignment ?? "";
  $("audit-rationale").value = la.rationale_md || org.summary_notes || "";

  // Uploaded PDFs
  const docsHost = $("org-docs-list");
  docsHost.replaceChildren();
  const docs = org.documents || [];
  if (!docs.length) {
    docsHost.textContent = "No annual reports or 990 PDFs uploaded yet.";
  } else {
    for (const d of docs) {
      const row = document.createElement("div");
      row.className = "holding-row";
      const left = document.createElement("span");
      left.textContent = `${d.filename} (${Math.round((d.text_length || 0) / 1000)}k chars extracted)`;
      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn-icon";
      delBtn.setAttribute("aria-label", `Delete document ${d.filename}`);
      delBtn.textContent = "×";
      delBtn.addEventListener("click", async () => {
        await apiFetch(`/api/orgs/${org.id}/documents/${d.id}`, { method: "DELETE" });
        const refreshed = await apiFetch(`/api/orgs/${org.id}`);
        populateOrgModal(refreshed);
      });
      row.append(left, delBtn);
      docsHost.append(row);
    }
  }

  // Prior audit log
  const histHost = $("org-audit-history");
  histHost.replaceChildren();
  if ((org.audits || []).length) {
    const h = document.createElement("div");
    h.className = "meta-inline strong";
    h.style.marginBottom = "0.35rem";
    h.textContent = "Previous Audits";
    histHost.append(h);
    for (const a of org.audits.slice(0, 5)) {
      const card = document.createElement("div");
      card.className = "preview-file-card";
      card.style.marginBottom = "0.4rem";
      card.innerHTML = `
        <div class="row-inline">
          <span class="pill ${verdictPillClass(a.verdict)}">${verdictLabel(a.verdict)}</span>
          <span class="meta-inline num">${escapeHtml(a.reviewed_at)} · by ${escapeHtml(a.created_by)}</span>
        </div>
        <div style="font-size:0.84rem;">${escapeHtml(a.rationale_md || "")}</div>
      `;
      histHost.append(card);
    }
  }
}

async function enrichSingleOrg(orgId, btn = null, explicitEin = "") {
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Fetching…";
  }
  try {
    const res = await apiFetch(`/api/orgs/${orgId}/enrich-990`, {
      method: "POST",
      body: { ein: explicitEin, force_refresh: Boolean(explicitEin) },
    });
    if (res.needs_selection && res.candidates?.length) {
      await openOrgModal(orgId);
      renderProPublicaPicker(res.candidates, orgId);
      showToast({ message: "Multiple ProPublica matches found — pick the right entity in the dialog." });
    } else {
      showToast({ message: res.cached ? "Form 990 data already up to date." : "Synced Form 990 financials from ProPublica." });
      await refreshAll();
      if ($("org-modal").open && state.activeOrgId === orgId) {
        const refreshed = await apiFetch(`/api/orgs/${orgId}`);
        populateOrgModal(refreshed);
      }
    }
  } catch (err) {
    showToast({ message: err.message, tone: "danger" });
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = "Fetch 990";
    }
  }
}

function renderProPublicaPicker(candidates, orgId) {
  const box = $("propublica-picker");
  box.replaceChildren();
  box.hidden = false;
  const head = document.createElement("div");
  head.className = "strong";
  head.textContent = "Select Matching 501(c)(3) Entity:";
  box.append(head);
  for (const c of candidates) {
    const row = document.createElement("div");
    row.className = "holding-row";
    const info = document.createElement("div");
    info.innerHTML = `<div class="strong">${escapeHtml(c.name)}</div><div class="meta-inline num">EIN ${escapeHtml(c.ein_formatted)} · ${escapeHtml([c.city, c.state].filter(Boolean).join(", "))}${c.ntee_code ? ` · NTEE ${escapeHtml(c.ntee_code)}` : ""}</div>`;
    const pickBtn = document.createElement("button");
    pickBtn.type = "button";
    pickBtn.className = "btn btn-primary btn-sm";
    pickBtn.textContent = "Link & Fetch 990";
    pickBtn.addEventListener("click", () => enrichSingleOrg(orgId, pickBtn, c.ein));
    row.append(info, pickBtn);
    box.append(row);
  }
}

function promptOrgAiAudit(org) {
  const prompt = `Please conduct a thorough effectiveness audit of **${org.name}** (org_id: \`${org.id}\`${org.ein_formatted ? `, EIN ${org.ein_formatted}` : ""}). Check its Form 990 financials & reserve runway, research independent evaluations (GiveWell, Giving What We Can, Charity Navigator, recent news/annual reports), compare it against 2–3 high-leverage alternatives in the same cause area, and emit a \`giving-proposal\` to save the 5-axis scorecard and verdict (plus any candidate alternatives if warranted).`;
  openAdvisorWithPrompt(prompt, { selected_org_id: org.id });
}

// ── Grant / Contribution / Checkpoint / Slate Modals ─────────────────────────

function openGrantModal(grant = null) {
  state.editingGrantId = grant?.id || "";
  $("grant-modal-title").textContent = grant ? "Edit Grant" : "Record Grant";
  $("gr-org-name").value = grant?.org_name || "";
  $("gr-org-name").disabled = Boolean(grant);
  $("gr-date").value = grant?.grant_date || new Date().toISOString().slice(0, 10);
  $("gr-amount").value = grant?.amount_usd ?? "";
  $("gr-channel").value = grant?.channel || "daf";
  $("gr-status").value = grant?.status || "approved";
  $("gr-designation").value = grant?.designation || "";
  $("gr-memo").value = grant?.memo || "";
  openModal($("grant-modal"));
}

function openContribModal(contrib = null) {
  state.editingContribId = contrib?.id || "";
  $("contrib-modal-title").textContent = contrib ? "Edit DAF Contribution" : "Log DAF Contribution";
  $("cn-date").value = contrib?.contrib_date || new Date().toISOString().slice(0, 10);
  $("cn-asset-kind").value = contrib?.asset_kind || "stock";
  $("cn-symbol").value = contrib?.symbol || "";
  $("cn-shares").value = contrib?.shares ?? "";
  $("cn-fmv").value = contrib?.fmv_usd ?? "";
  $("cn-basis").value = contrib?.cost_basis_usd ?? "";
  $("cn-memo").value = contrib?.memo || "";
  openModal($("contrib-modal"));
}

function openSlateModal(slate = null) {
  state.editingSlateId = slate?.id || "";
  $("slate-modal-title").textContent = slate ? "Edit Grant Slate" : "Draft Grant Slate";
  $("sl-title").value = slate?.title || "";
  $("sl-budget").value = slate?.target_budget_usd || "";
  $("sl-notes").value = slate?.notes || "";
  const host = $("sl-items-host");
  host.replaceChildren();
  const items = slate?.items?.length ? slate.items : [{ org_id: "", amount_usd: "", designation: "", rationale: "" }];
  for (const it of items) appendSlateItemRow(host, it);
  openModal($("slate-modal"));
}

function appendSlateItemRow(host, item = {}) {
  const row = document.createElement("div");
  row.className = "preview-file-card slate-item-row";
  const top = document.createElement("div");
  top.className = "slate-item-top";

  const orgSel = document.createElement("select");
  orgSel.className = "sl-org";
  orgSel.append(new Option("Select organization…", ""));
  for (const o of state.overview?.organizations || []) {
    orgSel.append(new Option(o.name, o.id));
  }
  orgSel.value = item.org_id || "";

  const amtIn = applyNoAutofill(document.createElement("input"));
  amtIn.type = "number";
  amtIn.min = "1";
  amtIn.step = "1";
  amtIn.placeholder = "Amount ($)";
  amtIn.className = "sl-amt num";
  amtIn.value = item.amount_usd ?? "";

  const rmBtn = document.createElement("button");
  rmBtn.type = "button";
  rmBtn.className = "btn-icon";
  rmBtn.setAttribute("aria-label", "Remove slate item");
  rmBtn.textContent = "×";
  rmBtn.addEventListener("click", () => row.remove());

  top.append(orgSel, amtIn, rmBtn);

  const ratIn = applyNoAutofill(document.createElement("input"));
  ratIn.type = "text";
  ratIn.placeholder = "Rationale / designation (optional)";
  ratIn.className = "sl-rat";
  ratIn.value = item.rationale || item.designation || "";

  row.append(top, ratIn);
  host.append(row);
}

// ── AI Giving Advisor Split-Pane, Zero-Leak Streaming & Proposals ────────────

function sanitizeStreamingProposals(rawText, fenceTag = PROPS_FENCE, { isFinal = false } = {}) {
  const text = String(rawText || "");
  const esc = fenceTag.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const completeRe = new RegExp(`\`\`\`${esc}(?:[ \\t]*(?:\\r?\\n|\\{))[\\s\\S]*?\`\`\``, "gi");
  const openRe = new RegExp(`\`\`\`${esc}(?:[ \\t]*(?:\\r?\\n|\\{|$))`, "i");
  const marker = `\`\`\`${fenceTag}`.toLowerCase();

  let building = false;
  const malformed = [];

  let cleaned = text.replace(completeRe, (match) => {
    if (isFinal) malformed.push(match);
    else building = true;
    return "";
  });

  const openM = cleaned.match(openRe);
  if (openM && openM.index !== undefined) {
    if (isFinal) malformed.push(cleaned.slice(openM.index));
    else building = true;
    cleaned = cleaned.slice(0, openM.index);
  } else if (!isFinal) {
    const low = cleaned.toLowerCase();
    const maxLen = Math.min(marker.length, cleaned.length);
    for (let k = maxLen; k >= 1; k -= 1) {
      if (marker.startsWith(low.slice(-k))) {
        cleaned = cleaned.slice(0, cleaned.length - k);
        if (k >= 6) building = true;
        break;
      }
    }
  }
  return { cleanText: cleaned.trimEnd(), buildingProposal: building, malformed };
}

function setAdvisorOpen(open, { persist = true } = {}) {
  state.advisorOpen = Boolean(open);
  const layout = $("workspace-layout");
  layout.classList.toggle("advisor-collapsed", !state.advisorOpen);
  $("toggle-advisor-btn").setAttribute("aria-expanded", String(state.advisorOpen));
  const mobBtn = $("suite-advisor-btn");
  if (mobBtn) mobBtn.setAttribute("aria-expanded", String(state.advisorOpen));
  $("advisor-scrim").hidden = !(state.advisorOpen && mobileMedia.matches);
  if (persist && !mobileMedia.matches) lsSet("advisorOpen", state.advisorOpen ? "1" : "0");
  if (state.advisorOpen) {
    ensureAdvisorThreadsLoaded();
  }
}

function restoreAdvisorState() {
  const savedW = Number(lsGet("advisorWidthPx", "0"));
  if (savedW >= 340) {
    $("workspace-layout").style.setProperty("--advisor-width", `${savedW}px`);
  }
  const savedOpen = lsGet("advisorOpen", "0") === "1";
  setAdvisorOpen(!mobileMedia.matches && savedOpen, { persist: false });
}

function wireAdvisorResizer() {
  const resizer = $("advisor-resizer");
  const layout = $("workspace-layout");
  if (!resizer || !layout) return;

  const clampWidth = (px) => {
    const W = window.innerWidth;
    const maxW = Math.max(460, Math.min(Math.floor(0.72 * W), W - 360));
    return Math.max(340, Math.min(maxW, Math.round(px)));
  };

  let dragging = false;
  resizer.addEventListener("pointerdown", (e) => {
    dragging = true;
    resizer.classList.add("dragging");
    resizer.setPointerCapture(e.pointerId);
  });
  resizer.addEventListener("pointermove", (e) => {
    if (!dragging) return;
    const next = clampWidth(e.clientX);
    layout.style.setProperty("--advisor-width", `${next}px`);
    lsSet("advisorWidthPx", next);
  });
  const endDrag = (e) => {
    if (!dragging) return;
    dragging = false;
    resizer.classList.remove("dragging");
    try {
      resizer.releasePointerCapture(e.pointerId);
    } catch {
      // ignore
    }
  };
  resizer.addEventListener("pointerup", endDrag);
  resizer.addEventListener("pointercancel", endDrag);
  resizer.addEventListener("dblclick", () => {
    layout.style.removeProperty("--advisor-width");
    lsSet("advisorWidthPx", "0");
  });
  resizer.addEventListener("keydown", (e) => {
    const cur = $("advisor-pane").getBoundingClientRect().width || 480;
    if (e.key === "ArrowLeft") {
      e.preventDefault();
      const n = clampWidth(cur - 28);
      layout.style.setProperty("--advisor-width", `${n}px`);
      lsSet("advisorWidthPx", n);
    } else if (e.key === "ArrowRight") {
      e.preventDefault();
      const n = clampWidth(cur + 28);
      layout.style.setProperty("--advisor-width", `${n}px`);
      lsSet("advisorWidthPx", n);
    } else if (e.key === "Home") {
      e.preventDefault();
      const n = clampWidth(340);
      layout.style.setProperty("--advisor-width", `${n}px`);
      lsSet("advisorWidthPx", n);
    } else if (e.key === "End") {
      e.preventDefault();
      const n = clampWidth(9999);
      layout.style.setProperty("--advisor-width", `${n}px`);
      lsSet("advisorWidthPx", n);
    }
  });
}

async function ensureAdvisorThreadsLoaded() {
  if (_advisorThreadsInFlight) return _advisorThreadsInFlight;
  _advisorThreadsInFlight = (async () => {
    const threads = await apiFetch("/api/advisor/threads");
    state.advisorThreads = threads;
    if (!threads.length) {
      const created = await apiFetch("/api/advisor/threads", { method: "POST", body: { title: "New Giving Audit" } });
      state.advisorThreads = [created];
    }
    if (!state.activeThreadId || !state.advisorThreads.some((t) => t.id === state.activeThreadId)) {
      state.activeThreadId = state.advisorThreads[0].id;
    }
    renderThreadSelect();
    await loadActiveThread();
  })().finally(() => {
    _advisorThreadsInFlight = null;
  });
  return _advisorThreadsInFlight;
}

function renderThreadSelect() {
  const sel = $("chat-thread-select");
  sel.replaceChildren();
  for (const t of state.advisorThreads) {
    sel.append(new Option(t.title || "Untitled Audit", t.id));
  }
  sel.value = state.activeThreadId;
  $("chat-delete-thread-btn").hidden = state.advisorThreads.length <= 1;
}

async function loadActiveThread() {
  if (!state.activeThreadId) return;
  state.activeThread = await apiFetch(`/api/advisor/threads/${state.activeThreadId}`);
  renderAdvisorMessages();
}

function renderAdvisorMessages() {
  const host = $("advisor-messages");
  host.replaceChildren();
  const msgs = state.activeThread?.messages || [];

  if (!msgs.length) {
    const empty = document.createElement("div");
    empty.className = "advisor-empty";
    empty.innerHTML = `<p class="muted" style="font-size:0.86rem;">Your sandboxed Giving Advisor can search GiveWell, Charity Navigator, and news, inspect your cached Form 990s &amp; uploaded annual reports, and propose 1-click audits or grant slates.</p>`;
    const qp = document.createElement("div");
    qp.className = "quick-prompts";
    for (const p of QUICK_PROMPTS) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "quick-prompt-btn";
      btn.textContent = p;
      btn.addEventListener("click", () => sendAdvisorMessage(p));
      qp.append(btn);
    }
    empty.append(qp);
    host.append(empty);
    return;
  }

  for (const m of msgs) {
    host.append(buildMessageNode(m));
  }
  host.scrollTop = host.scrollHeight;
}

function buildMessageNode(m) {
  const wrap = document.createElement("div");
  wrap.className = `msg ${m.role === "user" ? "msg-user" : "msg-assistant"}`;

  if (m.role === "user") {
    wrap.textContent = m.content;
    return wrap;
  }

  if ((m.tool_steps || []).length) {
    const det = document.createElement("details");
    det.className = "tool-steps-details";
    const sum = document.createElement("summary");
    sum.textContent = `${m.tool_steps.length} research / analysis step(s)`;
    const ul = document.createElement("ul");
    ul.className = "tool-steps-list";
    for (const st of m.tool_steps) {
      const li = document.createElement("li");
      li.textContent = `${st.tool}${st.detail ? `: ${st.detail}` : ""}`;
      ul.append(li);
    }
    det.append(sum, ul);
    wrap.append(det);
  }

  const { cleanText, malformed } = sanitizeStreamingProposals(m.content, PROPS_FENCE, { isFinal: true });
  const body = document.createElement("div");
  body.className = "msg-body";
  renderMarkdown(body, cleanText);
  wrap.append(body);

  if (malformed.length) {
    const det = document.createElement("details");
    det.className = "proposal-malformed";
    const sum = document.createElement("summary");
    sum.textContent = "Unparsed proposal block (click to inspect)";
    const pre = document.createElement("pre");
    pre.textContent = malformed.join("\n\n");
    det.append(sum, pre);
    wrap.append(det);
  }

  if ((m.proposals || []).length) {
    wrap.append(buildProposalsStack(m.proposals));
  }

  const foot = document.createElement("div");
  foot.className = "msg-foot";
  const left = document.createElement("span");
  left.textContent = m.model || "AI Advisor";
  const right = document.createElement("div");
  right.className = "row-inline";
  const cpBtn = document.createElement("button");
  cpBtn.type = "button";
  cpBtn.className = "btn btn-ghost btn-sm";
  cpBtn.textContent = "Copy";
  cpBtn.addEventListener("click", async () => {
    await navigator.clipboard?.writeText?.(cleanText).catch(() => {});
    cpBtn.textContent = "Copied ✓";
    window.setTimeout(() => {
      cpBtn.textContent = "Copy";
    }, 1500);
  });
  const retryBtn = document.createElement("button");
  retryBtn.type = "button";
  retryBtn.className = "btn btn-ghost btn-sm";
  retryBtn.textContent = "Retry";
  retryBtn.addEventListener("click", () => {
    const prevUser = [...(state.activeThread?.messages || [])].reverse().find((x) => x.role === "user");
    if (prevUser) sendAdvisorMessage(prevUser.content);
  });
  right.append(cpBtn, retryBtn);
  foot.append(left, right);
  wrap.append(foot);

  return wrap;
}

function buildProposalsStack(proposals) {
  const stack = document.createElement("div");
  stack.className = "proposals-stack";

  const pending = proposals.filter((p) => p.status === "pending");
  if (pending.length > 1) {
    const bulk = document.createElement("div");
    bulk.className = "row-inline";
    const applyAll = document.createElement("button");
    applyAll.type = "button";
    applyAll.className = "btn btn-primary btn-sm";
    applyAll.textContent = `Apply All (${pending.length})`;
    applyAll.addEventListener("click", async () => {
      applyAll.disabled = true;
      for (const p of pending) {
        await apiFetch(`/api/advisor/proposals/${p.id}/apply`, { method: "POST" }).catch(() => {});
      }
      showToast({ message: `Applied ${pending.length} proposals.` });
      await Promise.all([refreshAll(), loadActiveThread()]);
    });
    const dismissAll = document.createElement("button");
    dismissAll.type = "button";
    dismissAll.className = "btn btn-sm";
    dismissAll.textContent = "Dismiss All";
    dismissAll.addEventListener("click", async () => {
      for (const p of pending) {
        await apiFetch(`/api/advisor/proposals/${p.id}/dismiss`, { method: "POST" }).catch(() => {});
      }
      await loadActiveThread();
    });
    bulk.append(applyAll, dismissAll);
    stack.append(bulk);
  }

  for (const p of proposals) {
    const card = document.createElement("div");
    card.className = "proposal-card";
    const title = document.createElement("div");
    title.className = "row-inline";
    title.innerHTML = `<strong>${escapeHtml(p.title)}</strong> <span class="badge">${escapeHtml(p.proposal_type.replace(/_/g, " "))}</span>`;
    const sum = document.createElement("div");
    sum.className = "meta-inline";
    sum.textContent = p.summary || "";
    card.append(title, sum);

    if (p.status === "applied") {
      const done = document.createElement("div");
      done.className = "meta-inline text-ok";
      done.textContent = `✓ ${p.result_note || "Applied"}`;
      card.append(done);
    } else if (p.status === "dismissed") {
      const dis = document.createElement("div");
      dis.className = "meta-inline";
      dis.textContent = "Dismissed";
      card.append(dis);
    } else {
      const acts = document.createElement("div");
      acts.className = "proposal-actions";
      const appBtn = document.createElement("button");
      appBtn.type = "button";
      appBtn.className = "btn btn-primary btn-sm";
      appBtn.textContent = "Apply";
      appBtn.addEventListener("click", async () => {
        appBtn.disabled = true;
        try {
          const res = await apiFetch(`/api/advisor/proposals/${p.id}/apply`, { method: "POST" });
          showToast({ message: res.note || "Proposal applied." });
          await Promise.all([refreshAll(), loadActiveThread()]);
        } catch (err) {
          showToast({ message: err.message, tone: "danger" });
          appBtn.disabled = false;
        }
      });
      const disBtn = document.createElement("button");
      disBtn.type = "button";
      disBtn.className = "btn btn-sm";
      disBtn.textContent = "Dismiss";
      disBtn.addEventListener("click", async () => {
        await apiFetch(`/api/advisor/proposals/${p.id}/dismiss`, { method: "POST" });
        await loadActiveThread();
      });
      acts.append(appBtn, disBtn);
      card.append(acts);
    }
    stack.append(card);
  }
  return stack;
}

async function openAdvisorWithPrompt(promptText, extraCtx = {}) {
  setAdvisorOpen(true);
  await ensureAdvisorThreadsLoaded();
  if ($("org-modal").open) $("org-modal").close();
  await sendAdvisorMessage(promptText, extraCtx);
}

async function sendAdvisorMessage(messageText, extraCtx = {}) {
  const msg = String(messageText || "").trim();
  if (!msg || state.streaming) return;
  await ensureAdvisorThreadsLoaded();
  if (!state.activeThreadId) return;

  state.streaming = true;
  _userScrolledUp = false;
  _lastUserPrompt = msg;
  $("chat-send-btn").disabled = true;
  $("chat-cancel-btn").hidden = false;
  $("advisor-input").value = "";

  const host = $("advisor-messages");
  const emptyEl = host.querySelector(".advisor-empty");
  if (emptyEl) emptyEl.remove();

  // Append user bubble + single live assistant bubble
  const userBubble = document.createElement("div");
  userBubble.className = "msg msg-user";
  userBubble.textContent = msg;
  host.append(userBubble);

  const liveWrap = document.createElement("div");
  liveWrap.className = "msg msg-assistant";
  const activity = document.createElement("div");
  activity.className = "chat-live-activity num";
  activity.textContent = "Starting sandboxed advisor… 0s";
  const stepsDet = document.createElement("details");
  stepsDet.className = "tool-steps-details";
  stepsDet.hidden = true;
  stepsDet.open = true;
  const stepsSum = document.createElement("summary");
  stepsSum.textContent = "Researching…";
  const stepsUl = document.createElement("ul");
  stepsUl.className = "tool-steps-list";
  stepsDet.append(stepsSum, stepsUl);

  const bodyEl = document.createElement("div");
  bodyEl.className = "msg-body";
  const pendingCard = document.createElement("div");
  pendingCard.className = "proposal-card proposal-pending";
  pendingCard.hidden = true;
  pendingCard.textContent = "Preparing 1-click proposal…";

  liveWrap.append(activity, stepsDet, bodyEl, pendingCard);
  host.append(liveWrap);
  host.scrollTop = host.scrollHeight;

  const startedAt = Date.now();
  let stepCount = 0;
  let lastPendingKey = "";
  let latestRaw = "";
  let renderTimer = null;

  const tickTimer = window.setInterval(() => {
    const sec = Math.floor((Date.now() - startedAt) / 1000);
    activity.textContent = stepCount > 0 ? `Researching & analyzing (${stepCount} step${stepCount === 1 ? "" : "s"})… ${sec}s` : `Thinking… ${sec}s`;
  }, 1000);

  const flushLiveRender = () => {
    renderTimer = null;
    const { cleanText, buildingProposal } = sanitizeStreamingProposals(latestRaw, PROPS_FENCE, { isFinal: false });
    if (cleanText) {
      stepsDet.open = false;
      renderMarkdown(bodyEl, cleanText);
    }
    if (buildingProposal) {
      pendingCard.hidden = false;
      if (!lastPendingKey) {
        lastPendingKey = "building";
        pendingCard.textContent = "Preparing 1-click proposal…";
      }
    } else {
      pendingCard.hidden = true;
      lastPendingKey = "";
    }
    if (!_userScrolledUp) host.scrollTop = host.scrollHeight;
  };

  try {
    const resp = await fetch(`/api/advisor/threads/${state.activeThreadId}/messages`, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        message: msg,
        timeframe: state.timeframe,
        year: state.year ? Number(state.year) : null,
        channel: state.channel,
        custom_from: state.customFrom,
        custom_to: state.customTo,
        client_context: { active_tab: state.activeTab, ...extraCtx },
      }),
    });
    if (!resp.ok) {
      const errData = await resp.json().catch(() => ({}));
      throw new Error(errData.detail || `Advisor error (${resp.status})`);
    }
    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let currentEvent = "message";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n");
      buffer = lines.pop() || "";

      for (const rawLine of lines) {
        const line = rawLine.trimEnd();
        if (line.startsWith("event:")) {
          currentEvent = line.slice(6).trim();
        } else if (line.startsWith("data:")) {
          let payload = {};
          try {
            payload = JSON.parse(line.slice(5).trim());
          } catch {
            continue;
          }
          if (currentEvent === "delta") {
            latestRaw = payload.content || "";
            if (!renderTimer) renderTimer = window.setTimeout(flushLiveRender, 65);
          } else if (currentEvent === "proposal_building") {
            pendingCard.hidden = false;
            const titles = (payload.titles || []).filter(Boolean);
            const key = `${payload.count}:${titles.join("|")}`;
            if (key !== lastPendingKey) {
              lastPendingKey = key;
              pendingCard.textContent = titles.length
                ? `Preparing proposal: ${titles.join(" · ")}…`
                : `Preparing ${payload.count || 1} proposal(s)…`;
            }
          } else if (currentEvent === "step") {
            stepCount += 1;
            stepsDet.hidden = false;
            stepsSum.textContent = `${stepCount} tool step(s)`;
            const li = document.createElement("li");
            li.textContent = `${payload.tool}${payload.detail ? `: ${payload.detail}` : ""}`;
            stepsUl.append(li);
          } else if (currentEvent === "error") {
            throw new Error(payload.error || "Advisor turn failed.");
          } else if (currentEvent === "done") {
            window.clearTimeout(renderTimer);
            await ensureAdvisorThreadsLoaded();
          }
        }
      }
    }
  } catch (err) {
    liveWrap.innerHTML = `<div class="text-danger">${escapeHtml(err.message)}</div>`;
    const rBtn = document.createElement("button");
    rBtn.type = "button";
    rBtn.className = "btn btn-sm";
    rBtn.textContent = "Retry";
    rBtn.addEventListener("click", () => sendAdvisorMessage(_lastUserPrompt, extraCtx));
    liveWrap.append(rBtn);
  } finally {
    window.clearInterval(tickTimer);
    window.clearTimeout(renderTimer);
    state.streaming = false;
    $("chat-send-btn").disabled = false;
    $("chat-cancel-btn").hidden = true;
    $("advisor-status").textContent = "";
  }
}

function escapeHtml(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

// ── Event Wiring & Bootstrap ─────────────────────────────────────────────────

function wireEvents() {
  // Dialog Safari backdrop fallbacks & close-button helpers
  document.querySelectorAll("dialog.modal-dialog").forEach((dlg) => {
    attachSafariDialogBackdropFallback(dlg);
    dlg.addEventListener("close", () => {
      dlg.returnValue = "";
      flushDeferredToasts();
    });
  });
  document.querySelectorAll(".modal-close-x").forEach((btn) => {
    btn.addEventListener("click", () => btn.closest("dialog")?.close());
  });

  wirePopoverPositionFallback("suite-switcher-btn", "suite-switcher-popover");
  wirePopoverPositionFallback("shortcuts-btn", "shortcuts-popover");
  wireAdvisorResizer();

  // Auto-grow fallback when CSS field-sizing is unsupported
  const advInput = $("advisor-input");
  if (!CSS.supports("field-sizing", "content")) {
    advInput.addEventListener("input", () => {
      advInput.style.height = "auto";
      advInput.style.height = `${Math.min(220, advInput.scrollHeight)}px`;
    });
  }

  // IME-safe Enter to send in Advisor composer
  advInput.addEventListener("keydown", (e) => {
    if (e.isComposing || e.keyCode === 229) return;
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      $("advisor-form").requestSubmit();
    }
  });

  $("advisor-messages").addEventListener("wheel", () => { _userScrolledUp = true; }, { passive: true });
  $("advisor-messages").addEventListener("touchmove", () => { _userScrolledUp = true; }, { passive: true });

  // Auth actions
  $("dev-login-btn").addEventListener("click", async () => {
    try {
      const data = await apiFetch("/api/auth/dev-login", { method: "POST" });
      await onAuthenticated(data);
    } catch (err) {
      $("auth-error").textContent = err.message;
      $("auth-error").hidden = false;
    }
  });

  const doLogout = async () => {
    flushAllPendingDeletes();
    await apiFetch("/api/auth/logout", { method: "POST" }).catch(() => {});
    if (navigator.serviceWorker?.controller) {
      navigator.serviceWorker.controller.postMessage({ type: "CLEAR_USER_CACHES" });
    }
    showAuthGate();
  };
  $("logout-btn").addEventListener("click", doLogout);
  $("suite-logout-btn").addEventListener("click", doLogout);

  // Advisor toggle & controls
  $("toggle-advisor-btn").addEventListener("click", () => setAdvisorOpen(!state.advisorOpen));
  $("suite-advisor-btn").addEventListener("click", () => {
    try { $("suite-switcher-popover").hidePopover?.(); } catch {}
    setAdvisorOpen(!state.advisorOpen);
  });
  $("chat-close-btn").addEventListener("click", () => setAdvisorOpen(false));
  $("advisor-scrim").addEventListener("click", () => setAdvisorOpen(false));
  $("chat-new-btn").addEventListener("click", async () => {
    const created = await apiFetch("/api/advisor/threads", { method: "POST", body: { title: "New Giving Audit" } });
    state.advisorThreads.unshift(created);
    state.activeThreadId = created.id;
    renderThreadSelect();
    await loadActiveThread();
  });
  $("chat-thread-select").addEventListener("change", async (e) => {
    state.activeThreadId = e.target.value;
    await loadActiveThread();
  });
  $("chat-delete-thread-btn").addEventListener("click", async () => {
    if (!state.activeThreadId) return;
    const ok = await confirmAction({
      title: "Delete Thread",
      message: "Delete this AI Advisor conversation thread?",
      confirmLabel: "Delete",
    });
    if (!ok) return;
    await apiFetch(`/api/advisor/threads/${state.activeThreadId}`, { method: "DELETE" });
    state.activeThreadId = "";
    await ensureAdvisorThreadsLoaded();
  });
  $("advisor-form").addEventListener("submit", (e) => {
    e.preventDefault();
    sendAdvisorMessage($("advisor-input").value);
  });
  $("chat-cancel-btn").addEventListener("click", () => {
    apiFetch("/api/advisor/cancel", { method: "POST" }).catch(() => {});
  });

  // Topbar filters
  document.querySelectorAll("#channel-segmented button").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.channel = btn.dataset.channel;
      updateChannelButtons();
      syncHashState();
      refreshAll();
    });
  });
  $("timeframe-select").addEventListener("change", (e) => {
    state.timeframe = e.target.value;
    updateTimeframeInputsVisibility();
    syncHashState();
    if (state.timeframe !== "custom") refreshAll();
  });
  $("year-select").addEventListener("change", (e) => {
    state.year = e.target.value;
    syncHashState();
    refreshAll();
  });
  const onCustomDateChange = () => {
    state.customFrom = $("custom-from-input").value;
    state.customTo = $("custom-to-input").value;
    if (state.customFrom && state.customTo) refreshAll();
  };
  $("custom-from-input").addEventListener("change", onCustomDateChange);
  $("custom-to-input").addEventListener("change", onCustomDateChange);

  // Tabs & Ledger subviews
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });
  document.querySelectorAll("#ledger-subview-segmented button").forEach((btn) => {
    btn.addEventListener("click", () => switchLedgerSubview(btn.dataset.subview));
  });

  // Overview quick buttons
  $("empty-goto-import-btn").addEventListener("click", () => switchTab("ledger"));
  $("empty-seed-sample-btn").addEventListener("click", async () => {
    await apiFetch("/api/sample/seed", { method: "POST" });
    showToast({ message: "Loaded synthetic sample giving portfolio." });
    await refreshAll();
  });
  $("clear-sample-btn").addEventListener("click", async () => {
    const ok = await confirmAction({
      title: "Clear Sample Data",
      message: "Remove all sample organizations, grants, and DAF transfers so you can import your real Schwab history?",
      confirmLabel: "Clear Sample Data",
    });
    if (!ok) return;
    await apiFetch("/api/sample/clear", { method: "POST" });
    showToast({ message: "Cleared sample data." });
    await refreshAll();
  });
  $("rebalance-advisor-btn").addEventListener("click", () =>
    openAdvisorWithPrompt("Draft a DAF grant slate to rebalance my underweight cause buckets and deploy idle DAF balance, using my Giving Thesis and best-rated organizations."),
  );
  $("audit-overdue-advisor-btn").addEventListener("click", () =>
    openAdvisorWithPrompt("Review all flagged, overdue, high-reserve, and unreviewed organizations in my roster. Prioritize which ones I should keep, trim, or replace with higher-leverage alternatives."),
  );

  // Organizations tab controls
  $("org-search-input").addEventListener("input", (e) => {
    state.orgSearch = e.target.value;
    renderOrgsTable();
  });
  $("org-filter-select").addEventListener("change", (e) => {
    state.orgFilter = e.target.value;
    renderOrgsTable();
  });
  $("org-cause-filter").addEventListener("change", (e) => {
    state.orgCauseFilter = e.target.value;
    renderOrgsTable();
  });
  $("auto-assign-causes-btn").addEventListener("click", () =>
    openAdvisorWithPrompt(
      "Review all of my organizations and actual giving history. Propose a clean set of cause buckets and target weights tailored to what I actually donate to (creating any needed buckets and pruning unused defaults via delete_slugs), and assign every unassigned organization to the right cause bucket in a single 1-click update_cause_targets proposal.",
    ),
  );
  $("add-org-btn").addEventListener("click", async () => {
    const created = await apiFetch("/api/orgs", {
      method: "POST",
      body: { name: "New Organization", status: "candidate" },
    });
    await refreshAll();
    await openOrgModal(created.id);
  });
  $("enrich-missing-btn").addEventListener("click", async () => {
    const btn = $("enrich-missing-btn");
    btn.disabled = true;
    btn.textContent = "Enriching 990s…";
    try {
      const res = await apiFetch("/api/orgs/enrich-missing", { method: "POST" });
      const banner = $("enrich-status-banner");
      banner.hidden = false;
      const parts = [];
      if (res.enriched?.length) parts.push(`Synced Form 990s for ${res.enriched.length} org(s): ${res.enriched.join(", ")}.`);
      if (res.needs_review?.length) parts.push(`${res.needs_review.length} org(s) had multiple ProPublica matches — click Inspect to pick the exact EIN.`);
      if (!parts.length) parts.push("All active organizations already have cached 990 filings.");
      banner.innerHTML = `<div class="row-inline" style="justify-content:space-between;"><span>${escapeHtml(parts.join(" "))}</span><button type="button" class="btn-icon" aria-label="Dismiss">✕</button></div>`;
      banner.querySelector("button").addEventListener("click", () => { banner.hidden = true; });
      await refreshAll();
    } catch (err) {
      showToast({ message: err.message, tone: "danger" });
    } finally {
      btn.disabled = false;
      btn.textContent = "Enrich Missing 990s";
    }
  });

  // Org Detail Modal actions
  $("org-modal-close-btn").addEventListener("click", () => $("org-modal").close());
  $("org-modal-done-btn").addEventListener("click", () => $("org-modal").close());
  $("org-modal-ai-audit-btn").addEventListener("click", () => {
    const org = (state.overview?.organizations || []).find((o) => o.id === state.activeOrgId);
    if (org) promptOrgAiAudit(org);
  });
  $("org-profile-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    await apiFetch(`/api/orgs/${state.activeOrgId}`, {
      method: "PATCH",
      body: {
        name: $("org-ed-name").value.trim(),
        ein: $("org-ed-ein").value.trim(),
        cause_bucket_id: $("org-ed-cause").value || null,
        status: $("org-ed-status").value,
        website: $("org-ed-website").value.trim(),
      },
    });
    showToast({ message: "Saved organization profile." });
    await refreshAll();
    const refreshed = await apiFetch(`/api/orgs/${state.activeOrgId}`);
    populateOrgModal(refreshed);
  });
  $("org-ed-enrich-btn").addEventListener("click", () =>
    enrichSingleOrg(state.activeOrgId, $("org-ed-enrich-btn"), $("org-ed-ein").value.trim()),
  );
  $("org-propublica-search-btn").addEventListener("click", async () => {
    const q = $("org-ed-name").value.trim();
    if (q.length < 2) return;
    try {
      const res = await apiFetch(`/api/propublica/search?q=${encodeURIComponent(q)}`);
      if (!res.results?.length) {
        showToast({ message: `No ProPublica matches for "${q}".`, tone: "danger" });
        return;
      }
      renderProPublicaPicker(res.results, state.activeOrgId);
    } catch (err) {
      showToast({ message: err.message, tone: "danger" });
    }
  });
  $("org-audit-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const numOrNull = (id) => {
      const v = $(id).value;
      return v === "" ? null : Number(v);
    };
    await apiFetch(`/api/orgs/${state.activeOrgId}/audits`, {
      method: "POST",
      body: {
        verdict: $("audit-verdict").value,
        score_evidence: numOrNull("audit-evidence"),
        score_cost_effectiveness: numOrNull("audit-cost-eff"),
        score_room_for_funding: numOrNull("audit-room"),
        score_transparency: numOrNull("audit-transparency"),
        score_alignment: numOrNull("audit-alignment"),
        rationale_md: $("audit-rationale").value.trim(),
      },
    });
    showToast({ message: "Saved effectiveness audit scorecard." });
    await refreshAll();
    const refreshed = await apiFetch(`/api/orgs/${state.activeOrgId}`);
    populateOrgModal(refreshed);
  });
  $("org-doc-file-input").addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    if (!file || !state.activeOrgId) return;
    const fd = new FormData();
    fd.append("file", file);
    fd.append("doc_kind", "impact_report");
    try {
      await apiFetch(`/api/orgs/${state.activeOrgId}/documents`, { method: "POST", body: fd });
      showToast({ message: `Uploaded & indexed ${file.name} for AI Advisor.` });
      const refreshed = await apiFetch(`/api/orgs/${state.activeOrgId}`);
      populateOrgModal(refreshed);
    } catch (err) {
      showToast({ message: err.message, tone: "danger" });
    } finally {
      e.target.value = "";
    }
  });
  $("org-modal-delete-btn").addEventListener("click", async () => {
    const org = (state.overview?.organizations || []).find((o) => o.id === state.activeOrgId);
    const ok = await confirmAction({
      title: "Delete Organization",
      message: `Delete "${org?.name || "this organization"}" and its associated grants and audits?`,
      confirmLabel: "Delete",
    });
    if (!ok) return;
    await apiFetch(`/api/orgs/${state.activeOrgId}`, { method: "DELETE" });
    $("org-modal").close();
    showToast({ message: "Organization deleted." });
    await refreshAll();
  });

  // CSV Dropzone & Receipt Extraction
  const dz = $("csv-dropzone");
  dz.addEventListener("dragover", (e) => {
    e.preventDefault();
    dz.classList.add("drag-over");
  });
  dz.addEventListener("dragleave", () => dz.classList.remove("drag-over"));
  dz.addEventListener("drop", (e) => {
    e.preventDefault();
    dz.classList.remove("drag-over");
    previewCsvFiles(e.dataTransfer?.files);
  });
  $("csv-file-input").addEventListener("change", (e) => previewCsvFiles(e.target.files));

  $("receipt-file-input").addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const fd = new FormData();
    fd.append("file", file);
    showToast({ message: `Extracting receipt ${file.name}…` });
    try {
      const ext = await apiFetch("/api/extract-receipt", { method: "POST", body: fd });
      if (ext.entry_kind === "contribution") {
        openContribModal({
          contrib_date: ext.tx_date,
          symbol: ext.symbol,
          shares: ext.shares,
          fmv_usd: ext.amount_usd,
          memo: ext.memo,
          asset_kind: ext.symbol ? "stock" : "cash",
        });
      } else {
        openGrantModal(null);
        $("gr-org-name").value = ext.org_name || "";
        if (ext.tx_date) $("gr-date").value = ext.tx_date;
        if (ext.amount_usd) $("gr-amount").value = ext.amount_usd;
        $("gr-channel").value = ext.channel || "direct";
        $("gr-designation").value = ext.designation || "";
        $("gr-memo").value = ext.memo || "";
      }
    } catch (err) {
      showToast({ message: err.message, tone: "danger" });
    } finally {
      e.target.value = "";
    }
  });

  // Ledger manual add buttons & search
  $("ledger-search-input").addEventListener("input", (e) => {
    state.ledgerSearch = e.target.value;
    renderLedgerTables();
  });
  $("add-grant-btn").addEventListener("click", () => openGrantModal(null));
  $("add-contrib-btn").addEventListener("click", () => openContribModal(null));
  $("add-checkpoint-btn").addEventListener("click", () => {
    $("ck-date").value = new Date().toISOString().slice(0, 10);
    $("ck-balance").value = "";
    $("ck-notes").value = "";
    openModal($("checkpoint-modal"));
  });
  $("new-slate-btn").addEventListener("click", () => openSlateModal(null));
  $("sl-add-item-btn").addEventListener("click", () => appendSlateItemRow($("sl-items-host")));

  // Form submissions
  $("grant-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const body = {
      org_name: $("gr-org-name").value.trim(),
      grant_date: $("gr-date").value,
      amount_usd: Number($("gr-amount").value),
      channel: $("gr-channel").value,
      status: $("gr-status").value,
      designation: $("gr-designation").value.trim(),
      memo: $("gr-memo").value.trim(),
    };
    if (state.editingGrantId) {
      await apiFetch(`/api/grants/${state.editingGrantId}`, { method: "PATCH", body });
    } else {
      await apiFetch("/api/grants", { method: "POST", body });
    }
    $("grant-modal").close();
    showToast({ message: state.editingGrantId ? "Updated grant." : "Recorded grant." });
    await refreshAll();
  });

  $("contrib-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const body = {
      contrib_date: $("cn-date").value,
      asset_kind: $("cn-asset-kind").value,
      symbol: $("cn-symbol").value.trim().toUpperCase(),
      shares: $("cn-shares").value ? Number($("cn-shares").value) : null,
      fmv_usd: Number($("cn-fmv").value),
      cost_basis_usd: $("cn-basis").value !== "" ? Number($("cn-basis").value) : null,
      memo: $("cn-memo").value.trim(),
    };
    if (state.editingContribId) {
      await apiFetch(`/api/contributions/${state.editingContribId}`, { method: "PATCH", body });
    } else {
      await apiFetch("/api/contributions", { method: "POST", body });
    }
    $("contrib-modal").close();
    showToast({ message: state.editingContribId ? "Updated DAF contribution." : "Logged DAF contribution." });
    await refreshAll();
  });

  $("checkpoint-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    await apiFetch("/api/daf-checkpoints", {
      method: "POST",
      body: {
        as_of_date: $("ck-date").value,
        balance_usd: Number($("ck-balance").value),
        notes: $("ck-notes").value.trim(),
      },
    });
    $("checkpoint-modal").close();
    showToast({ message: "Saved DAF balance checkpoint." });
    await refreshAll();
  });

  $("slate-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const items = [];
    $("sl-items-host").querySelectorAll(".slate-item-row").forEach((row) => {
      const oid = row.querySelector(".sl-org").value;
      const amt = Number(row.querySelector(".sl-amt").value || 0);
      const rat = row.querySelector(".sl-rat").value.trim();
      if (oid && amt > 0) items.push({ org_id: oid, amount_usd: amt, rationale: rat, designation: "" });
    });
    const body = {
      title: $("sl-title").value.trim(),
      target_budget_usd: Number($("sl-budget").value || 0),
      notes: $("sl-notes").value.trim(),
      items,
    };
    if (state.editingSlateId) {
      await apiFetch(`/api/slates/${state.editingSlateId}`, { method: "PUT", body });
    } else {
      await apiFetch("/api/slates", { method: "POST", body });
    }
    $("slate-modal").close();
    showToast({ message: "Saved Grant Slate." });
    await refreshAll();
  });

  // Thesis & Settings
  $("settings-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    await apiFetch("/api/settings", {
      method: "PATCH",
      body: {
        daf_provider: $("set-daf-provider").value.trim(),
        annual_giving_target_usd: Number($("set-annual-target").value || 0),
        review_cadence_months: Number($("set-review-cadence").value || 12),
        marginal_fed_state_rate_pct: Number($("set-marginal-rate").value || 37),
        ltcg_rate_pct: Number($("set-ltcg-rate").value || 23.8),
        thesis_notes: $("set-thesis-notes").value,
      },
    });
    showToast({ message: "Saved Giving Policy & targets." });
    await refreshAll();
  });
  $("add-cause-btn").addEventListener("click", async () => {
    await apiFetch("/api/causes", {
      method: "POST",
      body: { name: "New Cause Bucket", target_pct: 0 },
    });
    await refreshAll();
  });
  $("settings-seed-sample-btn").addEventListener("click", async () => {
    const ok = await confirmAction({
      title: "Load Sample Data",
      message: "Replace current workspace records with synthetic demo DAF & grant data?",
      confirmLabel: "Load Sample Data",
    });
    if (!ok) return;
    await apiFetch("/api/sample/seed", { method: "POST" });
    showToast({ message: "Loaded synthetic sample data." });
    await refreshAll();
  });
  $("settings-clear-all-btn").addEventListener("click", async () => {
    const ok = await confirmAction({
      title: "Clear All Giving Data",
      message: "Permanently remove all organizations, grants, contributions, checkpoints, and slates from your workspace?",
      confirmLabel: "Clear All Data",
    });
    if (!ok) return;
    await apiFetch("/api/sample/clear", { method: "POST" });
    showToast({ message: "All workspace data cleared." });
    await refreshAll();
  });

  // Global keyboard shortcuts (guarded when auth view or modal dialog is open)
  document.addEventListener("keydown", (e) => {
    const shell = $("app-shell");
    if (!shell || shell.hidden) return;
    if (document.querySelector("dialog:modal")) return;

    if ((e.metaKey || e.ctrlKey) && e.key === ".") {
      e.preventDefault();
      setAdvisorOpen(!state.advisorOpen);
      return;
    }

    const tag = (e.target?.tagName || "").toLowerCase();
    const inEditable = tag === "input" || tag === "textarea" || tag === "select" || e.target?.isContentEditable;
    if (e.key === "Escape" && state.advisorOpen && mobileMedia.matches) {
      setAdvisorOpen(false);
      return;
    }
    if (inEditable) return;

    if (e.key === "a") {
      e.preventDefault();
      setAdvisorOpen(!state.advisorOpen);
    } else if (e.key === "1") {
      switchTab("overview");
    } else if (e.key === "2") {
      switchTab("orgs");
    } else if (e.key === "3") {
      switchTab("ledger");
    } else if (e.key === "4") {
      switchTab("thesis");
    } else if (e.key === "/") {
      e.preventDefault();
      if (state.activeTab === "orgs") $("org-search-input")?.focus();
      else if (state.activeTab === "ledger") $("ledger-search-input")?.focus();
      else {
        switchTab("orgs");
        $("org-search-input")?.focus();
      }
    } else if (e.key === "?") {
      e.preventDefault();
      $("shortcuts-popover")?.togglePopover?.();
    }
  });

  window.addEventListener("hashchange", () => {
    if (state.user) {
      applyHashState({ resetDefaults: true });
      refreshAll();
    }
  });

  mobileMedia.addEventListener("change", () => {
    renderSuiteSwitcher();
    $("advisor-scrim").hidden = !(state.advisorOpen && mobileMedia.matches);
  });
}

async function boot() {
  try {
    state.boot = JSON.parse($("boot-config")?.textContent || "{}");
  } catch {
    state.boot = {};
  }
  wireEvents();

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }

  try {
    const me = await apiFetch("/api/me");
    await onAuthenticated(me);
  } catch {
    showAuthGate();
  }
}

boot();
