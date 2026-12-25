import { renderMarkdown } from "./markdown.js?v=1";
import {
  fmtUsd,
  renderBracketStackChart,
  renderBunchingChart,
  renderTaxBreakdownDonut,
} from "./charts.js?v=1";

const $ = (id) => document.getElementById(id);

const INCOME_LABELS = {
  w2: "W-2 Wages",
  div_qualified: "Qualified Div",
  div_ordinary: "Ordinary Div",
  interest_treasury: "U.S. Treasury (CA/NY Exempt)",
  interest_bank: "Bank Interest",
  ltcg: "Long-Term Cap Gain",
  stcg: "Short-Term Cap Gain",
  ira_dist: "IRA / Roth Conv",
  other: "Other Income",
};

const DEDUCTION_LABELS = {
  charity_stock: "Charity (Stock / DAF)",
  charity_cash: "Charity (Cash)",
  property_tax: "Property Tax",
  mortgage_interest: "Mortgage Interest",
  state_income_tax: "State Income Tax (SALT)",
  hsa: "HSA (Above-the-Line)",
  other_above_line: "Other Above-the-Line",
  other_itemized: "Other Itemized",
};

const SOURCE_LABELS = {
  auto: "Auto",
  ca: "California",
  ny: "NY / NYC",
  split: "Day-Split",
  trailing_ca: "Trailing CA (Credit)",
};

const state = {
  config: null,
  user: null,
  suite: null,
  taxYear: 2026,
  activeTab: "overview",
  data: null,
  lastExtraction: null,
  editingEntityId: null,
  threads: [],
  activeThreadId: "",
  streaming: false,
  advisorOpen: false,
  advisorWidthPx: 500,
  _threadsInFlight: null,
  pendingDeletes: new Map(),
};

const darkMedia = window.matchMedia("(prefers-color-scheme: dark)");

// ── Helpers & API ────────────────────────────────────────────────────────────

function announce(msg) {
  const el = $("live-announcer");
  if (!el) return;
  el.textContent = "";
  requestAnimationFrame(() => { el.textContent = msg; });
}

async function api(path, opts = {}) {
  const init = {
    credentials: "same-origin",
    headers: { ...(opts.headers || {}) },
    ...opts,
  };
  if (init.body && !(init.body instanceof FormData) && typeof init.body !== "string") {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(init.body);
  }
  const resp = await fetch(path, init);
  if (resp.status === 401) {
    showAuthGate();
    throw new Error("Session expired.");
  }
  const isJson = (resp.headers.get("content-type") || "").includes("application/json");
  const data = isJson ? await resp.json() : await resp.text();
  if (!resp.ok) {
    const detail = (data && data.detail) || `HTTP ${resp.status}`;
    throw new Error(detail);
  }
  return data;
}

function setAutofillOff(el) {
  el.setAttribute("autocomplete", "off");
  el.setAttribute("data-1p-ignore", "true");
  el.setAttribute("data-lpignore", "true");
  el.setAttribute("data-bwignore", "true");
  el.setAttribute("data-form-type", "other");
  return el;
}

// ── Popover & Dialog Polyfill/Fallbacks (Modern Web Guidance) ────────────────

function setupDialogBackdropFallback() {
  if ("closedBy" in HTMLDialogElement.prototype) return;
  const outside = (e, d) => {
    const r = d.getBoundingClientRect();
    return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
  };
  for (const dialog of document.querySelectorAll('dialog[closedby="any"]')) {
    let pressedOutside = false;
    dialog.addEventListener("pointerdown", (e) => { pressedOutside = outside(e, dialog); });
    dialog.addEventListener("pointerup", (e) => { if (pressedOutside && outside(e, dialog)) dialog.close(); });
  }
}

function setupPopoverFallbacks() {
  const hasNative = Object.hasOwn(HTMLElement.prototype, "popover");
  const positionPop = (btn, pop) => {
    if (!btn || !pop) return;
    const r = btn.getBoundingClientRect();
    pop.style.setProperty("--suite-pop-top", `${Math.round(r.bottom + 6)}px`);
    pop.style.setProperty("--suite-pop-left", `${Math.max(8, Math.min(window.innerWidth - 260, Math.round(r.left)))}px`);
  };
  for (const [btnId, popId] of [["suite-switcher-btn", "suite-switcher-popover"], ["shortcuts-btn", "shortcuts-popover"]]) {
    const btn = $(btnId);
    const pop = $(popId);
    if (!btn || !pop) continue;
    if (hasNative) {
      pop.addEventListener("toggle", () => positionPop(btn, pop));
    } else {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        positionPop(btn, pop);
        pop.classList.toggle(":popover-open");
      });
      document.addEventListener("click", (e) => {
        if (!pop.contains(e.target) && e.target !== btn) pop.classList.remove(":popover-open");
      });
    }
    window.addEventListener("resize", () => positionPop(btn, pop), { passive: true });
  }
}

function openConfirm(title, message, okLabel = "Confirm") {
  return new Promise((resolve) => {
    const d = $("confirm-dialog");
    $("confirm-title").textContent = title;
    $("confirm-message").textContent = message;
    const okBtn = $("confirm-ok-btn");
    const cancelBtn = $("confirm-cancel-btn");
    okBtn.textContent = okLabel;
    d.returnValue = "";

    const onOk = () => d.close("ok");
    const onCancel = () => d.close("cancel");
    const onClose = () => {
      okBtn.removeEventListener("click", onOk);
      cancelBtn.removeEventListener("click", onCancel);
      d.removeEventListener("close", onClose);
      const val = d.returnValue;
      d.returnValue = "";
      resolve(val === "ok");
    };
    okBtn.addEventListener("click", onOk);
    cancelBtn.addEventListener("click", onCancel);
    d.addEventListener("close", onClose);
    d.showModal();
  });
}

// ── Toasts & 5-Second Undo Delete Safety ─────────────────────────────────────

function showToast(message, { danger = false, undoFn = null, durationMs = 5000 } = {}) {
  const region = $("toast-region");
  if (!region) return;
  const el = document.createElement("div");
  el.className = `toast-item${danger ? " toast-danger" : ""}`;
  el.setAttribute("popover", "manual");

  const txt = document.createElement("span");
  txt.textContent = message;
  el.append(txt);

  const actions = document.createElement("div");
  actions.className = "row-inline";
  if (undoFn) {
    const uBtn = document.createElement("button");
    uBtn.type = "button";
    uBtn.className = "btn btn-sm btn-primary";
    uBtn.textContent = "Undo";
    uBtn.addEventListener("click", () => {
      dismiss();
      undoFn();
    });
    actions.append(uBtn);
  }
  const cBtn = document.createElement("button");
  cBtn.type = "button";
  cBtn.className = "btn-icon";
  cBtn.textContent = "✕";
  cBtn.setAttribute("aria-label", "Dismiss notification");
  cBtn.addEventListener("click", () => dismiss());
  actions.append(cBtn);
  el.append(actions);
  region.append(el);

  let timer = null;
  let paused = false;
  const dismiss = () => {
    if (timer) clearTimeout(timer);
    try { el.hidePopover?.(); } catch { /* ignore */ }
    el.remove();
  };
  const arm = () => {
    if (timer) clearTimeout(timer);
    timer = setTimeout(() => {
      if (paused || document.querySelector("dialog:modal")) {
        arm();
        return;
      }
      dismiss();
    }, durationMs);
  };
  el.addEventListener("pointerenter", () => { paused = true; });
  el.addEventListener("pointerleave", () => { paused = false; });
  el.addEventListener("focusin", () => { paused = true; });
  el.addEventListener("focusout", () => { paused = false; });

  try { el.showPopover?.(); } catch { /* fallback fixed */ }
  announce(undoFn ? `${message}. Actions available` : message);
  arm();
}

function scheduleUndoableDelete(key, label, commitFn, restoreFn) {
  const timer = setTimeout(() => {
    const entry = state.pendingDeletes.get(key);
    if (!entry) return;
    state.pendingDeletes.delete(key);
    entry.commitFn();
  }, 5200);
  state.pendingDeletes.set(key, { timer, commitFn });
  showToast(`Removed "${label}"`, {
    undoFn: () => {
      const entry = state.pendingDeletes.get(key);
      if (entry) {
        clearTimeout(entry.timer);
        state.pendingDeletes.delete(key);
        restoreFn();
      }
    },
  });
}

function flushPendingDeletes() {
  const entries = Array.from(state.pendingDeletes.values());
  state.pendingDeletes.clear();
  for (const e of entries) {
    clearTimeout(e.timer);
    e.commitFn();
  }
}

// ── Auth & Suite Switcher ────────────────────────────────────────────────────

function showAuthGate(errText = "") {
  state.user = null;
  state.suite = null;
  $("app-shell").hidden = true;
  $("auth-view").hidden = false;
  const errEl = $("auth-error");
  if (errText) {
    errEl.textContent = errText;
    errEl.hidden = false;
  } else {
    errEl.hidden = true;
  }
  initGoogleSignIn();
}

function initGoogleSignIn() {
  const cfg = state.config;
  if (!cfg) return;
  $("dev-login-wrap").hidden = !cfg.dev_bypass_enabled;
  const slot = $("google-signin-slot");
  slot.replaceChildren();
  if (!cfg.google_oauth_client_id || !window.google?.accounts?.id) return;
  window.google.accounts.id.initialize({
    client_id: cfg.google_oauth_client_id,
    callback: async (resp) => {
      try {
        const res = await api("/api/auth/google", { method: "POST", body: { credential: resp.credential } });
        state.user = res.user;
        state.suite = res.suite;
        await enterApp();
      } catch (err) {
        showAuthGate(err.message);
      }
    },
  });
  window.google.accounts.id.renderButton(slot, {
    theme: darkMedia.matches ? "filled_black" : "outline",
    size: "large",
    width: 280,
  });
}

darkMedia.addEventListener("change", () => {
  if (!$("auth-view").hidden) initGoogleSignIn();
  renderSuiteSwitcher();
});

function renderSuiteSwitcher() {
  const btn = $("suite-switcher-btn");
  const list = $("suite-app-list");
  const footer = $("suite-popover-footer");
  const appsSec = $("suite-apps-section");
  const suite = state.suite;
  const apps = suite?.suite_apps || [];
  const isMobile = window.matchMedia("(max-width: 960px)").matches;
  btn.hidden = apps.length === 0 && !isMobile;
  appsSec.hidden = apps.length === 0;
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
    const name = document.createElement("span");
    name.textContent = app.name;
    a.append(dot, name);
    li.append(a);
    list.append(li);
  }

  footer.replaceChildren();
  if (suite?.wake_origin) {
    const hub = document.createElement("a");
    hub.className = "suite-app-link";
    hub.href = suite.wake_origin;
    hub.textContent = "Wake Hub ↗";
    footer.append(hub);
    if (suite.is_admin) {
      const adm = document.createElement("a");
      adm.className = "suite-app-link";
      adm.href = `${suite.wake_origin}/admin`;
      adm.textContent = "Manage Allowlists ↗";
      footer.append(adm);
    }
    footer.hidden = false;
  } else {
    footer.hidden = true;
  }

  const acctEl = $("suite-account-user");
  if (state.user?.email) {
    acctEl.textContent = state.user.email;
    acctEl.hidden = false;
  } else {
    acctEl.hidden = true;
  }
}

