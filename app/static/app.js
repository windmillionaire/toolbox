import { fmtExactUsd, fmtUsd, renderCategoryBars, renderCategoryDonut, renderMonthlyTrendChart } from "/static/charts.js?v=17";
import { renderMarkdown } from "/static/markdown.js";

const BOOT = JSON.parse(document.getElementById("boot-config")?.textContent || "{}");

const state = {
  user: null,
  activeTab: "overview",
  scope: "combined",
  timeframe: "12m",
  year: null,
  month: "",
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
  txSort: {
    by: "date",
    dir: "desc",
  },
  txFilters: {
    search: "",
    account_id: "",
    category_id: "",
    flow_kind: "",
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
  aiCatExpanded: true,
  advisorOpen: false,
  advisorStreaming: false,
  activeThreadId: "",
  threads: [],
  messages: [],
  swarmRunning: false,
  swarmSuggestions: [],
};

// ── Utilities ─────────────────────────────────────────────────────────────────

const $ = (id) => document.getElementById(id);

function llcLabel() {
  const raw = state.overview?.settings?.llc_label;
  return (typeof raw === "string" && raw.trim()) ? raw.trim() : "LLC";
}

function scopeLabel(scope) {
  return scope === "llc" ? llcLabel() : (scope === "personal" ? "Personal" : "Any");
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
  const accSub = $("accounts-subtitle");
  if (accSub) accSub.textContent = `Default Personal vs. ${lbl} scope for each bank or card`;
  const catSub = $("categories-subtitle");
  if (catSub) catSub.textContent = `Editable broad buckets for Personal & ${lbl}`;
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

let toastTimer = null;
function showToast(msg, duration = 3400) {
  const el = $("toast");
  el.textContent = msg;
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    el.hidden = true;
  }, duration);
}

async function api(path, options = {}) {
  const opts = { credentials: "same-origin", ...options };
  if (opts.body && !(opts.body instanceof FormData) && typeof opts.body === "object") {
    opts.headers = { "Content-Type": "application/json", ...(opts.headers || {}) };
    opts.body = JSON.stringify(opts.body);
  }
  const resp = await fetch(path, opts);
  if (resp.status === 401) {
    showAuthGate();
    throw new Error("Please sign in again.");
  }
  const text = await resp.text();
  let data = {};
  try {
    data = text ? JSON.parse(text) : {};
  } catch {
    data = { detail: text };
  }
  if (!resp.ok) {
    throw new Error(data.detail || `Request failed (${resp.status})`);
  }
  return data;
}

// Mandatory fallback for light-dismiss <dialog closedby="any"> on browsers without closedBy
function wireLightDismissDialogs() {
  for (const dialog of document.querySelectorAll("dialog")) {
    dialog.querySelectorAll(".dialog-close-btn").forEach((btn) => {
      btn.addEventListener("click", () => dialog.close());
    });
    if (!("closedBy" in HTMLDialogElement.prototype)) {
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
  }
}

// ── Auth ──────────────────────────────────────────────────────────────────────

function showAuthGate(errorText = "") {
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
    slot.replaceChildren();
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
    window.google.accounts.id.renderButton(slot, {
      theme: "outline",
      size: "large",
      width: 300,
    });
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
  } catch {
    showAuthGate();
    return;
  }
  $("auth-view").hidden = true;
  $("app-shell").hidden = false;
  $("user-pill").textContent = state.user.email;
  await Promise.all([refreshAll(), refreshPortfolioContext(), loadAdvisorThread()]);
}

// ── Data Loading ──────────────────────────────────────────────────────────────

