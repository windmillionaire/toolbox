import {
  fmtPct,
  fmtUsd,
  renderAllocationBars,
  renderDonutChart,
  renderStressTornado,
  renderTaxBucketsBar,
  renderTimelineChart,
} from "./charts.js";
import { renderMarkdown } from "./markdown.js";

const state = {
  config: null,
  user: null,
  pricingMode: "statement",
  activeTab: "overview",
  advisorOpen: false,
  overview: null,
  stagedImports: [],
  rebalancePreview: null,
  rebalancePlans: [],
  selectedPlanId: "",
  whatifResult: null,
  whatifScenarios: [],
  chatMessages: [],
  chatThreads: [],
  activeThreadId: "",
  chatAttachments: [],
  chatStreaming: false,
  bucketsDraft: [],
};

const $ = (id) => document.getElementById(id);

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "className") node.className = v;
    else if (k === "textContent") node.textContent = v;
    else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2).toLowerCase(), v);
    else if (k === "dataset") Object.assign(node.dataset, v);
    else if (k === "style" && typeof v === "object") Object.assign(node.style, v);
    else if (v === true) node.setAttribute(k, "");
    else node.setAttribute(k, String(v));
  }
  for (const ch of children.flat()) {
    if (ch === null || ch === undefined || ch === false) continue;
    node.append(typeof ch === "string" ? document.createTextNode(ch) : ch);
  }
  return node;
}

function showToast(message, isError = false) {
  const stack = $("toast-stack");
  const item = el("div", { className: `toast${isError ? " error" : ""}`, textContent: message });
  stack.append(item);
  setTimeout(() => item.remove(), isError ? 5000 : 3200);
}

async function api(path, options = {}) {
  const opts = { credentials: "same-origin", ...options };
  if (opts.body && !(opts.body instanceof FormData) && typeof opts.body !== "string") {
    opts.headers = { "Content-Type": "application/json", ...(opts.headers || {}) };
    opts.body = JSON.stringify(opts.body);
  }
  const resp = await fetch(path, opts);
  if (resp.status === 401 && path !== "/api/me") {
    showAuthView();
    throw new Error("Please sign in.");
  }
  const text = await resp.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = { detail: text };
  }
  if (!resp.ok) {
    throw new Error((data && (data.detail || data.error)) || `Request failed (${resp.status})`);
  }
  return data;
}

function taxBucketLabel(tb) {
  return (
    {
      taxable: "Taxable",
      tax_deferred: "Tax-Deferred",
      tax_free: "Tax-Free",
    }[tb] || tb
  );
}

function taxBucketPillClass(tb) {
  return (
    {
      taxable: "pill-warm",
      tax_deferred: "pill-info",
      tax_free: "pill-ok",
    }[tb] || ""
  );
}

// ── Native Dialog Light-Dismiss Fallback (Safari without closedby) ────────────

function wireDialogFallbacks() {
  document.querySelectorAll("[data-close-dialog]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const dlg = $(btn.dataset.closeDialog);
      if (dlg && dlg.open) {
        dlg.returnValue = "";
        dlg.close();
      }
    });
  });

  document.querySelectorAll("dialog").forEach((dlg) => {
    dlg.addEventListener("close", () => {
      dlg.returnValue = "";
    });
  });

  if (!("closedBy" in HTMLDialogElement.prototype)) {
    const outside = (e, dialog) => {
      const r = dialog.getBoundingClientRect();
      return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    };
    document.querySelectorAll('dialog[closedby="any"]').forEach((dialog) => {
      let pressedOutside = false;
      dialog.addEventListener("pointerdown", (e) => {
        pressedOutside = outside(e, dialog);
      });
      dialog.addEventListener("pointerup", (e) => {
        if (pressedOutside && outside(e, dialog)) dialog.close();
      });
    });
  }
}

// ── Auth Bootstrapping ────────────────────────────────────────────────────────

function showAuthView(errorMsg = "") {
  $("app-shell").hidden = true;
  $("auth-view").hidden = false;
  const errEl = $("auth-error");
  if (errorMsg) {
    errEl.textContent = errorMsg;
    errEl.hidden = false;
  } else {
    errEl.hidden = true;
  }
  renderGoogleButton();
}

function renderGoogleButton() {
  const slot = $("google-signin-slot");
  slot.replaceChildren();
  const clientId = state.config && state.config.google_oauth_client_id;
  if (state.config && state.config.dev_bypass_enabled) {
    $("dev-login-wrap").hidden = false;
  }
  if (!clientId) {
    slot.append(
      el("p", {
        className: "muted",
        textContent: state.config?.dev_bypass_enabled
          ? "Local dev bypass is enabled below."
          : "Google OAuth Client ID is not configured in .env yet.",
      }),
    );
    return;
  }
  if (!window.google || !window.google.accounts || !window.google.accounts.id) {
    setTimeout(renderGoogleButton, 250);
    return;
  }
  window.google.accounts.id.initialize({
    client_id: clientId,
    callback: async (res) => {
      try {
        const data = await api("/api/auth/google", {
          method: "POST",
          body: { credential: res.credential },
        });
        state.user = data.user;
        await enterApp();
      } catch (err) {
        showAuthView(err.message);
      }
    },
  });
  window.google.accounts.id.renderButton(slot, {
    theme: "outline",
    size: "large",
    width: 300,
    shape: "rectangular",
  });
}

function readBootConfig() {
  const tag = $("boot-config");
  if (!tag || !tag.textContent) return null;
  try {
    const parsed = JSON.parse(tag.textContent);
    return parsed && typeof parsed === "object" ? parsed : null;
  } catch {
    return null;
  }
}

async function bootstrap() {
  wireDialogFallbacks();
  wireTopbarAndTabs();
  wireHoldingsAndImport();
  wireTargetsAndPolicy();
  wireRebalanceControls();
  wireWhatIfControls();
  wireAdvisorSidebar();

  state.config = readBootConfig();
  if (!state.config) {
    try {
      state.config = await api("/api/public-config");
    } catch {
      state.config = null;
    }
  }

  try {
    const me = await api("/api/me");
    state.user = me.user;
    await enterApp();
  } catch {
    showAuthView();
  }
}

async function enterApp() {
  $("auth-view").hidden = true;
  $("app-shell").hidden = false;
  $("user-pill").textContent = state.user.email;
  await Promise.all([refreshOverview(), refreshImports(), refreshRebalancePlans(), refreshWhatIfScenarios(), loadChatThread()]);
  if (state.overview && state.overview.accounts.length > 0) {
    await runRebalancePreview();
  }
}

// ── Topbar, Tabs & Review Banner ──────────────────────────────────────────────

function setActiveTab(tabName) {
  state.activeTab = tabName;
  const tabs = Array.from(document.querySelectorAll('.tabs-bar [role="tab"]'));
  for (const t of tabs) {
    const selected = t.dataset.tab === tabName;
    t.setAttribute("aria-selected", selected ? "true" : "false");
    if (selected) t.scrollIntoView({ block: "nearest", inline: "nearest" });
  }
  ["overview", "holdings", "targets", "rebalance", "whatif"].forEach((name) => {
    const panel = $(`panel-${name}`);
    if (panel) panel.hidden = name !== tabName;
  });
  if (tabName === "rebalance" && !state.rebalancePreview && state.overview?.accounts.length) {
    runRebalancePreview();
  }
  if (tabName === "whatif" && !state.whatifResult && state.overview?.accounts.length) {
    runWhatIfAnalysis(false);
  }
}