// ── Tabs & URL Hash Persistence ──────────────────────────────────────────────

const VALID_TABS = ["overview", "documents", "deductions", "move", "whatif"];

function syncHash() {
  const params = new URLSearchParams();
  params.set("tab", state.activeTab);
  params.set("year", String(state.taxYear));
  const next = `#${params.toString()}`;
  if (location.hash !== next) history.replaceState(null, "", next);
}

function readHash({ resetDefaults = false } = {}) {
  const raw = location.hash.replace(/^#/, "");
  const params = new URLSearchParams(raw);
  const tab = params.get("tab");
  const yr = Number(params.get("year"));
  if (tab && VALID_TABS.includes(tab)) {
    state.activeTab = tab;
  } else if (resetDefaults) {
    state.activeTab = "overview";
  }
  if (yr >= 2024 && yr <= 2030) {
    state.taxYear = yr;
  }
}

function setActiveTab(tab, { updateHash = true } = {}) {
  if (!VALID_TABS.includes(tab)) tab = "overview";
  state.activeTab = tab;
  for (const t of VALID_TABS) {
    const btn = $(`tab-btn-${t}`);
    const panel = $(`panel-${t}`);
    const active = t === tab;
    if (btn) {
      btn.setAttribute("aria-selected", active ? "true" : "false");
      if (active && window.matchMedia("(max-width: 960px)").matches) {
        btn.scrollIntoView({ inline: "center", block: "nearest" });
      }
    }
    if (panel) panel.hidden = !active;
  }
  if (updateHash) syncHash();
}

// ── Advisor Resizable Split-Pane (Group A Standard) ──────────────────────────

function applyAdvisorLayout() {
  const layout = $("workspace-layout");
  const isMobile = window.matchMedia("(max-width: 960px)").matches;
  layout.classList.toggle("advisor-collapsed", !state.advisorOpen);
  $("advisor-scrim").hidden = !(state.advisorOpen && isMobile);
  $("toggle-advisor-btn").setAttribute("aria-expanded", String(state.advisorOpen));
  $("suite-advisor-btn").setAttribute("aria-expanded", String(state.advisorOpen));
  if (!isMobile && state.advisorOpen) {
    const w = window.innerWidth;
    const clamped = Math.max(340, Math.min(Math.max(460, Math.min(Math.floor(0.72 * w), w - 360)), state.advisorWidthPx));
    layout.style.setProperty("--advisor-width", `${clamped}px`);
  }
}

function setAdvisorOpen(open) {
  state.advisorOpen = Boolean(open);
  try { localStorage.setItem("tax.advisorOpen", state.advisorOpen ? "1" : "0"); } catch { /* ignore */ }
  applyAdvisorLayout();
  if (state.advisorOpen) {
    loadAdvisorThreads();
    $("advisor-input")?.focus();
  }
}

function setupAdvisorResizer() {
  const resizer = $("advisor-resizer");
  const layout = $("workspace-layout");
  let dragging = false;

  const clampW = (px) => {
    const w = window.innerWidth;
    const maxW = Math.max(460, Math.min(Math.floor(0.72 * w), w - 360));
    return Math.max(340, Math.min(maxW, Math.round(px)));
  };

  const setW = (px) => {
    state.advisorWidthPx = clampW(px);
    layout.style.setProperty("--advisor-width", `${state.advisorWidthPx}px`);
    try { localStorage.setItem("tax.advisorWidthPx", String(state.advisorWidthPx)); } catch { /* ignore */ }
  };

  resizer.addEventListener("pointerdown", (e) => {
    dragging = true;
    resizer.classList.add("dragging");
    resizer.setPointerCapture(e.pointerId);
  });
  resizer.addEventListener("pointermove", (e) => {
    if (!dragging) return;
    setW(e.clientX);
  });
  const endDrag = () => {
    dragging = false;
    resizer.classList.remove("dragging");
  };
  resizer.addEventListener("pointerup", endDrag);
  resizer.addEventListener("pointercancel", endDrag);
  resizer.addEventListener("dblclick", () => setW(500));
  resizer.addEventListener("keydown", (e) => {
    if (e.key === "ArrowLeft") { e.preventDefault(); setW(state.advisorWidthPx - 28); }
    else if (e.key === "ArrowRight") { e.preventDefault(); setW(state.advisorWidthPx + 28); }
    else if (e.key === "Home") { e.preventDefault(); setW(340); }
    else if (e.key === "End") { e.preventDefault(); setW(640); }
  });
  window.addEventListener("resize", () => applyAdvisorLayout(), { passive: true });
}

// ── Zero-Leak Streaming Proposal Sanitizer (Client Mirror) ───────────────────

function sanitizeStreamingProposals(rawText, fenceTag = "tax-proposal", { isFinal = false } = {}) {
  const marker = `\`\`\`${fenceTag}`.toLowerCase();
  const completeRe = new RegExp("```" + fenceTag + "(?:[ \\t]*(?:\\r?\\n|\\{))[\\s\\S]*?```", "gi");
  const openRe = new RegExp("```" + fenceTag + "(?:[ \\t]*(?:\\r?\\n|\\{|$))", "i");
  let building = false;
  let malformed = "";

  let cleaned = String(rawText || "").replace(completeRe, (match) => {
    if (isFinal) malformed += match + "\n";
    building = true;
    return "";
  });

  const openM = cleaned.match(openRe);
  if (openM && openM.index !== undefined) {
    if (isFinal) malformed += cleaned.slice(openM.index);
    cleaned = cleaned.slice(0, openM.index);
    building = true;
  } else if (!isFinal) {
    const low = cleaned.toLowerCase();
    const maxK = Math.min(marker.length, cleaned.length);
    for (let k = maxK; k >= 1; k -= 1) {
      if (marker.startsWith(low.slice(-k))) {
        cleaned = cleaned.slice(0, cleaned.length - k);
        if (k >= Math.min(6, marker.length)) building = true;
        break;
      }
    }
  }
  return { cleaned: cleaned.trimEnd(), buildingProposal: building && !isFinal, malformed: isFinal ? malformed.trim() : "" };
}

// ── Data Loading & Rendering ─────────────────────────────────────────────────

async function loadOverview() {
  const data = await api(`/api/overview?tax_year=${state.taxYear}`);
  state.data = data;
  renderAll();
}

function renderAll() {
  const d = state.data;
  if (!d) return;
  const comp = d.computation;
  const summ = comp.summary;
  const fed = comp.federal;
  const ca = comp.california;
  const ny = comp.new_york;
  const pied = ny.pied_a_terre;
  const ded = comp.deductions;

  // Year selector & topbar pill
  const yrSel = $("tax-year-select");
  yrSel.replaceChildren();
  for (const yr of d.available_years || [2027, 2026, 2025]) {
    const opt = document.createElement("option");
    opt.value = String(yr);
    opt.textContent = yr === 2027 ? "2027 (CA → NYC)" : `${yr} Tax Year`;
    if (yr === state.taxYear) opt.selected = true;
    yrSel.append(opt);
  }
  $("topbar-summary-pill").textContent = `Est. Tax ${fmtUsd(summ.grand_total_tax_incl_pied_usd)} (${summ.combined_effective_rate_pct.toFixed(1)}%)`;
  $("sample-banner").hidden = !d.is_sample_data;
  $("empty-state-card").hidden = d.has_any_income;
  $("projected-pill").hidden = !comp.rules_projected;
  $("download-ics-btn").href = `/api/reminders.ics?tax_year=${state.taxYear}`;
  $("export-json-btn").href = `/api/export?format=json&tax_year=${state.taxYear}`;

  // Tab counters
  const pendingDocs = (d.documents || []).filter((doc) => doc.status === "expected").length;
  const docBadge = $("docs-pending-badge");
  docBadge.textContent = String(pendingDocs);
  docBadge.hidden = pendingDocs === 0;

  const moveAlertCount = (comp.alerts || []).filter((a) => a.severity === "warn" || a.severity === "danger").length;
  const moveBadge = $("move-alerts-badge");
  moveBadge.textContent = String(moveAlertCount);
  moveBadge.hidden = moveAlertCount === 0;

  // 1. KPI Grid
  const kpiGrid = $("kpi-grid");
  kpiGrid.replaceChildren();
  const bal = summ.total_balance_due_usd;
  const balText = bal > 0 ? `Owe ${fmtUsd(bal)}` : `Refund ${fmtUsd(Math.abs(bal))}`;
  const kpis = [
    {
      label: "Federal AGI",
      value: fmtUsd(comp.income.fed_agi_usd),
      sub: `Taxable ${fmtUsd(fed.taxable_income_usd)} · Treasury saved ${fmtUsd(comp.income.treasury_state_tax_saved_usd)} state tax`,
    },
    {
      label: "Est. Income Tax (Fed + State)",
      value: fmtUsd(summ.total_income_tax_usd),
      sub: `Fed ${fmtUsd(fed.total_tax_usd)} · CA ${fmtUsd(ca.total_tax_usd)} · NY/NYC ${fmtUsd(ny.total_tax_usd)}`,
    },
    {
      label: "Marginal / Effective Rate",
      value: `${summ.combined_marginal_ord_pct.toFixed(1)}% / ${summ.combined_effective_rate_pct.toFixed(1)}%`,
      sub: `LTCG marginal ${summ.combined_marginal_ltcg_pct.toFixed(1)}% (incl. NIIT + state)`,
    },
    {
      label: pied.applicable && !pied.is_exempt ? "Balance Due (+ NYC Surcharge)" : "Est. Balance Due / Refund",
      value: balText,
      sub: pied.applicable
        ? (pied.is_exempt
          ? `NYC Pied-à-Terre Exempt (saves ${fmtUsd(pied.annual_avoided_usd)}/yr)`
          : `Plus ${fmtUsd(pied.calendar_year_owed_usd)} cal-${state.taxYear} (${fmtUsd(pied.annual_owed_usd)}/yr) NYC surcharge`)
        : `Paid/Withheld ${fmtUsd(summ.total_paid_usd)} · Safe Harbor ${comp.safe_harbor.federal.met ? "Met" : "Short"}`,
      cls: bal > 2500 ? "text-warm" : bal <= 0 ? "text-ok" : "",
    },
  ];
  for (const k of kpis) {
    const card = document.createElement("div");
    card.className = "kpi-card";
    const lbl = document.createElement("div");
    lbl.className = "kpi-label";
    lbl.textContent = k.label;
    const val = document.createElement("div");
    val.className = `kpi-value num ${k.cls || ""}`;
    val.textContent = k.value;
    const sub = document.createElement("div");
    sub.className = "kpi-sub";
    sub.textContent = k.sub;
    card.append(lbl, val, sub);
    kpiGrid.append(card);
  }

  // 2. Alerts
  const alerts = comp.alerts || [];
  $("alerts-card").hidden = alerts.length === 0;
  const aList = $("alerts-list");
  aList.replaceChildren();
  for (const a of alerts) {
    const row = document.createElement("div");
    row.className = `alert-row alert-${a.severity}`;
    const body = document.createElement("div");
    const t = document.createElement("strong");
    t.textContent = a.title;
    const p = document.createElement("div");
    p.className = "meta-inline";
    p.textContent = a.detail;
    body.append(t, p);
    const pill = document.createElement("span");
    pill.className = `pill ${a.severity === "danger" ? "pill-danger" : a.severity === "warn" ? "pill-warn" : "pill-accent"}`;
    pill.textContent = a.severity === "danger" ? "Action" : a.severity === "warn" ? "Watch" : "Note";
    row.append(body, pill);
    aList.append(row);
  }

  // 3. Charts
  $("bracket-sub").textContent = fed.next_bracket_headroom_usd !== null
    ? `${fmtUsd(fed.next_bracket_headroom_usd)} ordinary headroom before next federal bracket · SALT cap ${fmtUsd(ded.effective_salt_cap_usd)}`
    : `Top 37% federal bracket · 35% itemized cap active`;
  const jurParts = [ca.form, ny.form].filter((x) => x && x !== "None");
  if (pied.applicable) jurParts.push(pied.is_exempt ? "NYC Surcharge Exempt" : "+ NYC Surcharge");
  $("jurisdiction-sub").textContent = jurParts.join(" · ") || "Federal Form 1040";
  renderBracketStackChart($("bracket-chart"), comp);
  renderTaxBreakdownDonut($("donut-chart"), comp);

  // 4. Income Table
  renderIncomeTable(d.income_items || []);
  // 5. Bridges Strip
  renderBridgesGrid(d.bridges || {});
  // 6. Documents Table
  renderDocumentsTable(d.documents || []);
  // 7. Deductions & Bunching
  renderDeductionComparison(ded);
  renderBunchingChart($("bunching-chart"), d.bunching);
  renderDeductionsTable(d.deduction_items || []);
  // 8. Profile, Safe Harbor, Payments, LLC & Move Checklist
  hydrateProfileForm(d.profile, comp);
  renderSafeHarborAndPayments(comp, d.tax_payments || []);
  renderSideEntities(d.side_entities || [], d.bridges?.spending);
  renderMoveChecklist(d.move_checklist || []);
  // 9. What-If & Filing Packet
  renderSavedScenarios(d.scenarios || []);
  renderFilingPacket(d);
}

function renderIncomeTable(items) {
  const tbody = $("income-tbody");
  tbody.replaceChildren();
  if (!items.length) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 6;
    td.className = "muted";
    td.textContent = "No income items recorded for this tax year yet.";
    tr.append(td);
    tbody.append(tr);
    return;
  }
  for (const item of items) {
    const tr = document.createElement("tr");
    const th = document.createElement("th");
    th.scope = "row";
    const strong = document.createElement("div");
    strong.className = "strong";
    strong.textContent = item.label;
    th.append(strong);
    if (item.payer || item.memo) {
      const m = document.createElement("div");
      m.className = "meta-inline";
      m.textContent = [item.payer, item.event_date, item.memo].filter(Boolean).join(" · ");
      th.append(m);
    }

    const tdCat = document.createElement("td");
    tdCat.dataset.label = "Category";
    const badge = document.createElement("span");
    badge.className = item.category === "interest_treasury" ? "pill pill-ok" : "badge";
    badge.textContent = INCOME_LABELS[item.category] || item.category;
    tdCat.append(badge);

    const tdSrc = document.createElement("td");
    tdSrc.dataset.label = "State Source";
    tdSrc.textContent = SOURCE_LABELS[item.state_source] || item.state_source;

    const tdAmt = document.createElement("td");
    tdAmt.dataset.label = "Amount";
    tdAmt.className = "num strong";
    tdAmt.textContent = fmtUsd(item.amount_usd);

    const stWh = (item.ca_withheld_usd || 0) + (item.ny_withheld_usd || 0) + (item.nyc_withheld_usd || 0);
    const tdWh = document.createElement("td");
    tdWh.dataset.label = "Withheld";
    tdWh.className = "num muted";
    tdWh.textContent = `${fmtUsd(item.fed_withheld_usd)} / ${fmtUsd(stWh)}`;

    const tdAct = document.createElement("td");
    tdAct.dataset.label = "Actions";
    const acts = document.createElement("div");
    acts.className = "row-actions";
    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn-icon";
    delBtn.textContent = "✕";
    delBtn.setAttribute("aria-label", `Remove ${item.label}`);
    delBtn.addEventListener("click", () => {
      const snapshot = [...state.data.income_items];
      state.data.income_items = snapshot.filter((x) => x.id !== item.id);
      renderIncomeTable(state.data.income_items);
      scheduleUndoableDelete(
        `inc:${item.id}`,
        item.label,
        () => fetch(`/api/income/${item.id}`, { method: "DELETE", keepalive: true }).then(() => loadOverview()),
        () => { state.data.income_items = snapshot; renderIncomeTable(snapshot); },
      );
    });
    acts.append(delBtn);
    tdAct.append(acts);

    tr.append(th, tdCat, tdSrc, tdAmt, tdWh, tdAct);
    tbody.append(tr);
  }
}