async function refreshAll({ preserveTxScroll = false } = {}) {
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
  const [ov, rulesRes, impRes] = await Promise.all([
    api(`/api/overview?${params.toString()}`),
    api("/api/rules"),
    api("/api/imports"),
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
  await refreshTransactions({ preserveScroll: preserveTxScroll });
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

  const params = new URLSearchParams({
    scope: state.scope,
    limit: "500",
    offset: append ? String(state.transactions.length) : "0",
    sort_by: state.txSort.by,
    sort_dir: state.txSort.dir,
  });
  const localMonth = monthDateBounds(state.txFilters.month);
  if (localMonth) {
    params.set("date_from", localMonth.date_from);
    params.set("date_to", localMonth.date_to);
  } else if (state.overview?.date_from && state.timeframe !== "all") {
    params.set("date_from", state.overview.date_from);
    params.set("date_to", state.overview.date_to);
  }
  if (state.txFilters.search) params.set("search", state.txFilters.search);
  if (state.txFilters.account_id) params.set("account_id", state.txFilters.account_id);
  if (state.txFilters.category_id) params.set("category_id", state.txFilters.category_id);
  if (state.txFilters.flow_kind) params.set("flow_kind", state.txFilters.flow_kind);
  if (state.txFilters.only_one_off) params.set("only_one_off", "true");

  const res = await api(`/api/transactions?${params.toString()}`);
  const fetched = res.transactions || [];
  state.transactions = append ? [...state.transactions, ...fetched] : fetched;
  state.txTotalCount = Number(res.total_count ?? state.transactions.length);
  renderTransactionsTable();
  if ((preserveScroll || append) && wrapper) {
    wrapper.scrollTop = prevScroll;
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

  $("sample-banner").hidden = !ov.is_sample_data;
  $("topbar-spend-pill").textContent = `${fmtUsd(ov.kpis?.baseline_spend_usd || 0)} base · ${ov.timeframe_label}`;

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
      label: `Baseline Spend (${ov.timeframe_label})`,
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
      badge.textContent = `${fmtUsd(d.total_usd || 0)} total`;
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

  renderCategoryBars($("category-bars-container"), ov.categories || [], (catId) => {
    state.txFilters.category_id = catId;
    $("tx-category-filter").value = catId;
    switchTab("transactions");
    refreshTransactions();
  }, lbl);
  renderCategoryDonut($("category-donut-container"), ov.categories || [], Number(k.total_spend_usd || 0));
  renderMonthlyTrendSection();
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
  state.txFilters.category_id = categoryId;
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
  totalPill.textContent = `${fmtUsd(entry.total_usd)} spend`;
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

  const input = document.createElement("input");
  input.type = "text";
  input.className = "cat-picker-input";
  input.setAttribute("role", "combobox");
  input.setAttribute("aria-autocomplete", "list");
  input.setAttribute("aria-expanded", "false");
  input.setAttribute("aria-label", ariaLabel);
  input.autocomplete = "off";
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

function renderTriageCard() {
  const triage = state.overview?.triage;
  const card = $("triage-card");
  const aiHeaderBtn = $("tx-ai-categorize-btn");
  if (!triage || triage.total_count === 0) {
    card.hidden = true;
    aiHeaderBtn.hidden = true;
    return;
  }
  card.hidden = false;
  const uncatCnt = triage.uncategorized_total_count || 0;
  const opCnt = triage.opaque_pending_count || 0;
  aiHeaderBtn.hidden = uncatCnt === 0;
  $("run-ai-categorize-btn").hidden = uncatCnt === 0;
  $("dismiss-opaque-btn").hidden = opCnt === 0;

  $("triage-summary-pill").textContent = `${uncatCnt} uncategorized · ${opCnt} opaque ≥ ${fmtUsd(triage.opaque_threshold_usd)}`;
  $("triage-body").hidden = !state.triageExpanded;
  $("toggle-triage-body-btn").textContent = state.triageExpanded ? "Collapse" : "Expand";
  $("toggle-triage-body-btn").setAttribute("aria-expanded", String(state.triageExpanded));

  const list = $("triage-list");
  list.replaceChildren();
  for (const tx of (triage.items || []).slice(0, 40)) {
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

    const memoIn = document.createElement("input");
    memoIn.className = "tx-memo-input";
    memoIn.value = tx.memo || "";
    memoIn.placeholder = tx.is_opaque ? "Quick note (e.g. plumber)..." : "Optional memo...";
    memoIn.setAttribute("aria-label", `Memo for ${tx.merchant_name}`);

    const actions = document.createElement("div");
    actions.className = "row-inline";
    const saveBtn = document.createElement("button");
    saveBtn.type = "button";
    saveBtn.className = "btn btn-primary btn-sm";
    saveBtn.textContent = "Save";
    saveBtn.addEventListener("click", async () => {
      try {
        await api(`/api/transactions/${tx.id}`, {
          method: "PATCH",
          body: {
            category_id: catPicker.getValue() || null,
            memo: memoIn.value,
            triage_reviewed: true,
          },
        });
        showToast("Saved triage item.");
        await refreshAll();
      } catch (err) {
        showToast(err.message);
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
        showToast(`Saved rule (updated ${res.reapplied_count || 0} matching rows).`);
        await refreshAll();
      } catch (err) {
        showToast(err.message);
      }
    });

    const dismissBtn = document.createElement("button");
    dismissBtn.type = "button";
    dismissBtn.className = "btn btn-ghost btn-sm";
    dismissBtn.textContent = "OK";
    dismissBtn.title = "Mark reviewed";
    dismissBtn.addEventListener("click", async () => {
      await api("/api/triage/dismiss", { method: "POST", body: { tx_ids: [tx.id] } });
      await refreshAll();
    });

    actions.append(saveBtn, ruleBtn, dismissBtn);
    row.append(info, amt, catPicker, memoIn, actions);
    list.append(row);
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

function renderTransactionsTable() {
  syncTxSortHeaders();

  // Sync filter dropdowns
  const acctSel = $("tx-account-filter");
  const curAcct = state.txFilters.account_id;
  acctSel.replaceChildren(new Option("All Accounts", ""));
  for (const a of state.accounts) {
    acctSel.append(new Option(`${a.name} (${scopeLabel(a.entity_scope)})`, a.id));
  }
  acctSel.value = curAcct;

  const catSel = $("tx-category-filter");
  const curCat = state.txFilters.category_id;
  catSel.replaceChildren(new Option("All Categories", ""), new Option("Uncategorized Only", "__uncategorized__"));
  for (const c of state.categories) {
    catSel.append(new Option(`${c.name} (${scopeLabel(c.entity_scope)})`, c.id));
  }
  catSel.value = curCat;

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
  const windowLabel = state.txFilters.month ? formatMonthLabel(state.txFilters.month) : (state.overview?.timeframe_label || "");
  $("tx-count-caption").textContent = `${countStr} (${windowLabel})${sortSuffix}`;

  const monthChip = $("tx-month-chip");
  if (monthChip) {
    if (state.txFilters.month) {
      monthChip.hidden = false;
      monthChip.replaceChildren(
        document.createTextNode(formatMonthLabel(state.txFilters.month)),
        makeSvgIcon("x"),
      );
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

  if (!rows.length) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 7;
    td.className = "muted";
    td.textContent = "No transactions match the current filters.";
    tr.append(td);
    tbody.append(tr);
    return;
  }

  for (const tx of rows) {
    const tr = document.createElement("tr");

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
    const mTitle = document.createElement("span");
    mTitle.className = "tx-merch-name";
    mTitle.textContent = tx.merchant_name || tx.raw_description;
    mTitle.title = tx.merchant_name || tx.raw_description;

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

    const memoIn = document.createElement("input");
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
      try {
        await api(`/api/transactions/${tx.id}`, { method: "PATCH", body: { memo: memoIn.value } });
        tx.memo = memoIn.value;
        showToast(memoIn.value.trim() ? "Note saved." : "Note cleared.");
      } catch (err) {
        showToast(err.message);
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
        onChange: async (newVal, _opt, changed) => {
          if (!changed) return;
          try {
            await api(`/api/transactions/${tx.id}`, {
              method: "PATCH",
              body: { category_id: newVal || null },
            });
            await refreshAll({ preserveTxScroll: true });
          } catch (err) {
            showToast(err.message);
          }
        },
      });
      tdCat.append(picker);
    } else {
      const badge = document.createElement("span");
      badge.className = "pill muted";
      badge.textContent = tx.transfer_subtype ? tx.transfer_subtype.replaceAll("_", " ") : tx.flow_kind;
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
      await api(`/api/transactions/${tx.id}`, { method: "PATCH", body: { flow_kind: flowSel.value } });
      await refreshAll({ preserveTxScroll: true });
    });

    const scopeBtn = document.createElement("button");
    scopeBtn.type = "button";
    scopeBtn.className = `pill ${tx.entity_scope === "llc" ? "pill-llc" : ""}`;
    scopeBtn.style.cursor = "pointer";
    scopeBtn.title = `Click to toggle Personal vs. ${llcLabel()}`;
    scopeBtn.textContent = scopeLabel(tx.entity_scope);
    scopeBtn.addEventListener("click", async () => {
      const next = tx.entity_scope === "llc" ? "personal" : "llc";
      await api(`/api/transactions/${tx.id}`, { method: "PATCH", body: { entity_scope: next } });
      await refreshAll({ preserveTxScroll: true });
    });

    const oneOffBtn = document.createElement("button");
    oneOffBtn.type = "button";
    oneOffBtn.className = `pill ${tx.is_one_off ? "pill-warm" : ""}`;
    oneOffBtn.style.cursor = "pointer";
    oneOffBtn.title = "Flag as One-off / Extraordinary expense";
    oneOffBtn.textContent = tx.is_one_off ? "One-off ✓" : "One-off";
    oneOffBtn.addEventListener("click", async () => {
      await api(`/api/transactions/${tx.id}`, { method: "PATCH", body: { is_one_off: !tx.is_one_off } });
      await refreshAll({ preserveTxScroll: true });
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
      if (!confirm(`Delete transaction "${tx.merchant_name}" (${fmtExactUsd(tx.amount_usd)})?`)) return;
      await api(`/api/transactions/${tx.id}`, { method: "DELETE" });
      await refreshAll({ preserveTxScroll: true });
    });
    actWrap.append(ruleBtn, delBtn);
    tdAct.append(actWrap);

    tr.append(tdDate, tdMerch, tdAcct, tdCat, tdFlow, tdAmt, tdAct);
    tbody.append(tr);
  }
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
      const top = document.createElement("div");
      top.className = "row-inline";
      const nm = document.createElement("strong");
      nm.textContent = a.name;
      const pill = document.createElement("span");
      pill.className = `pill ${a.entity_scope === "llc" ? "pill-llc" : ""}`;
      pill.textContent = scopeLabel(a.entity_scope);
      top.append(nm, pill);
      const sub = document.createElement("div");
      sub.className = "muted";
      sub.style.fontSize = "0.78rem";
      sub.textContent = `${a.institution} · ${a.account_type.replace("_", " ")} · ${a.tx_count || 0} txs` +
        (a.last_tx_date ? ` (${a.first_tx_date} to ${a.last_tx_date})` : "");
      left.append(top, sub);

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn btn-ghost btn-sm text-danger";
      delBtn.textContent = "Delete";
      delBtn.addEventListener("click", async () => {
        if (!confirm(`Delete account "${a.name}" and all ${a.tx_count || 0} of its transactions?`)) return;
        await api(`/api/accounts/${a.id}`, { method: "DELETE" });
        await refreshAll();
      });
      item.append(left, delBtn);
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
      const nm = document.createElement("strong");
      nm.textContent = imp.filename;
      const sub = document.createElement("div");
      sub.className = "muted";
      sub.style.fontSize = "0.78rem";
      sub.textContent = `${imp.account_name} · +${imp.rows_inserted} new, ${imp.rows_duplicate} dupes · ${imp.date_min || "—"} to ${imp.date_max || "—"}`;
      left.append(nm, sub);

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn btn-ghost btn-sm text-danger";
      delBtn.textContent = "Undo";
      delBtn.addEventListener("click", async () => {
        if (!confirm(`Undo import "${imp.filename}" and remove its ${imp.rows_inserted} transactions?`)) return;
        await api(`/api/imports/${imp.id}`, { method: "DELETE" });
        await refreshAll();
      });
      item.append(left, delBtn);
      impList.append(item);
    }
  }

  // Categories grid (compact)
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
    sc.className = `pill ${c.entity_scope === "llc" ? "pill-llc" : ""}`;
    sc.style.fontSize = "0.7rem";
    sc.style.padding = "0.1rem 0.42rem";
    sc.textContent = scopeLabel(c.entity_scope);
    left.append(sw, nm, sc);

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn btn-ghost btn-sm text-danger tx-del-btn";
    delBtn.title = `Delete category "${c.name}"`;
    delBtn.setAttribute("aria-label", `Delete category ${c.name}`);
    delBtn.append(makeSvgIcon("x"));
    delBtn.addEventListener("click", async () => {
      if (!confirm(`Delete category "${c.name}"? Matching transactions will become Uncategorized.`)) return;
      await api(`/api/categories/${c.id}`, { method: "DELETE" });
      await refreshAll();
    });
    item.append(left, delBtn);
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

function openRuleDialogFromRule(r) {
  const catSel = $("rule-category-input");
  catSel.replaceChildren(new Option("(None)", ""));
  for (const c of state.categories) {
    catSel.append(new Option(`${c.name} (${scopeLabel(c.entity_scope)})`, c.id));
  }
  $("rule-pattern-input").value = r.pattern || "";
  $("rule-clean-input").value = r.clean_merchant || "";
  $("rule-acct-scope-input").value = r.account_scope || "any";
  $("rule-flow-input").value = r.flow_kind || "expense";
  catSel.value = r.category_id || "";
  $("rule-dialog").showModal();
}

function renderRulesManager() {
  syncRuleSortHeaders();

  const ui = state.rulesUi;
  const allRules = state.rules || [];
  $("rules-count-pill").textContent = `${allRules.length.toLocaleString()} rule${allRules.length === 1 ? "" : "s"}`;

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
      dot.className = "swatch";
      dot.style.width = "7px";
      dot.style.height = "7px";
      dot.style.borderRadius = "50%";
      dot.style.background = r.category_color;
      pill.append(dot);
    }
    pill.append(document.createTextNode(r.category_name || r.flow_kind || "Rule"));
    mCell.append(makeSvgIcon("arrow-right"), pill);
    tdMap.append(mCell);

    // Scope
    const tdScope = document.createElement("td");
    tdScope.dataset.label = "Scope";
    const scPill = document.createElement("span");
    const scVal = r.account_scope || "any";
    scPill.className = `pill ${scVal === "llc" ? "pill-llc" : ""}`;
    scPill.style.fontSize = "0.72rem";
    scPill.style.padding = "0.12rem 0.45rem";
    scPill.textContent = scopeLabel(scVal);
    tdScope.append(scPill);

    // Source
    const tdSrc = document.createElement("td");
    tdSrc.dataset.label = "Source";
    tdSrc.className = "muted";
    tdSrc.style.fontSize = "0.78rem";
    tdSrc.textContent = r.source === "user" ? "Manual" : (r.source || "ai").toUpperCase();

    // Added date
    const tdDate = document.createElement("td");
    tdDate.dataset.label = "Added";
    tdDate.className = "num tx-date-td";
    tdDate.textContent = (r.created_at || "").slice(0, 10) || "—";

    // Actions
    const tdAct = document.createElement("td");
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
      await api(`/api/rules/${r.id}`, { method: "DELETE" });
      await refreshAll();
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
  const p = state.portfolio;
  if (!p || !p.configured) {
    pill.hidden = true;
    const div = document.createElement("p");
    div.className = "muted";
    div.textContent = "Portfolio Planner bridge is not configured on this server.";
    card.append(div);
    return;
  }

  pill.hidden = false;
  if (!p.found) {
    pill.className = "pill muted";
    pill.textContent = p.connected ? "Portfolio: No user data" : "Portfolio: Offline";
    const div = document.createElement("p");
    div.className = "muted";
    div.textContent = p.reason || "No Portfolio Planner summary found for your email.";
    card.append(div);
    return;
  }

  pill.className = "pill pill-ok num";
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
}

// ── CSV Upload Handler ────────────────────────────────────────────────────────

async function handleCsvUpload(files) {
  const accountId = $("import-account-select").value;
  if (!accountId) {
    showToast("Add and select an account first.");
    return;
  }
  if (!files || !files.length) return;
  const fd = new FormData();
  fd.append("account_id", accountId);
  for (const f of files) fd.append("files", f);

  const banner = $("import-result-banner");
  banner.hidden = false;
  banner.textContent = `Importing ${files.length} CSV file(s)...`;

  try {
    const res = await api("/api/imports/csv", { method: "POST", body: fd });
    const s = res.summary || {};
    banner.replaceChildren();
    const strong = document.createElement("strong");
    const xferPart = s.matched_transfer_pairs > 0
      ? ` · Auto-matched ${s.matched_transfer_pairs} cross-account transfer pair(s)`
      : "";
    strong.textContent = `Imported ${s.rows_inserted} new transactions (${s.rows_duplicate} duplicates skipped, ${s.rows_skipped} non-cash rows skipped)${xferPart}.`;
    banner.append(strong);
    if (s.uncategorized_merchant_groups > 0) {
      const row = document.createElement("div");
      row.className = "row-inline";
      const txt = document.createElement("span");
      txt.textContent = `${s.uncategorized_merchant_groups} unrecognized merchant group(s) ready for parallel Helium categorization.`;
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn btn-primary btn-sm";
      btn.textContent = "Run AI Categorize Unknowns";
      btn.addEventListener("click", () => launchInlineCategorizer({ autoStart: true }));
      row.append(txt, btn);
      banner.append(row);
    }
    showToast(`Imported ${s.rows_inserted} new transactions.`);
    await refreshAll();
  } catch (err) {
    banner.textContent = `Import error: ${err.message}`;
    showToast(err.message);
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

  $("ai-cat-count-pill").textContent = state.swarmRunning
    ? "● Workers running..."
    : `${savedCnt} saved suggestion${savedCnt === 1 ? "" : "s"}`;
  $("ai-cat-count-pill").className = `pill ${state.swarmRunning ? "pill-warm" : "pill-accent"}`;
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
  $("ai-cat-count-pill").textContent = "Workers running...";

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
    confPill.textContent = s.confidence;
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

// ── Modal: Inspect Exact Matching Rows for an AI Suggestion ──────────────────

let inspectDirty = false;

async function openInspectRowsDialog(suggestion) {
  const dialog = $("inspect-rows-dialog");
  const tbody = $("inspect-rows-tbody");
  const statusEl = $("inspect-rows-status");
  inspectDirty = false;

  $("inspect-rows-title").textContent = suggestion.clean_name || suggestion.merchant_key;
  $("inspect-rows-pill").textContent = `${suggestion.tx_count} tx · ${fmtUsd(suggestion.total_usd)}`;
  $("inspect-rows-sub").textContent = `Exact uncategorized rows matching "${suggestion.merchant_key}" (${suggestion.entity_scope.toUpperCase()}) — changes save immediately.`;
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
    $("inspect-rows-pill").textContent = `${rows.length} tx · ${fmtUsd(totalExact)}`;
    statusEl.textContent = rows.length ? "Edit any row individually below, or click Done to return." : "All rows in this group are already categorized!";

    if (!rows.length) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 6;
      td.className = "muted";
      td.textContent = "No remaining uncategorized rows in this group.";
      tr.append(td);
      tbody.append(tr);
      return;
    }

    for (const tx of rows) {
      const tr = document.createElement("tr");

      const tdDate = document.createElement("td");
      tdDate.dataset.label = "Date";
      tdDate.className = "num";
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
      const memoIn = document.createElement("input");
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
      fWrap.className = "row-inline";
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
      oneOffBtn.className = `pill ${tx.is_one_off ? "pill-warm" : ""}`;
      oneOffBtn.style.cursor = "pointer";
      oneOffBtn.textContent = tx.is_one_off ? "One-off ✓" : "One-off";
      oneOffBtn.addEventListener("click", async () => {
        tx.is_one_off = !tx.is_one_off;
        oneOffBtn.className = `pill ${tx.is_one_off ? "pill-warm" : ""}`;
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
  } catch (err) {
    statusEl.textContent = `Failed to load rows: ${err.message}`;
  }
}

// ── Modals: Account, Category, Rule ───────────────────────────────────────────

function openRuleDialogFromTx(tx) {
  const catSel = $("rule-category-input");
  catSel.replaceChildren(new Option("(None)", ""));
  for (const c of state.categories) {
    catSel.append(new Option(`${c.name} (${scopeLabel(c.entity_scope)})`, c.id));
  }
  $("rule-pattern-input").value = tx ? (tx.merchant_key || tx.merchant_name || "") : "";
  $("rule-clean-input").value = tx ? (tx.merchant_name || "") : "";
  $("rule-acct-scope-input").value = tx ? (tx.entity_scope || "any") : "any";
  $("rule-flow-input").value = tx ? (tx.flow_kind || "expense") : "expense";
  catSel.value = tx?.category_id || "";
  $("rule-dialog").showModal();
}

// ── AI Finance Advisor Sidebar ────────────────────────────────────────────────

function toggleAdvisor(open) {
  state.advisorOpen = open;
  $("advisor-sidebar").hidden = !open;
  $("advisor-resizer").hidden = !open;
  $("toggle-advisor-btn").setAttribute("aria-expanded", String(open));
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

  for (const msg of state.messages) {
    box.append(buildMessageNode(msg));
  }
  box.scrollTop = box.scrollHeight;
}

function buildMessageNode(msg) {
  const wrap = document.createElement("div");
  wrap.className = `chat-msg ${msg.role}`;

  if (msg.steps && msg.steps.length) {
    const stepsEl = document.createElement("div");
    stepsEl.className = "chat-steps";
    for (const s of msg.steps) {
      const chip = document.createElement("span");
      chip.className = "step-chip";
      chip.textContent = s.detail ? `${s.tool}: ${s.detail.slice(0, 48)}` : s.tool;
      stepsEl.append(chip);
    }
    wrap.append(stepsEl);
  }

  const body = document.createElement("div");
  if (msg.role === "assistant") {
    renderMarkdown(body, msg.content || "");
  } else {
    body.textContent = msg.content || "";
  }
  wrap.append(body);

  for (const prop of msg.proposals || []) {
    const card = document.createElement("div");
    card.className = `proposal-card ${prop.status}`;
    const title = document.createElement("strong");
    title.textContent = prop.title;
    const sum = document.createElement("div");
    sum.className = "muted";
    sum.style.fontSize = "0.8rem";
    sum.textContent = prop.summary || prop.proposal_type;
    const foot = document.createElement("div");
    foot.className = "row-inline";

    if (prop.status === "pending") {
      const applyBtn = document.createElement("button");
      applyBtn.type = "button";
      applyBtn.className = "btn btn-primary btn-sm";
      applyBtn.textContent = "Apply";
      applyBtn.addEventListener("click", async () => {
        try {
          const res = await api(`/api/chat/proposals/${prop.id}/apply`, { method: "POST" });
          showToast(res.detail || "Proposal applied.");
          await Promise.all([refreshAll(), loadAdvisorThread(state.activeThreadId)]);
        } catch (err) {
          showToast(err.message);
        }
      });
      const disBtn = document.createElement("button");
      disBtn.type = "button";
      disBtn.className = "btn btn-ghost btn-sm";
      disBtn.textContent = "Dismiss";
      disBtn.addEventListener("click", async () => {
        await api(`/api/chat/proposals/${prop.id}/dismiss`, { method: "POST" });
        await loadAdvisorThread(state.activeThreadId);
      });
      foot.append(applyBtn, disBtn);
    } else {
      const st = document.createElement("span");
      st.className = `pill ${prop.status === "applied" ? "pill-ok" : ""}`;
      st.textContent = prop.status === "applied" ? "Applied ✓" : "Dismissed";
      foot.append(st);
    }
    card.append(title, sum, foot);
    wrap.append(card);
  }
  return wrap;
}

async function sendAdvisorMessage(text) {
  const clean = text.trim();
  if (!clean || state.advisorStreaming) return;
  if (!state.advisorOpen) toggleAdvisor(true);

  state.advisorStreaming = true;
  $("chat-send-btn").disabled = true;
  $("chat-cancel-btn").hidden = false;
  $("advisor-status").textContent = "Thinking...";

  const box = $("advisor-messages");
  box.append(buildMessageNode({ role: "user", content: clean }));
  const liveNode = document.createElement("div");
  liveNode.className = "chat-msg assistant";
  const liveSteps = document.createElement("div");
  liveSteps.className = "chat-steps";
  const liveBody = document.createElement("div");
  liveBody.className = "muted";
  liveBody.textContent = "Analyzing transactions & portfolio context...";
  liveNode.append(liveSteps, liveBody);
  box.append(liveNode);
  box.scrollTop = box.scrollHeight;

  try {
    const resp = await fetch("/api/chat/stream", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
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
      const blocks = buf.split("\n\n");
      buf = blocks.pop() || "";
      for (const blk of blocks) {
        let evType = "message";
        let dataStr = "";
        for (const line of blk.split("\n")) {
          if (line.startsWith("event:")) evType = line.slice(6).trim();
          else if (line.startsWith("data:")) dataStr += line.slice(5).trim();
        }
        if (!dataStr) continue;
        const payload = JSON.parse(dataStr);
        if (evType === "meta" && payload.thread_id) {
          state.activeThreadId = payload.thread_id;
        } else if (evType === "step" && payload.step) {
          const chip = document.createElement("span");
          chip.className = "step-chip";
          chip.textContent = payload.step.detail ? `${payload.step.tool}: ${payload.step.detail.slice(0, 42)}` : payload.step.tool;
          liveSteps.append(chip);
          $("advisor-status").textContent = `Running ${payload.step.tool}...`;
        } else if (evType === "delta" && payload.content) {
          liveBody.classList.remove("muted");
          renderMarkdown(liveBody, payload.content);
          box.scrollTop = box.scrollHeight;
        } else if (evType === "error") {
          liveBody.className = "text-danger";
          liveBody.textContent = payload.error || "Advisor error";
        } else if (evType === "done") {
          await loadAdvisorThread(state.activeThreadId);
        }
      }
    }
  } catch (err) {
    liveBody.className = "text-danger";
    liveBody.textContent = err.message;
  } finally {
    state.advisorStreaming = false;
    $("chat-send-btn").disabled = false;
    $("chat-cancel-btn").hidden = true;
    $("advisor-status").textContent = "Ready";
  }
}

// ── Navigation & Events ───────────────────────────────────────────────────────

function switchTab(tabName) {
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
}

function wireSidebarResizer() {
  const resizer = $("advisor-resizer");
  const sidebar = $("advisor-sidebar");
  let dragging = false;

  resizer.addEventListener("pointerdown", (e) => {
    dragging = true;
    resizer.classList.add("dragging");
    resizer.setPointerCapture(e.pointerId);
  });
  resizer.addEventListener("pointermove", (e) => {
    if (!dragging) return;
    const width = Math.max(300, Math.min(680, e.clientX));
    sidebar.style.setProperty("--advisor-width", `${width}px`);
  });
  resizer.addEventListener("pointerup", () => {
    dragging = false;
    resizer.classList.remove("dragging");
  });
  resizer.addEventListener("dblclick", () => {
    sidebar.style.removeProperty("--advisor-width");
  });
}

function wireEvents() {
  wireLightDismissDialogs();
  wireSidebarResizer();

  $("dev-login-btn").addEventListener("click", async () => {
    try {
      await api("/api/auth/dev-login", { method: "POST", body: { email: BOOT.dev_bypass_email } });
      await bootAuthenticated();
    } catch (err) {
      showAuthGate(err.message);
    }
  });

  $("logout-btn").addEventListener("click", async () => {
    await api("/api/auth/logout", { method: "POST" });
    showAuthGate();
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
      await refreshAll();
    });
  });

  $("timeframe-select").addEventListener("change", async (e) => {
    state.timeframe = e.target.value;
    state.txFilters.month = "";
    await refreshAll();
  });
  $("year-select").addEventListener("change", async (e) => {
    state.year = Number(e.target.value);
    state.txFilters.month = "";
    await refreshAll();
  });
  $("month-select").addEventListener("change", async (e) => {
    state.month = e.target.value;
    state.txFilters.month = "";
    await refreshAll();
  });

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
    if (!confirm("Clear all saved AI categorization suggestions?")) return;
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
  $("tx-category-filter").addEventListener("change", (e) => {
    state.txFilters.category_id = e.target.value;
    refreshTransactions();
  });
  $("tx-flow-filter").addEventListener("change", (e) => {
    state.txFilters.flow_kind = e.target.value;
    refreshTransactions();
  });
  $("tx-oneoff-only").addEventListener("change", (e) => {
    state.txFilters.only_one_off = e.target.checked;
    refreshTransactions();
  });
  $("tx-reset-filters-btn").addEventListener("click", () => {
    state.txFilters = { search: "", account_id: "", category_id: "", flow_kind: "", only_one_off: false, month: "" };
    state.txSort = { by: "date", dir: "desc" };
    $("tx-search").value = "";
    $("tx-account-filter").value = "";
    $("tx-category-filter").value = "";
    $("tx-flow-filter").value = "";
    $("tx-oneoff-only").checked = false;
    refreshTransactions();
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
  $("inspect-rows-dialog").addEventListener("close", async () => {
    closeActivePicker({ restoreLabel: true });
    if (inspectDirty) {
      inspectDirty = false;
      await refreshAll();
    }
  });
  $("open-add-account-btn").addEventListener("click", () => $("account-dialog").showModal());
  $("account-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("/api/accounts", {
        method: "POST",
        body: {
          name: $("acc-name-input").value,
          institution: $("acc-inst-input").value,
          account_mask: $("acc-mask-input").value,
          account_type: $("acc-type-input").value,
          entity_scope: $("acc-scope-input").value,
        },
      });
      $("account-dialog").close();
      $("account-form").reset();
      showToast("Account created.");
      await refreshAll();
    } catch (err) {
      showToast(err.message);
    }
  });

  $("open-add-category-btn").addEventListener("click", () => $("category-dialog").showModal());
  $("category-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("/api/categories", {
        method: "POST",
        body: {
          name: $("cat-name-input").value,
          entity_scope: $("cat-scope-input").value,
          color: $("cat-color-input").value,
        },
      });
      $("category-dialog").close();
      $("category-form").reset();
      showToast("Category created.");
      await refreshAll();
    } catch (err) {
      showToast(err.message);
    }
  });

  $("open-add-rule-btn").addEventListener("click", () => openRuleDialogFromTx(null));
  $("rule-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const res = await api("/api/rules", {
        method: "POST",
        body: {
          pattern: $("rule-pattern-input").value,
          clean_merchant: $("rule-clean-input").value,
          account_scope: $("rule-acct-scope-input").value,
          flow_kind: $("rule-flow-input").value,
          category_id: $("rule-category-input").value || null,
          apply_to_existing: $("rule-apply-existing").checked,
        },
      });
      $("rule-dialog").close();
      showToast(`Rule saved (updated ${res.reapplied_count || 0} rows).`);
      await refreshAll();
    } catch (err) {
      showToast(err.message);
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
    if (!confirm("Delete ALL accounts, transactions, imports, and custom rules in your workspace?")) return;
    await api("/api/data/clear", { method: "POST", body: { scope: "all" } });
    showToast("All workspace data cleared.");
    await refreshAll();
  });

  // Advisor sidebar controls
  $("toggle-advisor-btn").addEventListener("click", () => toggleAdvisor(!state.advisorOpen));
  $("chat-close-btn").addEventListener("click", () => toggleAdvisor(false));
  $("chat-reset-btn").addEventListener("click", async () => {
    const res = await api("/api/chat/reset", { method: "POST" });
    state.activeThreadId = res.thread.id;
    state.threads = res.threads || [];
    state.messages = [];
    renderAdvisorSidebar();
  });
  $("chat-thread-select").addEventListener("change", (e) => loadAdvisorThread(e.target.value));
  $("chat-delete-thread-btn").addEventListener("click", async () => {
    if (!confirm("Delete this advisor thread?")) return;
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
    sendAdvisorMessage(txt);
  });
  $("advisor-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      $("advisor-form").requestSubmit();
    }
  });
  document.querySelectorAll("[data-quick-prompt]").forEach((btn) => {
    btn.addEventListener("click", () => sendAdvisorMessage(btn.dataset.quickPrompt));
  });
}

// ── Boot ──────────────────────────────────────────────────────────────────────

wireEvents();
bootAuthenticated();