function wireTopbarAndTabs() {
  $("dev-login-btn").addEventListener("click", async () => {
    try {
      const data = await api("/api/auth/dev-login", {
        method: "POST",
        body: { email: state.config?.dev_bypass_email || "" },
      });
      state.user = data.user;
      await enterApp();
    } catch (err) {
      showAuthView(err.message);
    }
  });

  $("logout-btn").addEventListener("click", async () => {
    await api("/api/auth/logout", { method: "POST" });
    state.user = null;
    showAuthView();
  });

  const tabs = Array.from(document.querySelectorAll('.tabs-bar [role="tab"]'));
  tabs.forEach((tab, idx) => {
    tab.addEventListener("click", () => setActiveTab(tab.dataset.tab));
    tab.addEventListener("keydown", (e) => {
      if (!["ArrowRight", "ArrowLeft", "Home", "End"].includes(e.key)) return;
      e.preventDefault();
      let nextIdx = idx;
      if (e.key === "ArrowRight") nextIdx = (idx + 1) % tabs.length;
      else if (e.key === "ArrowLeft") nextIdx = (idx - 1 + tabs.length) % tabs.length;
      else if (e.key === "Home") nextIdx = 0;
      else if (e.key === "End") nextIdx = tabs.length - 1;
      tabs[nextIdx].focus();
      setActiveTab(tabs[nextIdx].dataset.tab);
    });
  });

  document.querySelectorAll("[data-jump-tab]").forEach((btn) => {
    btn.addEventListener("click", () => setActiveTab(btn.dataset.jumpTab));
  });

  $("mode-statement-btn").addEventListener("click", async () => {
    if (state.pricingMode === "statement") return;
    state.pricingMode = "statement";
    updatePricingButtons();
    await refreshOverview();
  });

  $("mode-live-btn").addEventListener("click", async () => {
    if (state.pricingMode === "live") return;
    state.pricingMode = "live";
    updatePricingButtons();
    await refreshOverview();
  });

  $("refresh-prices-btn").addEventListener("click", async () => {
    const btn = $("refresh-prices-btn");
    btn.disabled = true;
    btn.textContent = "Refreshing...";
    try {
      state.pricingMode = "live";
      updatePricingButtons();
      state.overview = await api("/api/portfolio/refresh-prices?include_analytics=true", { method: "POST" });
      renderAllFromOverview();
      showToast("Refreshed delayed quotes & 3-year return analytics.");
    } catch (err) {
      showToast(err.message, true);
    } finally {
      btn.disabled = false;
      btn.textContent = "Refresh Prices";
    }
  });

  $("mark-reviewed-btn").addEventListener("click", async () => {
    try {
      const data = await api("/api/portfolio/mark-reviewed", { method: "POST" });
      if (state.overview) {
        state.overview.policy = data.policy;
        state.overview.review_status = data.review_status;
        renderReviewBanner();
      }
      showToast("Marked portfolio reviewed today.");
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("seed-demo-btn").addEventListener("click", async () => {
    try {
      await api("/api/demo/seed", { method: "POST" });
      await refreshOverview();
      await runRebalancePreview();
      showToast("Loaded sample portfolio (Fidelity Brokerage, Roth IRA, and 401k).");
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("clear-sample-btn").addEventListener("click", async () => {
    try {
      await api("/api/portfolio/clear", { method: "POST", body: { scope: "sample" } });
      state.rebalancePreview = null;
      state.whatifResult = null;
      await Promise.all([refreshOverview(), refreshImports(), refreshRebalancePlans(), refreshWhatIfScenarios()]);
      showToast("Cleared sample portfolio. Ready for your real statements!");
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("reset-all-data-btn").addEventListener("click", async () => {
    if (!confirm("Remove all accounts, snapshots, rebalance checklists, and saved What-If scenarios? (Your Targets & Policy settings will be kept.)")) {
      return;
    }
    try {
      await api("/api/portfolio/clear", { method: "POST", body: { scope: "all" } });
      state.rebalancePreview = null;
      state.whatifResult = null;
      await Promise.all([refreshOverview(), refreshImports(), refreshRebalancePlans(), refreshWhatIfScenarios()]);
      showToast("Cleared all portfolio data.");
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("toggle-advisor-btn").addEventListener("click", () => setAdvisorOpen(!state.advisorOpen));
  $("chat-close-btn").addEventListener("click", () => setAdvisorOpen(false));
}

function setAdvisorOpen(open) {
  state.advisorOpen = open;
  $("advisor-sidebar").hidden = !open;
  const resizer = $("advisor-resizer");
  if (resizer) resizer.hidden = !open;
  $("workspace-layout").classList.toggle("advisor-open", open);
  $("toggle-advisor-btn").setAttribute("aria-expanded", open ? "true" : "false");
}

function wireAdvisorResizer() {
  const layout = $("workspace-layout");
  const resizer = $("advisor-resizer");
  if (!layout || !resizer) return;

  const STORAGE_KEY = "portfolio.advisorWidthPx";
  const applyWidth = (px) => {
    const maxW = Math.max(420, Math.floor(window.innerWidth * 0.72));
    const clamped = Math.max(340, Math.min(maxW, Math.round(px)));
    layout.style.setProperty("--advisor-width", `${clamped}px`);
    return clamped;
  };

  try {
    const saved = parseInt(localStorage.getItem(STORAGE_KEY) || "", 10);
    if (Number.isFinite(saved) && saved >= 340) applyWidth(saved);
  } catch {
    /* ignore storage failures */
  }

  let dragging = false;
  resizer.addEventListener("pointerdown", (e) => {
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
    const cur = parseInt(getComputedStyle(layout).getPropertyValue("--advisor-width"), 10);
    if (Number.isFinite(cur) && cur >= 340) {
      try {
        localStorage.setItem(STORAGE_KEY, String(cur));
      } catch {
        /* ignore */
      }
    }
  };
  resizer.addEventListener("pointerup", endDrag);
  resizer.addEventListener("pointercancel", endDrag);

  resizer.addEventListener("dblclick", () => {
    layout.style.removeProperty("--advisor-width");
    try {
      localStorage.removeItem(STORAGE_KEY);
    } catch {
      /* ignore */
    }
  });
}

function updatePricingButtons() {
  $("mode-statement-btn").setAttribute("aria-pressed", state.pricingMode === "statement" ? "true" : "false");
  $("mode-live-btn").setAttribute("aria-pressed", state.pricingMode === "live" ? "true" : "false");
}

// ── Overview Refresh & Rendering ──────────────────────────────────────────────

async function refreshOverview() {
  state.overview = await api(`/api/portfolio/overview?pricing_mode=${state.pricingMode}`);
  state.bucketsDraft = structuredClone(state.overview.target_buckets || []);
  renderAllFromOverview();
}

function renderAllFromOverview() {
  const ov = state.overview;
  if (!ov) return;
  $("topbar-total").textContent = fmtUsd(ov.total_value_usd);
  $("sample-banner").hidden = !ov.is_sample_portfolio;
  $("reset-all-data-btn").hidden = !ov.accounts || ov.accounts.length === 0;

  const driftBadge = $("badge-drift");
  if (ov.drift_count > 0) {
    driftBadge.textContent = String(ov.drift_count);
    driftBadge.hidden = false;
  } else {
    driftBadge.hidden = true;
  }

  renderReviewBanner();
  renderOverviewTab();
  renderAccountsList();
  renderTargetsEditor();
  populatePolicyForm();
  populateWhatIfSelectors();
}

function renderReviewBanner() {
  const rs = state.overview?.review_status;
  const banner = $("review-banner");
  if (!rs) {
    banner.hidden = true;
    return;
  }
  banner.hidden = false;
  banner.classList.toggle("overdue", rs.status === "overdue" || rs.status === "due_soon");
  $("review-banner-title").textContent = `${rs.cadence_label} Cadence`;
  $("review-banner-msg").textContent = rs.message;
}

function renderOverviewTab() {
  const ov = state.overview;
  $("empty-onboarding-card").hidden = ov.accounts.length > 0;

  // KPI strip
  const kpis = $("overview-kpis");
  kpis.replaceChildren();
  const taxAdvPct = ov.tax_buckets
    .filter((tb) => tb.key !== "taxable")
    .reduce((acc, tb) => acc + Number(tb.pct || 0), 0);

  const hasLegacy = Number(ov.legacy_value_usd || 0) > 0;
  const kpiCards = [
    {
      label: hasLegacy ? "Total Net Worth" : ov.pricing_mode === "live" ? "Estimated Live Value" : "Statement Value",
      val: fmtUsd(ov.total_value_usd),
      sub: hasLegacy
        ? `Core ${fmtUsd(ov.core_value_usd)} · Legacy ${fmtUsd(ov.legacy_value_usd)} (${fmtPct(ov.legacy_pct_of_total)})`
        : ov.pricing_mode === "live"
          ? `${fmtUsd(ov.live_delta_usd, true)} vs statements (${ov.live_priced_count}/${ov.total_quoted_eligible} live)`
          : `${ov.accounts.length} account(s) · ${ov.holdings.length} holding(s)`,
    },
    {
      label: hasLegacy && ov.legacy_handling_mode === "carve_out" ? "Core Drift Status" : "Drift Status",
      val: ov.drift_count > 0 ? `${ov.drift_count} Out of Band` : "On Target",
      valClass: ov.drift_count > 0 ? "text-warm" : "text-ok",
      sub: `Band: ±${ov.policy.drift_abs_threshold_pct}% abs / ±${ov.policy.drift_rel_threshold_pct}% rel`,
    },
    {
      label: "Unrealized Gain / Loss",
      val: ov.total_unrealized_gain_usd !== null ? fmtUsd(ov.total_unrealized_gain_usd, true) : "—",
      valClass:
        ov.total_unrealized_gain_usd === null
          ? ""
          : ov.total_unrealized_gain_usd >= 0
            ? "text-ok"
            : "text-danger",
      sub:
        ov.total_cost_basis_usd !== null
          ? `Tracked cost basis: ${fmtUsd(ov.total_cost_basis_usd)}`
          : "Add cost basis to estimate tax impact",
    },
    {
      label: "Tax-Advantaged Share",
      val: fmtPct(taxAdvPct),
      sub: "IRA / 401(k) / Roth / HSA room for $0-tax rebalances",
    },
  ];
  for (const k of kpiCards) {
    kpis.append(
      el(
        "div",
        { className: "kpi-card" },
        el("span", { className: "kpi-label", textContent: k.label }),
        el("span", { className: `kpi-val num ${k.valClass || ""}`, textContent: k.val }),
        el("span", { className: "kpi-sub", textContent: k.sub }),
      ),
    );
  }

  // Dedicated Legacy / Attrition-Only Sleeve card (shown only when user marks legacy holdings)
  const legCard = $("overview-legacy-card");
  legCard.replaceChildren();
  const ls = ov.legacy_summary;
  if (ls && Number(ls.total_value_usd || 0) > 0) {
    legCard.hidden = false;
    const trendBadge =
      ls.attrition_delta_pct != null
        ? el("span", {
            className: `pill num ${ls.attrition_delta_pct <= 0 ? "pill-ok" : "pill-warm"}`,
            textContent: `Attrition trend: ${fmtPct(ls.attrition_delta_pct, true)} share of net worth`,
          })
        : null;
    legCard.append(
      el(
        "div",
        { className: "card-header" },
        el(
          "div",
          {},
          el(
            "div",
            { className: "row-inline" },
            el("h3", { textContent: "Legacy / Attrition-Only Sleeve" }),
            el("span", { className: "pill pill-info num", textContent: `${fmtUsd(ls.total_value_usd)} · ${fmtPct(ls.pct_of_total)} of Net Worth` }),
            trendBadge,
          ),
          el("p", {
            className: "muted",
            style: { fontSize: "0.84rem", marginTop: "0.2rem" },
            textContent:
              ov.legacy_handling_mode === "carve_out"
                ? "Carved out from Core rebalance targets & flyer caps. Never auto-sold — preferred for DAF gifting & planned cash attrition."
                : "Included in Total targets (Count & Dilute mode), locked from auto-sells — preferred for DAF gifting & planned cash attrition.",
          }),
        ),
        el("button", {
          type: "button",
          className: "btn btn-sm",
          textContent: "Plan DAF Gift / Cash Attrition",
          onClick: () => setActiveTab("rebalance"),
        }),
      ),
      el(
        "div",
        { className: "table-wrapper", tabIndex: 0, role: "region", "aria-label": "Legacy attrition holdings" },
        el(
          "table",
          {},
          el(
            "thead",
            {},
            el(
              "tr",
              {},
              el("th", { textContent: "Holding" }),
              el("th", { className: "num", textContent: "Value" }),
              el("th", { className: "num", textContent: "% of Total Net Worth" }),
              el("th", { className: "num", textContent: "Unrealized Gain" }),
              el("th", { textContent: "DAF Priority" }),
            ),
          ),
          el(
            "tbody",
            {},
            (ls.holdings || []).map((lh) =>
              el(
                "tr",
                {},
                el("td", {}, el("strong", { textContent: lh.ticker }), el("span", { className: "muted", style: { marginLeft: "0.45rem", fontSize: "0.82rem" }, textContent: lh.accounts.join(", ") })),
                el("td", { className: "num strong", textContent: fmtUsd(lh.value_usd) }),
                el("td", { className: "num", textContent: fmtPct(lh.pct_of_total) }),
                el("td", { className: "num text-ok", textContent: lh.unrealized_gain_usd != null ? fmtUsd(lh.unrealized_gain_usd, true) : "—" }),
                el("td", {}, lh.daf_priority ? el("span", { className: "pill pill-ok", textContent: "DAF Priority" }) : el("span", { className: "muted", textContent: "Attrition-Only" })),
              ),
            ),
          ),
        ),
      ),
    );
  } else {
    legCard.hidden = true;
  }

  // Callouts
  const calloutBox = $("overview-callouts");
  calloutBox.replaceChildren();
  for (const c of ov.callouts || []) {
    calloutBox.append(
      el(
        "div",
        { className: `callout ${c.severity}` },
        el("strong", { textContent: c.title }),
        el("span", { textContent: c.body }),
      ),
    );
  }

  const baseNote =
    hasLegacy && ov.legacy_handling_mode === "carve_out"
      ? ` · Manageable Core ${fmtUsd(ov.core_value_usd)} (Legacy ${fmtUsd(ov.legacy_value_usd)} carved out)`
      : "";
  $("overview-pricing-caption").textContent =
    (ov.pricing_mode === "live"
      ? `Live delayed quotes (${ov.live_priced_count}/${ov.total_quoted_eligible} quoted positions refreshed)`
      : "Statement-verified balances") + baseNote;

  renderAllocationBars($("overview-alloc-bars"), ov.allocations);
  renderDonutChart($("overview-donut"), ov.leaf_allocations, ov.allocation_base_usd || ov.total_value_usd);
  renderTaxBucketsBar($("overview-tax-buckets"), ov.tax_buckets);

  // Guardrails
  const grBox = $("overview-guardrails");
  grBox.replaceChildren();
  for (const g of ov.guardrails || []) {
    const pillCls = g.status === "breach" ? "pill-danger" : g.status === "warn" ? "pill-warm" : "pill-ok";
    grBox.append(
      el(
        "div",
        { className: "guardrail-card" },
        el(
          "div",
          { className: "row-between" },
          el("strong", { textContent: g.label }),
          el("span", { className: `pill ${pillCls}`, textContent: g.status.toUpperCase() }),
        ),
        el("span", { className: "muted num", textContent: g.detail }),
      ),
    );
  }

  renderTimelineChart($("overview-timeline"), ov.timeline);

  // Sectors table (show both Core % and Total incl. Legacy % when Legacy is carved out)
  const secBox = $("overview-sectors");
  secBox.replaceChildren();
  const totalSecMap = new Map((ov.total_sector_exposure || []).map((s) => [s.sector, s]));
  const secRows = hasLegacy && ov.legacy_handling_mode === "carve_out" ? (ov.total_sector_exposure || []) : (ov.sector_exposure || []);
  const coreSecMap = new Map((ov.sector_exposure || []).map((s) => [s.sector, s]));
  if (!secRows.length) {
    secBox.append(el("p", { className: "muted", textContent: "Refresh prices/analytics or classify holdings to view look-through sector weights." }));
  } else {
    const showBoth = hasLegacy && ov.legacy_handling_mode === "carve_out";
    const tbl = el(
      "div",
      { className: "table-wrapper", tabIndex: 0, role: "region", "aria-label": "Look-through sector exposure" },
      el(
        "table",
        {},
        el(
          "thead",
          {},
          el(
            "tr",
            {},
            el("th", { textContent: "Sector" }),
            el("th", { className: "num", textContent: "Total $" }),
            showBoth ? el("th", { className: "num", textContent: "Core %" }) : null,
            el("th", { className: "num", textContent: showBoth ? "Total % (incl. Legacy)" : "Weight" }),
          ),
        ),
        el(
          "tbody",
          {},
          secRows.map((s) => {
            const cRow = coreSecMap.get(s.sector);
            const tRow = totalSecMap.get(s.sector) || s;
            return el(
              "tr",
              {},
              el("td", { textContent: s.sector }),
              el("td", { className: "num", textContent: fmtUsd(tRow.value_usd) }),
              showBoth ? el("td", { className: "num muted", textContent: cRow ? fmtPct(cRow.pct) : "0.0%" }) : null,
              el("td", { className: "num strong", textContent: fmtPct(tRow.pct) }),
            );
          }),
        ),
      ),
    );
    secBox.append(tbl);
  }
}

// ── Holdings, Accounts & Staged Statement Import ──────────────────────────────

function wireHoldingsAndImport() {
  const dropzone = $("statement-dropzone");
  const fileInput = $("statement-file-input");

  $("choose-file-btn").addEventListener("click", (e) => {
    e.stopPropagation();
    fileInput.click();
  });
  dropzone.addEventListener("click", () => fileInput.click());
  dropzone.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      fileInput.click();
    }
  });
  dropzone.addEventListener("dragover", (e) => {
    e.preventDefault();
    dropzone.classList.add("dragover");
  });
  dropzone.addEventListener("dragleave", () => dropzone.classList.remove("dragover"));
  dropzone.addEventListener("drop", async (e) => {
    e.preventDefault();
    dropzone.classList.remove("dragover");
    const files = Array.from(e.dataTransfer?.files || []);
    for (const file of files) {
      await handleStatementUpload(file);
    }
  });
  fileInput.addEventListener("change", async () => {
    const files = Array.from(fileInput.files || []);
    fileInput.value = "";
    for (const file of files) {
      await handleStatementUpload(file);
    }
  });

  $("open-add-account-btn").addEventListener("click", () => openAccountDialog(null));
  $("open-add-account-empty").addEventListener("click", () => openAccountDialog(null));

  // Auto-select sensible tax bucket when account type changes
  $("acc-type").addEventListener("change", () => {
    const t = $("acc-type").value;
    if (["roth_ira", "hsa", "529"].includes(t)) $("acc-tax-bucket").value = "tax_free";
    else if (["traditional_ira", "401k", "403b"].includes(t)) $("acc-tax-bucket").value = "tax_deferred";
    else $("acc-tax-bucket").value = "taxable";
  });

  $("account-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const editId = $("acc-edit-id").value;
    const body = {
      name: $("acc-name").value.trim(),
      institution: $("acc-institution").value.trim(),
      account_mask: $("acc-mask").value.trim(),
      account_type: $("acc-type").value,
      tax_bucket: $("acc-tax-bucket").value,
      is_auto_rebalancing: $("acc-auto-rebalancing").checked,
      notes: $("acc-notes").value.trim(),
    };
    try {
      if (editId) {
        await api(`/api/accounts/${editId}`, { method: "PATCH", body });
        showToast("Account updated.");
      } else {
        await api("/api/accounts", { method: "POST", body });
        showToast("Account added.");
      }
      $("account-dialog").close();
      await refreshOverview();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  // Auto-calc value if shares & price entered
  const syncVal = () => {
    const sh = parseFloat($("hld-shares").value);
    const px = parseFloat($("hld-price").value);
    if (Number.isFinite(sh) && Number.isFinite(px) && sh > 0 && px > 0) {
      $("hld-value").value = (sh * px).toFixed(2);
    }
  };
  $("hld-shares").addEventListener("input", syncVal);
  $("hld-price").addEventListener("input", syncVal);

  $("holding-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const editId = $("hld-edit-id").value;
    const accId = $("hld-account-id").value;
    const snapId = $("hld-snapshot-id").value;
    const body = {
      ticker: $("hld-ticker").value.trim().toUpperCase(),
      name: $("hld-name").value.trim(),
      shares: $("hld-shares").value === "" ? null : parseFloat($("hld-shares").value),
      price_usd: $("hld-price").value === "" ? null : parseFloat($("hld-price").value),
      market_value_usd: parseFloat($("hld-value").value),
      cost_basis_usd: $("hld-basis").value === "" ? null : parseFloat($("hld-basis").value),
      is_cash: $("hld-is-cash").checked,
      has_short_term_lots: $("hld-short-term").checked,
      rebalance_policy: $("hld-rebalance-policy").value,
      daf_priority: $("hld-daf-priority").checked,
    };
    try {
      if (editId) {
        await api(`/api/holdings/${editId}`, { method: "PATCH", body });
        showToast("Holding updated.");
      } else if (snapId) {
        await api(`/api/snapshots/${snapId}/holdings`, { method: "POST", body });
        showToast("Holding added to latest snapshot.");
      } else {
        await api(`/api/accounts/${accId}/snapshots`, {
          method: "POST",
          body: { holdings: [body] },
        });
        showToast("Created initial snapshot with holding.");
      }
      $("holding-dialog").close();
      await refreshOverview();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("cls-add-split-btn").addEventListener("click", () => addClassifySplitRow("", 0));

  $("classify-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const rows = Array.from($("cls-splits-rows").querySelectorAll(".cls-split-row"));
    const splits = rows
      .map((r) => ({
        bucket_id: r.querySelector("select").value,
        weight_pct: parseFloat(r.querySelector("input").value),
      }))
      .filter((s) => s.bucket_id && Number.isFinite(s.weight_pct) && s.weight_pct > 0);
    const total = splits.reduce((a, b) => a + b.weight_pct, 0);
    if (Math.abs(total - 100) > 0.5) {
      showToast(`Split weights currently sum to ${total.toFixed(1)}% — adjust to 100%.`, true);
      return;
    }
    try {
      await api("/api/classifications", {
        method: "PUT",
        body: {
          symbol_key: $("cls-symbol-key").value,
          display_name: $("cls-display-name").value.trim(),
          asset_kind: $("cls-asset-kind").value,
          sector: $("cls-sector").value.trim(),
          splits,
        },
      });
      $("classify-dialog").close();
      await refreshOverview();
      showToast("Saved look-through classification.");
    } catch (err) {
      showToast(err.message, true);
    }
  });
}

async function handleStatementUpload(file) {
  const form = new FormData();
  form.append("file", file);
  form.append("delete_raw_on_commit", $("delete-raw-default").checked ? "true" : "false");
  showToast(`Uploading ${file.name}...`);
  try {
    const data = await api("/api/imports/upload", { method: "POST", body: form });
    await refreshImports();
    if (data.import.status === "ready") {
      showToast(`Parsed ${file.name} locally — review & confirm below.`);
    } else if (data.import.status === "pending_ai") {
      showToast(`Uploaded ${file.name}. Review PII scrub details & run sandboxed AI extraction below.`);
    } else if (data.import.status === "error") {
      showToast(data.import.error_message || "Parse failed.", true);
    }
  } catch (err) {
    showToast(err.message, true);
  }
}

async function refreshImports() {
  const data = await api("/api/imports");
  state.stagedImports = (data.imports || []).filter((i) => !["committed", "discarded"].includes(i.status));
  const badge = $("badge-imports");
  if (state.stagedImports.length > 0) {
    badge.textContent = String(state.stagedImports.length);
    badge.hidden = false;
  } else {
    badge.hidden = true;
  }
  renderStagedImports();
}

function renderStagedImports() {
  const sec = $("staged-imports-section");
  sec.replaceChildren();
  if (!state.stagedImports.length) {
    sec.hidden = true;
    return;
  }
  sec.hidden = false;

  for (const imp of state.stagedImports) {
    const card = el("div", { className: "card" });
    const redactions = Object.entries(imp.pii_redactions || {})
      .map(([k, v]) => `${v} ${k.replace(/_/g, " ")}`)
      .join(", ");

    card.append(
      el(
        "div",
        { className: "card-header" },
        el(
          "div",
          {},
          el("h3", { textContent: `Staged Import: ${imp.filename}` }),
          el(
            "div",
            { className: "row-inline", style: { marginTop: "0.25rem" } },
            el("span", { className: "pill pill-info", textContent: imp.source_type.toUpperCase() }),
            el("span", {
              className: `pill ${imp.status === "ready" ? "pill-ok" : imp.status === "error" ? "pill-danger" : "pill-warm"}`,
              textContent: imp.status,
            }),
            redactions
              ? el("span", { className: "pill pill-ok", textContent: `PII scrubbed locally: ${redactions}` })
              : null,
          ),
        ),
        el(
          "button",
          {
            type: "button",
            className: "btn btn-danger btn-sm",
            textContent: "Discard & Delete File",
            onClick: async () => {
              await api(`/api/imports/${imp.id}/discard`, { method: "POST" });
              await refreshImports();
              showToast("Discarded import and deleted uploaded file.");
            },
          },
        ),
      ),
    );

    if (imp.error_message) {
      card.append(el("div", { className: "callout warn" }, el("strong", { textContent: "Parser notice" }), el("span", { textContent: imp.error_message })));
    }

    if (imp.scrubbed_preview) {
      const det = el(
        "details",
        {},
        el("summary", { className: "muted", style: { cursor: "pointer", fontSize: "0.84rem" }, textContent: "Inspect PII-scrubbed text preview" }),
        el("pre", {
          style: {
            maxHeight: "180px",
            overflow: "auto",
            background: "var(--surface-2)",
            padding: "0.65rem",
            borderRadius: "8px",
            fontSize: "0.78rem",
            whiteSpace: "pre-wrap",
          },
          textContent: imp.scrubbed_preview,
        }),
      );
      card.append(det);
    }

    const payload = imp.parsed_payload || {};
    if (imp.status === "pending_ai") {
      const isScanned = Boolean(payload.is_scanned);
      let allowImgBox = null;
      const actionBar = el("div", { className: "row-inline" });
      if (isScanned) {
        allowImgBox = el("input", { type: "checkbox" });
        card.append(
          el(
            "label",
            { className: "callout warn", style: { cursor: "pointer" } },
            el(
              "span",
              { className: "row-inline" },
              allowImgBox,
              el("strong", { textContent: "Scanned PDF / Image detected — cannot scrub text locally. Approve sending raw image to sandboxed agy for vision extraction." }),
            ),
          ),
        );
      }
      const runBtn = el("button", {
        type: "button",
        className: "btn btn-primary btn-sm",
        textContent: isScanned ? "Extract Image with Sandboxed AI" : "Extract Scrubbed PDF Text with Sandboxed AI",
        onClick: async () => {
          if (isScanned && (!allowImgBox || !allowImgBox.checked)) {
            showToast("Check the approval box first to send an image/scanned PDF to sandboxed AI.", true);
            return;
          }
          runBtn.disabled = true;
          runBtn.textContent = "Extracting with sandboxed agy...";
          try {
            await api(`/api/imports/${imp.id}/parse-with-ai?allow_raw_image=${isScanned ? "true" : "false"}`, {
              method: "POST",
            });
            await refreshImports();
          } catch (err) {
            showToast(err.message, true);
            runBtn.disabled = false;
            runBtn.textContent = "Retry AI Extraction";
          }
        },
      });
      actionBar.append(runBtn);
      card.append(actionBar);
    }

    // Editable Review & Confirm screen for ready accounts
    const accounts = payload.accounts || [];
    if (accounts.length > 0) {
      if (payload.reconciliation_notes) {
        card.append(el("p", { className: "muted", style: { fontSize: "0.85rem" }, textContent: payload.reconciliation_notes }));
      }
      const existingAccounts = state.overview?.accounts || [];
      accounts.forEach((acct, acctIdx) => {
        if (acct.include_in_import === undefined) acct.include_in_import = true;
        const included = acct.include_in_import !== false;
        const computed = (acct.holdings || []).reduce((s, h) => s + Number(h.market_value_usd || 0), 0);
        const reported = acct.reported_total_usd !== null && acct.reported_total_usd !== undefined ? Number(acct.reported_total_usd) : computed;
        const diff = computed - reported;
        const reconciled = Math.abs(diff) <= Math.max(1, Math.abs(reported) * 0.002);

        // Pre-match to an existing account by mask or name unless user explicitly picked one
        if (acct.existing_account_id === undefined) {
          const inMask = (acct.account_mask || "").trim();
          const inName = (acct.account_name || "").trim().toLowerCase();
          const matched = existingAccounts.find(
            (ea) =>
              (inMask && ea.account_mask && ea.account_mask === inMask) ||
              (inName && ea.name.trim().toLowerCase() === inName),
          );
          acct.existing_account_id = matched ? matched.id : "__new__";
        }

        const acctBox = el("div", {
          style: {
            border: "1px solid var(--border)",
            borderRadius: "10px",
            padding: "0.85rem",
            display: "flex",
            flexDirection: "column",
            gap: "0.65rem",
            opacity: included ? "1" : "0.55",
          },
        });

        const includeChk = el("input", { type: "checkbox", checked: included });
        includeChk.addEventListener("change", () => {
          acct.include_in_import = includeChk.checked;
          renderStagedImports();
        });

        const autoChk = el("input", { type: "checkbox", checked: Boolean(acct.is_auto_rebalancing) });
        autoChk.addEventListener("change", () => {
          acct.is_auto_rebalancing = autoChk.checked;
        });

        const targetSel = el("select", {}, el("option", { value: "__new__", textContent: "+ Create new account" }));
        for (const ea of existingAccounts) {
          targetSel.append(
            el("option", {
              value: ea.id,
              textContent: `${ea.name}${ea.account_mask ? ` (${ea.account_mask})` : ""}`,
            }),
          );
        }
        targetSel.value = acct.existing_account_id || "__new__";
        targetSel.addEventListener("change", () => {
          acct.existing_account_id = targetSel.value;
        });

        const nameIn = el("input", { type: "text", value: acct.account_name || "" });
        nameIn.addEventListener("input", () => { acct.account_name = nameIn.value; });
        const dateIn = el("input", { type: "date", value: (acct.as_of_date || "").slice(0, 10) });
        dateIn.addEventListener("change", () => { acct.as_of_date = dateIn.value; });
        const tbSel = el(
          "select",
          {},
          el("option", { value: "taxable", textContent: "Taxable" }),
          el("option", { value: "tax_deferred", textContent: "Tax-Deferred" }),
          el("option", { value: "tax_free", textContent: "Tax-Free" }),
        );
        tbSel.value = acct.tax_bucket || "taxable";
        tbSel.addEventListener("change", () => { acct.tax_bucket = tbSel.value; });

        acctBox.append(
          el(
            "div",
            { className: "row-between" },
            el(
              "label",
              { className: "row-inline", style: { cursor: "pointer", fontSize: "0.88rem" } },
              includeChk,
              el("strong", { textContent: included ? "Include in import" : "Skipped (will not be imported)" }),
              acct.account_mask ? el("span", { className: "pill num", textContent: acct.account_mask }) : null,
            ),
            el(
              "label",
              { className: "row-inline", style: { cursor: "pointer", fontSize: "0.84rem" } },
              autoChk,
              "Auto-rebalancing (exclude from manual trades)",
            ),
          ),
          el(
            "div",
            { className: "form-grid" },
            el("div", { className: "field" }, el("label", { textContent: "Assign to Account" }), targetSel),
            el("div", { className: "field" }, el("label", { textContent: "Account Name" }), nameIn),
            el("div", { className: "field" }, el("label", { textContent: "Tax Bucket" }), tbSel),
            el("div", { className: "field" }, el("label", { textContent: "As-Of Date" }), dateIn),
            el(
              "div",
              { className: "field" },
              el("label", { textContent: "Reconciliation Check" }),
              el("span", {
                className: `pill num ${reconciled ? "pill-ok" : "pill-warm"}`,
                textContent: reconciled
                  ? `Matches total: ${fmtUsd(computed)}`
                  : `Sum ${fmtUsd(computed)} vs Reported ${fmtUsd(reported)} (${fmtUsd(diff, true)})`,
              }),
            ),
          ),
        );

        const tbody = el("tbody");
        (acct.holdings || []).forEach((h, hIdx) => {
          const mvIn = el("input", { type: "number", step: "0.01", value: h.market_value_usd ?? 0, style: { maxWidth: "120px" } });
          mvIn.addEventListener("change", () => {
            h.market_value_usd = parseFloat(mvIn.value) || 0;
            renderStagedImports();
          });
          const basisIn = el("input", { type: "number", step: "0.01", value: h.cost_basis_usd ?? "", placeholder: "—", style: { maxWidth: "110px" } });
          basisIn.addEventListener("change", () => {
            h.cost_basis_usd = basisIn.value === "" ? null : parseFloat(basisIn.value);
          });
          tbody.append(
            el(
              "tr",
              {},
              el("td", { className: "strong", textContent: h.ticker || (h.is_cash ? "CASH" : "—") }),
              el("td", { textContent: h.name }),
              el("td", { className: "num", textContent: h.shares != null ? Number(h.shares).toFixed(3) : "—" }),
              el("td", {}, mvIn),
              el("td", {}, basisIn),
              el(
                "td",
                {},
                el("button", {
                  type: "button",
                  className: "btn btn-ghost btn-sm text-danger",
                  textContent: "Remove",
                  onClick: () => {
                    acct.holdings.splice(hIdx, 1);
                    renderStagedImports();
                  },
                }),
              ),
            ),
          );
        });

        acctBox.append(
          el(
            "div",
            { className: "table-wrapper", tabIndex: 0, role: "region", "aria-label": `Extracted holdings for ${acct.account_name}` },
            el(
              "table",
              {},
              el(
                "thead",
                {},
                el(
                  "tr",
                  {},
                  el("th", { textContent: "Ticker" }),
                  el("th", { textContent: "Security" }),
                  el("th", { className: "num", textContent: "Shares" }),
                  el("th", { textContent: "Market Value ($)" }),
                  el("th", { textContent: "Cost Basis ($)" }),
                  el("th", { textContent: "" }),
                ),
              ),
              tbody,
            ),
          ),
        );
        card.append(acctBox);
        void acctIdx;
      });

      const includedCount = accounts.filter((a) => a.include_in_import !== false).length;
      const purgeChk = el("input", { type: "checkbox", checked: imp.delete_raw_on_commit });
      const commitBtn = el("button", {
        type: "button",
        className: "btn btn-primary",
        disabled: includedCount === 0,
        textContent:
          includedCount === accounts.length
            ? `Confirm & Commit ${includedCount} Snapshot(s)`
            : `Confirm & Commit ${includedCount} of ${accounts.length} Account(s)`,
        onClick: async () => {
          commitBtn.disabled = true;
          try {
            const res = await api(`/api/imports/${imp.id}/commit`, {
              method: "POST",
              body: {
                parsed_payload: payload,
                delete_raw_on_commit: purgeChk.checked,
              },
            });
            await Promise.all([refreshImports(), refreshOverview()]);
            showToast(
              `Committed ${res.snapshots.length} snapshot(s)${res.raw_file_purged ? " and purged raw statement file." : "."}`,
            );
          } catch (err) {
            showToast(err.message, true);
            commitBtn.disabled = false;
          }
        },
      });

      card.append(
        el(
          "div",
          { className: "row-between" },
          el("label", { className: "row-inline", style: { cursor: "pointer", fontSize: "0.86rem" } }, purgeChk, "Purge raw statement file on commit"),
          commitBtn,
        ),
      );
    }

    sec.append(card);
  }
}

function renderAccountsList() {
  const container = $("accounts-list");
  container.replaceChildren();
  const accounts = state.overview?.accounts || [];
  if (!accounts.length) {
    container.append(
      el(
        "div",
        { className: "card" },
        el("p", { className: "muted", textContent: "No accounts added yet. Upload a statement above or click + Add Account." }),
      ),
    );
    return;
  }

  for (const acc of accounts) {
    const snap = acc.latest_snapshot;
    const card = el("div", { className: "card" });

    const badges = [
      el("span", { className: `pill ${taxBucketPillClass(acc.tax_bucket)}`, textContent: taxBucketLabel(acc.tax_bucket) }),
      el("button", {
        type: "button",
        className: `pill ${acc.is_auto_rebalancing ? "pill-info" : ""}`,
        style: { cursor: "pointer" },
        title: acc.is_auto_rebalancing
          ? "Auto-rebalancing account: included in allocation totals, excluded from manual Buy/Sell trades. Click to make self-directed."
          : "Self-directed account: eligible for manual rebalance trades. Click to mark as Auto-Rebalancing / managed.",
        textContent: acc.is_auto_rebalancing ? "Auto-Rebalancing" : "Self-Directed",
        onClick: async () => {
          const nextAuto = !acc.is_auto_rebalancing;
          await api(`/api/accounts/${acc.id}`, {
            method: "PATCH",
            body: { is_auto_rebalancing: nextAuto },
          });
          await refreshOverview();
          showToast(
            nextAuto
              ? `Marked "${acc.name}" as Auto-Rebalancing (included in totals, excluded from manual Buy/Sell plans).`
              : `Marked "${acc.name}" as Self-Directed (eligible for rebalance plans).`,
          );
        },
      }),
    ];
    if (acc.institution) badges.push(el("span", { className: "pill", textContent: acc.institution }));
    if (acc.account_mask) badges.push(el("span", { className: "pill num", textContent: acc.account_mask }));
    if (acc.as_of_date) {
      badges.push(
        el("span", {
          className: `pill ${acc.is_stale ? "pill-warm" : ""}`,
          textContent: `As of ${acc.as_of_date}${acc.is_stale ? " (Stale)" : ""}`,
        }),
      );
    }
    if (snap && snap.source_type === "interim_rebalance") {
      badges.push(el("span", { className: "pill pill-info", textContent: "Interim Rebalance" }));
    }

    const headerActions = el(
      "div",
      { className: "row-inline" },
      el("strong", { className: "num", style: { fontSize: "1.05rem" }, textContent: fmtUsd(acc.total_value_usd) }),
      el("button", {
        type: "button",
        className: "btn btn-sm",
        textContent: "+ Holding",
        onClick: () => openHoldingDialog(null, acc),
      }),
      el("button", {
        type: "button",
        className: "btn btn-sm",
        textContent: "Edit Account",
        onClick: () => openAccountDialog(acc),
      }),
    );

    if (snap && snap.has_raw_file) {
      headerActions.append(
        el("button", {
          type: "button",
          className: "btn btn-sm",
          textContent: "Purge Raw PDF/CSV",
          onClick: async () => {
            await api(`/api/snapshots/${snap.id}/purge-raw-file`, { method: "POST" });
            await refreshOverview();
            showToast("Deleted raw statement file from disk.");
          },
        }),
      );
    }

    headerActions.append(
      el("button", {
        type: "button",
        className: "btn btn-ghost btn-sm text-danger",
        textContent: "Delete",
        onClick: async () => {
          if (!confirm(`Delete account "${acc.name}" and all its snapshots?`)) return;
          await api(`/api/accounts/${acc.id}`, { method: "DELETE" });
          await refreshOverview();
          showToast("Account deleted.");
        },
      }),
    );

    card.append(
      el(
        "div",
        { className: "card-header" },
        el("div", {}, el("h3", { textContent: acc.name }), el("div", { className: "row-inline", style: { marginTop: "0.3rem" } }, ...badges)),
        headerActions,
      ),
    );

    if (!acc.holdings.length) {
      card.append(el("p", { className: "muted", textContent: "No holdings recorded yet. Click + Holding or import a statement." }));
    } else {
      const tbody = el("tbody");
      for (const h of acc.holdings) {
        const splitsSummary = (h.splits || []).map((s) => `${s.bucket_name} ${Math.round(s.weight_pct)}%`).join(" / ");
        const lotToggle =
          acc.tax_bucket === "taxable" && !h.is_cash
            ? el("button", {
                type: "button",
                className: `pill ${h.has_short_term_lots ? "pill-warm" : ""}`,
                title: "Click to toggle short-term (<1 yr) lot override",
                textContent: h.has_short_term_lots ? "ST (<1yr)" : "LTCG",
                onClick: async () => {
                  await api(`/api/holdings/${h.id}`, {
                    method: "PATCH",
                    body: { has_short_term_lots: !h.has_short_term_lots },
                  });
                  await refreshOverview();
                },
              })
            : el("span", { className: "muted", textContent: acc.tax_bucket === "taxable" ? "Cash" : "Tax-Adv" });

        const isLegacy = h.rebalance_policy === "attrition_only";
        const policyControls = !h.is_cash
          ? el(
              "div",
              { className: "row-inline" },
              el("button", {
                type: "button",
                className: `pill ${isLegacy ? "pill-info" : ""}`,
                title: "Click to toggle Legacy / Attrition-Only (exempt from auto-rebalancing sells)",
                textContent: isLegacy ? "Legacy" : "Core",
                onClick: async () => {
                  const nextPol = isLegacy ? "normal" : "attrition_only";
                  const patch = { rebalance_policy: nextPol };
                  // Default DAF Priority on when tagging a taxable holding as Legacy
                  if (nextPol === "attrition_only" && acc.tax_bucket === "taxable") {
                    patch.daf_priority = true;
                  }
                  await api(`/api/holdings/${h.id}`, { method: "PATCH", body: patch });
                  await refreshOverview();
                  showToast(
                    nextPol === "attrition_only"
                      ? `Marked ${h.ticker || h.name} as Legacy / Attrition-Only (will carry forward on future imports).`
                      : `Returned ${h.ticker || h.name} to Core rebalanceable holdings.`,
                  );
                },
              }),
              acc.tax_bucket === "taxable"
                ? el("button", {
                    type: "button",
                    className: `pill ${h.daf_priority ? "pill-ok" : ""}`,
                    title: "Click to toggle DAF / Charitable Gifting Priority",
                    textContent: h.daf_priority ? "DAF ★" : "DAF",
                    onClick: async () => {
                      await api(`/api/holdings/${h.id}`, {
                        method: "PATCH",
                        body: { daf_priority: !h.daf_priority },
                      });
                      await refreshOverview();
                    },
                  })
                : null,
            )
          : el("span", { className: "muted", textContent: "Core" });

        tbody.append(
          el(
            "tr",
            {},
            el(
              "th",
              { scope: "row" },
              el("div", { className: "strong", textContent: h.ticker || (h.is_cash ? "CASH" : "—") }),
              el("div", { className: "muted", style: { fontSize: "0.78rem", fontWeight: 400 }, textContent: h.name }),
            ),
            el(
              "td",
              {},
              el("button", {
                type: "button",
                className: "btn btn-sm",
                style: { fontSize: "0.76rem", padding: "0.2rem 0.5rem" },
                title: "Edit look-through asset-class splits",
                textContent: splitsSummary || "Classify...",
                onClick: () => openClassifyDialog(h),
              }),
            ),
            el("td", {}, policyControls),
            el("td", { className: "num", textContent: h.shares != null ? Number(h.shares).toLocaleString("en-US", { maximumFractionDigits: 3 }) : "—" }),
            el(
              "td",
              { className: "num strong" },
              fmtUsd(h.effective_value_usd),
              h.price_source === "live"
                ? el("div", {
                    className: `num ${h.live_delta_usd >= 0 ? "text-ok" : "text-danger"}`,
                    style: { fontSize: "0.74rem" },
                    textContent: `${fmtUsd(h.live_delta_usd, true)} live`,
                  })
                : null,
            ),
            el(
              "td",
              { className: `num ${h.unrealized_gain_usd == null ? "muted" : h.unrealized_gain_usd >= 0 ? "text-ok" : "text-danger"}` },
              h.unrealized_gain_usd != null ? fmtUsd(h.unrealized_gain_usd, true) : "—",
            ),
            el("td", {}, lotToggle),
            el(
              "td",
              {},
              el(
                "div",
                { className: "row-inline", style: { flexWrap: "nowrap", justifyContent: "flex-end" } },
                el("button", {
                  type: "button",
                  className: "btn btn-ghost btn-sm",
                  textContent: "Edit",
                  onClick: () => openHoldingDialog(h, acc),
                }),
                el("button", {
                  type: "button",
                  className: "btn btn-ghost btn-sm text-danger",
                  textContent: "✕",
                  "aria-label": `Delete ${h.ticker || h.name}`,
                  onClick: async () => {
                    await api(`/api/holdings/${h.id}`, { method: "DELETE" });
                    await refreshOverview();
                  },
                }),
              ),
            ),
          ),
        );
      }

      card.append(
        el(
          "div",
          { className: "table-wrapper", tabIndex: 0, role: "region", "aria-label": `${acc.name} holdings` },
          el(
            "table",
            {},
            el(
              "thead",
              {},
              el(
                "tr",
                {},
                el("th", { textContent: "Holding" }),
                el("th", { textContent: "Look-Through Bucket(s)" }),
                el("th", { textContent: "Treatment / DAF" }),
                el("th", { className: "num", textContent: "Shares" }),
                el("th", { className: "num", textContent: "Value" }),
                el("th", { className: "num", textContent: "Unrealized G/L" }),
                el("th", { textContent: "Tax Lot" }),
                el("th", { textContent: "" }),
              ),
            ),
            tbody,
          ),
        ),
      );
    }

    container.append(card);
  }
}

function openAccountDialog(acc) {
  $("account-dialog-title").textContent = acc ? "Edit Account" : "Add Account";
  $("acc-edit-id").value = acc ? acc.id : "";
  $("acc-name").value = acc ? acc.name : "";
  $("acc-institution").value = acc ? acc.institution : "";
  $("acc-mask").value = acc ? acc.account_mask : "";
  $("acc-type").value = acc ? acc.account_type : "taxable_brokerage";
  $("acc-tax-bucket").value = acc ? acc.tax_bucket : "taxable";
  $("acc-auto-rebalancing").checked = acc ? Boolean(acc.is_auto_rebalancing) : false;
  $("acc-notes").value = acc ? acc.notes : "";
  $("account-dialog").showModal();
}

function openHoldingDialog(h, acc) {
  $("holding-dialog-title").textContent = h ? `Edit ${h.ticker || h.name}` : `Add Holding to ${acc.name}`;
  $("hld-edit-id").value = h ? h.id : "";
  $("hld-account-id").value = acc.id;
  $("hld-snapshot-id").value = acc.latest_snapshot ? acc.latest_snapshot.id : "";
  $("hld-ticker").value = h ? h.ticker : "";
  $("hld-name").value = h ? h.name : "";
  $("hld-shares").value = h && h.shares != null ? h.shares : "";
  $("hld-price").value = h && h.price_usd != null ? h.price_usd : "";
  $("hld-value").value = h ? h.market_value_usd : "";
  $("hld-basis").value = h && h.cost_basis_usd != null ? h.cost_basis_usd : "";
  $("hld-is-cash").checked = h ? Boolean(h.is_cash) : false;
  $("hld-short-term").checked = h ? Boolean(h.has_short_term_lots) : false;
  $("hld-rebalance-policy").value = h ? (h.rebalance_policy || "normal") : "normal";
  $("hld-daf-priority").checked = h ? Boolean(h.daf_priority) : false;
  $("holding-dialog").showModal();
}

function openClassifyDialog(h) {
  $("cls-symbol-key").value = h.symbol_key;
  $("cls-display-name").value = h.name || h.ticker || h.symbol_key;
  $("cls-asset-kind").value = h.asset_kind || "etf";
  $("cls-sector").value = h.sector || "";
  const container = $("cls-splits-rows");
  container.replaceChildren();
  const splits = h.splits && h.splits.length ? h.splits : [{ bucket_id: state.overview.leaf_allocations[0]?.id || "", weight_pct: 100 }];
  for (const sp of splits) {
    addClassifySplitRow(sp.bucket_id, sp.weight_pct);
  }
  $("classify-dialog").showModal();
}

function addClassifySplitRow(bucketId, weightPct) {
  const leaves = state.overview?.leaf_allocations || state.overview?.target_buckets || [];
  const sel = el("select", {});
  for (const b of leaves) {
    sel.append(el("option", { value: b.id, textContent: b.name }));
  }
  if (bucketId) sel.value = bucketId;
  const pctIn = el("input", { type: "number", step: "0.5", min: "0", max: "100", value: weightPct ?? 0, style: { maxWidth: "110px" } });
  const row = el(
    "div",
    { className: "row-inline cls-split-row" },
    el("div", { style: { flex: "1" } }, sel),
    pctIn,
    el("span", { textContent: "%" }),
    el("button", {
      type: "button",
      className: "btn btn-ghost btn-sm text-danger",
      textContent: "✕",
      onClick: () => row.remove(),
    }),
  );
  $("cls-splits-rows").append(row);
}

// ── Targets & Policy Tab ──────────────────────────────────────────────────────

function wireTargetsAndPolicy() {
  $("add-bucket-btn").addEventListener("click", () => {
    state.bucketsDraft.push({
      id: "",
      parent_id: null,
      slug: "",
      name: "New Bucket",
      target_pct: 0,
      is_flyer_sleeve: false,
      preferred_tax_bucket: "any",
      proxy_tickers: [],
      color: "#2f7da3",
    });
    renderTargetsEditor();
  });

  $("ask-ai-targets-btn").addEventListener("click", () => {
    setAdvisorOpen(true);
    $("advisor-input").value =
      "I want to set up / refine my target asset allocation buckets and Investment Policy rules. Ask me about my rough plan and propose a clean bucket structure I can apply in one click.";
    $("advisor-input").focus();
  });

  $("save-targets-btn").addEventListener("click", async () => {
    const parentIds = new Set(state.bucketsDraft.map((b) => b.parent_id).filter(Boolean));
    const leafSum = state.bucketsDraft
      .filter((b) => !b.id || !parentIds.has(b.id))
      .reduce((acc, b) => acc + Number(b.target_pct || 0), 0);
    if (Math.abs(leafSum - 100) > 0.25) {
      showToast(`Leaf target buckets currently sum to ${leafSum.toFixed(1)}% (should total 100%).`, true);
      return;
    }
    try {
      await api("/api/targets", { method: "PUT", body: { buckets: state.bucketsDraft } });
      await refreshOverview();
      showToast("Saved target allocation buckets.");
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("save-policy-btn").addEventListener("click", async () => {
    try {
      await api("/api/policy", {
        method: "PATCH",
        body: {
          drift_abs_threshold_pct: parseFloat($("pol-drift-abs").value),
          drift_rel_threshold_pct: parseFloat($("pol-drift-rel").value),
          max_flyer_sleeve_pct: parseFloat($("pol-max-flyer").value),
          max_single_stock_pct: parseFloat($("pol-max-single").value),
          max_sector_pct: parseFloat($("pol-max-sector").value),
          default_ltcg_rate_pct: parseFloat($("pol-ltcg").value),
          default_stcg_rate_pct: parseFloat($("pol-stcg").value),
          min_trade_usd: parseFloat($("pol-min-trade").value),
          review_cadence: $("pol-cadence").value,
          legacy_handling_mode: $("pol-legacy-mode").value,
          whatif_basis: $("pol-whatif-basis").value,
          ips_notes: $("pol-ips").value,
        },
      });
      await refreshOverview();
      showToast("Saved Investment Policy guardrails & tax settings.");
    } catch (err) {
      showToast(err.message, true);
    }
  });
}

function updateTargetsSumPill() {
  const parentIds = new Set(state.bucketsDraft.map((b) => b.parent_id).filter(Boolean));
  const sum = state.bucketsDraft
    .filter((b) => !b.id || !parentIds.has(b.id))
    .reduce((acc, b) => acc + Number(b.target_pct || 0), 0);
  const pill = $("targets-sum-pill");
  const ok = Math.abs(sum - 100) <= 0.1;
  pill.textContent = `Leaf Sum: ${sum.toFixed(1)}% ${ok ? "✓" : ""}`;
  pill.className = `pill num ${ok ? "pill-ok" : "pill-warm"}`;
}

function renderTargetsEditor() {
  const wrap = $("targets-editor-wrap");
  wrap.replaceChildren();
  const tbody = el("tbody");

  state.bucketsDraft.forEach((b, idx) => {
    const colorIn = el("input", { type: "color", value: b.color || "#1c6b5e", style: { width: "36px", height: "32px", padding: "2px", border: "1px solid var(--border)", borderRadius: "6px" } });
    colorIn.addEventListener("input", () => { b.color = colorIn.value; });

    const nameIn = el("input", { type: "text", value: b.name || "" });
    nameIn.addEventListener("input", () => { b.name = nameIn.value; });

    const parentSel = el("select", {}, el("option", { value: "", textContent: "(Top-level)" }));
    state.bucketsDraft.forEach((cand) => {
      if (cand !== b && cand.id && !cand.parent_id) {
        parentSel.append(el("option", { value: cand.id, textContent: cand.name }));
      }
    });
    parentSel.value = b.parent_id || "";
    parentSel.addEventListener("change", () => {
      b.parent_id = parentSel.value || null;
      updateTargetsSumPill();
    });

    const pctIn = el("input", { type: "number", step: "0.5", min: "0", max: "100", value: b.target_pct ?? 0, style: { maxWidth: "90px" } });
    pctIn.addEventListener("input", () => {
      b.target_pct = parseFloat(pctIn.value) || 0;
      updateTargetsSumPill();
    });

    const taxSel = el(
      "select",
      {},
      el("option", { value: "any", textContent: "Any" }),
      el("option", { value: "taxable", textContent: "Taxable" }),
      el("option", { value: "tax_deferred", textContent: "Tax-Deferred" }),
      el("option", { value: "tax_free", textContent: "Tax-Free" }),
    );
    taxSel.value = b.preferred_tax_bucket || "any";
    taxSel.addEventListener("change", () => { b.preferred_tax_bucket = taxSel.value; });

    const proxyIn = el("input", { type: "text", value: (b.proxy_tickers || []).join(", "), placeholder: "VTI, FSKAX" });
    proxyIn.addEventListener("input", () => {
      b.proxy_tickers = proxyIn.value.split(",").map((s) => s.trim().toUpperCase()).filter(Boolean);
    });

    const flyerChk = el("input", { type: "checkbox", checked: Boolean(b.is_flyer_sleeve) });
    flyerChk.addEventListener("change", () => { b.is_flyer_sleeve = flyerChk.checked; });

    tbody.append(
      el(
        "tr",
        {},
        el("td", {}, colorIn),
        el("td", {}, nameIn),
        el("td", {}, parentSel),
        el("td", {}, pctIn),
        el("td", {}, taxSel),
        el("td", {}, proxyIn),
        el("td", { style: { textAlign: "center" } }, flyerChk),
        el(
          "td",
          {},
          el("button", {
            type: "button",
            className: "btn btn-ghost btn-sm text-danger",
            textContent: "✕",
            onClick: () => {
              state.bucketsDraft.splice(idx, 1);
              renderTargetsEditor();
            },
          }),
        ),
      ),
    );
  });

  wrap.append(
    el(
      "div",
      { className: "table-wrapper", tabIndex: 0, role: "region", "aria-label": "Target asset-class buckets" },
      el(
        "table",
        {},
        el(
          "thead",
          {},
          el(
            "tr",
            {},
            el("th", { textContent: "" }),
            el("th", { textContent: "Bucket Name" }),
            el("th", { textContent: "Parent" }),
            el("th", { textContent: "Target %" }),
            el("th", { textContent: "Preferred Tax" }),
            el("th", { textContent: "Proxy Tickers" }),
            el("th", { textContent: "Flyer?" }),
            el("th", { textContent: "" }),
          ),
        ),
        tbody,
      ),
    ),
  );
  updateTargetsSumPill();
}

function populatePolicyForm() {
  const p = state.overview?.policy;
  if (!p) return;
  $("pol-drift-abs").value = p.drift_abs_threshold_pct;
  $("pol-drift-rel").value = p.drift_rel_threshold_pct;
  $("pol-max-flyer").value = p.max_flyer_sleeve_pct;
  $("pol-max-single").value = p.max_single_stock_pct;
  $("pol-max-sector").value = p.max_sector_pct;
  $("pol-ltcg").value = p.default_ltcg_rate_pct;
  $("pol-stcg").value = p.default_stcg_rate_pct;
  $("pol-min-trade").value = p.min_trade_usd;
  $("pol-cadence").value = p.review_cadence;
  $("pol-legacy-mode").value = p.legacy_handling_mode || "carve_out";
  $("pol-whatif-basis").value = p.whatif_basis || "core";
  $("pol-ips").value = p.ips_notes || "";
  $("rbl-min-trade").value = p.min_trade_usd;
}

// ── Tax-Aware Rebalance Planner & Persistent Checklist ────────────────────────

function wireRebalanceControls() {
  $("run-rebalance-preview-btn").addEventListener("click", runRebalancePreview);
  $("rbl-mode").addEventListener("change", runRebalancePreview);
  $("rbl-daf-swap").addEventListener("change", runRebalancePreview);

  $("save-rebalance-plan-btn").addEventListener("click", async () => {
    try {
      const data = await api("/api/rebalance/plans", {
        method: "POST",
        body: {
          mode: $("rbl-mode").value,
          new_cash_usd: parseFloat($("rbl-new-cash").value) || 0,
          daf_gift_usd: parseFloat($("rbl-daf-gift").value) || 0,
          daf_swap_cash: $("rbl-daf-swap").checked,
          cash_withdraw_usd: parseFloat($("rbl-cash-withdraw").value) || 0,
          min_trade_usd: parseFloat($("rbl-min-trade").value) || 250,
          pricing_mode: state.pricingMode,
        },
      });
      state.selectedPlanId = data.plan.id;
      await refreshRebalancePlans();
      showToast("Saved broker-grouped Rebalance To-Do List.");
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("saved-plan-select").addEventListener("change", () => {
    state.selectedPlanId = $("saved-plan-select").value;
    renderActiveRebalancePlan();
  });

  $("apply-interim-btn").addEventListener("click", async () => {
    if (!state.selectedPlanId) return;
    if (!confirm("Create interim snapshots today reflecting your checked-off trades? (Your original broker statements remain in history.)")) {
      return;
    }
    try {
      const res = await api(`/api/rebalance/plans/${state.selectedPlanId}/apply-interim`, { method: "POST" });
      await Promise.all([refreshOverview(), refreshRebalancePlans()]);
      showToast(`Applied completed trades to ${res.snapshots.length} interim account snapshot(s).`);
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("delete-plan-btn").addEventListener("click", async () => {
    if (!state.selectedPlanId) return;
    if (!confirm("Delete this saved rebalance checklist?")) return;
    await api(`/api/rebalance/plans/${state.selectedPlanId}`, { method: "DELETE" });
    state.selectedPlanId = "";
    await refreshRebalancePlans();
    showToast("Deleted rebalance plan.");
  });
}

async function runRebalancePreview() {
  try {
    const data = await api("/api/rebalance/preview", {
      method: "POST",
      body: {
        mode: $("rbl-mode").value,
        new_cash_usd: parseFloat($("rbl-new-cash").value) || 0,
        daf_gift_usd: parseFloat($("rbl-daf-gift").value) || 0,
        daf_swap_cash: $("rbl-daf-swap").checked,
        cash_withdraw_usd: parseFloat($("rbl-cash-withdraw").value) || 0,
        min_trade_usd: parseFloat($("rbl-min-trade").value) || 250,
        pricing_mode: state.pricingMode,
      },
    });
    state.rebalancePreview = data.preview;
    renderRebalancePreview();
  } catch (err) {
    showToast(err.message, true);
  }
}

function actionPillMeta(action) {
  if (action === "buy") return { cls: "pill-ok", label: "BUY" };
  if (action === "donate_daf") return { cls: "pill-info", label: "DONATE TO DAF" };
  return { cls: "pill-warm", label: "SELL" };
}

function renderRebalancePreview() {
  const box = $("rebalance-preview-box");
  box.replaceChildren();
  const prev = state.rebalancePreview;
  if (!prev) return;
  const s = prev.summary || {};

  const kpis = [
    el("div", { className: "kpi-card" }, el("span", { className: "kpi-label", textContent: "Proposed Actions" }), el("span", { className: "kpi-val num", textContent: String((prev.actions || []).length) }), el("span", { className: "kpi-sub", textContent: `Buys ${fmtUsd(s.total_buy_usd)} · Sells ${fmtUsd(s.total_sell_usd)}` })),
    el("div", { className: "kpi-card" }, el("span", { className: "kpi-label", textContent: "Est. Capital Gains Tax" }), el("span", { className: `kpi-val num ${s.est_total_tax_usd > 0 ? "text-warm" : "text-ok"}`, textContent: fmtUsd(s.est_total_tax_usd) }), el("span", { className: "kpi-sub", textContent: s.wash_sale_warnings ? `${s.wash_sale_warnings} wash-sale warning(s)` : "No wash-sale warnings" })),
  ];
  if (Number(s.total_daf_gift_usd || 0) > 0) {
    kpis.push(
      el(
        "div",
        { className: "kpi-card" },
        el("span", { className: "kpi-label", textContent: "DAF In-Kind Gift" }),
        el("span", { className: "kpi-val num text-ok", textContent: fmtUsd(s.total_daf_gift_usd) }),
        el("span", { className: "kpi-sub", textContent: `Est. ${fmtUsd(s.est_tax_avoided_usd)} LTCG tax permanently avoided` }),
      ),
    );
  }
  kpis.push(
    el(
      "div",
      { className: "kpi-card" },
      el("span", { className: "kpi-label", textContent: Number(s.legacy_pct_before || 0) > 0 ? "Post-Plan Core / Legacy" : "Post-Rebalance Total" }),
      el("span", { className: "kpi-val num", textContent: fmtUsd(s.post_total_usd) }),
      el("span", {
        className: "kpi-sub",
        textContent:
          Number(s.legacy_pct_before || 0) > 0
            ? `Legacy share: ${fmtPct(s.legacy_pct_before)} → ${fmtPct(s.legacy_pct_after)} of net worth`
            : prev.new_cash_usd > 0
              ? `Includes ${fmtUsd(prev.new_cash_usd)} new cash`
              : "No new cash added",
      }),
    ),
  );
  box.append(el("div", { className: "kpi-grid" }, ...kpis));

  for (const note of s.notes || []) {
    box.append(el("div", { className: "callout info", style: { marginTop: "0.7rem" } }, el("span", { textContent: note })));
  }

  if ((s.post_allocations || []).length > 0) {
    const tbl = el(
      "div",
      { className: "table-wrapper", tabIndex: 0, role: "region", "aria-label": "Projected before and after allocation", style: { marginTop: "0.8rem" } },
      el(
        "table",
        {},
        el(
          "thead",
          {},
          el(
            "tr",
            {},
            el("th", { textContent: "Bucket" }),
            el("th", { className: "num", textContent: "Target" }),
            el("th", { className: "num", textContent: "Before" }),
            el("th", { className: "num", textContent: "After" }),
            el("th", { className: "num", textContent: "Remaining Drift" }),
          ),
        ),
        el(
          "tbody",
          {},
          s.post_allocations.map((row) =>
            el(
              "tr",
              {},
              el("td", { className: "strong", textContent: row.name }),
              el("td", { className: "num", textContent: fmtPct(row.target_pct) }),
              el("td", { className: "num muted", textContent: fmtPct(row.before_pct) }),
              el("td", { className: "num strong", textContent: fmtPct(row.after_pct) }),
              el("td", { className: `num ${Math.abs(row.after_drift_pct) > 2 ? "text-warm" : "text-ok"}`, textContent: fmtPct(row.after_drift_pct, true) }),
            ),
          ),
        ),
      ),
    );
    box.append(tbl);
  }

  if ((prev.actions || []).length > 0) {
    const tbody = el("tbody");
    for (const a of prev.actions) {
      const pm = actionPillMeta(a.action);
      tbody.append(
        el(
          "tr",
          {},
          el(
            "td",
            {},
            el(
              "div",
              { className: "cell-stack" },
              el("span", { className: "strong", textContent: a.account_name }),
              el("span", { className: `pill ${taxBucketPillClass(a.tax_bucket)}`, textContent: taxBucketLabel(a.tax_bucket) }),
            ),
          ),
          el("td", {}, el("span", { className: `pill ${pm.cls}`, textContent: pm.label })),
          el("td", { className: "strong", textContent: a.ticker }),
          el("td", { className: "num strong", textContent: fmtUsd(a.amount_usd) }),
          el("td", { className: "num muted", textContent: a.est_shares != null ? `~${Number(a.est_shares).toFixed(2)} sh` : "—" }),
          el("td", { style: { fontSize: "0.82rem" } }, el("div", { textContent: a.rationale }), el("div", { className: a.wash_sale_warning ? "text-danger" : "muted", textContent: a.tax_note })),
        ),
      );
    }
    box.append(
      el(
        "div",
        { className: "table-wrapper", tabIndex: 0, role: "region", "aria-label": "Previewed rebalance trades", style: { marginTop: "0.8rem" } },
        el(
          "table",
          {},
          el(
            "thead",
            {},
            el("tr", {}, el("th", { textContent: "Account" }), el("th", { textContent: "Action" }), el("th", { textContent: "Ticker" }), el("th", { className: "num", textContent: "Amount" }), el("th", { className: "num", textContent: "Est. Shares" }), el("th", { textContent: "Rationale & Tax Note" })),
          ),
          tbody,
        ),
      ),
    );
  }
}

async function refreshRebalancePlans() {
  const data = await api("/api/rebalance/plans");
  state.rebalancePlans = data.plans || [];
  const sel = $("saved-plan-select");
  sel.replaceChildren();
  if (!state.rebalancePlans.length) {
    sel.append(el("option", { value: "", textContent: "No saved checklists yet" }));
    state.selectedPlanId = "";
  } else {
    for (const p of state.rebalancePlans) {
      const done = (p.actions || []).filter((a) => a.is_completed).length;
      sel.append(el("option", { value: p.id, textContent: `${p.title} (${done}/${p.actions.length})` }));
    }
    if (!state.selectedPlanId || !state.rebalancePlans.some((p) => p.id === state.selectedPlanId)) {
      state.selectedPlanId = state.rebalancePlans[0].id;
    }
    sel.value = state.selectedPlanId;
  }
  renderActiveRebalancePlan();
}

function renderActiveRebalancePlan() {
  const container = $("active-plan-checklist");
  container.replaceChildren();
  const plan = state.rebalancePlans.find((p) => p.id === state.selectedPlanId);
  $("apply-interim-btn").hidden = !plan;
  $("delete-plan-btn").hidden = !plan;

  if (!plan) {
    container.append(
      el("p", { className: "muted", textContent: "Click 'Save as Execution To-Do List' above to lock in a broker-grouped checklist you can check off at your own pace." }),
    );
    return;
  }

  const actions = plan.actions || [];
  const doneCount = actions.filter((a) => a.is_completed).length;
  $("apply-interim-btn").disabled = doneCount === 0;

  container.append(
    el(
      "div",
      { className: "row-between", style: { marginBottom: "0.75rem" } },
      el(
        "div",
        { className: "row-inline" },
        el("strong", { textContent: `${doneCount} of ${actions.length} trades completed` }),
        plan.interim_applied_at
          ? el("span", { className: "pill pill-ok", textContent: `Interim snapshot applied ${plan.interim_applied_at.slice(0, 10)}` })
          : null,
      ),
      el("span", { className: "muted num", textContent: `Est. tax: ${fmtUsd(plan.summary?.est_total_tax_usd || 0)}` }),
    ),
  );

  // Group actions by Institution + Account Name so user opens each broker once!
  const groups = new Map();
  for (const act of actions) {
    const key = `${act.institution || "Broker"} — ${act.account_name || "Account"}`;
    if (!groups.has(key)) groups.set(key, { key, tax_bucket: act.tax_bucket, items: [] });
    groups.get(key).items.push(act);
  }

  const stack = el("div", { style: { display: "flex", flexDirection: "column", gap: "0.85rem" } });
  for (const group of groups.values()) {
    const grpEl = el(
      "div",
      { className: "checklist-group" },
      el(
        "div",
        { className: "checklist-group-header" },
        el("span", { textContent: group.key }),
        el("span", { className: `pill ${taxBucketPillClass(group.tax_bucket)}`, textContent: taxBucketLabel(group.tax_bucket) }),
      ),
    );

    for (const act of group.items) {
      const chk = el("input", { type: "checkbox", checked: Boolean(act.is_completed) });
      chk.addEventListener("change", async () => {
        await api(`/api/rebalance/actions/${act.id}`, {
          method: "PATCH",
          body: { is_completed: chk.checked },
        });
        await refreshRebalancePlans();
      });

      const execIn = el("input", {
        type: "number",
        step: "0.01",
        placeholder: `Executed $ (${act.amount_usd})`,
        value: act.executed_amount_usd ?? "",
        style: { maxWidth: "155px", padding: "0.25rem 0.45rem", fontSize: "0.8rem" },
      });
      execIn.addEventListener("change", async () => {
        await api(`/api/rebalance/actions/${act.id}`, {
          method: "PATCH",
          body: { executed_amount_usd: execIn.value === "" ? null : parseFloat(execIn.value) },
        });
        showToast("Saved executed amount.");
      });

      const noteIn = el("input", {
        type: "text",
        placeholder: "Execution notes (order #, settled date...)",
        value: act.notes || "",
        style: { flex: "1", minWidth: "180px", padding: "0.25rem 0.45rem", fontSize: "0.8rem" },
      });
      noteIn.addEventListener("change", async () => {
        await api(`/api/rebalance/actions/${act.id}`, {
          method: "PATCH",
          body: { notes: noteIn.value },
        });
      });

      grpEl.append(
        el(
          "div",
          { className: `checklist-item${act.is_completed ? " completed" : ""}` },
          chk,
          el(
            "div",
            { className: "checklist-meta" },
            el(
              "div",
              { className: "row-between" },
              el(
                "div",
                { className: "row-inline" },
                el("span", { className: `pill ${actionPillMeta(act.action).cls}`, textContent: actionPillMeta(act.action).label }),
                el("strong", { textContent: `${act.ticker} — ${fmtUsd(act.amount_usd)}` }),
                act.est_shares != null ? el("span", { className: "muted num", textContent: `(~${Number(act.est_shares).toFixed(2)} shares)` }) : null,
                act.wash_sale_warning ? el("span", { className: "pill pill-danger", textContent: "Wash-Sale Risk" }) : null,
              ),
              el(
                "div",
                { className: "row-inline", style: { flexWrap: "nowrap" } },
                act.bucket_name ? el("span", { className: "muted", style: { fontSize: "0.8rem" }, textContent: act.bucket_name }) : null,
                el("button", {
                  type: "button",
                  className: "btn btn-ghost btn-sm text-danger",
                  title: "Remove this item from the checklist",
                  "aria-label": `Remove ${act.action} ${act.ticker}`,
                  textContent: "✕",
                  onClick: async () => {
                    await api(`/api/rebalance/actions/${act.id}`, { method: "DELETE" });
                    await refreshRebalancePlans();
                    showToast(`Removed ${act.ticker} from checklist.`);
                  },
                }),
              ),
            ),
            el("div", { style: { fontSize: "0.86rem" }, textContent: act.rationale }),
            el("div", { className: act.wash_sale_warning ? "text-danger" : "muted", style: { fontSize: "0.82rem" }, textContent: act.tax_note }),
            el("div", { className: "row-inline", style: { marginTop: "0.25rem" } }, execIn, noteIn),
          ),
        ),
      );
    }
    stack.append(grpEl);
  }
  container.append(stack);
}

// ── What-If / Flyer Sizing Lab ────────────────────────────────────────────────

let whatifTimer = null;

function populateWhatIfSelectors() {
  const accounts = state.overview?.accounts || [];
  const holdings = (state.overview?.holdings || []).filter((h) => !h.is_cash);

  const accSel = $("wif-account");
  const prevAcc = accSel.value;
  accSel.replaceChildren();
  for (const a of accounts) {
    const autoNote = a.is_auto_rebalancing ? " · Auto-Rebalancing" : "";
    accSel.append(el("option", { value: a.id, textContent: `${a.name} (${taxBucketLabel(a.tax_bucket)}${autoNote})` }));
  }
  if (prevAcc && accounts.some((a) => a.id === prevAcc)) accSel.value = prevAcc;
  else {
    const manualRoth = accounts.find((a) => a.tax_bucket === "tax_free" && !a.is_auto_rebalancing);
    const manualAny = accounts.find((a) => !a.is_auto_rebalancing);
    const roth = accounts.find((a) => a.tax_bucket === "tax_free");
    const chosen = manualRoth || manualAny || roth;
    if (chosen) accSel.value = chosen.id;
  }

  const trimSel = $("wif-trim-holding");
  const prevTrim = trimSel.value;
  trimSel.replaceChildren();
  for (const h of holdings) {
    trimSel.append(
      el("option", {
        value: h.id,
        textContent: `${h.ticker || h.name} in ${h.account_name} (${fmtUsd(h.effective_value_usd)})`,
      }),
    );
  }
  if (prevTrim && holdings.some((h) => h.id === prevTrim)) trimSel.value = prevTrim;
}

function updateWhatIfSliderBounds() {
  const mode = $("wif-sizing-mode").value;
  const slider = $("wif-slider");
  const numIn = $("wif-size-input");
  const useCore = (state.overview?.policy?.whatif_basis || "core") === "core" && (state.overview?.core_value_usd || 0) > 0;
  const total = (useCore ? state.overview?.core_value_usd : state.overview?.total_value_usd) || 100000;
  if (mode === "usd") {
    const maxUsd = Math.max(5000, Math.round((total * 0.1) / 500) * 500);
    slider.min = "250";
    slider.max = String(maxUsd);
    slider.step = "250";
    if (parseFloat(slider.value) < 100) {
      slider.value = String(Math.round((total * 0.015) / 250) * 250 || 1500);
      numIn.value = slider.value;
    }
  } else if (mode === "pct_flyer_sleeve") {
    slider.min = "5";
    slider.max = "150";
    slider.step = "5";
    if (parseFloat(slider.value) > 150 || parseFloat(slider.value) < 5) {
      slider.value = "35";
      numIn.value = "35";
    }
  } else {
    slider.min = "0.25";
    slider.max = "10";
    slider.step = "0.25";
    if (parseFloat(slider.value) > 10) {
      slider.value = "1.5";
      numIn.value = "1.5";
    }
  }
  updateWhatIfReadout();
}

function updateWhatIfReadout() {
  const mode = $("wif-sizing-mode").value;
  const v = parseFloat($("wif-size-input").value) || 0;
  const hasLeg = (state.overview?.legacy_value_usd || 0) > 0;
  const basisLabel = (state.overview?.policy?.whatif_basis || "core") === "core" && hasLeg ? "Core" : "Portfolio";
  $("wif-slider-readout").textContent =
    mode === "usd" ? fmtUsd(v) : mode === "pct_flyer_sleeve" ? `${v}% of Flyer Cap` : `${v}% of ${basisLabel}`;
}

function scheduleWhatIf(refreshMarket = false) {
  clearTimeout(whatifTimer);
  whatifTimer = setTimeout(() => runWhatIfAnalysis(refreshMarket), 180);
}

function wireWhatIfControls() {
  $("wif-funding").addEventListener("change", () => {
    $("wif-trim-wrap").hidden = $("wif-funding").value !== "trim_holding";
    scheduleWhatIf(false);
  });
  $("wif-account").addEventListener("change", () => scheduleWhatIf(false));
  $("wif-trim-holding").addEventListener("change", () => scheduleWhatIf(false));
  $("wif-sizing-mode").addEventListener("change", () => {
    updateWhatIfSliderBounds();
    scheduleWhatIf(false);
  });
  $("wif-slider").addEventListener("input", () => {
    $("wif-size-input").value = $("wif-slider").value;
    updateWhatIfReadout();
    scheduleWhatIf(false);
  });
  $("wif-size-input").addEventListener("input", () => {
    $("wif-slider").value = $("wif-size-input").value;
    updateWhatIfReadout();
    scheduleWhatIf(false);
  });

  document.querySelectorAll("[data-wif-preset]").forEach((btn) => {
    btn.addEventListener("click", () => {
      $("wif-sizing-mode").value = "pct_portfolio";
      updateWhatIfSliderBounds();
      const raw = btn.dataset.wifPreset;
      const pct = raw === "policy" ? Number(state.overview?.policy?.max_single_stock_pct || 2.5) : parseFloat(raw);
      $("wif-slider").value = String(pct);
      $("wif-size-input").value = String(pct);
      updateWhatIfReadout();
      runWhatIfAnalysis(false);
    });
  });

  $("wif-analyze-btn").addEventListener("click", () => runWhatIfAnalysis(true));

  $("whatif-save-btn").addEventListener("click", async () => {
    if (!state.whatifResult) {
      await runWhatIfAnalysis(false);
    }
    try {
      const sym = $("wif-ticker").value.trim().toUpperCase();
      await api("/api/whatif/scenarios", {
        method: "POST",
        body: {
          name: `${sym} (${$("wif-slider-readout").textContent})`,
          ticker: sym,
          funding_source: $("wif-funding").value,
          target_account_id: $("wif-account").value,
          trim_holding_id: $("wif-trim-holding").value,
          sizing_mode: $("wif-sizing-mode").value,
          sizing_value: parseFloat($("wif-size-input").value) || 0,
          last_result: state.whatifResult || {},
        },
      });
      await refreshWhatIfScenarios();
      showToast(`Saved ${sym} scenario.`);
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("whatif-promote-btn").addEventListener("click", async () => {
    if (!state.whatifResult) await runWhatIfAnalysis(false);
    const r = state.whatifResult;
    if (!r || r.trade_usd <= 0) {
      showToast("Analyze a non-zero position size first.", true);
      return;
    }
    try {
      const data = await api("/api/whatif/promote-to-plan", {
        method: "POST",
        body: {
          plan_id: state.selectedPlanId || "",
          ticker: r.ticker,
          funding_source: r.funding_source,
          target_account_id: r.target_account?.id || $("wif-account").value,
          trim_holding_id: $("wif-trim-holding").value,
          trade_usd: r.trade_usd,
          est_shares: r.est_shares,
          est_price_usd: r.quote_price,
          rationale: `What-If Lab: ${r.trade_pct_portfolio}% flyer in ${r.ticker} (${r.funding_note})`,
          tax_note: r.funding_note,
          est_funding_tax_usd: r.est_funding_tax_usd,
        },
      });
      state.selectedPlanId = data.plan.id;
      await refreshRebalancePlans();
      showToast(`Added ${r.ticker} (${fmtUsd(r.trade_usd)}) to your Action To-Do List.`);
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("whatif-discuss-btn").addEventListener("click", () => {
    const sym = $("wif-ticker").value.trim().toUpperCase() || "this stock";
    setAdvisorOpen(true);
    $("advisor-input").value =
      `I'm looking at taking a ${$("wif-slider-readout").textContent} flyer on ${sym} in the What-If Lab. Based on my live scenario metrics (overlap, volatility, drawdowns, and policy caps), how should I size it, which account (Roth vs Taxable) makes more sense, and what risks am I overlooking?`;
    $("advisor-input").focus();
  });
}

async function runWhatIfAnalysis(refreshMarket = true) {
  const ticker = $("wif-ticker").value.trim().toUpperCase();
  if (!ticker) return;
  const btn = $("wif-analyze-btn");
  if (refreshMarket) {
    btn.disabled = true;
    btn.textContent = "Fetching...";
  }
  try {
    const data = await api("/api/whatif/analyze", {
      method: "POST",
      body: {
        ticker,
        funding_source: $("wif-funding").value,
        target_account_id: $("wif-account").value,
        trim_holding_id: $("wif-trim-holding").value,
        sizing_mode: $("wif-sizing-mode").value,
        sizing_value: parseFloat($("wif-size-input").value) || 0,
        pricing_mode: state.pricingMode,
        refresh_market: refreshMarket,
      },
    });
    state.whatifResult = data.result;
    renderWhatIfResults();
  } catch (err) {
    showToast(err.message, true);
  } finally {
    btn.disabled = false;
    btn.textContent = "Analyze Ticker";
  }
}

function renderWhatIfResults() {
  const area = $("whatif-results-area");
  area.replaceChildren();
  const r = state.whatifResult;
  if (!r) return;

  $("wif-funding-note").textContent = r.funding_note || "";

  // Top KPI Strip
  area.append(
    el(
      "div",
      { className: "kpi-grid" },
      el(
        "div",
        { className: "kpi-card" },
        el("span", { className: "kpi-label", textContent: `${r.ticker} Flyer Size${r.has_legacy_carveout ? " (Core Basis)" : ""}` }),
        el("span", { className: "kpi-val num", textContent: `${fmtUsd(r.trade_usd)} (${fmtPct(r.trade_pct_portfolio, false, 2)})` }),
        el("span", {
          className: "kpi-sub",
          textContent:
            (r.est_shares != null ? `~${r.est_shares.toFixed(2)} shares @ ${fmtUsd(r.quote_price)}` : r.name) +
            (r.has_legacy_carveout ? ` · ${fmtPct(r.trade_pct_total_net_worth, false, 2)} of Total Net Worth` : ""),
        }),
      ),
      el(
        "div",
        { className: "kpi-card" },
        el("span", { className: "kpi-label", textContent: "Total Effective Exposure" }),
        el("span", { className: "kpi-val num", textContent: `${fmtUsd(r.overlap.total_effective_usd)} (${fmtPct(r.overlap.total_effective_pct, false, 2)})` }),
        el("span", {
          className: "kpi-sub",
          textContent: `Direct ${fmtUsd(r.overlap.direct_existing_usd + r.trade_usd)} + Indirect ETFs ${fmtUsd(r.overlap.indirect_etf_usd)}`,
        }),
      ),
      el(
        "div",
        { className: "kpi-card" },
        el("span", { className: "kpi-label", textContent: "Policy-Compliant Max Room" }),
        el("span", { className: "kpi-val num text-ok", textContent: `${fmtUsd(r.recommended_max_usd)} (${fmtPct(r.recommended_max_pct, false, 2)})` }),
        el("span", { className: "kpi-sub", textContent: "Fits inside both Single-Stock & Flyers caps" }),
      ),
      el(
        "div",
        { className: "kpi-card" },
        el("span", { className: "kpi-label", textContent: "Portfolio Volatility Impact" }),
        el("span", {
          className: "kpi-val num",
          textContent: r.risk_metrics.available
            ? `${fmtPct(r.risk_metrics.portfolio_vol_before_pct)} → ${fmtPct(r.risk_metrics.portfolio_vol_after_pct)}`
            : r.risk_metrics.candidate_annual_vol_pct != null
              ? `${r.ticker} Vol ${fmtPct(r.risk_metrics.candidate_annual_vol_pct)}`
              : "Click Analyze Ticker",
        }),
        el("span", {
          className: "kpi-sub",
          textContent: r.risk_metrics.available
            ? `Delta ${fmtPct(r.risk_metrics.portfolio_vol_delta_pct, true, 2)} · Corr ${r.risk_metrics.correlation_to_portfolio ?? "—"} · Beta ${r.risk_metrics.candidate_beta ?? "—"}`
            : r.risk_metrics.note,
        }),
      ),
    ),
  );

  // Guardrails
  area.append(
    el(
      "div",
      { className: "card" },
      el("h3", { textContent: "Policy Guardrail Checks" }),
      el(
        "div",
        { className: "grid-3" },
        (r.guardrails || []).map((g) => {
          const pillCls = g.status === "breach" ? "pill-danger" : g.status === "warn" ? "pill-warm" : "pill-ok";
          return el(
            "div",
            { className: "guardrail-card" },
            el("div", { className: "row-between" }, el("strong", { textContent: g.label }), el("span", { className: `pill ${pillCls}`, textContent: g.status.toUpperCase() })),
            el("span", { className: "muted num", textContent: g.detail }),
          );
        }),
      ),
    ),
  );

  // Overlap + Stress Tests side by side
  const overlapCard = el(
    "div",
    { className: "card" },
    el("h3", { textContent: `Hidden ETF & Sector Overlap (${r.ticker})` }),
    el("p", {
      className: "muted",
      textContent: r.sector
        ? `${r.name} · ${r.sector}${r.industry ? ` (${r.industry})` : ""} — Sector weight moves ${fmtPct(r.overlap.sector_before_pct)} → ${fmtPct(r.overlap.sector_after_pct)}.`
        : `${r.name}`,
    }),
  );
  if ((r.overlap.indirect_sources || []).length > 0) {
    overlapCard.append(
      el(
        "div",
        { className: "table-wrapper", tabIndex: 0, role: "region", "aria-label": "Indirect ETF overlap" },
        el(
          "table",
          {},
          el("thead", {}, el("tr", {}, el("th", { textContent: "Existing Fund" }), el("th", { textContent: "Account" }), el("th", { className: "num", textContent: `${r.ticker} Weight` }), el("th", { className: "num", textContent: "Indirect $" }))),
          el(
            "tbody",
            {},
            r.overlap.indirect_sources.map((src) =>
              el(
                "tr",
                {},
                el("td", { className: "strong", textContent: src.fund_ticker }),
                el("td", { textContent: src.account_name }),
                el("td", { className: "num", textContent: fmtPct(src.fund_weight_pct, false, 2) }),
                el("td", { className: "num strong", textContent: fmtUsd(src.indirect_usd) }),
              ),
            ),
          ),
        ),
      ),
    );
  } else {
    overlapCard.append(el("p", { className: "muted", textContent: `No significant indirect ${r.ticker} overlap detected in your existing ETFs.` }));
  }
  overlapCard.append(el("div", { className: "callout info" }, el("strong", { textContent: "Account Placement Trade-off" }), el("span", { textContent: r.account_placement_tip })));

  const stressCard = el("div", { className: "card" }, el("h3", { textContent: `Concrete Stress Test (${r.ticker} Flyer)` }));
  const tornadoHost = el("div");
  renderStressTornado(tornadoHost, r.stress_tests);
  stressCard.append(tornadoHost);
  if (r.risk_metrics.candidate_max_drawdown_pct != null) {
    stressCard.append(
      el("p", {
        className: "muted",
        style: { fontSize: "0.84rem" },
        textContent: `3-year historical volatility: ${fmtPct(r.risk_metrics.candidate_annual_vol_pct)} · 3-year max peak-to-trough drawdown: ${fmtPct(r.risk_metrics.candidate_max_drawdown_pct)}.`,
      }),
    );
  }

  area.append(el("div", { className: "grid-2" }, overlapCard, stressCard));

  // Sizing Comparison Ladder
  area.append(
    el(
      "div",
      { className: "card" },
      el("h3", { textContent: "Sizing Comparison Ladder" }),
      el(
        "div",
        { className: "table-wrapper", tabIndex: 0, role: "region", "aria-label": "Position sizing ladder" },
        el(
          "table",
          {},
          el(
            "thead",
            {},
            el(
              "tr",
              {},
              el("th", { className: "num", textContent: "% Portfolio" }),
              el("th", { className: "num", textContent: "Dollar Size" }),
              el("th", { className: "num", textContent: "Est. Shares" }),
              el("th", { className: "num", textContent: "If Drops -50%" }),
              el("th", { className: "num", textContent: "If Doubles (+100%)" }),
              el("th", { textContent: "Policy Check" }),
            ),
          ),
          el(
            "tbody",
            {},
            (r.sizing_ladder || []).map((row) =>
              el(
                "tr",
                {},
                el("td", { className: "num strong", textContent: fmtPct(row.pct_of_portfolio, false, 2) }),
                el("td", { className: "num", textContent: fmtUsd(row.amount_usd) }),
                el("td", { className: "num muted", textContent: row.est_shares != null ? row.est_shares.toFixed(1) : "—" }),
                el("td", { className: "num text-danger", textContent: fmtUsd(row.down_50_usd, true) }),
                el("td", { className: "num text-ok", textContent: fmtUsd(row.up_100_usd, true) }),
                el("td", {}, el("span", { className: `pill ${row.policy_status === "pass" ? "pill-ok" : "pill-danger"}`, textContent: row.policy_status === "pass" ? "Within Caps" : "Breaches Cap" })),
              ),
            ),
          ),
        ),
      ),
    ),
  );
}

async function refreshWhatIfScenarios() {
  const data = await api("/api/whatif/scenarios");
  state.whatifScenarios = data.scenarios || [];
  const card = $("whatif-saved-card");
  const list = $("whatif-saved-list");
  list.replaceChildren();
  if (!state.whatifScenarios.length) {
    card.hidden = true;
    return;
  }
  card.hidden = false;
  for (const sc of state.whatifScenarios) {
    list.append(
      el(
        "div",
        { className: "row-between", style: { padding: "0.45rem 0", borderBottom: "1px solid var(--border)" } },
        el("div", {}, el("strong", { textContent: sc.name }), el("span", { className: "muted", style: { marginLeft: "0.5rem", fontSize: "0.82rem" }, textContent: `${sc.ticker} · ${sc.funding_source}` })),
        el(
          "div",
          { className: "row-inline" },
          el("button", {
            type: "button",
            className: "btn btn-sm",
            textContent: "Load",
            onClick: () => {
              $("wif-ticker").value = sc.ticker;
              $("wif-funding").value = sc.funding_source;
              $("wif-trim-wrap").hidden = sc.funding_source !== "trim_holding";
              if (sc.target_account_id) $("wif-account").value = sc.target_account_id;
              if (sc.trim_holding_id) $("wif-trim-holding").value = sc.trim_holding_id;
              $("wif-sizing-mode").value = sc.sizing_mode;
              updateWhatIfSliderBounds();
              $("wif-slider").value = String(sc.sizing_value);
              $("wif-size-input").value = String(sc.sizing_value);
              updateWhatIfReadout();
              runWhatIfAnalysis(false);
            },
          }),
          el("button", {
            type: "button",
            className: "btn btn-ghost btn-sm text-danger",
            textContent: "✕",
            onClick: async () => {
              await api(`/api/whatif/scenarios/${sc.id}`, { method: "DELETE" });
              await refreshWhatIfScenarios();
            },
          }),
        ),
      ),
    );
  }
}

// ── AI Advisor Sidebar & 1-Click Proposals ────────────────────────────────────

function wireAdvisorSidebar() {
  wireAdvisorResizer();
  document.querySelectorAll("[data-quick-prompt]").forEach((btn) => {
    btn.addEventListener("click", () => {
      $("advisor-input").value = btn.dataset.quickPrompt;
      $("advisor-form").requestSubmit();
    });
  });

  $("chat-reset-btn").addEventListener("click", async () => {
    const data = await api("/api/chat/reset", { method: "POST" });
    state.activeThreadId = data.thread?.id || "";
    state.chatThreads = data.threads || [];
    state.chatMessages = [];
    state.chatAttachments = [];
    renderThreadSelector();
    renderAdvisorAttachments();
    renderChatMessages();
    showToast("Started fresh thread (previous threads remain saved in the dropdown).");
  });

  $("chat-thread-select").addEventListener("change", async () => {
    const tid = $("chat-thread-select").value;
    if (!tid || tid === state.activeThreadId) return;
    await loadChatThread(tid);
  });

  $("chat-delete-thread-btn").addEventListener("click", async () => {
    if (!state.activeThreadId) return;
    if (!confirm("Delete this saved advisor thread?")) return;
    const data = await api(`/api/chat/threads/${state.activeThreadId}`, { method: "DELETE" });
    state.activeThreadId = data.thread?.id || "";
    state.chatThreads = data.threads || [];
    state.chatMessages = data.messages || [];
    renderThreadSelector();
    renderChatMessages();
    showToast("Deleted thread.");
  });

  $("chat-cancel-btn").addEventListener("click", async () => {
    await api("/api/chat/cancel", { method: "POST" });
    showToast("Cancelled running advisor turn.");
  });

  const advisorFileIn = $("advisor-file-input");
  $("chat-attach-btn").addEventListener("click", () => advisorFileIn.click());
  advisorFileIn.addEventListener("change", async () => {
    const files = Array.from(advisorFileIn.files || []);
    advisorFileIn.value = "";
    if (files.length) await uploadAdvisorFiles(files);
  });

  const advisorInput = $("advisor-input");
  const autoResizeAdvisorInput = () => {
    advisorInput.style.height = "auto";
    advisorInput.style.height = `${Math.min(220, Math.max(76, advisorInput.scrollHeight))}px`;
  };
  advisorInput.addEventListener("input", autoResizeAdvisorInput);

  // Convert copied HTML tables (e.g. from Schwab Bond Finder / Positions) into clean Markdown tables
  const htmlTableToMarkdown = (html) => {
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
  };

  // Allow pasting screenshots OR copied Schwab web tables (Ctrl/Cmd+V) directly into the AI Advisor box
  advisorInput.addEventListener("paste", async (e) => {
    const items = Array.from(e.clipboardData?.items || []);
    const files = [];
    for (const item of items) {
      if (item.kind === "file") {
        const f = item.getAsFile();
        if (f) {
          const ext = (f.type || "").split("/")[1] || "png";
          const named = f.name && f.name !== "image.png" ? f : new File([f], `pasted_note_${Date.now()}.${ext}`, { type: f.type || "image/png" });
          files.push(named);
        }
      }
    }
    if (files.length) {
      e.preventDefault();
      await uploadAdvisorFiles(files);
      return;
    }

    const html = e.clipboardData?.getData("text/html") || "";
    const mdTable = htmlTableToMarkdown(html);
    if (mdTable) {
      e.preventDefault();
      const start = advisorInput.selectionStart ?? advisorInput.value.length;
      const end = advisorInput.selectionEnd ?? advisorInput.value.length;
      const prefix = start > 0 && !advisorInput.value.slice(0, start).endsWith("\n") ? "\n" : "";
      const insert = `${prefix}${mdTable}\n`;
      advisorInput.value = advisorInput.value.slice(0, start) + insert + advisorInput.value.slice(end);
      const pos = start + insert.length;
      advisorInput.selectionStart = advisorInput.selectionEnd = pos;
      autoResizeAdvisorInput();
      showToast("Formatted pasted table cleanly for AI Advisor.");
      return;
    }
    setTimeout(autoResizeAdvisorInput, 0);
  });

  // Allow dragging images/notes directly onto the AI Advisor sidebar
  const sidebar = $("advisor-sidebar");
  sidebar.addEventListener("dragover", (e) => {
    if (e.dataTransfer?.types?.includes("Files")) {
      e.preventDefault();
      sidebar.style.outline = "2px dashed var(--accent)";
    }
  });
  sidebar.addEventListener("dragleave", () => {
    sidebar.style.outline = "";
  });
  sidebar.addEventListener("drop", async (e) => {
    sidebar.style.outline = "";
    const files = Array.from(e.dataTransfer?.files || []);
    if (files.length) {
      e.preventDefault();
      await uploadAdvisorFiles(files);
    }
  });

  $("advisor-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      $("advisor-form").requestSubmit();
    }
  });

  $("advisor-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (state.chatStreaming) return;
    let message = $("advisor-input").value.trim();
    if (!message && state.chatAttachments.length > 0) {
      message = "Please read the attached image/notes and propose 1-click target bucket and Investment Policy updates to match my plan.";
    }
    if (!message) return;
    $("advisor-input").value = "";
    $("advisor-input").style.height = "";
    await sendAdvisorMessage(message);
  });
}

async function uploadAdvisorFiles(files) {
  for (const file of files) {
    const form = new FormData();
    form.append("file", file);
    $("advisor-status").textContent = `Uploading ${file.name}...`;
    try {
      const data = await api("/api/chat/attachments", { method: "POST", body: form });
      if (data.attachment) {
        state.chatAttachments.push(data.attachment);
        renderAdvisorAttachments();
      }
    } catch (err) {
      showToast(err.message, true);
    }
  }
  $("advisor-status").textContent = "Ready";
}

function renderAdvisorAttachments() {
  const wrap = $("advisor-attachments");
  wrap.replaceChildren();
  if (!state.chatAttachments.length) {
    wrap.hidden = true;
    return;
  }
  wrap.hidden = false;
  state.chatAttachments.forEach((att, idx) => {
    wrap.append(
      el(
        "span",
        { className: "attach-chip" },
        el("span", { textContent: `📎 ${att.filename}` }),
        el("button", {
          type: "button",
          textContent: "×",
          "aria-label": `Remove ${att.filename}`,
          onClick: () => {
            state.chatAttachments.splice(idx, 1);
            renderAdvisorAttachments();
          },
        }),
      ),
    );
  });
}

function renderThreadSelector() {
  const sel = $("chat-thread-select");
  if (!sel) return;
  sel.replaceChildren();
  const threads = state.chatThreads || [];
  for (const t of threads) {
    const dt = (t.updated_at || t.created_at || "").slice(0, 10);
    const cnt = t.message_count ?? 0;
    const title = t.display_title || t.title || "Thread";
    sel.append(el("option", { value: t.id, textContent: `${dt} · ${title} (${cnt})` }));
  }
  if (state.activeThreadId) sel.value = state.activeThreadId;
  const delBtn = $("chat-delete-thread-btn");
  if (delBtn) delBtn.hidden = threads.length <= 1;
}

async function loadChatThread(threadId = "") {
  const targetId = threadId || state.activeThreadId;
  const qs = targetId ? `?thread_id=${encodeURIComponent(targetId)}` : "";
  const data = await api(`/api/chat/thread${qs}`);
  state.activeThreadId = data.thread?.id || "";
  state.chatThreads = data.threads || [];
  state.chatMessages = data.messages || [];
  renderThreadSelector();
  renderChatMessages();
}

function friendlyToolStep(st) {
  const tool = String(st?.tool || "tool");
  const labelMap = {
    read_file: "Reading file",
    run_command: "Running calculation",
    bash: "Running calculation",
    shell: "Running calculation",
    search_web: "Searching web",
    list_dir: "Inspecting workspace",
    find_by_name: "Finding files",
    grep_search: "Searching files",
    write_file: "Writing scratch file",
    edit_file: "Editing scratch file",
  };
  const label = labelMap[tool] || tool;
  const rawDetail = String(st?.detail || "").replace(/\s+/g, " ").trim();
  if (!rawDetail) return label;
  const shortDetail = rawDetail.length > 72 ? `${rawDetail.slice(0, 69)}...` : rawDetail;
  return `${label}: ${shortDetail}`;
}

function sanitizeStreamingProposalBlocks(rawText) {
  const src = String(rawText || "");
  const titles = [];
  let pendingProposals = 0;

  const peekTitle = (block) => {
    const m = block.match(/"title"\s*:\s*"([^"]{1,100})"/);
    return m ? m[1] : "";
  };

  // 1. Strip completed ```portfolio-proposal ... ``` fenced blocks
  let cleaned = src.replace(/```portfolio-proposal\b[\s\S]*?```/gi, (match) => {
    pendingProposals += 1;
    const t = peekTitle(match);
    if (t) titles.push(t);
    return "";
  });

  // 2. Strip an in-progress unclosed ```portfolio-proposal ... block while streaming
  let buildingProposal = false;
  const openIdx = cleaned.search(/```portfolio-proposal\b/i);
  if (openIdx !== -1) {
    const tail = cleaned.slice(openIdx);
    const t = peekTitle(tail);
    if (t) titles.push(t);
    cleaned = cleaned.slice(0, openIdx);
    buildingProposal = true;
    pendingProposals += 1;
  } else {
    // Also hide a partial opening fence like "```portfolio" at the very tail of a stream chunk
    cleaned = cleaned.replace(/```portfolio[a-z-]*$/i, () => {
      buildingProposal = true;
      return "";
    });
  }

  return {
    text: cleaned.trimEnd(),
    pendingProposals,
    buildingProposal,
    titles,
  };
}

function renderChatMessages() {
  const box = $("advisor-messages");
  box.replaceChildren();
  if (!state.chatMessages.length) {
    box.append(
      el(
        "div",
        { className: "chat-msg assistant" },
        el("strong", { textContent: "Portfolio Advisor Ready" }),
        el("p", {
          className: "muted",
          textContent:
            "Ask me to explain your drift, formalize your existing target plan into buckets & IPS guardrails, research a weird 401(k) ticker, or critique your active What-If flyer.",
        }),
      ),
    );
    return;
  }

  for (const m of state.chatMessages) {
    const msgEl = el("div", { className: `chat-msg ${m.role}` });
    if (m.role === "user") {
      msgEl.append(el("div", { style: { whiteSpace: "pre-wrap", overflowX: "auto" }, textContent: m.content }));
    } else {
      const steps = m.steps || [];
      const isStreaming = Boolean(m.streaming);
      const parsedStream = isStreaming
        ? sanitizeStreamingProposalBlocks(m.content)
        : { text: m.content, pendingProposals: 0, buildingProposal: false, titles: [] };

      if (isStreaming) {
        const elapsed = Math.max(0, Math.round((Date.now() - (m.startedAt || Date.now())) / 1000));
        let statusLabel = "Thinking in sandboxed agy...";
        if (parsedStream.buildingProposal || parsedStream.pendingProposals > 0) {
          statusLabel = "Preparing 1-click Apply proposal...";
        } else if (parsedStream.text.trim()) {
          statusLabel = "Writing response...";
        } else if (steps.length > 0) {
          statusLabel = friendlyToolStep(steps[steps.length - 1]);
        }
        msgEl.append(
          el(
            "div",
            { className: "chat-live-activity" },
            el(
              "span",
              { className: "chat-live-main" },
              el("span", { className: "pulse-dot", "aria-hidden": "true" }),
              el("span", { className: "chat-live-text", textContent: statusLabel }),
            ),
            el("span", { className: "muted num", id: "live-elapsed-sec", textContent: `${elapsed}s` }),
          ),
        );
      }

      if (steps.length > 0) {
        const det = el(
          "details",
          { open: isStreaming && !parsedStream.text.trim() },
          el("summary", {
            className: "muted",
            style: { fontSize: "0.76rem", cursor: "pointer" },
            textContent: isStreaming
              ? `Working (${steps.length} tool step${steps.length === 1 ? "" : "s"} so far)`
              : `Verified with ${steps.length} tool step(s)`,
          }),
          el(
            "ul",
            { className: "chat-step-log" },
            steps.map((st) => el("li", { textContent: friendlyToolStep(st) })),
          ),
        );
        msgEl.append(det);
      }

      if (parsedStream.text.trim() || !isStreaming) {
        const mdWrap = el("div", { className: "chat-md" });
        renderMarkdown(mdWrap, parsedStream.text);
        msgEl.append(mdWrap);
      }

      if (isStreaming && (parsedStream.pendingProposals > 0 || parsedStream.buildingProposal)) {
        const titleHint = parsedStream.titles.length
          ? parsedStream.titles.join(" · ")
          : `${Math.max(1, parsedStream.pendingProposals)} clickable action(s) finishing up...`;
        msgEl.append(
          el(
            "div",
            { className: "proposal-card proposal-pending" },
            el(
              "div",
              { className: "row-inline" },
              el("span", { className: "pulse-dot", "aria-hidden": "true" }),
              el("strong", { textContent: "Building 1-Click Proposal" }),
            ),
            el("p", { className: "muted", style: { fontSize: "0.82rem" }, textContent: titleHint }),
          ),
        );
      }

      for (const prop of m.proposals || []) {
        const statusPill =
          prop.status === "applied"
            ? el("span", { className: "pill pill-ok", textContent: "Applied ✓" })
            : prop.status === "dismissed"
              ? el("span", { className: "pill muted", textContent: "Dismissed" })
              : null;

        const propCard = el(
          "div",
          { className: "proposal-card" },
          el("div", { className: "row-between" }, el("strong", { textContent: prop.title }), statusPill || el("span", { className: "pill pill-info", textContent: prop.proposal_type })),
          prop.summary ? el("p", { className: "muted", style: { fontSize: "0.82rem" }, textContent: prop.summary }) : null,
        );

        if (prop.status === "pending") {
          propCard.append(
            el(
              "div",
              { className: "row-inline" },
              el("button", {
                type: "button",
                className: "btn btn-primary btn-sm",
                textContent: "Apply Change",
                onClick: async () => {
                  try {
                    await api(`/api/chat/proposals/${prop.id}/apply`, { method: "POST" });
                    await Promise.all([refreshOverview(), refreshRebalancePlans(), refreshWhatIfScenarios(), loadChatThread()]);
                    showToast(`Applied: ${prop.title}`);
                  } catch (err) {
                    showToast(err.message, true);
                  }
                },
              }),
              el("button", {
                type: "button",
                className: "btn btn-sm",
                textContent: "Dismiss",
                onClick: async () => {
                  await api(`/api/chat/proposals/${prop.id}/dismiss`, { method: "POST" });
                  await loadChatThread();
                },
              }),
            ),
          );
        }
        msgEl.append(propCard);
      }
    }
    box.append(msgEl);
  }
  box.scrollTop = box.scrollHeight;
}

async function sendAdvisorMessage(message) {
  state.chatStreaming = true;
  $("chat-send-btn").disabled = true;
  $("chat-cancel-btn").hidden = false;
  $("advisor-status").textContent = "Thinking in sandboxed agy...";

  const pendingAttachments = [...state.chatAttachments];
  state.chatAttachments = [];
  renderAdvisorAttachments();

  const userDisplay = pendingAttachments.length
    ? `${message}\n\n(Attached: ${pendingAttachments.map((a) => a.filename).join(", ")})`
    : message;

  // Optimistically show user message + live assistant bubble
  state.chatMessages.push({ role: "user", content: userDisplay, steps: [], proposals: [] });
  const startedAt = Date.now();
  const liveMsg = { role: "assistant", content: "", steps: [], proposals: [], streaming: true, startedAt };
  state.chatMessages.push(liveMsg);
  renderChatMessages();

  const elapsedTimer = setInterval(() => {
    const elNode = $("live-elapsed-sec");
    if (elNode) {
      elNode.textContent = `${Math.max(0, Math.round((Date.now() - startedAt) / 1000))}s`;
    }
  }, 1000);

  try {
    const resp = await fetch("/api/chat/stream", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        message,
        thread_id: state.activeThreadId || "",
        pricing_mode: state.pricingMode,
        attachments: pendingAttachments,
        context: {
          active_tab: state.activeTab,
          selected_plan_id: state.selectedPlanId || "",
          whatif: state.whatifResult || null,
        },
      }),
    });
    if (!resp.ok || !resp.body) {
      throw new Error(`Advisor request failed (${resp.status})`);
    }
    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const parts = buffer.split("\n\n");
      buffer = parts.pop() || "";
      for (const chunk of parts) {
        let evName = "message";
        let dataLine = "";
        for (const line of chunk.split("\n")) {
          if (line.startsWith("event:")) evName = line.slice(6).trim();
          else if (line.startsWith("data:")) dataLine += line.slice(5).trim();
        }
        if (!dataLine) continue;
        let payload;
        try {
          payload = JSON.parse(dataLine);
        } catch {
          continue;
        }
        if (evName === "delta") {
          liveMsg.content += payload.text || "";
          const check = sanitizeStreamingProposalBlocks(liveMsg.content);
          $("advisor-status").textContent =
            check.buildingProposal || check.pendingProposals > 0 ? "Building proposal..." : "Writing response...";
          renderChatMessages();
        } else if (evName === "step") {
          liveMsg.steps.push(payload.step);
          $("advisor-status").textContent = friendlyToolStep(payload.step);
          renderChatMessages();
        } else if (evName === "error") {
          showToast(payload.error || "Advisor error", true);
        } else if (evName === "done") {
          liveMsg.streaming = false;
          await loadChatThread();
        }
      }
    }
  } catch (err) {
    showToast(err.message, true);
    await loadChatThread();
  } finally {
    clearInterval(elapsedTimer);
    liveMsg.streaming = false;
    state.chatStreaming = false;
    $("chat-send-btn").disabled = false;
    $("chat-cancel-btn").hidden = true;
    $("advisor-status").textContent = "Ready";
  }
}

bootstrap();