function renderBridgesGrid(bridges) {
  const grid = $("bridges-grid");
  grid.replaceChildren();
  const defs = [
    { key: "giving", title: "Giving Planner", detail: (b) => `Deductible giving ${fmtUsd(b.total_deductible_giving_usd)} (DAF stock ${fmtUsd(b.daf_stock_contributions_fmv_usd)}, direct ${fmtUsd(b.direct_charitable_grants_usd)})` },
    { key: "spending", title: "Spending Tracker", detail: (b) => `Taxes paid ${fmtUsd(b.tax_paid_usd)} · LLC inflows ${fmtUsd(b.llc?.gross_inflows_usd)} / expenses ${fmtUsd(b.llc?.gross_expenses_usd)}` },
    { key: "portfolio", title: "Portfolio Planner", detail: (b) => `Investable ${fmtUsd(b.total_investable_usd)} · Legacy low-basis sleeve ${fmtUsd(b.legacy_value_usd)}` },
  ];
  for (const def of defs) {
    const b = bridges[def.key] || {};
    const card = document.createElement("div");
    card.className = "sub-card";
    const head = document.createElement("div");
    head.className = "row-inline";
    head.style.justifyContent = "space-between";
    const title = document.createElement("strong");
    title.textContent = def.title;
    const pill = document.createElement("span");
    pill.className = `pill ${b.found ? "pill-ok" : b.configured ? "pill-warn" : "pill-muted"}`;
    pill.textContent = b.found ? "Connected" : b.configured ? "No Data / Offline" : "Unconfigured";
    head.append(title, pill);
    const body = document.createElement("div");
    body.className = "meta-inline";
    body.textContent = b.found ? def.detail(b) : (b.reason || "Pair bridge token in .env via ./setup.sh");
    card.append(head, body);
    grid.append(card);
  }
}

function renderDocumentsTable(docs) {
  const tbody = $("docs-tbody");
  tbody.replaceChildren();
  if (!docs.length) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 5;
    td.className = "muted";
    td.textContent = "No forms tracked yet. Drop a PDF above or add expected W-2 / 1099 forms.";
    tr.append(td);
    tbody.append(tr);
    return;
  }
  const nextStatus = { expected: "received", received: "verified", verified: "expected" };
  for (const doc of docs) {
    const tr = document.createElement("tr");
    const th = document.createElement("th");
    th.scope = "row";
    const title = document.createElement("div");
    title.className = "strong";
    title.textContent = `${doc.form_type} — ${doc.issuer}`;
    th.append(title);
    if (doc.account_mask) {
      const m = document.createElement("div");
      m.className = "meta-inline";
      m.textContent = `Account ${doc.account_mask}`;
      th.append(m);
    }

    const tdSt = document.createElement("td");
    tdSt.dataset.label = "Status";
    const pill = document.createElement("span");
    pill.className = `pill ${doc.status === "verified" ? "pill-ok" : doc.status === "received" ? "pill-accent" : "pill-warn"}`;
    pill.textContent = doc.status.charAt(0).toUpperCase() + doc.status.slice(1);
    tdSt.append(pill);

    const tdDt = document.createElement("td");
    tdDt.dataset.label = "Received";
    tdDt.className = "num muted";
    tdDt.textContent = doc.received_date || "—";

    const tdNotes = document.createElement("td");
    tdNotes.dataset.label = "Notes";
    const red = doc.pii_redactions || {};
    const redParts = Object.entries(red).map(([k, v]) => `${v} ${k}`);
    tdNotes.textContent = [doc.notes, redParts.length ? `Redacted: ${redParts.join(", ")}` : ""].filter(Boolean).join(" · ") || "—";

    const tdAct = document.createElement("td");
    tdAct.dataset.label = "Actions";
    const acts = document.createElement("div");
    acts.className = "row-actions";
    const cycBtn = document.createElement("button");
    cycBtn.type = "button";
    cycBtn.className = "btn btn-sm";
    cycBtn.textContent = doc.status === "expected" ? "Mark Received" : doc.status === "received" ? "Verify" : "Reset";
    cycBtn.addEventListener("click", async () => {
      const target = nextStatus[doc.status] || "received";
      await api(`/api/documents/${doc.id}`, {
        method: "PATCH",
        body: { status: target, received_date: target === "expected" ? "" : (doc.received_date || new Date().toISOString().slice(0, 10)) },
      });
      await loadOverview();
    });
    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn-icon";
    delBtn.textContent = "✕";
    delBtn.setAttribute("aria-label", `Remove ${doc.form_type}`);
    delBtn.addEventListener("click", async () => {
      await api(`/api/documents/${doc.id}`, { method: "DELETE" });
      await loadOverview();
    });
    acts.append(cycBtn, delBtn);
    tdAct.append(acts);

    tr.append(th, tdSt, tdDt, tdNotes, tdAct);
    tbody.append(tr);
  }
}

function renderDeductionComparison(ded) {
  const grid = $("deduction-compare-grid");
  grid.replaceChildren();
  const cols = [
    {
      title: "Federal (Form 1040)",
      mode: ded.fed_uses_itemized ? "Itemizing" : "Standard",
      used: ded.fed_deduction_used_usd,
      std: ded.fed_standard_usd,
      lines: [
        `SALT Allowed: ${fmtUsd(ded.allowed_salt_usd)} / ${fmtUsd(ded.raw_salt_usd)} (cap ${fmtUsd(ded.effective_salt_cap_usd)})`,
        `Mortgage Interest: ${fmtUsd(ded.mortgage_interest)}`,
        `Charitable Allowed: ${fmtUsd(ded.fed_charity_deductible_usd)} (0.5% floor: -${fmtUsd(ded.charity_floor_usd)})`,
        ded.fed_itemized_35_cap_cut_usd > 0 ? `35% Top-Bracket Cap Reduction: -${fmtUsd(ded.fed_itemized_35_cap_cut_usd)}` : `Advantage over Std: ${fmtUsd(ded.fed_itemized_advantage_usd)}`,
      ],
    },
    {
      title: "California (Schedule CA)",
      mode: ded.ca_uses_itemized ? "Itemizing" : "Standard",
      used: ded.ca_uses_itemized ? ded.ca_itemized_net_usd : ded.ca_standard_usd,
      std: ded.ca_standard_usd,
      lines: [
        `Uncapped Property Tax + Mortgage + Charity (no 0.5% floor): ${fmtUsd(ded.ca_itemized_raw_usd)}`,
        `CA High-Income 6% Reduction: -${fmtUsd(ded.ca_itemized_cut_usd)}`,
        `Net CA Itemized: ${fmtUsd(ded.ca_itemized_net_usd)} vs. Std ${fmtUsd(ded.ca_standard_usd)}`,
      ],
    },
    {
      title: "New York (Form IT-196)",
      mode: ded.ny_uses_itemized ? "Itemizing" : "Standard",
      used: ded.ny_uses_itemized ? ded.ny_itemized_net_usd : ded.ny_standard_usd,
      std: ded.ny_standard_usd,
      lines: [
        `Uncapped Property Tax + Mortgage + Charity: ${fmtUsd(ded.ny_itemized_raw_usd)}`,
        `NY IT-196 High-Income Clawback: -${fmtUsd(ded.ny_itemized_cut_usd)}`,
        `Net NY Itemized: ${fmtUsd(ded.ny_itemized_net_usd)} vs. Std ${fmtUsd(ded.ny_standard_usd)}`,
      ],
    },
  ];
  for (const c of cols) {
    const box = document.createElement("div");
    box.className = "sub-card";
    const head = document.createElement("div");
    head.className = "row-inline";
    head.style.justifyContent = "space-between";
    const t = document.createElement("strong");
    t.textContent = c.title;
    const pill = document.createElement("span");
    pill.className = `pill ${c.mode === "Itemizing" ? "pill-ok" : "pill-muted"}`;
    pill.textContent = `${c.mode} ${fmtUsd(c.used)}`;
    head.append(t, pill);
    box.append(head);
    for (const line of c.lines) {
      const p = document.createElement("div");
      p.className = "meta-inline";
      p.textContent = line;
      box.append(p);
    }
    grid.append(box);
  }
}

function renderDeductionsTable(items) {
  const tbody = $("deductions-tbody");
  tbody.replaceChildren();
  if (!items.length) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 5;
    td.className = "muted";
    td.textContent = "No deductions logged yet.";
    tr.append(td);
    tbody.append(tr);
    return;
  }
  for (const item of items) {
    const tr = document.createElement("tr");
    const th = document.createElement("th");
    th.scope = "row";
    const s = document.createElement("div");
    s.className = "strong";
    s.textContent = item.label;
    th.append(s);
    const meta = [item.recipient, item.cost_basis_usd !== null ? `Basis ${fmtUsd(item.cost_basis_usd)}` : "", item.memo].filter(Boolean).join(" · ");
    if (meta) {
      const m = document.createElement("div");
      m.className = "meta-inline";
      m.textContent = meta;
      th.append(m);
    }

    const tdCat = document.createElement("td");
    tdCat.dataset.label = "Category";
    const b = document.createElement("span");
    b.className = "badge";
    b.textContent = DEDUCTION_LABELS[item.category] || item.category;
    tdCat.append(b);

    const tdRec = document.createElement("td");
    tdRec.dataset.label = "Receipt";
    const isCharLarge = (item.category === "charity_cash" || item.category === "charity_stock") && item.amount_usd >= 250;
    const rBtn = document.createElement("button");
    rBtn.type = "button";
    rBtn.className = `pill ${item.receipt_verified ? "pill-ok" : isCharLarge ? "pill-warn" : "pill-muted"}`;
    rBtn.style.cursor = "pointer";
    rBtn.textContent = item.receipt_verified ? "Verified ✓" : isCharLarge ? "Needs Receipt" : "Unchecked";
    rBtn.addEventListener("click", async () => {
      await api(`/api/deductions/${item.id}`, { method: "PATCH", body: { receipt_verified: !item.receipt_verified } });
      await loadOverview();
    });
    tdRec.append(rBtn);

    const tdAmt = document.createElement("td");
    tdAmt.dataset.label = "Amount";
    tdAmt.className = "num strong";
    tdAmt.textContent = fmtUsd(item.amount_usd);

    const tdAct = document.createElement("td");
    tdAct.dataset.label = "Actions";
    const acts = document.createElement("div");
    acts.className = "row-actions";
    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn-icon";
    delBtn.textContent = "✕";
    delBtn.setAttribute("aria-label", `Remove ${item.label}`);
    delBtn.addEventListener("click", () => {
      const snap = [...state.data.deduction_items];
      state.data.deduction_items = snap.filter((x) => x.id !== item.id);
      renderDeductionsTable(state.data.deduction_items);
      scheduleUndoableDelete(
        `ded:${item.id}`,
        item.label,
        () => fetch(`/api/deductions/${item.id}`, { method: "DELETE", keepalive: true }).then(() => loadOverview()),
        () => { state.data.deduction_items = snap; renderDeductionsTable(snap); },
      );
    });
    acts.append(delBtn);
    tdAct.append(acts);

    tr.append(th, tdCat, tdRec, tdAmt, tdAct);
    tbody.append(tr);
  }
}

function hydrateProfileForm(prof, comp) {
  $("prof-status").value = prof.filing_status || "single";
  $("prof-residency").value = prof.residency_mode || "ca_full";
  $("prof-move-date").value = prof.move_date || "";
  $("prof-nyc-resident").checked = Boolean(prof.nyc_resident);
  $("prof-ca-days").value = String(prof.ca_days || 0);
  $("prof-ny-days").value = String(prof.ny_days || 0);
  $("prof-prior-agi").value = String(prof.prior_year_fed_agi || 0);
  $("prof-prior-fed").value = String(prof.prior_year_fed_tax || 0);
  $("prof-prior-ca").value = String(prof.prior_year_ca_tax || 0);
  $("prof-prior-ny").value = String(prof.prior_year_ny_tax || 0);
  $("prof-cap-cf").value = String(prof.capital_loss_carryforward_usd || 0);
  $("prof-char-cf").value = String(prof.charitable_carryforward_usd || 0);
  $("prof-pied-enabled").checked = Boolean(prof.nyc_pied_a_terre_enabled);
  $("prof-pied-class").value = prof.nyc_property_class || "class2_condo_coop";
  $("prof-pied-val").value = String(prof.nyc_dof_market_value_usd || 0);
  $("prof-pied-exempt").value = prof.nyc_exempt_reason || "none";
  $("prof-notes").value = prof.tax_notes || "";

  const pied = comp.new_york.pied_a_terre;
  const pill = $("pied-status-pill");
  const line = $("pied-summary-line");
  if (!pied.enabled) {
    pill.className = "pill pill-muted";
    pill.textContent = "Disabled";
    line.textContent = "Enable if you own an NYC condo/co-op (≥$1M DOF) or Class 1 home (≥$5M DOF) before establishing NYC primary residency.";
  } else if (!pied.applicable) {
    pill.className = "pill pill-ok";
    pill.textContent = "Below Threshold";
    line.textContent = `DOF market value (${fmtUsd(pied.dof_market_value_usd)}) is below the ${fmtUsd(pied.threshold_usd)} surcharge threshold (or pre-July 2026).`;
  } else if (pied.is_exempt) {
    pill.className = "pill pill-ok";
    pill.textContent = `Exempt (Saves ${fmtUsd(pied.annual_avoided_usd)}/yr)`;
    line.textContent = `Exempt via ${pied.exempt_reason.replaceAll("_", " ")}. Without exemption, ${pied.rate_pct}% on ${fmtUsd(pied.dof_market_value_usd)} would cost ${fmtUsd(pied.annual_avoided_usd)}/yr.`;
  } else {
    pill.className = "pill pill-warn";
    pill.textContent = `${fmtUsd(pied.annual_owed_usd)}/yr (${pied.rate_pct}%)`;
    line.textContent = `Active surcharge: ${fmtUsd(pied.calendar_year_owed_usd)} for calendar ${state.taxYear} (${fmtUsd(pied.annual_owed_usd)}/yr full run-rate). Moving to NYC as your primary residence drops this to $0.`;
  }
}

function renderSafeHarborAndPayments(comp, payments) {
  const grid = $("safe-harbor-grid");
  grid.replaceChildren();
  for (const [key, label] of [["federal", "Federal"], ["ca", "California"], ["ny", "NY / NYC"]]) {
    const sh = comp.safe_harbor[key];
    const box = document.createElement("div");
    box.className = "sub-card";
    const head = document.createElement("div");
    head.className = "row-inline";
    head.style.justifyContent = "space-between";
    const t = document.createElement("strong");
    t.textContent = label;
    const pill = document.createElement("span");
    pill.className = `pill ${sh.met ? "pill-ok" : "pill-warn"}`;
    pill.textContent = sh.met ? "Safe Harbor Met" : `Short ${fmtUsd(sh.shortfall_usd)}`;
    head.append(t, pill);
    const meta = document.createElement("div");
    meta.className = "meta-inline num";
    meta.textContent = `Paid ${fmtUsd(sh.paid_usd)} / Req ${fmtUsd(sh.required_usd)}`;
    box.append(head, meta);
    grid.append(box);
  }

  const tbody = $("payments-tbody");
  tbody.replaceChildren();
  if (!payments.length) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 5;
    td.className = "muted";
    td.textContent = "No estimated payments logged yet (W-2 withholding is counted automatically).";
    tr.append(td);
    tbody.append(tr);
    return;
  }
  for (const p of payments) {
    const tr = document.createElement("tr");
    const th = document.createElement("th");
    th.scope = "row";
    th.textContent = p.jurisdiction.toUpperCase();
    const tdT = document.createElement("td");
    tdT.dataset.label = "Type";
    tdT.textContent = p.payment_type.replaceAll("_", " ").toUpperCase();
    const tdD = document.createElement("td");
    tdD.dataset.label = "Date";
    tdD.className = "num muted";
    tdD.textContent = p.pay_date || "—";
    const tdA = document.createElement("td");
    tdA.dataset.label = "Amount";
    tdA.className = "num strong";
    tdA.textContent = fmtUsd(p.amount_usd);
    const tdAct = document.createElement("td");
    tdAct.dataset.label = "Actions";
    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn-icon";
    delBtn.textContent = "✕";
    delBtn.setAttribute("aria-label", "Remove payment");
    delBtn.addEventListener("click", async () => {
      await api(`/api/payments/${p.id}`, { method: "DELETE" });
      await loadOverview();
    });
    tdAct.append(delBtn);
    tr.append(th, tdT, tdD, tdA, tdAct);
    tbody.append(tr);
  }
}

function renderSideEntities(entities, spendingBridge) {
  const list = $("entities-list");
  list.replaceChildren();
  if (!entities.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "No LLC or side entity added yet. Add your single-member hobby LLC to track CA Form 568 ($800) exit and federal $0-gross documentation.";
    list.append(p);
    return;
  }
  const spLlc = spendingBridge?.found ? spendingBridge.llc : null;
  for (const ent of entities) {
    const effRev = Math.max(ent.gross_revenue_usd || 0, spLlc?.gross_inflows_usd || 0);
    const fedClean = ent.entity_type === "single_member_llc" && effRev === 0;
    const caActive = ent.ca_nexus && !["cancelled", "na"].includes(ent.ca_568_status);

    const card = document.createElement("div");
    card.className = `alert-row ${caActive || !fedClean ? "alert-warn" : ""}`;
    const left = document.createElement("div");
    const head = document.createElement("div");
    head.className = "row-inline";
    const strong = document.createElement("strong");
    strong.textContent = `${ent.name} (${ent.formation_state})`;
    const fedPill = document.createElement("span");
    fedPill.className = `pill ${fedClean ? "pill-ok" : "pill-warn"}`;
    fedPill.textContent = fedClean ? "Fed 1040: Excluded ($0 Gross)" : `Gross Receipts ${fmtUsd(effRev)}`;
    const caPill = document.createElement("span");
    caPill.className = `pill ${caActive ? "pill-warn" : "pill-ok"}`;
    caPill.textContent = caActive ? `CA 568: ${ent.ca_568_status} ($800)` : "CA Exit Clean";
    head.append(strong, fedPill, caPill);

    const sub = document.createElement("div");
    sub.className = "meta-inline";
    sub.textContent = `Expenses: ${fmtUsd(ent.expenses_usd)} · NY IT-204-LL: ${ent.ny_nexus && effRev > 0 ? "$25 fee" : "$0 (no NY source income)"}${ent.renewal_due_date ? ` · Cutoff ${ent.renewal_due_date}` : ""}`;
    left.append(head, sub);
    if (ent.notes) {
      const n = document.createElement("div");
      n.className = "meta-inline";
      n.textContent = ent.notes;
      left.append(n);
    }

    const acts = document.createElement("div");
    acts.className = "row-actions";
    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "btn btn-sm";
    editBtn.textContent = "Edit";
    editBtn.addEventListener("click", () => openEntityModal(ent));
    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn-icon";
    delBtn.textContent = "✕";
    delBtn.setAttribute("aria-label", `Remove ${ent.name}`);
    delBtn.addEventListener("click", async () => {
      if (await openConfirm("Delete Side Entity", `Remove ${ent.name} from Tax Checkup?`, "Delete")) {
        await api(`/api/entities/${ent.id}`, { method: "DELETE" });
        await loadOverview();
      }
    });
    acts.append(editBtn, delBtn);
    card.append(left, acts);
    list.append(card);
  }
}

function renderMoveChecklist(steps) {
  const doneCount = steps.filter((s) => s.completed).length;
  $("checklist-progress").textContent = `${doneCount} of ${steps.length} CA → NYC transition proof steps completed.`;
  const list = $("move-checklist-list");
  list.replaceChildren();
  for (const s of steps) {
    const row = document.createElement("div");
    row.className = "checklist-row";
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.checked = Boolean(s.completed);
    cb.id = `chk-${s.id}`;
    cb.addEventListener("change", async () => {
      await api(`/api/move-checklist/${s.id}`, {
        method: "PATCH",
        body: { completed: cb.checked, completed_date: cb.checked ? new Date().toISOString().slice(0, 10) : "" },
      });
      await loadOverview();
    });
    const body = document.createElement("div");
    body.style.flex = "1";
    const lbl = document.createElement("label");
    lbl.htmlFor = cb.id;
    lbl.className = "strong";
    lbl.style.cursor = "pointer";
    lbl.textContent = s.title;
    const det = document.createElement("div");
    det.className = "meta-inline";
    det.textContent = s.detail + (s.completed_date ? ` · Done ${s.completed_date}` : "");
    body.append(lbl, det);
    row.append(cb, body);
    list.append(row);
  }
}

function renderSavedScenarios(scenarios) {
  const list = $("saved-scenarios-list");
  list.replaceChildren();
  if (!scenarios.length) return;
  const h = document.createElement("div");
  h.className = "kpi-label";
  h.textContent = "Saved Scenarios";
  list.append(h);
  for (const sc of scenarios) {
    const row = document.createElement("div");
    row.className = "alert-row";
    const left = document.createElement("div");
    const t = document.createElement("strong");
    t.textContent = sc.name;
    const d = sc.deltas || {};
    const m = document.createElement("div");
    m.className = "meta-inline num";
    m.textContent = `Total Tax Δ ${d.total_tax_usd >= 0 ? "+" : ""}${fmtUsd(d.total_tax_usd)} (Fed ${fmtUsd(d.federal_tax_usd)} · CA ${fmtUsd(d.ca_tax_usd)} · NY/NYC ${fmtUsd(d.ny_nyc_tax_usd)})${sc.notes ? ` — ${sc.notes}` : ""}`;
    left.append(t, m);
    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn-icon";
    delBtn.textContent = "✕";
    delBtn.setAttribute("aria-label", `Delete scenario ${sc.name}`);
    delBtn.addEventListener("click", async () => {
      await api(`/api/scenarios/${sc.id}`, { method: "DELETE" });
      await loadOverview();
    });
    row.append(left, delBtn);
    list.append(row);
  }
}

function renderFilingPacket(d) {
  const yoy = d.yoy_diff;
  const yoyEl = $("yoy-diff-strip");
  if (yoy) {
    yoyEl.hidden = false;
    yoyEl.replaceChildren();
    const strong = document.createElement("strong");
    strong.textContent = `Year-over-Year Delta (${yoy.prior_year} → ${d.tax_year})`;
    const line = document.createElement("div");
    line.className = "meta-inline num";
    line.textContent = `Fed AGI ${yoy.fed_agi_delta_usd >= 0 ? "+" : ""}${fmtUsd(yoy.fed_agi_delta_usd)} · Fed Tax ${fmtUsd(yoy.fed_tax_delta_usd)} · CA ${fmtUsd(yoy.ca_tax_delta_usd)} · NY/NYC ${fmtUsd(yoy.ny_tax_delta_usd)} · NYC Pied-à-Terre ${fmtUsd(yoy.pied_delta_usd)} · Net Total ${yoy.total_tax_delta_usd >= 0 ? "+" : ""}${fmtUsd(yoy.total_tax_delta_usd)}`;
    yoyEl.append(strong, line);
  } else {
    yoyEl.hidden = true;
  }

  const comp = d.computation;
  const inc = comp.income;
  const ded = comp.deductions;
  const fed = comp.federal;
  const ca = comp.california;
  const ny = comp.new_york;
  const pied = ny.pied_a_terre;

  const body = $("filing-packet-body");
  body.replaceChildren();

  const sections = [
    {
      title: `Federal Form 1040 (${d.tax_year} · ${comp.filing_status.toUpperCase()})`,
      rows: [
        ["Line 1a — W-2 Wages", fmtUsd(inc.w2)],
        ["Line 2b — Taxable Interest (Bank + Treasury)", fmtUsd(inc.interest_bank + inc.interest_treasury)],
        ["  ↳ U.S. Treasury Interest (State-Exempt)", fmtUsd(inc.interest_treasury)],
        ["Line 3a / 3b — Qualified / Total Dividends", `${fmtUsd(inc.div_qualified)} / ${fmtUsd(inc.div_qualified + inc.div_ordinary)}`],
        ["Line 7 — Net Capital Gain / (Loss)", fmtUsd(inc.net_capital_gain_or_loss_usd)],
        ["Line 11 — Adjusted Gross Income (AGI)", fmtUsd(inc.fed_agi_usd)],
        [`Line 12 — ${ded.fed_uses_itemized ? "Itemized (Sch. A)" : "Standard"} Deduction`, fmtUsd(ded.fed_deduction_used_usd)],
        ["  ↳ SALT Allowed / Charity Allowed", `${fmtUsd(ded.allowed_salt_usd)} / ${fmtUsd(ded.fed_charity_deductible_usd)}`],
        ["Line 15 — Taxable Income", fmtUsd(fed.taxable_income_usd)],
        ["Line 24 — Total Federal Tax (incl. NIIT/Addl Med)", fmtUsd(fed.total_tax_usd)],
        ["Total Withheld + Estimated Paid", fmtUsd(fed.paid_total_usd)],
        ["Estimated Federal Balance Due / (Refund)", fmtUsd(fed.balance_due_usd)],
      ],
    },
    {
      title: `State & Local Packet (${ca.form} · ${ny.form})`,
      rows: [
        ["CA AGI (Worldwide, excl. Treasury Int.)", fmtUsd(ca.agi_worldwide_usd)],
        ["CA Source Ratio / CA Tax", `${(ca.source_ratio * 100).toFixed(1)}% → ${fmtUsd(ca.total_tax_usd)}`],
        ["CA Balance Due / (Refund)", fmtUsd(ca.balance_due_usd)],
        ["CA SDI Payroll (Info, 1.3% uncapped)", fmtUsd(ca.sdi_payroll_info_usd)],
        ["NY AGI (Worldwide, excl. Treasury Int.)", fmtUsd(ny.agi_worldwide_usd)],
        ["NY State Tax (after Resident Credit)", fmtUsd(ny.state_tax_usd)],
        ["NYC Resident Income Tax", fmtUsd(ny.nyc_tax_usd)],
        ["NY / NYC Balance Due / (Refund)", fmtUsd(ny.balance_due_usd)],
        ["NYC Pied-à-Terre Surcharge (Cal. Year)", pied.is_exempt ? `Exempt ($0 — saves ${fmtUsd(pied.annual_avoided_usd)}/yr)` : fmtUsd(pied.calendar_year_owed_usd)],
        ["Next-Year Carryforwards (Cap Loss / Charity)", `${fmtUsd(inc.next_capital_loss_cf_usd)} / ${fmtUsd(ded.next_charity_cf_usd)}`],
      ],
    },
  ];

  for (const sec of sections) {
    const card = document.createElement("div");
    card.className = "sub-card";
    const h = document.createElement("strong");
    h.textContent = sec.title;
    card.append(h);
    for (const [k, v] of sec.rows) {
      const r = document.createElement("div");
      r.className = "row-inline";
      r.style.justifyContent = "space-between";
      r.style.borderBottom = "1px solid var(--border)";
      r.style.padding = "0.28rem 0";
      const kl = document.createElement("span");
      kl.className = "muted";
      kl.textContent = k;
      const vl = document.createElement("span");
      vl.className = "num strong";
      vl.textContent = v;
      r.append(kl, vl);
      card.append(r);
    }
    body.append(card);
  }
}

// ── Modals & Form Handlers ───────────────────────────────────────────────────

function openEntityModal(ent = null) {
  state.editingEntityId = ent ? ent.id : null;
  $("entity-dialog-title").textContent = ent ? `Edit ${ent.name}` : "Add Side Entity / Hobby LLC";
  $("ent-name").value = ent?.name || "";
  $("ent-type").value = ent?.entity_type || "single_member_llc";
  $("ent-state").value = ent?.formation_state || "CA";
  $("ent-treatment").value = ent?.tax_treatment || "hobby_unreported";
  $("ent-gross").value = String(ent?.gross_revenue_usd ?? 0);
  $("ent-exp").value = String(ent?.expenses_usd ?? 0);
  $("ent-ca568").value = ent?.ca_568_status || "pending";
  $("ent-renewal").value = ent?.renewal_due_date || "";
  $("ent-ca-nexus").checked = ent ? Boolean(ent.ca_nexus) : true;
  $("ent-ny-nexus").checked = ent ? Boolean(ent.ny_nexus) : false;
  $("ent-notes").value = ent?.notes || "";
  $("entity-dialog").showModal();
}

async function handleDocumentUpload(file) {
  if (!file) return;
  const st = $("extract-status");
  st.textContent = `Extracting & scrubbing PII from ${file.name}…`;
  st.hidden = false;
  const fd = new FormData();
  fd.append("file", file);
  fd.append("tax_year", String(state.taxYear));
  try {
    const res = await api("/api/documents/extract", { method: "POST", body: fd });
    state.lastExtraction = res.extraction;
    st.textContent = `Parsed ${res.extraction.form_type} (${res.extraction.extractor_mode}) — raw file purged.`;
    renderExtractionPreview(res.extraction);
    await loadOverview();
  } catch (err) {
    st.textContent = `Extraction error: ${err.message}`;
    showToast(err.message, { danger: true });
  }
}

function renderExtractionPreview(ext) {
  const card = $("extract-review-card");
  card.hidden = false;
  $("extract-review-title").textContent = `${ext.form_type} — ${ext.issuer}`;
  const reds = Object.entries(ext.pii_redactions || {}).map(([k, v]) => `${v} ${k}`);
  $("extract-redactions-meta").textContent =
    `Mode: ${ext.extractor_mode} · Raw file purged ✓` +
    (reds.length ? ` · PII scrubbed locally: ${reds.join(", ")}` : " · Zero raw PII detected");

  const body = $("extract-review-body");
  body.replaceChildren();
  const inc = ext.suggested_income || [];
  const deds = ext.suggested_deductions || [];
  if (!inc.length && !deds.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = ext.notes || "Form logged in checklist. No numeric boxes auto-detected — add lines manually if needed.";
    body.append(p);
    $("extract-import-btn").hidden = true;
    return;
  }
  $("extract-import-btn").hidden = false;
  for (const i of inc) {
    const div = document.createElement("div");
    div.className = "meta-inline num";
    div.textContent = `+ Income [${INCOME_LABELS[i.category] || i.category}] ${i.label}: ${fmtUsd(i.amount_usd)}`;
    body.append(div);
  }
  for (const d of deds) {
    const div = document.createElement("div");
    div.className = "meta-inline num";
    div.textContent = `+ Deduction [${DEDUCTION_LABELS[d.category] || d.category}] ${d.label}: ${fmtUsd(d.amount_usd)}`;
    body.append(div);
  }
}

// ── AI Tax Advisor (Threads, SSE Streaming & 1-Click Proposals) ──────────────

async function loadAdvisorThreads() {
  if (state._threadsInFlight) return state._threadsInFlight;
  state._threadsInFlight = (async () => {
    try {
      const res = await api("/api/chat/threads");
      state.threads = res.threads || [];
      if (!state.activeThreadId || !state.threads.some((t) => t.id === state.activeThreadId)) {
        state.activeThreadId = state.threads[0]?.id || "";
      }
      renderThreadSelect();
      if (state.activeThreadId) await loadActiveThreadMessages();
    } finally {
      state._threadsInFlight = null;
    }
  })();
  return state._threadsInFlight;
}

function renderThreadSelect() {
  const sel = $("chat-thread-select");
  sel.replaceChildren();
  for (const t of state.threads) {
    const opt = document.createElement("option");
    opt.value = t.id;
    opt.textContent = t.title || "Tax Advisor";
    if (t.id === state.activeThreadId) opt.selected = true;
    sel.append(opt);
  }
  $("chat-delete-thread-btn").hidden = state.threads.length <= 1;
}

async function loadActiveThreadMessages() {
  if (!state.activeThreadId) return;
  const res = await api(`/api/chat/threads/${state.activeThreadId}`);
  renderAdvisorMessages(res.messages || []);
}

function renderAdvisorMessages(messages) {
  const box = $("advisor-messages");
  box.replaceChildren();
  if (!messages.length) {
    const empty = document.createElement("div");
    empty.className = "advisor-empty";
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "Ask exact Federal + CA + NY/NYC tax questions. Only PII-free structured numbers are shared with the sandbox.";
    const qp = document.createElement("div");
    qp.className = "quick-prompts";
    const prompts = [
      "Should I bunch 3 years of DAF stock donations in 2026 (CA) or wait until 2027 (NYC)?",
      "Check my 2026 SALT $505k phase-down cliff and 0.5% charitable floor impact.",
      "Walk through my CA → NYC move checklist, NYC Pied-à-Terre exemption, and CA Form 568 LLC exit.",
      "How much LTCG can I realize before moving to NYC vs. after?",
    ];
    for (const text of prompts) {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "quick-prompt-btn";
      b.textContent = text;
      b.addEventListener("click", () => sendAdvisorMessage(text));
      qp.append(b);
    }
    empty.append(p, qp);
    box.append(empty);
    return;
  }

  for (const msg of messages) {
    box.append(buildMessageEl(msg));
  }
  box.scrollTop = box.scrollHeight;
}

function buildMessageEl(msg) {
  const wrap = document.createElement("div");
  wrap.className = `msg ${msg.role === "user" ? "msg-user" : "msg-assistant"}`;
  if (msg.role === "user") {
    wrap.textContent = msg.content;
    return wrap;
  }
  if (msg.steps?.length) {
    const det = document.createElement("details");
    det.className = "tool-steps-details";
    const sum = document.createElement("summary");
    sum.textContent = `Checked ${msg.steps.length} tool step${msg.steps.length === 1 ? "" : "s"}`;
    const ul = document.createElement("ul");
    ul.className = "tool-steps-list";
    for (const s of msg.steps) {
      const li = document.createElement("li");
      li.textContent = `${s.tool}${s.detail ? `: ${s.detail}` : ""}`;
      ul.append(li);
    }
    det.append(sum, ul);
    wrap.append(det);
  }
  const body = document.createElement("div");
  body.className = "msg-body";
  const { cleaned, malformed } = sanitizeStreamingProposals(msg.content, "tax-proposal", { isFinal: true });
  renderMarkdown(body, cleaned);
  wrap.append(body);

  if (malformed) {
    const det = document.createElement("details");
    det.className = "proposal-malformed";
    const sum = document.createElement("summary");
    sum.textContent = "Malformed proposal block (click to inspect)";
    const pre = document.createElement("pre");
    pre.textContent = malformed;
    det.append(sum, pre);
    wrap.append(det);
  }

  if (msg.proposals?.length) {
    wrap.append(buildProposalsStack(msg.proposals));
  }

  const foot = document.createElement("div");
  foot.className = "msg-foot";
  const meta = document.createElement("span");
  meta.textContent = [msg.model, msg.duration_seconds ? `${msg.duration_seconds}s` : ""].filter(Boolean).join(" · ");
  const copyBtn = document.createElement("button");
  copyBtn.type = "button";
  copyBtn.className = "btn btn-ghost btn-sm";
  copyBtn.textContent = "Copy";
  copyBtn.addEventListener("click", async () => {
    await navigator.clipboard?.writeText(cleaned).catch(() => {});
    copyBtn.textContent = "Copied ✓";
    setTimeout(() => { copyBtn.textContent = "Copy"; }, 1400);
  });
  foot.append(meta, copyBtn);
  wrap.append(foot);
  return wrap;
}

function buildProposalsStack(proposals) {
  const stack = document.createElement("div");
  stack.className = "proposals-stack";
  const pending = proposals.filter((p) => p.status === "pending");
  if (pending.length > 1) {
    const bar = document.createElement("div");
    bar.className = "row-inline";
    const applyAll = document.createElement("button");
    applyAll.type = "button";
    applyAll.className = "btn btn-primary btn-sm";
    applyAll.textContent = `Apply All (${pending.length})`;
    applyAll.addEventListener("click", async () => {
      for (const p of pending) {
        await api(`/api/chat/proposals/${p.id}/apply?tax_year=${state.taxYear}`, { method: "POST" });
      }
      await loadOverview();
      await loadActiveThreadMessages();
      showToast(`Applied ${pending.length} proposals.`);
    });
    const dismissAll = document.createElement("button");
    dismissAll.type = "button";
    dismissAll.className = "btn btn-sm";
    dismissAll.textContent = "Dismiss All";
    dismissAll.addEventListener("click", async () => {
      for (const p of pending) {
        await api(`/api/chat/proposals/${p.id}/dismiss`, { method: "POST" });
      }
      await loadActiveThreadMessages();
    });
    bar.append(applyAll, dismissAll);
    stack.append(bar);
  }

  for (const prop of proposals) {
    const card = document.createElement("div");
    card.className = "proposal-card";
    const title = document.createElement("strong");
    title.textContent = prop.title;
    const sum = document.createElement("div");
    sum.className = "meta-inline";
    sum.textContent = prop.summary || prop.proposal_type;
    card.append(title, sum);

    const acts = document.createElement("div");
    acts.className = "proposal-actions";
    if (prop.status === "pending") {
      const aBtn = document.createElement("button");
      aBtn.type = "button";
      aBtn.className = "btn btn-primary btn-sm";
      aBtn.textContent = "Apply";
      aBtn.addEventListener("click", async () => {
        const res = await api(`/api/chat/proposals/${prop.id}/apply?tax_year=${state.taxYear}`, { method: "POST" });
        await loadOverview();
        await loadActiveThreadMessages();
        showToast(res.detail || "Applied proposal.");
      });
      const dBtn = document.createElement("button");
      dBtn.type = "button";
      dBtn.className = "btn btn-sm";
      dBtn.textContent = "Dismiss";
      dBtn.addEventListener("click", async () => {
        await api(`/api/chat/proposals/${prop.id}/dismiss`, { method: "POST" });
        await loadActiveThreadMessages();
      });
      acts.append(aBtn, dBtn);
    } else {
      const st = document.createElement("span");
      st.className = `pill ${prop.status === "applied" ? "pill-ok" : "pill-muted"}`;
      st.textContent = prop.status === "applied" ? "Applied ✓" : "Dismissed";
      acts.append(st);
    }
    card.append(acts);
    stack.append(card);
  }
  return stack;
}

async function openAdvisorWithPrompt(promptText) {
  setAdvisorOpen(true);
  await loadAdvisorThreads();
  await sendAdvisorMessage(promptText);
}

async function sendAdvisorMessage(overrideText = "") {
  if (state.streaming) return;
  const input = $("advisor-input");
  const text = (overrideText || input.value).trim();
  if (!text) return;
  if (!overrideText) input.value = "";

  state.streaming = true;
  $("chat-send-btn").disabled = true;
  $("chat-cancel-btn").hidden = false;
  $("advisor-status").textContent = "Running…";

  const box = $("advisor-messages");
  box.querySelector(".advisor-empty")?.remove();
  const uEl = document.createElement("div");
  uEl.className = "msg msg-user";
  uEl.textContent = text;
  box.append(uEl);

  const liveEl = document.createElement("div");
  liveEl.className = "msg msg-assistant";
  const liveAct = document.createElement("div");
  liveAct.className = "chat-live-activity num";
  liveAct.textContent = "Analyzing tax state… 0s";
  const liveBody = document.createElement("div");
  liveBody.className = "msg-body";
  const pendingProp = document.createElement("div");
  pendingProp.className = "proposal-card proposal-pending";
  pendingProp.hidden = true;
  pendingProp.textContent = "Preparing 1-click tax action proposal…";
  liveEl.append(liveAct, liveBody, pendingProp);
  box.append(liveEl);

  let userScrolled = false;
  const onUserScroll = () => { userScrolled = true; };
  box.addEventListener("wheel", onUserScroll, { passive: true });
  box.addEventListener("touchmove", onUserScroll, { passive: true });

  const startMs = Date.now();
  const secTimer = setInterval(() => {
    const s = Math.floor((Date.now() - startMs) / 1000);
    liveAct.textContent = `Working in sandbox… ${s}s`;
  }, 1000);

  let lastRender = 0;
  let pendingRender = null;
  let latestRaw = "";
  let pendingPropKey = "";

  const paintLive = () => {
    const { cleaned, buildingProposal } = sanitizeStreamingProposals(latestRaw, "tax-proposal", { isFinal: false });
    renderMarkdown(liveBody, cleaned);
    if (buildingProposal) {
      pendingProp.hidden = false;
    } else {
      pendingProp.hidden = true;
      pendingPropKey = "";
    }
    if (!userScrolled) box.scrollTop = box.scrollHeight;
  };

  try {
    const resp = await fetch("/api/chat/stream", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        message: text,
        thread_id: state.activeThreadId,
        tax_year: state.taxYear,
        context: { active_tab: state.activeTab },
      }),
    });
    if (!resp.ok) {
      const errData = await resp.json().catch(() => ({}));
      throw new Error(errData.detail || `HTTP ${resp.status}`);
    }

    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buf = "";
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      const parts = buf.split("\n\n");
      buf = parts.pop() || "";
      for (const chunk of parts) {
        const lines = chunk.split("\n");
        let evType = "";
        let dataStr = "";
        for (const l of lines) {
          if (l.startsWith("event:")) evType = l.slice(6).trim();
          else if (l.startsWith("data:")) dataStr += l.slice(5).trim();
        }
        if (!dataStr) continue;
        const payload = JSON.parse(dataStr);
        if (evType === "meta" && payload.thread_id) {
          state.activeThreadId = payload.thread_id;
        } else if (evType === "step") {
          liveAct.textContent = `${payload.tool}${payload.detail ? `: ${payload.detail.slice(0, 60)}` : ""}`;
        } else if (evType === "proposal_building") {
          const k = (payload.titles || []).join("|") || String(payload.count || 1);
          if (k !== pendingPropKey) {
            pendingPropKey = k;
            pendingProp.textContent = payload.titles?.length
              ? `Building action: ${payload.titles[payload.titles.length - 1]}…`
              : "Building 1-click tax action…";
            pendingProp.hidden = false;
          }
        } else if (evType === "delta") {
          latestRaw = payload.content || "";
          const now = performance.now();
          if (now - lastRender >= 65) {
            lastRender = now;
            paintLive();
          } else if (!pendingRender) {
            pendingRender = setTimeout(() => {
              pendingRender = null;
              lastRender = performance.now();
              paintLive();
            }, 65);
          }
        } else if (evType === "error") {
          throw new Error(payload.error || "Advisor turn failed.");
        } else if (evType === "done") {
          if (pendingRender) { clearTimeout(pendingRender); pendingRender = null; }
          liveEl.replaceWith(buildMessageEl(payload.message));
          await loadAdvisorThreads();
        }
      }
    }
  } catch (err) {
    liveEl.replaceChildren();
    const p = document.createElement("p");
    p.className = "text-danger";
    p.textContent = err.message;
    liveEl.append(p);
  } finally {
    clearInterval(secTimer);
    if (pendingRender) clearTimeout(pendingRender);
    box.removeEventListener("wheel", onUserScroll);
    box.removeEventListener("touchmove", onUserScroll);
    state.streaming = false;
    $("chat-send-btn").disabled = false;
    $("chat-cancel-btn").hidden = true;
    $("advisor-status").textContent = "";
  }
}

// ── Event Wiring & Boot ──────────────────────────────────────────────────────

function bindEvents() {
  $("dev-login-btn").addEventListener("click", async () => {
    try {
      const res = await api("/api/auth/dev-login", { method: "POST", body: {} });
      state.user = res.user;
      state.suite = res.suite;
      await enterApp();
    } catch (err) {
      showAuthGate(err.message);
    }
  });

  const doLogout = async () => {
    flushPendingDeletes();
    await fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" }).catch(() => {});
    navigator.serviceWorker?.controller?.postMessage({ type: "CLEAR_USER_CACHES" });
    showAuthGate();
  };
  $("logout-btn").addEventListener("click", doLogout);
  $("suite-logout-btn").addEventListener("click", doLogout);

  $("tax-year-select").addEventListener("change", async (e) => {
    state.taxYear = Number(e.target.value) || 2026;
    syncHash();
    await loadOverview();
  });

  for (const t of VALID_TABS) {
    $(`tab-btn-${t}`)?.addEventListener("click", () => setActiveTab(t));
  }

  $("toggle-advisor-btn").addEventListener("click", () => setAdvisorOpen(!state.advisorOpen));
  $("suite-advisor-btn").addEventListener("click", () => {
    try { $("suite-switcher-popover").hidePopover?.(); } catch { /* ignore */ }
    setAdvisorOpen(!state.advisorOpen);
  });
  $("chat-close-btn").addEventListener("click", () => setAdvisorOpen(false));
  $("advisor-scrim").addEventListener("click", () => setAdvisorOpen(false));

  // Sync Bridges
  const runSync = async (source = "all") => {
    try {
      const res = await api("/api/bridges/sync", { method: "POST", body: { tax_year: state.taxYear, source } });
      state.data = res.state;
      renderAll();
      const s = res.summary;
      showToast(`Synced Suite: ${s.giving_items} giving, ${s.spending_payments} payments, ${s.expected_docs_added} expected forms.`);
    } catch (err) {
      showToast(err.message, { danger: true });
    }
  };
  $("sync-bridges-btn").addEventListener("click", () => runSync("all"));
  $("sync-bridges-card-btn").addEventListener("click", () => runSync("all"));
  $("sync-giving-btn").addEventListener("click", () => runSync("giving"));

  // Sample Seed / Clear
  $("seed-demo-btn").addEventListener("click", async () => {
    state.data = await api("/api/demo/seed", { method: "POST" });
    state.taxYear = 2026;
    syncHash();
    renderAll();
    showToast("Loaded 2026 (CA) + 2027 (CA → NYC) synthetic sample data.");
  });
  $("clear-sample-btn").addEventListener("click", async () => {
    if (await openConfirm("Clear Sample Data", "Remove synthetic sample items while keeping any real data you entered?", "Clear Sample")) {
      state.data = await api("/api/data/clear", { method: "POST", body: { scope: "sample" } });
      renderAll();
      showToast("Sample data cleared.");
    }
  });

  // Dialog close buttons
  for (const btn of document.querySelectorAll("[data-close-dialog]")) {
    btn.addEventListener("click", () => $(btn.dataset.closeDialog)?.close());
  }

  // Income Modal
  const openIncome = () => {
    $("income-form").reset();
    $("income-dialog").showModal();
  };
  $("add-income-btn").addEventListener("click", openIncome);
  $("empty-add-income-btn").addEventListener("click", openIncome);
  $("income-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    await api("/api/income", {
      method: "POST",
      body: {
        tax_year: state.taxYear,
        category: $("inc-cat").value,
        label: $("inc-label").value.trim(),
        payer: $("inc-payer").value.trim(),
        amount_usd: Number($("inc-amount").value || 0),
        state_source: $("inc-state-src").value,
        event_date: $("inc-date").value,
        fed_withheld_usd: Number($("inc-fed-wh").value || 0),
        ca_withheld_usd: Number($("inc-ca-wh").value || 0),
        ny_withheld_usd: Number($("inc-ny-wh").value || 0),
        nyc_withheld_usd: Number($("inc-nyc-wh").value || 0),
        memo: $("inc-memo").value.trim(),
      },
    });
    $("income-dialog").close();
    await loadOverview();
    showToast("Income item saved.");
  });

  // Deduction Modal
  $("add-deduction-btn").addEventListener("click", () => {
    $("deduction-form").reset();
    $("deduction-dialog").showModal();
  });
  $("deduction-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const basisRaw = $("ded-basis").value;
    await api("/api/deductions", {
      method: "POST",
      body: {
        tax_year: state.taxYear,
        category: $("ded-cat").value,
        label: $("ded-label").value.trim(),
        recipient: $("ded-recipient").value.trim(),
        amount_usd: Number($("ded-amount").value || 0),
        cost_basis_usd: basisRaw === "" ? null : Number(basisRaw),
        event_date: $("ded-date").value,
        receipt_verified: $("ded-verified").checked,
        memo: $("ded-memo").value.trim(),
      },
    });
    $("deduction-dialog").close();
    await loadOverview();
    showToast("Deduction saved.");
  });

  // Payment Modal
  $("add-payment-btn").addEventListener("click", () => {
    $("payment-form").reset();
    $("payment-dialog").showModal();
  });
  $("payment-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    await api("/api/payments", {
      method: "POST",
      body: {
        tax_year: state.taxYear,
        jurisdiction: $("pay-jur").value,
        payment_type: $("pay-type").value,
        pay_date: $("pay-date").value,
        amount_usd: Number($("pay-amount").value || 0),
        memo: $("pay-memo").value.trim(),
      },
    });
    $("payment-dialog").close();
    await loadOverview();
    showToast("Tax payment logged.");
  });

  // Expected Document Modal + Dropzone
  $("add-doc-btn").addEventListener("click", () => {
    $("doc-form").reset();
    $("doc-dialog").showModal();
  });
  $("doc-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    await api("/api/documents", {
      method: "POST",
      body: {
        tax_year: state.taxYear,
        form_type: $("doc-type").value,
        issuer: $("doc-issuer").value.trim(),
        account_mask: $("doc-mask").value.trim(),
        status: "expected",
        notes: $("doc-notes").value.trim(),
      },
    });
    $("doc-dialog").close();
    await loadOverview();
  });

  const dz = $("doc-dropzone");
  dz.addEventListener("dragover", (e) => { e.preventDefault(); dz.classList.add("drag-over"); });
  dz.addEventListener("dragleave", () => dz.classList.remove("drag-over"));
  dz.addEventListener("drop", (e) => {
    e.preventDefault();
    dz.classList.remove("drag-over");
    const file = e.dataTransfer?.files?.[0];
    if (file) handleDocumentUpload(file);
  });
  $("doc-file-input").addEventListener("change", (e) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (file) handleDocumentUpload(file);
  });
  $("extract-dismiss-btn").addEventListener("click", () => {
    $("extract-review-card").hidden = true;
    state.lastExtraction = null;
  });
  $("extract-import-btn").addEventListener("click", async () => {
    const ext = state.lastExtraction;
    if (!ext) return;
    for (const i of ext.suggested_income || []) {
      await api("/api/income", { method: "POST", body: { tax_year: state.taxYear, ...i } });
    }
    for (const d of ext.suggested_deductions || []) {
      await api("/api/deductions", { method: "POST", body: { tax_year: state.taxYear, ...d } });
    }
    $("extract-review-card").hidden = true;
    state.lastExtraction = null;
    await loadOverview();
    showToast("Imported extracted form lines.");
  });

  // Profile Save
  $("profile-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    state.data = await api(`/api/profile/${state.taxYear}`, {
      method: "PATCH",
      body: {
        filing_status: $("prof-status").value,
        residency_mode: $("prof-residency").value,
        move_date: $("prof-move-date").value,
        nyc_resident: $("prof-nyc-resident").checked,
        ca_days: Number($("prof-ca-days").value || 0),
        ny_days: Number($("prof-ny-days").value || 0),
        prior_year_fed_agi: Number($("prof-prior-agi").value || 0),
        prior_year_fed_tax: Number($("prof-prior-fed").value || 0),
        prior_year_ca_tax: Number($("prof-prior-ca").value || 0),
        prior_year_ny_tax: Number($("prof-prior-ny").value || 0),
        capital_loss_carryforward_usd: Number($("prof-cap-cf").value || 0),
        charitable_carryforward_usd: Number($("prof-char-cf").value || 0),
        nyc_pied_a_terre_enabled: $("prof-pied-enabled").checked,
        nyc_property_class: $("prof-pied-class").value,
        nyc_dof_market_value_usd: Number($("prof-pied-val").value || 0),
        nyc_exempt_reason: $("prof-pied-exempt").value,
        tax_notes: $("prof-notes").value,
      },
    });
    renderAll();
    showToast("Tax profile updated.");
  });

  // Side Entity Modal
  $("add-entity-btn").addEventListener("click", () => openEntityModal(null));
  $("entity-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const body = {
      name: $("ent-name").value.trim(),
      entity_type: $("ent-type").value,
      formation_state: $("ent-state").value.trim() || "CA",
      tax_treatment: $("ent-treatment").value,
      gross_revenue_usd: Number($("ent-gross").value || 0),
      expenses_usd: Number($("ent-exp").value || 0),
      ca_568_status: $("ent-ca568").value,
      renewal_due_date: $("ent-renewal").value,
      ca_nexus: $("ent-ca-nexus").checked,
      ny_nexus: $("ent-ny-nexus").checked,
      notes: $("ent-notes").value.trim(),
    };
    if (state.editingEntityId) {
      await api(`/api/entities/${state.editingEntityId}`, { method: "PATCH", body });
    } else {
      await api("/api/entities", { method: "POST", body });
    }
    $("entity-dialog").close();
    await loadOverview();
    showToast("Side entity saved.");
  });

  // DAF Bunching Simulator
  $("bunching-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const res = await api("/api/bunching", {
      method: "POST",
      body: {
        tax_year: state.taxYear,
        annual_giving_usd: Number($("bunch-annual-input").value || 0),
        bunch_years: Number($("bunch-years-select").value || 3),
        stock_basis_ratio: Number($("bunch-basis-input").value || 25) / 100,
      },
    });
    renderBunchingChart($("bunching-chart"), res);
  });

  // What-If Simulator
  const collectWhatIfParams = () => ({
    tax_year: state.taxYear,
    extra_ltcg_usd: Number($("wi-ltcg").value || 0),
    extra_ltcg_source: $("wi-ltcg-src").value,
    roth_conversion_usd: Number($("wi-roth").value || 0),
    extra_daf_stock_usd: Number($("wi-daf").value || 0),
    residency_mode: $("wi-residency").value || null,
    nyc_exempt_reason: $("wi-pied-exempt").value || null,
  });

  $("whatif-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const res = await api("/api/what-if", { method: "POST", body: collectWhatIfParams() });
    const out = $("whatif-results");
    out.hidden = false;
    out.replaceChildren();
    const d = res.deltas;
    const cards = [
      ["Total Tax Delta", `${d.total_tax_usd >= 0 ? "+" : ""}${fmtUsd(d.total_tax_usd)}`, d.incremental_effective_rate_pct !== null ? `Incremental eff. rate: ${d.incremental_effective_rate_pct}%` : "Incl. Fed + CA + NY/NYC + Pied-à-Terre"],
      ["Federal / CA Delta", `${fmtUsd(d.federal_tax_usd)} / ${fmtUsd(d.ca_tax_usd)}`, `New Fed AGI: ${fmtUsd(res.scenario.income.fed_agi_usd)}`],
      ["NY+NYC / Pied-à-Terre Δ", `${fmtUsd(d.ny_nyc_tax_usd)} / ${fmtUsd(d.nyc_pied_a_terre_usd)}`, `New Total Tax: ${fmtUsd(res.scenario.summary.grand_total_tax_incl_pied_usd)}`],
    ];
    for (const [label, val, sub] of cards) {
      const c = document.createElement("div");
      c.className = "sub-card";
      const l = document.createElement("div");
      l.className = "kpi-label";
      l.textContent = label;
      const v = document.createElement("div");
      v.className = "kpi-value num";
      v.textContent = val;
      const s = document.createElement("div");
      s.className = "meta-inline";
      s.textContent = sub;
      c.append(l, v, s);
      out.append(c);
    }
  });

  $("save-scenario-btn").addEventListener("click", async () => {
    const params = collectWhatIfParams();
    const name = `What-If (${params.extra_ltcg_usd ? `LTCG ${fmtUsd(params.extra_ltcg_usd)} ` : ""}${params.extra_daf_stock_usd ? `DAF ${fmtUsd(params.extra_daf_stock_usd)} ` : ""}${params.residency_mode || state.taxYear})`.trim();
    await api("/api/scenarios", { method: "POST", body: { tax_year: state.taxYear, name, params } });
    await loadOverview();
    showToast("Scenario saved.");
  });

  $("print-packet-btn").addEventListener("click", () => window.print());

  // AI Quick Triggers
  $("ask-advisor-alerts-btn").addEventListener("click", () => openAdvisorWithPrompt("Review all active tax guardrails and alerts for this year and recommend the highest-value next actions."));
  $("ask-advisor-bunch-btn").addEventListener("click", () => openAdvisorWithPrompt("Compare bunching 3 years of appreciated stock into my DAF in California vs. after moving to NYC, factoring in the 2026 0.5% AGI floor and NY IT-196 clawbacks."));
  $("ask-advisor-whatif-btn").addEventListener("click", () => openAdvisorWithPrompt("Analyze whether I should realize capital gains or do a Roth conversion before vs. after moving from California to NYC."));

  // Advisor Controls
  $("chat-new-btn").addEventListener("click", async () => {
    const res = await api("/api/chat/threads", { method: "POST" });
    state.activeThreadId = res.thread.id;
    await loadAdvisorThreads();
  });
  $("chat-thread-select").addEventListener("change", async (e) => {
    state.activeThreadId = e.target.value;
    await loadActiveThreadMessages();
  });
  $("chat-delete-thread-btn").addEventListener("click", async () => {
    if (!state.activeThreadId) return;
    if (await openConfirm("Delete Thread", "Delete this advisor conversation permanently?", "Delete")) {
      await api(`/api/chat/threads/${state.activeThreadId}`, { method: "DELETE" });
      state.activeThreadId = "";
      await loadAdvisorThreads();
    }
  });
  $("chat-cancel-btn").addEventListener("click", () => api("/api/chat/cancel", { method: "POST" }).catch(() => {}));
  $("advisor-form").addEventListener("submit", (e) => { e.preventDefault(); sendAdvisorMessage(); });

  const chatIn = $("advisor-input");
  setAutofillOff(chatIn);
  chatIn.addEventListener("keydown", (e) => {
    if (e.isComposing || e.keyCode === 229) return;
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      sendAdvisorMessage();
    }
  });
  if (!CSS.supports("field-sizing", "content")) {
    chatIn.addEventListener("input", () => {
      chatIn.style.height = "auto";
      chatIn.style.height = `${Math.min(chatIn.scrollHeight, 220)}px`;
    });
  }

  // Global Shortcuts
  window.addEventListener("hashchange", async () => {
    const prevYr = state.taxYear;
    readHash({ resetDefaults: true });
    setActiveTab(state.activeTab, { updateHash: false });
    if (state.taxYear !== prevYr && state.user) await loadOverview();
  });

  document.addEventListener("keydown", (e) => {
    if ($("app-shell")?.hidden) return;
    if (document.querySelector("dialog:modal")) return;
    if ((e.metaKey || e.ctrlKey) && e.key === ".") {
      e.preventDefault();
      setAdvisorOpen(!state.advisorOpen);
      return;
    }
    const tag = (e.target?.tagName || "").toLowerCase();
    if (tag === "input" || tag === "textarea" || tag === "select" || e.target?.isContentEditable) return;

    if (e.key === "Escape" && state.advisorOpen && window.matchMedia("(max-width: 960px)").matches) {
      setAdvisorOpen(false);
    } else if (e.key === "a") {
      e.preventDefault();
      setAdvisorOpen(!state.advisorOpen);
    } else if (e.key === "?") {
      e.preventDefault();
      try { $("shortcuts-popover").togglePopover?.(); } catch { /* ignore */ }
    } else if (["1", "2", "3", "4", "5"].includes(e.key)) {
      setActiveTab(VALID_TABS[Number(e.key) - 1]);
    }
  });
}

async function enterApp() {
  $("auth-view").hidden = true;
  $("app-shell").hidden = false;
  $("user-pill").textContent = state.user?.email || "";
  renderSuiteSwitcher();
  readHash({ resetDefaults: false });
  setActiveTab(state.activeTab, { updateHash: true });
  applyAdvisorLayout();
  await loadOverview();
  if (state.advisorOpen) await loadAdvisorThreads();
}

async function boot() {
  setupDialogBackdropFallback();
  setupPopoverFallbacks();
  setupAdvisorResizer();
  bindEvents();

  try {
    const savedW = Number(localStorage.getItem("tax.advisorWidthPx"));
    if (savedW >= 340) state.advisorWidthPx = savedW;
    const isMobile = window.matchMedia("(max-width: 960px)").matches;
    state.advisorOpen = !isMobile && localStorage.getItem("tax.advisorOpen") === "1";
  } catch { /* ignore */ }

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }

  try {
    state.config = await api("/api/public-config");
  } catch {
    state.config = {};
  }

  try {
    const me = await api("/api/me");
    state.user = me.user;
    state.suite = me.suite;
    if (me.config) state.config = me.config;
    await enterApp();
  } catch {
    showAuthGate();
  }
}

boot();
