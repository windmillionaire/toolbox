import {
  fmtPct,
  fmtUsd,
  renderAllocationBars,
  renderDonutChart,
  renderStressTornado,
  renderTaxBucketsBar,
  renderTimelineChart,
  renderTreasuryCurveChart,
} from "./charts.js?v=11";
import { renderMarkdown } from "./markdown.js?v=11";

const HOLDINGS_VIEW_STORAGE_KEY = "portfolio.holdingsView";

const state = {
  config: null,
  user: null,
  suite: null,
  pricingMode: "statement",
  activeTab: "overview",
  advisorOpen: false,
  taxView: "summary",
  overview: null,
  treasuryCurve: null,
  treasuryCurveLoading: false,
  treasuryCurveError: "",
  stagedImports: [],
  rebalancePlans: [],
  selectedPlanId: "",
  whatifResult: null,
  whatifScenarios: [],
  chatMessages: [],
  chatThreads: [],
  activeThreadId: "",
  defaultModel: "",
  chatAttachments: [],
  chatStreaming: false,
  bucketsDraft: [],
  outsideAssetsDraft: [],
  tempBucketSeq: 1,
  dirty: {
    targets: false,
    policy: false,
    context: false,
  },
  holdingsFilter: {
    q: "",
    bucketId: "",
    taxBucket: "",
    flag: "",
    sort: "value_desc",
    view: "by_account",
  },
  quickPasteRows: [],
  lastLookupTicker: "",
};

function flashAutofilled(node) {
  if (!node || !(node instanceof HTMLElement)) return;
  node.classList.remove("autofilled-flash");
  void node.offsetWidth;
  node.classList.add("autofilled-flash");
  const clear = () => node.classList.remove("autofilled-flash");
  node.addEventListener("animationend", clear, { once: true });
  window.setTimeout(clear, 1450);
}

function openAdvisorWithPrompt(promptText) {
  setAdvisorOpen(true);
  const input = $("advisor-input");
  if (!input) return;
  input.value = String(promptText || "");
  input.dispatchEvent(new Event("input", { bubbles: true }));
  input.focus();
  try {
    input.setSelectionRange(input.value.length, input.value.length);
  } catch {
    /* ignore */
  }
}

const $ = (id) => document.getElementById(id);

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

function disableAutofill(node) {
  if (!node) return node;
  const tag = node.tagName?.toLowerCase();
  if (tag === "form") {
    if (node.getAttribute("data-auth-form") !== "true") {
      node.setAttribute("autocomplete", "off");
    }
  } else if (tag === "input" || tag === "textarea") {
    const inputType = tag === "input" ? (node.getAttribute("type") || "text").toLowerCase() : "";
    if (tag === "textarea" || !SKIP_AUTOFILL_INPUT_TYPES.has(inputType)) {
      for (const [k, v] of Object.entries(NO_AUTOFILL_ATTRS)) {
        node.setAttribute(k, v);
      }
    }
  }
  return node;
}

function isTypingTarget(target) {
  if (!target || !(target instanceof HTMLElement)) return false;
  return Boolean(target.closest("input, textarea, select, [contenteditable='true'], [contenteditable='']"));
}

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
  const lowerTag = String(tag || "").toLowerCase();
  if ((lowerTag === "form" || lowerTag === "input" || lowerTag === "textarea") && !(attrs && attrs["data-auth-form"])) {
    disableAutofill(node);
  }
  for (const ch of children.flat()) {
    if (ch === null || ch === undefined || ch === false) continue;
    node.append(typeof ch === "string" ? document.createTextNode(ch) : ch);
  }
  return node;
}

let _activeToastDismiss = null;

function announceToast(message, hasAction) {
  const text = hasAction ? `${message}. Actions available.` : message;
  if (typeof document.ariaNotify === "function") {
    document.ariaNotify(text, { priority: "normal" });
    return;
  }
  const sr = document.getElementById("toast-sr");
  if (!sr) return;
  sr.textContent = "";
  window.setTimeout(() => {
    sr.textContent = text;
  }, 20);
}

function showToast(message, optsOrIsError = {}) {
  const opts =
    typeof optsOrIsError === "boolean"
      ? { tone: optsOrIsError ? "danger" : "info", durationMs: optsOrIsError ? 5000 : 3500 }
      : optsOrIsError || {};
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
    try {
      toast.hidePopover?.();
    } catch {
      /* ignore */
    }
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
        showToast(err.message || "Undo failed.", true);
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

async function copyToClipboard(text) {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    /* fallback below */
  }
  try {
    const ta = document.createElement("textarea");
    ta.value = text;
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
    // ignore cookie restrictions
  }
  return tz;
}

function tzHeaders(extra = {}) {
  const tz = detectClientTimezone();
  return tz ? { "X-Timezone": tz, ...extra } : { ...extra };
}

function localPlainDateIso() {
  if (typeof globalThis.Temporal !== "undefined" && globalThis.Temporal.Now?.plainDateISO) {
    try {
      return globalThis.Temporal.Now.plainDateISO().toString();
    } catch {
      // fall through
    }
  }
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

function diffPlainDaysFromToday(isoDate) {
  const s = String(isoDate || "").trim().slice(0, 10);
  const m = s.match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (!m) return null;
  const todayIso = localPlainDateIso();
  if (typeof globalThis.Temporal !== "undefined" && globalThis.Temporal.PlainDate) {
    try {
      return globalThis.Temporal.PlainDate.from(todayIso).until(
        globalThis.Temporal.PlainDate.from(s),
        { largestUnit: "day" },
      ).days;
    } catch {
      // fall through
    }
  }
  const tm = todayIso.match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (!tm) return null;
  const startMs = Date.UTC(Number(tm[1]), Number(tm[2]) - 1, Number(tm[3]));
  const endMs = Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  return Math.round((endMs - startMs) / 86400000);
}

async function api(path, options = {}) {
  const opts = { credentials: "same-origin", ...options };
  if (opts.body && !(opts.body instanceof FormData) && typeof opts.body !== "string") {
    opts.headers = tzHeaders({ "Content-Type": "application/json", ...(opts.headers || {}) });
    opts.body = JSON.stringify(opts.body);
  } else {
    opts.headers = tzHeaders(opts.headers || {});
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

function titleCaseLabel(raw) {
  const s = String(raw || "").trim();
  if (!s) return "";
  return s
    .replace(/[_-]+/g, " ")
    .replace(/\b\w/g, (ch) => ch.toUpperCase());
}

function guardrailStatusLabel(status) {
  const key = String(status || "").trim().toLowerCase();
  return (
    {
      pass: "Pass",
      warn: "Warn",
      breach: "Breach",
    }[key] || titleCaseLabel(key)
  );
}

function formatSourceTypeLabel(st) {
  const key = String(st || "").trim().toLowerCase();
  return (
    {
      csv: "CSV",
      pdf: "PDF",
      screenshot: "Screenshot",
      quick_paste: "Quick Paste",
      manual: "Manual",
      interim_rebalance: "Interim Rebalance",
    }[key] || titleCaseLabel(key)
  );
}

function formatProposalTypeLabel(pt) {
  const key = String(pt || "").trim().toLowerCase();
  return (
    {
      update_targets: "Update Targets",
      update_policy: "Update Policy",
      classify_holding: "Classify Holding",
      create_whatif: "What-If Scenario",
      add_rebalance_action: "Add Trade",
      update_rebalance_action: "Update Trade",
      remove_rebalance_action: "Remove Trade",
    }[key] || titleCaseLabel(key)
  );
}

// ── Native Dialog Light-Dismiss Fallback & Confirm/Prompt Modals (§5.3) ───────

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

function promptAction({
  title = "Enter value",
  label = "Name",
  placeholder = "",
  defaultValue = "",
  confirmLabel = "Create",
  cancelLabel = "Cancel",
} = {}) {
  const dialog = document.getElementById("prompt-dialog");
  if (!dialog) return Promise.resolve(null);
  initDialogClosedByFallback(dialog);

  document.getElementById("prompt-dialog-title").textContent = title;
  document.getElementById("prompt-dialog-label").textContent = label;
  const input = document.getElementById("prompt-dialog-input");
  input.value = defaultValue;
  input.placeholder = placeholder;
  document.getElementById("prompt-dialog-cancel").textContent = cancelLabel;
  document.getElementById("prompt-dialog-ok").textContent = confirmLabel;

  return new Promise((resolve) => {
    dialog.addEventListener(
      "close",
      () => {
        const confirmed = dialog.returnValue === "confirm";
        const val = input.value;
        dialog.returnValue = "";
        resolve(confirmed ? val : null);
      },
      { once: true },
    );
    dialog.showModal();
    input.focus();
    input.select();
  });
}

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
    if (!["confirm-dialog", "prompt-dialog"].includes(dlg.id)) {
      dlg.addEventListener("close", () => {
        dlg.returnValue = "";
      });
    }
    if (dlg.getAttribute("closedby") === "any") {
      initDialogClosedByFallback(dlg);
    }
  });
}

// ── Auth Bootstrapping & Suite Switcher ───────────────────────────────────────

const _darkSchemeMedia = window.matchMedia("(prefers-color-scheme: dark)");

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

function wirePopoverFallbacks(btn, pop) {
  if (!btn || !pop || pop.dataset.popWired === "1") return;
  pop.dataset.popWired = "1";

  const positionFallback = () => {
    const r = btn.getBoundingClientRect();
    const popW = Math.min(300, window.innerWidth - 16);
    const left = Math.max(8, Math.min(r.left, window.innerWidth - popW - 8));
    const top = Math.min(r.bottom + 6, window.innerHeight - 140);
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

  // Fallback 2: Browsers without native Popover API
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
  wirePopoverFallbacks(
    document.getElementById("suite-switcher-btn"),
    document.getElementById("suite-switcher-popover"),
  );
  wirePopoverFallbacks(
    document.getElementById("shortcuts-btn"),
    document.getElementById("shortcuts-popover"),
  );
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

function showAuthView(errorMsg = "") {
  closeSuiteSwitcherPopover();
  updateSuiteAccountUser("");
  state.user = null;
  state.suite = null;
  state.rebalancePlans = [];
  state.treasuryCurve = null;
  state.treasuryCurveLoading = false;
  state.treasuryCurveError = "";
  updateRebalanceTodoBadge();
  $("app-shell").hidden = true;
  $("auth-view").hidden = false;
  const switcherBtn = $("suite-switcher-btn");
  if (switcherBtn) {
    switcherBtn.hidden = true;
    switcherBtn.classList.remove("suite-switcher-mobile-only");
  }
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
        state.suite = data.suite || null;
        await enterApp();
      } catch (err) {
        showAuthView(err.message);
      }
    },
  });
  mountGoogleSignInButton(slot, {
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

const VALID_TABS = ["overview", "holdings", "targets", "rebalance", "whatif"];
const PRICING_MODE_STORAGE_KEY = "portfolio.pricingMode";

function applyStateFromHash({ triggerRefresh = false } = {}) {
  const hash = readHashState();
  const nextTab = VALID_TABS.includes(hash.tab) ? hash.tab : "overview";
  let nextPricing = state.pricingMode;
  if (hash.pricing === "live" || hash.pricing === "statement") {
    nextPricing = hash.pricing;
  } else {
    try {
      const savedMode = localStorage.getItem(PRICING_MODE_STORAGE_KEY);
      if (savedMode === "live" || savedMode === "statement") nextPricing = savedMode;
    } catch {
      /* ignore */
    }
  }
  const pricingChanged = nextPricing !== state.pricingMode;
  state.pricingMode = nextPricing;
  updatePricingButtons();
  setActiveTab(nextTab, { syncHash: false });
  if (triggerRefresh && pricingChanged && state.user) {
    refreshOverview();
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
    if (/^[1-5]$/.test(e.key) && typeof onTabIndex === "function") {
      e.preventDefault();
      onTabIndex(Number(e.key) - 1);
    }
  });
}

async function bootstrap() {
  initSuiteSwitcherFallbacks();
  wireDialogFallbacks();
  wireTopbarAndTabs();
  wireHoldingsAndImport();
  wireTargetsAndPolicy();
  wireRebalanceControls();
  wireWhatIfControls();
  wireAdvisorSidebar();

  applyStateFromHash({ triggerRefresh: false });
  window.addEventListener("hashchange", () => applyStateFromHash({ triggerRefresh: true }));
  wireSharedShortcuts({
    onTabIndex: (idx) => {
      const target = VALID_TABS[idx];
      if (target) setActiveTab(target);
    },
    focusSearch: () => {
      const searchIn = $("holdings-search");
      if (searchIn && state.overview?.accounts?.length) {
        if (state.activeTab !== "holdings") setActiveTab("holdings");
        searchIn.focus();
        searchIn.select();
      } else {
        setAdvisorOpen(true);
        $("advisor-input")?.focus();
      }
    },
  });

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
    state.suite = me.suite || {
      suite_apps: me.suite_apps || [],
      wake_origin: me.wake_origin || "",
      is_admin: Boolean(me.is_admin),
    };
    await enterApp();
  } catch {
    showAuthView();
  }
}

async function enterApp() {
  $("auth-view").hidden = true;
  $("app-shell").hidden = false;
  $("user-pill").textContent = state.user.email;
  updateSuiteAccountUser(state.user.email);
  renderSuiteSwitcher(state.suite);
  await Promise.all([refreshOverview(), refreshImports(), refreshRebalancePlans(), refreshWhatIfScenarios(), loadChatThread()]);
  if (state.activeTab === "whatif" && !state.whatifResult && state.overview?.accounts.length) {
    runWhatIfAnalysis(false);
  }
}

// ── Topbar & Tabs ─────────────────────────────────────────────────────────────

function persistPricingMode(mode) {
  state.pricingMode = mode;
  try {
    localStorage.setItem(PRICING_MODE_STORAGE_KEY, mode);
  } catch {
    /* ignore */
  }
  updatePricingButtons();
  writeHashState({ tab: state.activeTab, pricing: state.pricingMode }, { replace: true });
}

function setActiveTab(tabName, { syncHash = true, replace = false } = {}) {
  const valid = VALID_TABS.includes(tabName) ? tabName : "overview";
  state.activeTab = valid;
  const tabs = Array.from(document.querySelectorAll('.tabs-bar [role="tab"]'));
  for (const t of tabs) {
    const selected = t.dataset.tab === valid;
    t.setAttribute("aria-selected", selected ? "true" : "false");
    if (selected) t.scrollIntoView({ block: "nearest", inline: "nearest" });
  }
  VALID_TABS.forEach((name) => {
    const panel = $(`panel-${name}`);
    if (panel) panel.hidden = name !== valid;
  });
  if (syncHash) {
    writeHashState({ tab: valid, pricing: state.pricingMode }, { replace });
  }
  if (valid === "whatif" && !state.whatifResult && state.overview?.accounts.length) {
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
      state.suite = data.suite || null;
      await enterApp();
    } catch (err) {
      showAuthView(err.message);
    }
  });

  const handleLogout = async () => {
    closeSuiteSwitcherPopover();
    await api("/api/auth/logout", { method: "POST" });
    state.user = null;
    state.suite = null;
    renderSuiteSwitcher(null, { allowMobileMenu: false });
    showAuthView();
  };
  $("logout-btn").addEventListener("click", handleLogout);
  $("suite-logout-btn")?.addEventListener("click", handleLogout);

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
    persistPricingMode("statement");
    await refreshOverview();
  });

  $("mode-live-btn").addEventListener("click", async () => {
    if (state.pricingMode === "live") return;
    persistPricingMode("live");
    await refreshOverview();
  });

  $("refresh-prices-btn").addEventListener("click", async () => {
    const btn = $("refresh-prices-btn");
    btn.disabled = true;
    btn.textContent = "Refreshing...";
    try {
      persistPricingMode("live");
      state.overview = await api("/api/portfolio/refresh-prices?include_analytics=true", { method: "POST" });
      renderAllFromOverview();
      showToast("Refreshed delayed quotes & 3-year return analytics.", { tone: "ok" });
    } catch (err) {
      showToast(err.message, true);
    } finally {
      btn.disabled = false;
      btn.textContent = "Refresh Prices";
    }
  });

  $("print-overview-btn")?.addEventListener("click", () => window.print());
  $("print-rebalance-btn")?.addEventListener("click", () => window.print());

  $("tax-view-summary-btn")?.addEventListener("click", () => {
    if (state.taxView === "summary") return;
    state.taxView = "summary";
    if (state.overview) renderTaxBucketSection(state.overview);
  });
  $("tax-view-matrix-btn")?.addEventListener("click", () => {
    if (state.taxView === "matrix") return;
    state.taxView = "matrix";
    if (state.overview) renderTaxBucketSection(state.overview);
  });

  $("seed-demo-btn").addEventListener("click", async () => {
    try {
      await api("/api/demo/seed", { method: "POST" });
      await refreshOverview();
      showToast("Loaded sample portfolio (Fidelity Brokerage, Roth IRA, and 401k).", { tone: "ok" });
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("clear-sample-btn").addEventListener("click", async () => {
    try {
      await api("/api/portfolio/clear", { method: "POST", body: { scope: "sample" } });
      state.whatifResult = null;
      await Promise.all([refreshOverview(), refreshImports(), refreshRebalancePlans(), refreshWhatIfScenarios()]);
      showToast("Cleared sample portfolio. Ready for your real statements!", { tone: "ok" });
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("reset-all-data-btn").addEventListener("click", async () => {
    const ok = await confirmAction({
      title: "Reset all portfolio data?",
      body: "This removes all accounts, snapshots, rebalance checklists, and saved What-If scenarios. Your Targets & Policy settings will be kept.",
      confirmLabel: "Reset All Data",
      danger: true,
    });
    if (!ok) return;
    try {
      await api("/api/portfolio/clear", { method: "POST", body: { scope: "all" } });
      state.whatifResult = null;
      await Promise.all([refreshOverview(), refreshImports(), refreshRebalancePlans(), refreshWhatIfScenarios()]);
      showToast("Cleared all portfolio data.");
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("chat-close-btn").addEventListener("click", () => setAdvisorOpen(false));
}

let advisorSplitPane = null;

function setAdvisorOpen(open, opts) {
  advisorSplitPane?.setAdvisorOpen(open, opts);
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
    const computed = Math.round(document.getElementById("advisor-pane")?.getBoundingClientRect().width || 520);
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
      Math.round(document.getElementById("advisor-pane")?.getBoundingClientRect().width || 520);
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
      const returnFocusEl = toggleBtn && toggleBtn.offsetParent !== null ? toggleBtn : document.getElementById("suite-switcher-btn");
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

function updatePricingButtons() {
  $("mode-statement-btn").setAttribute("aria-pressed", state.pricingMode === "statement" ? "true" : "false");
  $("mode-live-btn").setAttribute("aria-pressed", state.pricingMode === "live" ? "true" : "false");
}

// ── Overview Refresh & Rendering ──────────────────────────────────────────────

async function refreshOverview() {
  state.overview = await api(`/api/portfolio/overview?pricing_mode=${state.pricingMode}`);
  state.bucketsDraft = structuredClone(state.overview.target_buckets || []);
  state.outsideAssetsDraft = structuredClone(state.overview.policy?.outside_assets || []);
  renderAllFromOverview();
}

function renderAllFromOverview() {
  const ov = state.overview;
  if (!ov) return;
  $("topbar-total").textContent = fmtUsd(ov.total_value_usd);
  $("sample-banner").hidden = !ov.is_sample_portfolio;
  $("reset-all-data-btn").hidden = !ov.accounts || ov.accounts.length === 0;

  renderOverviewTab();
  renderHoldingsBucketFilterOptions();
  populateQuickPasteAccountSelector();
  renderAccountsList();
  renderTargetsEditor();
  populatePolicyForm();
  renderReviewCadenceBar();
  renderOutsideAssetsEditor();
  populateWhatIfSelectors();
  populateTradeAccountSelector();
  setSectionDirty("targets", false);
  setSectionDirty("policy", false);
  setSectionDirty("context", false);
}

function renderOverviewTab() {
  const ov = state.overview;
  $("empty-onboarding-card").hidden = ov.accounts.length > 0;

  // KPI strip (P2: separate Taxable G/L on KPI #3)
  const kpis = $("overview-kpis");
  kpis.replaceChildren();
  const taxAdvPct = ov.tax_buckets
    .filter((tb) => tb.key !== "taxable")
    .reduce((acc, tb) => acc + Number(tb.pct || 0), 0);

  const hasLegacy = Number(ov.legacy_value_usd || 0) > 0;
  const outsideNetEquity = (ov.policy?.outside_assets || []).reduce(
    (acc, a) => acc + Math.max(0, Number(a.estimated_value_usd || 0) - Number(a.debt_usd || 0)),
    0,
  );
  const outsideNote = outsideNetEquity > 0 ? ` · +${fmtUsd(outsideNetEquity)} outside equity` : "";

  const taxableBasisHoldings = (ov.holdings || []).filter(
    (h) => h.tax_bucket === "taxable" && !h.is_cash && h.cost_basis_usd != null,
  );
  const hasTaxableBasis = taxableBasisHoldings.length > 0;
  const taxableGainUsd = taxableBasisHoldings.reduce((s, h) => s + Number(h.unrealized_gain_usd || 0), 0);
  const taxableBasisUsd = taxableBasisHoldings.reduce((s, h) => s + Number(h.cost_basis_usd || 0), 0);
  const taxableLossTotalUsd = taxableBasisHoldings
    .filter((h) => Number(h.unrealized_gain_usd || 0) < -1)
    .reduce((s, h) => s + Math.abs(Number(h.unrealized_gain_usd || 0)), 0);

  const kpiCards = [
    {
      label: hasLegacy ? "Total Investable Net Worth" : ov.pricing_mode === "live" ? "Estimated Live Value" : "Statement Value",
      val: fmtUsd(ov.total_value_usd),
      sub:
        (hasLegacy
          ? `Core ${fmtUsd(ov.core_value_usd)} · Legacy ${fmtUsd(ov.legacy_value_usd)} (${fmtPct(ov.legacy_pct_of_total)})`
          : ov.pricing_mode === "live"
            ? `${fmtUsd(ov.live_delta_usd, true)} vs statements (${ov.live_priced_count}/${ov.total_quoted_eligible} live)`
            : `${ov.accounts.length} account(s) · ${ov.holdings.length} holding(s)`) + outsideNote,
    },
    {
      label: hasLegacy && ov.legacy_handling_mode === "carve_out" ? "Core Drift Status" : "Drift Status",
      val: ov.drift_count > 0 ? `${ov.drift_count} Out of Band` : "On Target",
      valClass: ov.drift_count > 0 ? "text-warm" : "text-ok",
      sub: `Band: ±${ov.policy.drift_abs_threshold_pct}% abs / ±${ov.policy.drift_rel_threshold_pct}% rel`,
    },
    hasTaxableBasis
      ? {
          label: "Taxable Unrealized G/L",
          val: fmtUsd(taxableGainUsd, true),
          valClass: taxableGainUsd >= 0 ? "text-ok" : "text-danger",
          sub:
            `All accounts: ${ov.total_unrealized_gain_usd !== null ? fmtUsd(ov.total_unrealized_gain_usd, true) : "—"} · Taxable basis ${fmtUsd(taxableBasisUsd)}` +
            (taxableLossTotalUsd >= 1 ? ` · ${fmtUsd(taxableLossTotalUsd)} loss` : ""),
        }
      : {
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

  // P6: Conditional Financial Runway & Combined Net Worth Card
  renderFinancialRunwayCard(ov);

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
            textContent: `Attrition Trend: ${fmtPct(ls.attrition_delta_pct, true)} of Net Worth`,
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
        { className: "table-wrapper stackable", tabIndex: 0, role: "region", "aria-label": "Legacy attrition holdings" },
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
                el("th", { scope: "row" }, el("strong", { textContent: lh.ticker }), el("span", { className: "muted", style: { marginLeft: "0.45rem", fontSize: "0.82rem", fontWeight: 400 }, textContent: lh.accounts.join(", ") })),
                el("td", { className: "num strong", "data-label": "Value", textContent: fmtUsd(lh.value_usd) }),
                el("td", { className: "num", "data-label": "% of Net Worth", textContent: fmtPct(lh.pct_of_total) }),
                el("td", { className: "num text-ok", "data-label": "Unrealized Gain", textContent: lh.unrealized_gain_usd != null ? fmtUsd(lh.unrealized_gain_usd, true) : "—" }),
                el("td", { "data-label": "DAF Priority" }, lh.daf_priority ? el("span", { className: "pill pill-ok", textContent: "DAF Priority" }) : el("span", { className: "muted", textContent: "Attrition-Only" })),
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

  renderAllocationBars($("overview-alloc-bars"), ov.allocations, {
    onAskAdvisor: (bucket) => {
      openAdvisorWithPrompt(
        `Analyze my ${bucket.name} allocation (currently ${fmtPct(bucket.actual_pct)} / ${fmtUsd(bucket.actual_usd)} vs target ${fmtPct(bucket.target_pct)}, drift ${fmtPct(bucket.drift_pct, true)} / ${fmtUsd(bucket.drift_usd, true)}). What is the most tax-efficient way to bring this bucket closer to target?`,
      );
    },
  });
  // Make leaf allocation bar rows clickable to jump straight to Holdings filtered by bucket
  const allocRows = Array.from($("overview-alloc-bars").querySelectorAll(".alloc-bar-row"));
  const leafByName = new Map((ov.leaf_allocations || []).map((b) => [b.name, b.id]));
  allocRows.forEach((row) => {
    const titleEl = row.querySelector(".alloc-bar-name strong");
    const bId = titleEl ? leafByName.get(titleEl.textContent) : null;
    if (bId && !row.classList.contains("is-parent")) {
      row.classList.add("clickable");
      row.title = `Click to view ${titleEl.textContent} holdings`;
      row.addEventListener("click", () => {
        jumpToHoldingsFiltered({ bucketId: bId, resetOthers: true });
      });
    }
  });
  renderDonutChart($("overview-donut"), ov.leaf_allocations, ov.allocation_base_usd || ov.total_value_usd);
  renderTaxBucketSection(ov);
  renderTaxOpportunitiesCard(ov);
  renderFixedIncomeCard(ov);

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
          el("span", { className: `pill ${pillCls}`, textContent: guardrailStatusLabel(g.status) }),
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
    if (showBoth) {
      secBox.append(
        el("p", {
          className: "muted",
          style: { fontSize: "0.78rem", marginBottom: "0.45rem" },
          textContent: "Core % excludes carved-out Legacy holdings; Total % includes all accounts.",
        }),
      );
    }
    const tbl = el(
      "div",
      { className: "table-wrapper compact-table", tabIndex: 0, role: "region", "aria-label": "Look-through sector exposure" },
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
            el("th", { className: "num", textContent: showBoth ? "Total %" : "Weight" }),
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

function jumpToHoldingsFiltered({ taxBucket = null, bucketId = null, flag = null, q = null, view = null, resetOthers = true } = {}) {
  if (resetOthers) {
    state.holdingsFilter.q = "";
    state.holdingsFilter.bucketId = "";
    state.holdingsFilter.taxBucket = "";
    state.holdingsFilter.flag = "";
    if ($("holdings-search")) $("holdings-search").value = "";
    if ($("holdings-bucket-filter")) $("holdings-bucket-filter").value = "";
    if ($("holdings-tax-filter")) $("holdings-tax-filter").value = "";
    if ($("holdings-flag-filter")) $("holdings-flag-filter").value = "";
  }
  if (taxBucket !== null) {
    state.holdingsFilter.taxBucket = taxBucket;
    if ($("holdings-tax-filter")) $("holdings-tax-filter").value = taxBucket;
  }
  if (bucketId !== null) {
    state.holdingsFilter.bucketId = bucketId;
    if ($("holdings-bucket-filter")) $("holdings-bucket-filter").value = bucketId;
  }
  if (flag !== null) {
    state.holdingsFilter.flag = flag;
    if ($("holdings-flag-filter")) $("holdings-flag-filter").value = flag;
  }
  if (q !== null) {
    state.holdingsFilter.q = String(q).trim().toLowerCase();
    if ($("holdings-search")) $("holdings-search").value = String(q).trim();
  }
  if (view === "by_account" || view === "consolidated") {
    state.holdingsFilter.view = view;
    try {
      localStorage.setItem(HOLDINGS_VIEW_STORAGE_KEY, view);
    } catch {
      /* ignore */
    }
  }
  setActiveTab("holdings");
  renderAccountsList();
}

function computeFixedIncomeAndCashUsd(ov) {
  return (ov.holdings || [])
    .filter((h) => {
      if (h.is_cash) return true;
      if (h.asset_kind === "bond" || h.asset_kind === "cash") return true;
      return (h.splits || []).some((sp) => {
        const nm = String(sp.bucket_name || "").toLowerCase();
        return nm.includes("bond") || nm.includes("treasur") || nm.includes("tips") || nm.includes("cash");
      });
    })
    .reduce((sum, h) => sum + Number(h.effective_value_usd || 0), 0);
}

/**
 * P6: Conditional Financial Runway & Combined Net Worth Card on Overview.
 */
function renderFinancialRunwayCard(ov) {
  const card = $("overview-runway-card");
  if (!card) return;
  card.replaceChildren();

  const policy = ov.policy || {};
  const annualSpending = Number(policy.annual_spending_usd || 0);
  const otherIncome = Number(policy.other_annual_income_usd || 0);
  const outsideAssets = policy.outside_assets || [];
  if (annualSpending <= 0 && outsideAssets.length === 0) {
    card.hidden = true;
    return;
  }

  card.hidden = false;
  const totalOutsideVal = outsideAssets.reduce((s, a) => s + Number(a.estimated_value_usd || 0), 0);
  const totalOutsideDebt = outsideAssets.reduce((s, a) => s + Number(a.debt_usd || 0), 0);
  const netOutsideEquity = Math.max(0, totalOutsideVal - totalOutsideDebt);
  const totalInvestable = Number(ov.total_value_usd || 0);
  const coreInvestable = Number(ov.core_value_usd || totalInvestable);
  const combinedNetWorth = totalInvestable + netOutsideEquity;
  const hasLegacyCarve = Math.abs(coreInvestable - totalInvestable) > 1;

  const netDraw = Math.max(0, annualSpending - otherIncome);
  const wrTotalPct = annualSpending > 0 && totalInvestable > 0 ? (netDraw / totalInvestable) * 100 : null;
  const wrCorePct = annualSpending > 0 && coreInvestable > 0 ? (netDraw / coreInvestable) * 100 : null;
  const fiCashUsd = computeFixedIncomeAndCashUsd(ov);
  const runwayYears = annualSpending > 0 && netDraw > 0 ? fiCashUsd / netDraw : null;

  const wrTone =
    wrTotalPct == null
      ? ""
      : wrTotalPct <= 3.5
        ? "text-ok"
        : wrTotalPct <= 4.5
          ? "text-warm"
          : "text-danger";
  const runwayTone =
    annualSpending <= 0
      ? ""
      : netDraw === 0 || (runwayYears != null && runwayYears >= 5)
        ? "text-ok"
        : runwayYears != null && runwayYears >= 2
          ? "text-warm"
          : "text-danger";

  const stats = [
    {
      label: "Combined Net Worth",
      val: fmtUsd(combinedNetWorth),
      valClass: "",
      sub:
        netOutsideEquity > 0
          ? `Investable ${fmtUsd(totalInvestable)} + Outside Equity ${fmtUsd(netOutsideEquity)}${totalOutsideDebt > 0 ? ` (${fmtUsd(totalOutsideDebt)} debt)` : ""}`
          : `Investable portfolio (${ov.accounts.length} account(s))`,
    },
  ];

  if (annualSpending > 0) {
    stats.push({
      label: "Implied Withdrawal Rate",
      val: wrTotalPct != null ? `${wrTotalPct.toFixed(2)}%` : "—",
      valClass: wrTone,
      sub:
        (wrCorePct != null && hasLegacyCarve ? `Core ex-Legacy: ${wrCorePct.toFixed(2)}% · ` : "") +
        `Net draw ${fmtUsd(netDraw)}/yr (${fmtUsd(annualSpending)} spend${otherIncome > 0 ? ` − ${fmtUsd(otherIncome)} income` : ""})`,
    });
    stats.push({
      label: "Bond + Cash Runway",
      val: netDraw === 0 ? "Covered" : runwayYears != null ? `${runwayYears.toFixed(1)} yrs` : "—",
      valClass: runwayTone,
      sub: `${fmtUsd(fiCashUsd)} in Fixed Income & Cash (${totalInvestable > 0 ? fmtPct((fiCashUsd / totalInvestable) * 100) : "0.0%"} of investable)`,
    });
  } else {
    const netOutsideCashflow = outsideAssets.reduce((s, a) => s + Number(a.annual_cashflow_usd || 0), 0);
    stats.push({
      label: "Outside / Illiquid Equity",
      val: fmtUsd(netOutsideEquity),
      valClass: "",
      sub: `${outsideAssets.length} outside asset(s)${totalOutsideDebt > 0 ? ` · ${fmtUsd(totalOutsideVal)} gross / ${fmtUsd(totalOutsideDebt)} debt` : " · Paid off"}`,
    });
    stats.push({
      label: "Fixed Income & Cash Buffer",
      val: fmtUsd(fiCashUsd),
      valClass: "",
      sub:
        `${totalInvestable > 0 ? fmtPct((fiCashUsd / totalInvestable) * 100) : "0.0%"} of investable` +
        (netOutsideCashflow !== 0 ? ` · Outside cashflow ${fmtUsd(netOutsideCashflow, true)}/yr` : " · Add target spending in Targets & Policy for runway years"),
    });
  }

  const promptSummary =
    `Review my Spending Runway & Balance Sheet: Combined Net Worth ${fmtUsd(combinedNetWorth)} (Investable ${fmtUsd(totalInvestable)}, Outside Equity ${fmtUsd(netOutsideEquity)})` +
    (annualSpending > 0
      ? `, Target Spending ${fmtUsd(annualSpending)}/yr (net draw ${fmtUsd(netDraw)}/yr, Implied WR ${wrTotalPct != null ? `${wrTotalPct.toFixed(2)}%` : "n/a"} total${wrCorePct != null && hasLegacyCarve ? ` / ${wrCorePct.toFixed(2)}% Core` : ""}), Bond + Cash Runway ${runwayYears != null ? `${runwayYears.toFixed(1)} yrs` : "covered"} (${fmtUsd(fiCashUsd)}).`
      : ".") +
    " Stress-test my safe spending rate, liquidity runway, and asset mix.";

  card.append(
    el(
      "div",
      { className: "card-header" },
      el(
        "div",
        {},
        el(
          "div",
          { className: "row-inline" },
          el("h3", { textContent: "Spending Runway & Balance Sheet" }),
          policy.current_age != null ? el("span", { className: "pill num", textContent: `Age ${policy.current_age}` }) : null,
          annualSpending > 0 && otherIncome > 0
            ? el("span", { className: "pill pill-info num", textContent: `Other Income ${fmtUsd(otherIncome)}/yr` })
            : null,
        ),
        el("p", {
          className: "muted",
          style: { fontSize: "0.83rem", marginTop: "0.2rem" },
          textContent: "Outside assets remain excluded from brokerage allocation targets & drift math.",
        }),
      ),
      el(
        "div",
        { className: "row-inline" },
        el("button", {
          type: "button",
          className: "btn btn-sm",
          textContent: "Edit Life Context",
          onClick: () => setActiveTab("targets"),
        }),
        el("button", {
          type: "button",
          className: "btn btn-ghost btn-sm ask-advisor-link",
          textContent: "Stress-Test in Advisor →",
          onClick: () => openAdvisorWithPrompt(promptSummary),
        }),
      ),
    ),
    el(
      "div",
      { className: "grid-3" },
      stats.map((s) =>
        el(
          "div",
          { className: "runway-stat" },
          el("span", { className: "kpi-label", textContent: s.label }),
          el("span", { className: `runway-stat-val num ${s.valClass || ""}`, textContent: s.val }),
          el("span", { className: "kpi-sub", textContent: s.sub }),
        ),
      ),
    ),
  );

  if (outsideAssets.length > 0) {
    card.append(
      el(
        "div",
        { className: "outside-assets-strip" },
        el("span", { className: "muted strong", textContent: "Outside assets:" }),
        ...outsideAssets.map((a, idx) => {
          const eq = Math.max(0, Number(a.estimated_value_usd || 0) - Number(a.debt_usd || 0));
          const cf = a.annual_cashflow_usd != null && Number(a.annual_cashflow_usd) !== 0 ? ` (${fmtUsd(a.annual_cashflow_usd, true)}/yr)` : "";
          return el(
            "span",
            { className: "outside-asset-item num" },
            idx > 0 ? el("span", { className: "muted", "aria-hidden": "true", textContent: "·" }) : null,
            el("strong", { textContent: a.name }),
            el("span", { className: "muted", textContent: `${fmtUsd(eq)} equity${cf}` }),
          );
        }),
      ),
    );
  }
}

/**
 * P1 + P3: Tax-Bucket Placement card (clickable bars, Idle Cash breakdown, & Asset-Location Matrix).
 */
function renderTaxBucketSection(ov) {
  const summaryBtn = $("tax-view-summary-btn");
  const matrixBtn = $("tax-view-matrix-btn");
  const barsHost = $("overview-tax-buckets");
  const idleCashHost = $("overview-idle-cash");
  const matrixHost = $("overview-asset-location");
  const misplacedBadge = $("tax-misplaced-badge");
  if (!barsHost || !matrixHost) return;

  const isMatrix = state.taxView === "matrix";
  $("overview-tax-card")?.classList.toggle("card-span-full", isMatrix);
  summaryBtn?.setAttribute("aria-pressed", isMatrix ? "false" : "true");
  matrixBtn?.setAttribute("aria-pressed", isMatrix ? "true" : "false");

  // 1. Clickable Tax-Bucket stacked bar + legend cards (P1)
  renderTaxBucketsBar(barsHost, ov.tax_buckets, {
    onSelectTaxBucket: (tbKey) => {
      jumpToHoldingsFiltered({ taxBucket: tbKey });
    },
  });

  // 2. Per-Account Idle Cash Summary (P3)
  if (idleCashHost) {
    idleCashHost.replaceChildren();
    const cashByAccount = [];
    for (const acc of ov.accounts || []) {
      const cashUsd = (acc.holdings || [])
        .filter((h) => h.is_cash || h.asset_kind === "cash")
        .reduce((s, h) => s + Number(h.effective_value_usd || 0), 0);
      if (cashUsd >= 1) {
        cashByAccount.push({
          id: acc.id,
          name: acc.name,
          tax_bucket: acc.tax_bucket,
          cash_usd: cashUsd,
          is_tax_adv: acc.tax_bucket !== "taxable",
        });
      }
    }
    const totalCashUsd = cashByAccount.reduce((s, a) => s + a.cash_usd, 0);
    const taxAdvIdleUsd = cashByAccount.filter((a) => a.is_tax_adv).reduce((s, a) => s + a.cash_usd, 0);
    const cashTargetBucket = (ov.leaf_allocations || []).find(
      (b) => b.slug === "cash" || String(b.name || "").toLowerCase().includes("cash"),
    );
    const cashTargetUsd = cashTargetBucket ? Number(cashTargetBucket.target_usd || 0) : 0;
    const excessCashUsd = cashTargetBucket ? totalCashUsd - cashTargetUsd : totalCashUsd;

    if (totalCashUsd >= 1) {
      const cashBox = el(
        "div",
        { className: "idle-cash-box" },
        el(
          "div",
          { className: "row-between" },
          el(
            "div",
            { className: "row-inline" },
            el("strong", { textContent: `Idle Cash: ${fmtUsd(totalCashUsd)}` }),
            cashTargetBucket
              ? el("span", {
                  className: `pill num ${excessCashUsd > 500 ? "pill-warm" : "pill-ok"}`,
                  textContent: `Vs. ${fmtUsd(cashTargetUsd)} Target (${fmtUsd(excessCashUsd, true)})`,
                })
              : null,
            taxAdvIdleUsd >= 250
              ? el("span", {
                  className: "pill pill-warm num",
                  textContent: `${fmtUsd(taxAdvIdleUsd)} Uninvested in Roth/IRA`,
                })
              : null,
          ),
          el("button", {
            type: "button",
            className: "btn btn-ghost btn-sm ask-advisor-link",
            textContent: "Deploy Cash →",
            onClick: () => {
              const breakdown = cashByAccount
                .map((a) => `${a.name} [${taxBucketLabel(a.tax_bucket)}]: ${fmtUsd(a.cash_usd)}`)
                .join("; ");
              openAdvisorWithPrompt(
                `I have ${fmtUsd(totalCashUsd)} in cash across my accounts (${breakdown})${cashTargetBucket ? ` vs my ${fmtUsd(cashTargetUsd)} Cash target` : ""}. Which underweight sleeves should I buy first to eliminate cash drag—especially any uninvested tax-advantaged cash?`,
              );
            },
          }),
        ),
        el(
          "div",
          { className: "idle-cash-list" },
          cashByAccount
            .sort((a, b) => b.cash_usd - a.cash_usd)
            .map((a) =>
              el("button", {
                type: "button",
                className: `pill account-pill-btn num ${taxBucketPillClass(a.tax_bucket)}`,
                title: `Click to view cash holdings in ${a.name}`,
                textContent: `${a.name}: ${fmtUsd(a.cash_usd)}`,
                onClick: () => jumpToHoldingsFiltered({ taxBucket: a.tax_bucket, flag: "cash" }),
              }),
            ),
        ),
      );
      idleCashHost.append(cashBox);
      idleCashHost.hidden = isMatrix;
    } else {
      idleCashHost.hidden = true;
    }
  }

  // 3. Asset-Location Matrix (Bucket × Tax Bucket) (P3)
  matrixHost.replaceChildren();
  const taxTotals = Object.fromEntries((ov.tax_buckets || []).map((tb) => [tb.key, Number(tb.value_usd || 0)]));
  const leaves = (ov.leaf_allocations || []).filter((b) => Number(b.actual_usd || 0) > 0 || Number(b.target_pct || 0) > 0);
  const misplacedSleeves = [];

  const tbody = el("tbody");
  for (const b of leaves) {
    const tb = b.tax_breakdown || {};
    const vTax = Number(tb.taxable || 0);
    const vDef = Number(tb.tax_deferred || 0);
    const vFree = Number(tb.tax_free || 0);
    const pref = b.preferred_tax_bucket || "any";
    const actualUsd = Number(b.actual_usd || 0);
    const inPref = pref === "any" ? actualUsd : Number(tb[pref] || 0);
    const misplacedUsd = pref === "any" ? 0 : Math.max(0, actualUsd - inPref);
    const hasPrefCapacity = pref !== "any" && Number(taxTotals[pref] || 0) > 0;
    const isMisplaced =
      pref !== "any" &&
      hasPrefCapacity &&
      actualUsd > 0 &&
      misplacedUsd >= 250 &&
      (misplacedUsd >= 1000 || misplacedUsd / actualUsd >= 0.2);

    if (isMisplaced) {
      misplacedSleeves.push({
        name: b.name,
        preferred: taxBucketLabel(pref),
        misplacedUsd,
        actualUsd,
      });
    }

    const cellClass = (colKey, val) => {
      if (val <= 0) return "num muted";
      if (isMisplaced && colKey !== pref && val >= 250) return "num cell-misplaced";
      return "num";
    };

    const statusEl =
      pref === "any"
        ? el("span", { className: "muted", textContent: "Flexible" })
        : actualUsd <= 0
          ? el("span", { className: "muted", textContent: "Empty" })
          : isMisplaced
            ? el("span", {
                className: "pill pill-warm",
                title: `${fmtUsd(misplacedUsd)} of ${b.name} sits outside preferred ${taxBucketLabel(pref)} accounts`,
                textContent: `${fmtUsd(misplacedUsd)} Off-Location`,
              })
            : el("span", { className: "pill pill-ok", textContent: "Aligned" });

    tbody.append(
      el(
        "tr",
        {},
        el(
          "th",
          { scope: "row" },
          el(
            "div",
            { className: "row-inline", style: { flexWrap: "nowrap" } },
            el("span", { className: "swatch", style: { background: b.color || "var(--accent)" } }),
            el("span", { textContent: b.name }),
          ),
        ),
        el("td", { "data-label": "Preferred" }, pref === "any" ? el("span", { className: "muted", textContent: "Any" }) : el("span", { className: `pill ${taxBucketPillClass(pref)}`, textContent: taxBucketLabel(pref) })),
        el("td", { className: cellClass("taxable", vTax), "data-label": "Taxable", textContent: vTax > 0 ? fmtUsd(vTax) : "—" }),
        el("td", { className: cellClass("tax_deferred", vDef), "data-label": "Tax-Deferred", textContent: vDef > 0 ? fmtUsd(vDef) : "—" }),
        el("td", { className: cellClass("tax_free", vFree), "data-label": "Tax-Free", textContent: vFree > 0 ? fmtUsd(vFree) : "—" }),
        el("td", { "data-label": "Placement" }, statusEl),
      ),
    );
  }

  if (misplacedBadge) {
    if (misplacedSleeves.length > 0) {
      misplacedBadge.textContent = String(misplacedSleeves.length);
      misplacedBadge.hidden = false;
      misplacedBadge.title = `${misplacedSleeves.length} sleeve(s) outside preferred tax bucket`;
    } else {
      misplacedBadge.hidden = true;
    }
  }

  if (!leaves.length) {
    matrixHost.append(el("p", { className: "muted", textContent: "No target buckets configured yet." }));
  } else {
    matrixHost.append(
      el(
        "div",
        { className: "table-wrapper stackable", tabIndex: 0, role: "region", "aria-label": "Asset-location matrix by bucket and tax bucket" },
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
              el("th", { textContent: "Preferred" }),
              el("th", { className: "num", textContent: "Taxable" }),
              el("th", { className: "num", textContent: "Tax-Deferred" }),
              el("th", { className: "num", textContent: "Tax-Free" }),
              el("th", { textContent: "Placement" }),
            ),
          ),
          tbody,
        ),
      ),
    );
    if (misplacedSleeves.length > 0) {
      const desc = misplacedSleeves
        .map((m) => `${m.name}: ${fmtUsd(m.misplacedUsd)} outside preferred ${m.preferred}`)
        .join("; ");
      matrixHost.append(
        el(
          "div",
          { className: "row-between", style: { marginTop: "0.5rem" } },
          el("span", { className: "muted", style: { fontSize: "0.8rem" }, textContent: "Highlighted cells hold funds outside their preferred tax bucket." }),
          el("button", {
            type: "button",
            className: "btn btn-ghost btn-sm ask-advisor-link",
            textContent: "Optimize Placement in Advisor →",
            onClick: () =>
              openAdvisorWithPrompt(
                `Review my Asset-Location Matrix. These sleeves sit partially outside their preferred tax buckets: ${desc}. Suggest tax-free exchanges inside IRA/Roth or future cash flows to improve asset location without triggering unnecessary capital gains.`,
              ),
          }),
        ),
      );
    }
  }

  barsHost.hidden = isMatrix;
  matrixHost.hidden = !isMatrix;
}

/**
 * P2: Taxable Tax-Loss Harvesting & Embedded-Gain / DAF Spotlight Card on Overview.
 */
function renderTaxOpportunitiesCard(ov) {
  const card = $("overview-tax-opportunities");
  if (!card) return;
  card.replaceChildren();

  const holdings = ov.holdings || [];
  const ltcgRate = Number(ov.policy?.default_ltcg_rate_pct || 15);
  const stcgRate = Number(ov.policy?.default_stcg_rate_pct || 32);

  // Map tickers held in Tax-Deferred or Tax-Free accounts for cross-account IRA/Roth wash-sale checks
  const taxAdvAccountsByTicker = new Map();
  for (const h of holdings) {
    if (h.tax_bucket === "taxable" || h.is_cash) continue;
    const tkr = String(h.ticker || "").trim().toUpperCase();
    if (!tkr) continue;
    if (!taxAdvAccountsByTicker.has(tkr)) taxAdvAccountsByTicker.set(tkr, new Set());
    taxAdvAccountsByTicker.get(tkr).add(h.account_name);
  }

  const lossLots = holdings
    .filter((h) => h.tax_bucket === "taxable" && !h.is_cash && h.unrealized_gain_usd != null && Number(h.unrealized_gain_usd) < -1)
    .map((h) => {
      const lossAbs = Math.abs(Number(h.unrealized_gain_usd));
      const rate = h.has_short_term_lots ? stcgRate : ltcgRate;
      const tkr = String(h.ticker || "").trim().toUpperCase();
      const washAccounts = tkr && taxAdvAccountsByTicker.has(tkr) ? Array.from(taxAdvAccountsByTicker.get(tkr)) : [];
      return {
        ...h,
        lossAbs,
        taxRate: rate,
        estOffsetUsd: lossAbs * (rate / 100),
        washAccounts,
      };
    })
    .sort((a, b) => b.lossAbs - a.lossAbs);

  const dafCandidates = holdings
    .filter(
      (h) =>
        h.tax_bucket === "taxable" &&
        !h.is_cash &&
        !h.has_short_term_lots &&
        h.unrealized_gain_usd != null &&
        Number(h.unrealized_gain_usd) > 100,
    )
    .map((h) => {
      const gain = Number(h.unrealized_gain_usd);
      const val = Number(h.effective_value_usd || 0);
      const embeddedSharePct = val > 0 ? (gain / val) * 100 : 0;
      return {
        ...h,
        gain,
        embeddedSharePct,
        estLtcgAvoidedUsd: gain * (ltcgRate / 100),
      };
    })
    .sort((a, b) => {
      if (Boolean(b.daf_priority) !== Boolean(a.daf_priority)) return b.daf_priority ? 1 : -1;
      const aLeg = a.rebalance_policy === "attrition_only" ? 1 : 0;
      const bLeg = b.rebalance_policy === "attrition_only" ? 1 : 0;
      if (bLeg !== aLeg) return bLeg - aLeg;
      if (Math.abs(b.embeddedSharePct - a.embeddedSharePct) > 5) return b.embeddedSharePct - a.embeddedSharePct;
      return b.gain - a.gain;
    })
    .slice(0, 5);

  if (!lossLots.length && !dafCandidates.length) {
    card.hidden = true;
    return;
  }

  card.hidden = false;
  const totalHarvestableLoss = lossLots.reduce((s, l) => s + l.lossAbs, 0);
  const totalEstTaxOffset = lossLots.reduce((s, l) => s + l.estOffsetUsd, 0);

  const summaryPromptParts = [];
  if (lossLots.length) {
    const topL = lossLots
      .slice(0, 4)
      .map(
        (l) =>
          `${l.ticker || l.name} (${fmtUsd(l.unrealized_gain_usd, true)}, ~${fmtUsd(l.estOffsetUsd)} offset @ ${l.taxRate}%${l.washAccounts.length ? `; WATCH IRA/ROTH WASH-SALE in ${l.washAccounts.join(", ")}` : ""})`,
      )
      .join("; ");
    summaryPromptParts.push(`Tax-Loss Harvesting candidates: ${topL}`);
  }
  if (dafCandidates.length) {
    const topD = dafCandidates
      .slice(0, 4)
      .map((d) => `${d.ticker || d.name} (+${fmtUsd(d.gain)} gain, ${d.embeddedSharePct.toFixed(0)}% embedded, ~${fmtUsd(d.estLtcgAvoidedUsd)} LTCG avoided @ ${ltcgRate}%)`)
      .join("; ");
    summaryPromptParts.push(`Top DAF-gift candidates: ${topD}`);
  }

  const lossPanel = el(
    "div",
    { className: "opp-panel" },
    el(
      "div",
      { className: "row-between" },
      el("strong", { textContent: "Tax-Loss Harvesting Lots" }),
      lossLots.length
        ? el("span", {
            className: "pill pill-ok num",
            textContent: `~${fmtUsd(totalEstTaxOffset)} Est. Tax Offset`,
          })
        : el("span", { className: "muted", style: { fontSize: "0.78rem" }, textContent: "None currently" }),
    ),
  );

  if (!lossLots.length) {
    lossPanel.append(el("p", { className: "muted", style: { fontSize: "0.82rem" }, textContent: "No taxable positions are currently below cost basis." }));
  } else {
    for (const lot of lossLots.slice(0, 5)) {
      lossPanel.append(
        el(
          "div",
          { className: "opp-row" },
          el(
            "div",
            {},
            el(
              "div",
              { className: "row-inline" },
              el("strong", { textContent: lot.ticker || lot.name }),
              el("span", { className: "pill", textContent: lot.has_short_term_lots ? `ST ${lot.taxRate}%` : `LTCG ${lot.taxRate}%` }),
              lot.washAccounts.length
                ? el("span", {
                    className: "pill pill-danger",
                    title: `Also held in ${lot.washAccounts.join(", ")} — selling at a loss and buying/reinvesting within 30 days in an IRA/Roth permanently disallows the loss`,
                    textContent: "IRA/Roth Wash-Sale",
                  })
                : null,
            ),
            el("div", {
              className: "muted",
              style: { fontSize: "0.78rem" },
              textContent: `${lot.account_name} · Value ${fmtUsd(lot.effective_value_usd)}`,
            }),
          ),
          el(
            "div",
            { className: "row-inline" },
            el(
              "div",
              { style: { textAlign: "right" } },
              el("div", { className: "num strong text-danger", textContent: `${fmtUsd(lot.unrealized_gain_usd, true)}${lot.unrealized_gain_pct != null ? ` (${fmtPct(lot.unrealized_gain_pct, true)})` : ""}` }),
              el("div", { className: "muted num", style: { fontSize: "0.76rem" }, textContent: `~${fmtUsd(lot.estOffsetUsd)} tax offset` }),
            ),
            el("button", {
              type: "button",
              className: "btn btn-ghost btn-sm ask-advisor-link",
              textContent: "Plan →",
              onClick: () =>
                openAdvisorWithPrompt(
                  `Plan a tax-loss harvest for ${lot.ticker || lot.name} in ${lot.account_name} (value ${fmtUsd(lot.effective_value_usd)}, unrealized loss ${fmtUsd(lot.unrealized_gain_usd, true)}, est. ${fmtUsd(lot.estOffsetUsd)} offset @ ${lot.taxRate}%).${lot.washAccounts.length ? ` Note: I also hold ${lot.ticker} in ${lot.washAccounts.join(", ")}, so check 30-day IRA/Roth wash-sale rules and dividend reinvestment.` : ""} Recommend a clean non-substantially-identical replacement ETF.`,
                ),
            }),
          ),
        ),
      );
    }
  }

  const dafPanel = el(
    "div",
    { className: "opp-panel" },
    el(
      "div",
      { className: "row-between" },
      el("strong", { textContent: "Top Embedded-Gain / DAF Candidates" }),
      el("span", { className: "muted num", style: { fontSize: "0.78rem" }, textContent: `Est. @ ${ltcgRate}% LTCG` }),
    ),
  );

  if (!dafCandidates.length) {
    dafPanel.append(el("p", { className: "muted", style: { fontSize: "0.82rem" }, textContent: "No long-term appreciated taxable lots recorded yet." }));
  } else {
    for (const cand of dafCandidates) {
      dafPanel.append(
        el(
          "div",
          { className: "opp-row" },
          el(
            "div",
            {},
            el(
              "div",
              { className: "row-inline" },
              el("strong", { textContent: cand.ticker || cand.name }),
              cand.daf_priority ? el("span", { className: "pill pill-ok", textContent: "DAF ★" }) : null,
              cand.rebalance_policy === "attrition_only" ? el("span", { className: "pill pill-info", textContent: "Legacy" }) : null,
            ),
            el("div", {
              className: "muted",
              style: { fontSize: "0.78rem" },
              textContent: `${cand.account_name} · ${cand.embeddedSharePct.toFixed(0)}% embedded gain`,
            }),
          ),
          el(
            "div",
            { className: "row-inline" },
            el(
              "div",
              { style: { textAlign: "right" } },
              el("div", { className: "num strong text-ok", textContent: fmtUsd(cand.gain, true) }),
              el("div", { className: "muted num", style: { fontSize: "0.76rem" }, textContent: `~${fmtUsd(cand.estLtcgAvoidedUsd)} LTCG avoided` }),
            ),
            el("button", {
              type: "button",
              className: "btn btn-ghost btn-sm ask-advisor-link",
              textContent: "Plan →",
              onClick: () =>
                openAdvisorWithPrompt(
                  `Evaluate gifting appreciated shares of ${cand.ticker || cand.name} from ${cand.account_name} to my Donor-Advised Fund (value ${fmtUsd(cand.effective_value_usd)}, unrealized gain ${fmtUsd(cand.gain, true)}, ${cand.embeddedSharePct.toFixed(0)}% embedded gain, ~${fmtUsd(cand.estLtcgAvoidedUsd)} LTCG avoided on full lot @ ${ltcgRate}%). How much should I donate and pair with cash re-entry?`,
                ),
            }),
          ),
        ),
      );
    }
  }

  card.append(
    el(
      "div",
      { className: "card-header" },
      el(
        "div",
        {},
        el("h3", { textContent: "Taxable Opportunities: Loss Harvesting & DAF Gifting" }),
        el("p", {
          className: "muted",
          style: { fontSize: "0.83rem", marginTop: "0.18rem" },
          textContent: lossLots.length
            ? `${lossLots.length} taxable loss lot(s) totaling -${fmtUsd(totalHarvestableLoss)} alongside top long-term appreciated DAF candidates.`
            : "Highest embedded-gain long-term taxable lots ranked for charitable DAF gifting.",
        }),
      ),
      el(
        "div",
        { className: "row-inline" },
        lossLots.length
          ? el("button", {
              type: "button",
              className: "btn btn-sm",
              textContent: "Filter Taxable Losses",
              onClick: () => jumpToHoldingsFiltered({ taxBucket: "taxable", flag: "loss" }),
            })
          : null,
        el("button", {
          type: "button",
          className: "btn btn-primary btn-sm",
          textContent: "Plan in Advisor →",
          onClick: () =>
            openAdvisorWithPrompt(
              `Review my Taxable Opportunities and help me build a concrete tax-saving checklist.\n${summaryPromptParts.join("\n")}\nFlag wash-sale traps, pick replacement ETFs for any harvested losses, and recommend optimal DAF gift sizing.`,
            ),
        }),
      ),
    ),
    el("div", { className: "grid-2" }, lossPanel, dafPanel),
  );
}

let _treasuryCurvePromise = null;

async function loadTreasuryCurve(force = false) {
  if (!state.user) return;
  if (_treasuryCurvePromise && !force) return _treasuryCurvePromise;
  state.treasuryCurveLoading = true;
  state.treasuryCurveError = "";
  if (state.overview) renderFixedIncomeCard(state.overview);

  const req = (async () => {
    try {
      const data = await api(`/api/market/treasury-curve${force ? "?force=true" : ""}`);
      state.treasuryCurve = data.curve || { available: false };
    } catch (err) {
      state.treasuryCurveError = err.message || "Unable to load Treasury yield curve.";
      if (!state.treasuryCurve) state.treasuryCurve = { available: false };
    } finally {
      state.treasuryCurveLoading = false;
      _treasuryCurvePromise = null;
      if (state.overview) renderFixedIncomeCard(state.overview);
    }
  })();
  _treasuryCurvePromise = req;
  return req;
}

/**
 * P4: Fixed-Income Maturity Ladder & Live U.S. Treasury Yield Curve Card on Overview.
 */
function renderFixedIncomeCard(ov) {
  const card = $("overview-fixed-income-card");
  if (!card) return;
  card.replaceChildren();

  const fiHoldings = (ov.holdings || []).filter((h) => {
    if (h.is_cash || h.asset_kind === "bond" || h.asset_kind === "cash" || h.maturity_date || h.is_cusip) return true;
    return (h.splits || []).some((sp) => {
      const nm = String(sp.bucket_name || "").toLowerCase();
      return nm.includes("bond") || nm.includes("treasur") || nm.includes("tips") || nm.includes("cash");
    });
  });

  if (!fiHoldings.length) {
    card.hidden = true;
    return;
  }

  card.hidden = false;
  if (!state.treasuryCurve && !state.treasuryCurveLoading && !state.treasuryCurveError && state.user) {
    void loadTreasuryCurve(false);
  }

  const datedBonds = fiHoldings
    .filter((h) => Boolean(h.maturity_date))
    .map((h) => {
      const daysLeft = diffPlainDaysFromToday(h.maturity_date);
      return {
        ...h,
        daysLeft,
        matYear: String(h.maturity_date).slice(0, 4),
        maturingSoon: daysLeft != null && daysLeft <= 90,
      };
    })
    .sort((a, b) => String(a.maturity_date).localeCompare(String(b.maturity_date)));

  const maturingSoonBonds = datedBonds.filter((b) => b.maturingSoon);
  const undatedFi = fiHoldings.filter((h) => !h.maturity_date);
  const totalFiUsd = fiHoldings.reduce((s, h) => s + Number(h.effective_value_usd || 0), 0);

  const rolloverPrompt = (bonds) => {
    const listStr = bonds
      .map(
        (b) =>
          `${b.ticker || b.name} (${b.name}, ${fmtUsd(b.effective_value_usd)} in ${b.account_name}, matures ${b.maturity_date}${b.coupon_pct != null ? `, ${b.coupon_pct}% coupon` : ""})`,
      )
      .join("; ");
    const curveNote = state.treasuryCurve?.available
      ? ` Current Treasury par yields (${state.treasuryCurve.as_of_date || "latest"}): 2Y ${state.treasuryCurve.nominal_par_yields_pct?.["2Y"] ?? "n/a"}%, 5Y ${state.treasuryCurve.nominal_par_yields_pct?.["5Y"] ?? "n/a"}%, 10Y ${state.treasuryCurve.nominal_par_yields_pct?.["10Y"] ?? "n/a"}%; 5Y TIPS real ${state.treasuryCurve.tips_real_yields_pct?.["5Y"] ?? "n/a"}%.`
      : "";
    return `Plan a maturity rollover for my soon-maturing bond(s): ${listStr}.${curveNote} Compare rolling into a new Treasury rung, TIPS, a bond ETF, or deploying into underweight sleeves based on my target bond allocation and tax buckets.`;
  };

  // Left: U.S. Treasury Yield Curve
  const curveCol = el("div", { style: { display: "flex", flexDirection: "column", gap: "0.45rem", minWidth: "0" } });
  curveCol.append(
    el(
      "div",
      { className: "row-between" },
      el("strong", { textContent: "U.S. Treasury Nominal vs. TIPS Real Curve" }),
      state.treasuryCurve?.as_of_date
        ? el("span", { className: "muted num", style: { fontSize: "0.76rem" }, textContent: `As of ${state.treasuryCurve.as_of_date}` })
        : null,
    ),
  );
  const curveHost = el("div");
  if (state.treasuryCurveLoading && !state.treasuryCurve?.available) {
    curveHost.append(el("p", { className: "muted", style: { fontSize: "0.84rem" }, textContent: "Loading official daily U.S. Treasury yields..." }));
  } else if (state.treasuryCurve?.available) {
    renderTreasuryCurveChart(curveHost, state.treasuryCurve);
  } else {
    curveHost.append(
      el("p", {
        className: "muted",
        style: { fontSize: "0.84rem" },
        textContent: state.treasuryCurveError || "Official Treasury yield curve unavailable right now. Click Refresh Yields to retry.",
      }),
    );
  }
  curveCol.append(curveHost);
  if (state.treasuryCurve?.available) {
    curveCol.append(
      el("span", {
        className: "muted",
        style: { fontSize: "0.74rem" },
        textContent: "Source: U.S. Department of the Treasury (home.treasury.gov) · Hover, tap, or focus points for breakeven inflation.",
      }),
    );
  }

  // Right: Bond Maturity Ladder (by Year)
  const ladderCol = el("div", { style: { display: "flex", flexDirection: "column", gap: "0.55rem", minWidth: "0" } });
  ladderCol.append(
    el(
      "div",
      { className: "row-between" },
      el("strong", { textContent: datedBonds.length ? "Individual Bond Maturity Ladder" : "Fixed-Income & Cash Sleeves" }),
      datedBonds.length
        ? el("span", {
            className: "pill num",
            textContent: `${datedBonds.length} Dated ${datedBonds.length === 1 ? "Bond" : "Bonds"} · ${fmtUsd(datedBonds.reduce((s, b) => s + Number(b.effective_value_usd || 0), 0))}`,
          })
        : el("span", { className: "pill num", textContent: `${undatedFi.length} ${undatedFi.length === 1 ? "Holding" : "Holdings"} · ${fmtUsd(totalFiUsd)}` }),
    ),
  );

  if (datedBonds.length > 0) {
    const byYear = new Map();
    for (const b of datedBonds) {
      if (!byYear.has(b.matYear)) {
        byYear.set(b.matYear, { year: b.matYear, totalUsd: 0, count: 0, weightedCpnNum: 0, weightedCpnDen: 0, hasSoon: false });
      }
      const grp = byYear.get(b.matYear);
      const val = Number(b.effective_value_usd || 0);
      grp.totalUsd += val;
      grp.count += 1;
      if (b.coupon_pct != null) {
        grp.weightedCpnNum += Number(b.coupon_pct) * val;
        grp.weightedCpnDen += val;
      }
      if (b.maturingSoon) grp.hasSoon = true;
    }
    const rungs = Array.from(byYear.values()).sort((a, b) => a.year.localeCompare(b.year));
    const maxRungUsd = Math.max(1, ...rungs.map((r) => r.totalUsd));
    const barsWrap = el("div", { className: "maturity-ladder-bars" });
    for (const rung of rungs) {
      const avgCpn = rung.weightedCpnDen > 0 ? rung.weightedCpnNum / rung.weightedCpnDen : null;
      barsWrap.append(
        el(
          "div",
          { className: "maturity-rung" },
          el(
            "div",
            { className: "maturity-rung-year" },
            el("strong", { className: "num", textContent: rung.year }),
            rung.hasSoon ? el("span", { className: "pill pill-warm", textContent: "≤90d" }) : null,
          ),
          el(
            "div",
            { className: "maturity-rung-track" },
            el("div", {
              className: `maturity-rung-fill${rung.hasSoon ? " soon" : ""}`,
              style: { width: `${Math.max(4, Math.min(100, (rung.totalUsd / maxRungUsd) * 100))}%` },
            }),
          ),
          el(
            "div",
            { className: "maturity-rung-meta num" },
            el("strong", { textContent: fmtUsd(rung.totalUsd) }),
            avgCpn != null ? el("span", { className: "muted", style: { fontSize: "0.76rem" }, textContent: `${avgCpn.toFixed(2)}% avg` }) : null,
          ),
        ),
      );
    }
    ladderCol.append(barsWrap);
    if (undatedFi.length > 0) {
      const undatedUsd = undatedFi.reduce((s, h) => s + Number(h.effective_value_usd || 0), 0);
      ladderCol.append(
        el("p", {
          className: "muted num",
          style: { fontSize: "0.78rem" },
          textContent: `Plus ${fmtUsd(undatedUsd)} in bond ETFs / money-market cash (${undatedFi.length} position(s)).`,
        }),
      );
    }
  } else {
    const listWrap = el("div", { style: { display: "flex", flexDirection: "column", gap: "0.35rem" } });
    for (const h of undatedFi.sort((a, b) => Number(b.effective_value_usd || 0) - Number(a.effective_value_usd || 0)).slice(0, 6)) {
      listWrap.append(
        el(
          "div",
          { className: "row-between", style: { fontSize: "0.84rem" } },
          el(
            "div",
            { className: "row-inline" },
            el("strong", { textContent: h.ticker || (h.is_cash ? "CASH" : h.name) }),
            el("span", { className: "muted", style: { fontSize: "0.78rem" }, textContent: h.account_name }),
          ),
          el("span", { className: "num strong", textContent: fmtUsd(h.effective_value_usd) }),
        ),
      );
    }
    ladderCol.append(
      listWrap,
      el("p", {
        className: "muted",
        style: { fontSize: "0.78rem" },
        textContent: "Individual Treasury/bond CUSIPs with maturity dates in their descriptions automatically populate a yearly maturity ladder here.",
      }),
    );
  }

  card.append(
    el(
      "div",
      { className: "card-header" },
      el(
        "div",
        {},
        el(
          "div",
          { className: "row-inline" },
          el("h3", { textContent: "Fixed-Income Maturity Ladder & Treasury Curve" }),
          maturingSoonBonds.length > 0
            ? el("span", {
                className: "pill pill-warm num",
                textContent: `${maturingSoonBonds.length} Maturing ≤90d`,
              })
            : null,
        ),
        el("p", {
          className: "muted num",
          style: { fontSize: "0.83rem", marginTop: "0.18rem" },
          textContent: `Total Fixed Income & Cash: ${fmtUsd(totalFiUsd)} across ${fiHoldings.length} position(s).`,
        }),
      ),
      el(
        "div",
        { className: "row-inline" },
        maturingSoonBonds.length > 0
          ? el("button", {
              type: "button",
              className: "btn btn-primary btn-sm",
              textContent: "Plan Rollover in Advisor →",
              onClick: () => openAdvisorWithPrompt(rolloverPrompt(maturingSoonBonds)),
            })
          : null,
        el("button", {
          type: "button",
          className: "btn btn-sm",
          disabled: state.treasuryCurveLoading,
          textContent: state.treasuryCurveLoading ? "Loading..." : "Refresh Yields",
          onClick: () => void loadTreasuryCurve(true),
        }),
      ),
    ),
    el("div", { className: "grid-2 grid-2-wide" }, curveCol, ladderCol),
  );

  // Dated bonds detail table (when dated individual bonds exist)
  if (datedBonds.length > 0) {
    const tbody = el("tbody");
    for (const b of datedBonds) {
      const statusBadge =
        b.daysLeft != null && b.daysLeft <= 0
          ? el("span", { className: "pill pill-danger", textContent: "Matured" })
          : b.maturingSoon
            ? el("span", { className: "pill pill-warm num", textContent: `Matures in ${b.daysLeft}d` })
            : b.maturity_years != null
              ? el("span", { className: "muted num", textContent: `${Number(b.maturity_years).toFixed(1)} yrs` })
              : el("span", { className: "muted", textContent: "—" });
      tbody.append(
        el(
          "tr",
          {},
          el("th", { scope: "row", className: "num" }, el("strong", { textContent: b.maturity_date })),
          el(
            "td",
            { "data-label": "Bond / CUSIP" },
            el(
              "div",
              {},
              el("div", { className: "strong", textContent: b.ticker || "Bond" }),
              el("div", { className: "muted", style: { fontSize: "0.76rem" }, textContent: b.name }),
            ),
          ),
          el(
            "td",
            { "data-label": "Account" },
            el(
              "span",
              { className: "acct-inline-tag" },
              el("span", { className: `acct-dot ${b.tax_bucket || "taxable"}`, "aria-hidden": "true" }),
              el("span", { textContent: b.account_name }),
            ),
          ),
          el("td", { className: "num", "data-label": "Coupon", textContent: b.coupon_pct != null ? `${Number(b.coupon_pct).toFixed(3).replace(/0+$/, "").replace(/\.$/, "")}%` : "—" }),
          el("td", { className: "num strong", "data-label": "Value", textContent: fmtUsd(b.effective_value_usd) }),
          el("td", { "data-label": "Horizon" }, statusBadge),
          el(
            "td",
            { className: "actions-cell", "data-label": "Action" },
            el("button", {
              type: "button",
              className: "btn btn-ghost btn-sm ask-advisor-link",
              textContent: b.maturingSoon ? "Rollover →" : "Ask →",
              onClick: () => openAdvisorWithPrompt(rolloverPrompt([b])),
            }),
          ),
        ),
      );
    }
    card.append(
      el(
        "div",
        { className: "table-wrapper stackable compact-table", tabIndex: 0, role: "region", "aria-label": "Dated individual bond holdings" },
        el(
          "table",
          {},
          el(
            "thead",
            {},
            el(
              "tr",
              {},
              el("th", { textContent: "Maturity" }),
              el("th", { textContent: "Bond / CUSIP" }),
              el("th", { textContent: "Account" }),
              el("th", { className: "num", textContent: "Coupon" }),
              el("th", { className: "num", textContent: "Value" }),
              el("th", { textContent: "Horizon" }),
              el("th", { textContent: "" }),
            ),
          ),
          tbody,
        ),
      ),
    );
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
      return true;
    }
    return false;
  };
  $("hld-shares").addEventListener("input", syncVal);
  $("hld-price").addEventListener("input", syncVal);

  // Stage 3: Ticker auto-lookup on blur & explicit Lookup button (non-blocking)
  const runTickerLookup = async ({ force = false } = {}) => {
    const tickerEl = $("hld-ticker");
    const statusEl = $("hld-lookup-status");
    const lookupBtn = $("hld-lookup-btn");
    const raw = (tickerEl?.value || "").trim().toUpperCase().replace(/[^A-Z0-9.\-]/g, "");
    if (!raw) {
      if (statusEl) statusEl.textContent = "";
      return;
    }
    if (!force) {
      if ($("hld-is-cash")?.checked) return;
      if (raw === state.lastLookupTicker) return;
      if ($("hld-name").value.trim() && $("hld-price").value.trim()) return;
    }
    state.lastLookupTicker = raw;
    if (statusEl) statusEl.textContent = `Looking up ${raw}...`;
    if (lookupBtn) lookupBtn.disabled = true;
    try {
      const data = await api(`/api/market/quote?ticker=${encodeURIComponent(raw)}`);
      if (!data.available) {
        if (statusEl) statusEl.textContent = data.error || `No quote found for ${raw} — enter manually.`;
        return;
      }
      const updatedFields = [];
      if (data.name && (force || !$("hld-name").value.trim())) {
        $("hld-name").value = data.name;
        updatedFields.push($("hld-name"));
      }
      if (data.price_usd != null && Number.isFinite(Number(data.price_usd)) && (force || !$("hld-price").value.trim())) {
        $("hld-price").value = String(data.price_usd);
        updatedFields.push($("hld-price"));
        if (syncVal()) {
          updatedFields.push($("hld-value"));
        }
      }
      updatedFields.forEach((field) => flashAutofilled(field));
      const parts = [];
      if (data.price_usd != null) parts.push(`$${Number(data.price_usd).toFixed(2)}`);
      if (data.source) parts.push(`via ${data.source}`);
      if (statusEl) {
        statusEl.textContent = parts.length ? `Filled ${raw} (${parts.join(" ")})` : `Matched ${raw}`;
      }
    } catch (err) {
      if (statusEl) statusEl.textContent = `Lookup unavailable (${err.message})`;
    } finally {
      if (lookupBtn) lookupBtn.disabled = false;
    }
  };

  $("hld-ticker")?.addEventListener("blur", () => {
    void runTickerLookup({ force: false });
  });
  $("hld-lookup-btn")?.addEventListener("click", () => {
    void runTickerLookup({ force: true });
  });
  $("hld-ticker")?.addEventListener("paste", (e) => {
    const text = e.clipboardData?.getData("text/plain") || "";
    const html = e.clipboardData?.getData("text/html") || "";
    if (!text.includes("\t") && !/\s+\$?[\d,]/.test(text) && !html.includes("<table")) return;
    const rows = parseQuickPasteRows(text, html);
    if (rows.length > 0) {
      e.preventDefault();
      prefillHoldingModalFromRow(rows[0]);
      if ($("hld-quick-status")) {
        $("hld-quick-status").textContent =
          rows.length > 1
            ? `Prefilled 1st of ${rows.length} pasted rows — use Holdings → Quick Paste to stage all rows.`
            : "Prefilled holding fields from pasted row.";
      }
    }
  });

  // Stage 3: Screenshot paste / drop / upload inside #holding-dialog
  const holdingDialog = $("holding-dialog");
  const hldQuickZone = $("hld-quick-zone");
  const hldShotInput = $("hld-shot-input");
  const handleHoldingModalScreenshot = async (file) => {
    if (!file) return;
    const statusEl = $("hld-quick-status");
    const shotBtn = $("hld-shot-btn");
    if (statusEl) statusEl.textContent = `Extracting holding from ${file.name || "screenshot"}...`;
    if (shotBtn) shotBtn.disabled = true;
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("stage", "false");
      form.append("mode", "single");
      const data = await api("/api/holdings/extract-screenshot", { method: "POST", body: form });
      const holdings = data.extracted?.holdings || [];
      if (!holdings.length) {
        if (statusEl) statusEl.textContent = "No holdings detected in screenshot — enter manually.";
        showToast("No holdings detected in screenshot.", true);
        return;
      }
      prefillHoldingModalFromRow(holdings[0]);
      const msg =
        holdings.length > 1
          ? `Prefilled 1st of ${holdings.length} holdings (${data.model}) — use Holdings → Quick Paste to stage all rows.`
          : `Prefilled from screenshot (${data.model}). Review and click Save Holding.`;
      if (statusEl) statusEl.textContent = msg;
      showToast(msg, { tone: "ok" });
    } catch (err) {
      if (statusEl) statusEl.textContent = err.message;
      showToast(err.message, true);
    } finally {
      if (shotBtn) shotBtn.disabled = false;
    }
  };

  $("hld-shot-btn")?.addEventListener("click", () => hldShotInput?.click());
  hldShotInput?.addEventListener("change", async () => {
    const file = hldShotInput.files?.[0];
    hldShotInput.value = "";
    if (file) await handleHoldingModalScreenshot(file);
  });
  holdingDialog?.addEventListener("paste", async (e) => {
    if (e.defaultPrevented) return;
    const imgFile = extractClipboardImage(e.clipboardData);
    if (!imgFile) return;
    e.preventDefault();
    await handleHoldingModalScreenshot(imgFile);
  });
  hldQuickZone?.addEventListener("dragover", (e) => {
    e.preventDefault();
    hldQuickZone.classList.add("dragover");
  });
  hldQuickZone?.addEventListener("dragleave", () => hldQuickZone.classList.remove("dragover"));
  hldQuickZone?.addEventListener("drop", async (e) => {
    e.preventDefault();
    hldQuickZone.classList.remove("dragover");
    const file = Array.from(e.dataTransfer?.files || []).find((f) => isImageFile(f));
    if (file) await handleHoldingModalScreenshot(file);
  });

  // Stage 3: Quick Paste Rows / Screenshot panel in Holdings & Import
  const qpBox = $("quick-paste-box");
  const qpInput = $("quick-paste-input");
  const qpStageBtn = $("quick-paste-stage-btn");
  const qpShotBtn = $("quick-paste-shot-btn");
  const qpShotInput = $("quick-paste-shot-input");

  const updateQuickPastePreview = (rows) => {
    state.quickPasteRows = rows;
    const prevEl = $("quick-paste-preview");
    if (qpStageBtn) qpStageBtn.disabled = rows.length === 0;
    if (!prevEl) return;
    if (!rows.length) {
      prevEl.textContent = qpInput?.value.trim()
        ? "Could not parse holding rows yet — try 'VTI 120 $34,200' or paste a brokerage table."
        : "Paste rows or a screenshot to stage into Review & Confirm.";
      return;
    }
    const total = rows.reduce((s, r) => s + Number(r.market_value_usd || 0), 0);
    const sample = rows.slice(0, 4).map((r) => r.ticker || r.name).join(", ");
    prevEl.textContent = `Ready to stage ${rows.length} holding(s) totaling ${fmtUsd(total)} (${sample}${rows.length > 4 ? ", ..." : ""})`;
  };

  const handleQuickPasteScreenshot = async (file) => {
    if (!file) return;
    const prevEl = $("quick-paste-preview");
    if (prevEl) prevEl.textContent = `Extracting holdings from ${file.name || "screenshot"}...`;
    if (qpShotBtn) qpShotBtn.disabled = true;
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("stage", "true");
      form.append("mode", "table");
      form.append("existing_account_id", $("quick-paste-account")?.value || "__new__");
      const data = await api("/api/holdings/extract-screenshot", { method: "POST", body: form });
      await refreshImports();
      const count = data.extracted?.holdings?.length || 0;
      if (prevEl) prevEl.textContent = `Staged ${count} holding(s) from screenshot — review & confirm below.`;
      showToast(`Extracted and staged ${count} holding(s) from screenshot.`, { tone: "ok" });
      const stagedCard = $("staged-imports-section")?.querySelector(".card");
      if (stagedCard) {
        stagedCard.scrollIntoView({ behavior: "smooth", block: "nearest" });
        flashAutofilled(stagedCard);
      }
    } catch (err) {
      if (prevEl) prevEl.textContent = err.message;
      showToast(err.message, true);
    } finally {
      if (qpShotBtn) qpShotBtn.disabled = false;
    }
  };

  qpInput?.addEventListener("input", () => {
    updateQuickPastePreview(parseQuickPasteRows(qpInput.value, ""));
  });
  qpInput?.addEventListener("paste", async (e) => {
    const html = e.clipboardData?.getData("text/html") || "";
    const text = e.clipboardData?.getData("text/plain") || "";
    if (html && /<table\b/i.test(html)) {
      const rows = parseQuickPasteRows(text, html);
      if (rows.length > 0) {
        e.preventDefault();
        qpInput.value = rows
          .map((r) => [r.ticker || (r.is_cash ? "CASH" : ""), r.name, r.shares ?? "", r.market_value_usd ?? "", r.cost_basis_usd ?? ""].join("\t"))
          .join("\n");
        updateQuickPastePreview(rows);
        flashAutofilled(qpInput);
        return;
      }
    }
    const imgFile = extractClipboardImage(e.clipboardData);
    if (imgFile) {
      e.preventDefault();
      await handleQuickPasteScreenshot(imgFile);
    }
  });
  qpShotBtn?.addEventListener("click", () => qpShotInput?.click());
  qpShotInput?.addEventListener("change", async () => {
    const file = qpShotInput.files?.[0];
    qpShotInput.value = "";
    if (file) await handleQuickPasteScreenshot(file);
  });
  qpBox?.addEventListener("dragover", (e) => {
    e.preventDefault();
    qpBox.classList.add("dragover");
  });
  qpBox?.addEventListener("dragleave", () => qpBox.classList.remove("dragover"));
  qpBox?.addEventListener("drop", async (e) => {
    e.preventDefault();
    qpBox.classList.remove("dragover");
    const file = Array.from(e.dataTransfer?.files || []).find((f) => isImageFile(f));
    if (file) await handleQuickPasteScreenshot(file);
  });
  qpStageBtn?.addEventListener("click", async () => {
    const rows = state.quickPasteRows.length ? state.quickPasteRows : parseQuickPasteRows(qpInput?.value || "", "");
    if (!rows.length) {
      showToast("Paste at least one holding row first.", true);
      return;
    }
    const accId = $("quick-paste-account")?.value || "__new__";
    const matchedAcc = (state.overview?.accounts || []).find((a) => a.id === accId);
    qpStageBtn.disabled = true;
    try {
      await api("/api/imports/stage-rows", {
        method: "POST",
        body: {
          existing_account_id: accId,
          account_name: matchedAcc ? matchedAcc.name : "Quick Paste Import",
          institution: matchedAcc ? matchedAcc.institution : "",
          tax_bucket: matchedAcc ? matchedAcc.tax_bucket : "taxable",
          source_label: "Quick Paste",
          holdings: rows,
        },
      });
      if (qpInput) qpInput.value = "";
      updateQuickPastePreview([]);
      await refreshImports();
      showToast(`Staged ${rows.length} pasted holding(s) — review & confirm below.`, { tone: "ok" });
      const stagedCard = $("staged-imports-section")?.querySelector(".card");
      if (stagedCard) {
        stagedCard.scrollIntoView({ behavior: "smooth", block: "nearest" });
        flashAutofilled(stagedCard);
      }
    } catch (err) {
      showToast(err.message, true);
      qpStageBtn.disabled = false;
    }
  });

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

  $("cls-add-split-btn").addEventListener("click", () => {
    addClassifySplitRow("", 0);
    updateClassifySumPill();
  });

  $("cls-normalize-btn")?.addEventListener("click", () => {
    const inputs = Array.from($("cls-splits-rows").querySelectorAll(".cls-split-row input[type='number']"));
    if (!inputs.length) return;
    const vals = inputs.map((inp) => Math.max(0, parseFloat(inp.value) || 0));
    const total = vals.reduce((a, b) => a + b, 0);
    if (total <= 0) {
      const equal = Math.floor((1000 / inputs.length)) / 10;
      let rem = 100;
      inputs.forEach((inp, idx) => {
        const v = idx === inputs.length - 1 ? Math.round(rem * 10) / 10 : equal;
        inp.value = String(v);
        rem -= v;
      });
    } else {
      let running = 0;
      inputs.forEach((inp, idx) => {
        if (idx === inputs.length - 1) {
          inp.value = String(Math.max(0, Math.round((100 - running) * 10) / 10));
        } else {
          const scaled = Math.round((vals[idx] / total) * 1000) / 10;
          inp.value = String(scaled);
          running += scaled;
        }
      });
    }
    updateClassifySumPill();
  });

  // Restore saved Holdings view mode preference (P1)
  try {
    const savedView = localStorage.getItem(HOLDINGS_VIEW_STORAGE_KEY);
    if (savedView === "consolidated" || savedView === "by_account") {
      state.holdingsFilter.view = savedView;
    }
  } catch {
    /* ignore */
  }

  $("holdings-view-account-btn")?.addEventListener("click", () => {
    if (state.holdingsFilter.view === "by_account") return;
    state.holdingsFilter.view = "by_account";
    try {
      localStorage.setItem(HOLDINGS_VIEW_STORAGE_KEY, "by_account");
    } catch {
      /* ignore */
    }
    renderAccountsList();
  });
  $("holdings-view-consolidated-btn")?.addEventListener("click", () => {
    if (state.holdingsFilter.view === "consolidated") return;
    state.holdingsFilter.view = "consolidated";
    try {
      localStorage.setItem(HOLDINGS_VIEW_STORAGE_KEY, "consolidated");
    } catch {
      /* ignore */
    }
    renderAccountsList();
  });

  $("holdings-search")?.addEventListener("input", () => {
    state.holdingsFilter.q = $("holdings-search").value.trim().toLowerCase();
    renderAccountsList();
  });
  $("holdings-bucket-filter")?.addEventListener("change", () => {
    state.holdingsFilter.bucketId = $("holdings-bucket-filter").value;
    renderAccountsList();
  });
  $("holdings-tax-filter")?.addEventListener("change", () => {
    state.holdingsFilter.taxBucket = $("holdings-tax-filter").value;
    renderAccountsList();
  });
  $("holdings-flag-filter")?.addEventListener("change", () => {
    state.holdingsFilter.flag = $("holdings-flag-filter").value;
    renderAccountsList();
  });
  $("holdings-sort")?.addEventListener("change", () => {
    state.holdingsFilter.sort = $("holdings-sort").value;
    renderAccountsList();
  });
  $("holdings-filter-clear")?.addEventListener("click", () => {
    state.holdingsFilter = {
      ...state.holdingsFilter,
      q: "",
      bucketId: "",
      taxBucket: "",
      flag: "",
      sort: "value_desc",
    };
    if ($("holdings-search")) $("holdings-search").value = "";
    if ($("holdings-bucket-filter")) $("holdings-bucket-filter").value = "";
    if ($("holdings-tax-filter")) $("holdings-tax-filter").value = "";
    if ($("holdings-flag-filter")) $("holdings-flag-filter").value = "";
    if ($("holdings-sort")) $("holdings-sort").value = "value_desc";
    renderAccountsList();
  });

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

function isImageFile(file) {
  if (!file) return false;
  if ((file.type || "").startsWith("image/")) return true;
  return /\.(png|jpe?g|webp|gif|heic|heif)$/i.test(file.name || "");
}

function extractClipboardImage(clipboardData) {
  if (!clipboardData) return null;
  for (const item of Array.from(clipboardData.items || [])) {
    if (item.kind === "file" && (item.type || "").startsWith("image/")) {
      const f = item.getAsFile();
      if (f) return f;
    }
  }
  for (const f of Array.from(clipboardData.files || [])) {
    if (isImageFile(f)) return f;
  }
  return null;
}

const CASH_TICKER_SET = new Set([
  "CASH",
  "SPAXX",
  "FDRXX",
  "FZFXX",
  "VMFXX",
  "VMMXX",
  "SWVXX",
  "SNAXX",
  "TTTXX",
  "CORE",
  "USD",
  "MMF",
]);

function parseDollarNum(raw) {
  if (raw == null) return null;
  const s = String(raw).trim();
  if (!s || /^[-—]+$/.test(s)) return null;
  const neg = /^\(.*\)$/.test(s) || s.startsWith("-");
  const cleaned = s.replace(/[^0-9.]/g, "");
  if (!cleaned) return null;
  const n = parseFloat(cleaned);
  if (!Number.isFinite(n)) return null;
  return neg ? -n : n;
}

function splitDelimitedLine(line, sep) {
  if (sep === "\t") return line.split("\t").map((c) => c.trim());
  const out = [];
  let cur = "";
  let inQuotes = false;
  for (let i = 0; i < line.length; i += 1) {
    const ch = line[i];
    if (ch === '"') {
      inQuotes = !inQuotes;
    } else if (ch === sep && !inQuotes) {
      out.push(cur.trim());
      cur = "";
    } else {
      cur += ch;
    }
  }
  out.push(cur.trim());
  return out;
}

function finalizeParsedHolding(rec) {
  const rawTicker = String(rec.ticker || "").trim();
  const rawName = String(rec.name || "").trim();
  const rawCombined = `${rawTicker} ${rawName}`.trim();
  if (/^(account\s+|portfolio\s+|grand\s+)?(total|subtotal)s?\b|pending\s+activity/i.test(rawCombined)) {
    return null;
  }

  const ticker = rawTicker
    .toUpperCase()
    .replace(/[^A-Z0-9.\-]/g, "")
    .slice(0, 16);
  let name = rawName.slice(0, 160);
  const shares = rec.shares != null && Number.isFinite(Number(rec.shares)) ? Number(rec.shares) : null;
  let price = rec.price_usd != null && Number.isFinite(Number(rec.price_usd)) ? Number(rec.price_usd) : null;
  let value = rec.market_value_usd != null && Number.isFinite(Number(rec.market_value_usd)) ? Number(rec.market_value_usd) : null;
  const basis = rec.cost_basis_usd != null && Number.isFinite(Number(rec.cost_basis_usd)) ? Number(rec.cost_basis_usd) : null;

  if (value === null && shares !== null && price !== null) {
    value = Math.round(shares * price * 100) / 100;
  }
  if (value === null && basis !== null) {
    value = Math.round(basis * 100) / 100;
  }
  if (price === null && value !== null && shares !== null && shares > 0) {
    price = Math.round((value / shares) * 10000) / 10000;
  }
  if (value === null || !Number.isFinite(value)) return null;
  if (!ticker && !name) return null;

  const lower = `${ticker} ${name}`.toLowerCase();
  const isCash =
    Boolean(rec.is_cash) ||
    CASH_TICKER_SET.has(ticker) ||
    /\b(cash|money market|settlement fund|sweep)\b/i.test(lower);
  if (!name) name = isCash ? ticker || "Cash / Money Market" : ticker;

  return {
    ticker,
    name,
    shares,
    price_usd: price,
    market_value_usd: Math.round(value * 100) / 100,
    cost_basis_usd: basis !== null ? Math.round(basis * 100) / 100 : null,
    is_cash: isCash,
    has_short_term_lots: Boolean(rec.has_short_term_lots),
  };
}

function parseTableMatrix(matrix) {
  const cleanRows = matrix
    .map((r) => r.map((c) => String(c || "").replace(/\s+/g, " ").trim()))
    .filter((r) => r.some((c) => c.length > 0));
  if (!cleanRows.length) return [];

  const headerIdx = cleanRows.findIndex((row) =>
    row.some((c) => /^(symbol|ticker|security|description|quantity|shares|current value|market value|cost basis)$/i.test(c)),
  );
  let colMap = null;
  let dataRows = cleanRows;
  if (headerIdx !== -1 && cleanRows.length > headerIdx + 1) {
    const hdr = cleanRows[headerIdx].map((h) => h.toLowerCase());
    colMap = {
      ticker: hdr.findIndex((h) => /symbol|ticker/.test(h)),
      name: hdr.findIndex((h) => /desc|name|security|holding/.test(h)),
      shares: hdr.findIndex((h) => /qty|quant|share/.test(h)),
      price: hdr.findIndex((h) => /price|last/.test(h) && !/cost|avg/.test(h)),
      value: hdr.findIndex((h) => /value|balance|amount|market/.test(h) && !/cost|gain/.test(h)),
      basis: hdr.findIndex((h) => /cost|basis/.test(h) && !/per|avg|share/.test(h)),
    };
    dataRows = cleanRows.slice(headerIdx + 1);
  }

  const parsed = [];
  for (const row of dataRows) {
    if (colMap) {
      const tickerRaw = colMap.ticker >= 0 ? row[colMap.ticker] : "";
      const nameRaw = colMap.name >= 0 ? row[colMap.name] : "";
      const shares = colMap.shares >= 0 ? parseDollarNum(row[colMap.shares]) : null;
      const price = colMap.price >= 0 ? parseDollarNum(row[colMap.price]) : null;
      const value = colMap.value >= 0 ? parseDollarNum(row[colMap.value]) : null;
      const basis = colMap.basis >= 0 ? parseDollarNum(row[colMap.basis]) : null;
      const item = finalizeParsedHolding({
        ticker: tickerRaw,
        name: nameRaw,
        shares,
        price_usd: price,
        market_value_usd: value,
        cost_basis_usd: basis,
      });
      if (item) parsed.push(item);
      continue;
    }

    // Positional fallback for headerless TSV/CSV tables
    if (row.length >= 2) {
      const first = row[0];
      const maybeTicker = /^[A-Za-z][A-Za-z0-9.\-]{0,11}$/.test(first) ? first : "";
      const nums = [];
      let textName = "";
      for (let i = maybeTicker ? 1 : 0; i < row.length; i += 1) {
        const cell = row[i];
        if (!cell) continue;
        const n = parseDollarNum(cell);
        if (n !== null && /^[\s$+\-().,0-9%]+$/.test(cell)) {
          if (!cell.includes("%")) nums.push({ val: n, hasDollar: cell.includes("$") });
        } else if (!textName) {
          textName = cell;
        }
      }
      let shares = null;
      let price = null;
      let value = null;
      let basis = null;
      if (nums.length === 1) {
        value = nums[0].val;
      } else if (nums.length === 2) {
        if (!nums[0].hasDollar && nums[1].hasDollar) {
          shares = nums[0].val;
          value = nums[1].val;
        } else {
          shares = nums[0].val;
          value = nums[1].val;
        }
      } else if (nums.length === 3) {
        shares = nums[0].val;
        if (Math.abs(nums[0].val * nums[1].val - nums[2].val) <= Math.max(2, nums[2].val * 0.03)) {
          price = nums[1].val;
          value = nums[2].val;
        } else {
          value = nums[1].val;
          basis = nums[2].val;
        }
      } else if (nums.length >= 4) {
        shares = nums[0].val;
        price = nums[1].val;
        value = nums[2].val;
        basis = nums[3].val;
      }
      const item = finalizeParsedHolding({
        ticker: maybeTicker,
        name: textName || (!maybeTicker ? first : ""),
        shares,
        price_usd: price,
        market_value_usd: value,
        cost_basis_usd: basis,
      });
      if (item) parsed.push(item);
    }
  }
  return parsed;
}

function parseNaturalHoldingLine(rawLine) {
  const line = String(rawLine || "").trim();
  if (!line) return null;

  let working = line;
  const isCash = /\b(cash|money market|settlement)\b/i.test(working);
  let costBasis = null;
  let price = null;
  let shares = null;

  // Extract explicit cost/basis: "cost $15,000" or "basis 15000"
  const basisMatch = working.match(/\b(?:cost(?:\s+basis)?|basis)\s*[:=]?\s*\$?([\d,]+(?:\.\d+)?)/i);
  if (basisMatch) {
    costBasis = parseDollarNum(basisMatch[1]);
    working = working.replace(basisMatch[0], " ");
  }

  // Extract explicit "@ $285.00" or "at $285"
  const priceMatch = working.match(/(?:@|\bat\b)\s*\$?([\d,]+(?:\.\d+)?)/i);
  if (priceMatch) {
    price = parseDollarNum(priceMatch[1]);
    working = working.replace(priceMatch[0], " ");
  }

  // Extract explicit "50 shares" / "50 sh" / "50 qty"
  const sharesMatch = working.match(/\b([\d,]+(?:\.\d+)?)\s*(?:shares?|shs?|qty)\b/i);
  if (sharesMatch) {
    shares = parseDollarNum(sharesMatch[1]);
    working = working.replace(sharesMatch[0], " ");
  }

  // Extract ticker in parentheses like "Vanguard Total Bond (BND)" or leading ticker token
  let ticker = "";
  let name = "";
  const parenTicker = working.match(/\(([A-Za-z][A-Za-z0-9.\-]{0,11})\)/);
  if (parenTicker) {
    ticker = parenTicker[1].toUpperCase();
    working = working.replace(parenTicker[0], " ");
  }

  const tokens = working.trim().split(/\s+/).filter(Boolean);
  const dollarVals = [];
  const bareNums = [];
  const words = [];

  for (const tok of tokens) {
    if (!ticker && /^[A-Za-z][A-Za-z0-9.\-]{0,10}$/.test(tok) && !/^(cash|shares?|cost|basis|value|val)$/i.test(tok)) {
      ticker = tok.toUpperCase();
      continue;
    }
    if (/^\$[\d,]+(?:\.\d+)?$/.test(tok)) {
      const n = parseDollarNum(tok);
      if (n !== null) dollarVals.push(n);
      continue;
    }
    if (/^[\d,]+(?:\.\d+)?$/.test(tok)) {
      const n = parseDollarNum(tok);
      if (n !== null) bareNums.push(n);
      continue;
    }
    if (!/^(cash|value|val|usd)$/i.test(tok)) {
      words.push(tok);
    }
  }

  if (words.length) name = words.join(" ");

  let marketValue = null;
  if (dollarVals.length >= 1) {
    marketValue = dollarVals[0];
    if (dollarVals.length >= 2 && costBasis === null) {
      costBasis = dollarVals[1];
    }
  }
  if (shares === null && bareNums.length >= 1) {
    if (marketValue !== null || price !== null || costBasis !== null) {
      shares = bareNums[0];
      if (bareNums.length >= 2 && price === null && marketValue === null) {
        marketValue = bareNums[1];
      }
    } else if (bareNums.length >= 2) {
      shares = bareNums[0];
      marketValue = bareNums[1];
    } else {
      marketValue = bareNums[0];
    }
  }

  return finalizeParsedHolding({
    ticker,
    name,
    shares,
    price_usd: price,
    market_value_usd: marketValue,
    cost_basis_usd: costBasis,
    is_cash: isCash,
  });
}

function parseQuickPasteRows(text, html = "") {
  if (html && /<table\b/i.test(html)) {
    try {
      const doc = new DOMParser().parseFromString(html, "text/html");
      const table = doc.querySelector("table");
      if (table) {
        const matrix = Array.from(table.querySelectorAll("tr")).map((tr) =>
          Array.from(tr.querySelectorAll("th, td")).map((cell) => cell.textContent || ""),
        );
        const fromHtml = parseTableMatrix(matrix);
        if (fromHtml.length > 0) return fromHtml;
      }
    } catch {
      /* fall through to plain text */
    }
  }

  const lines = String(text || "")
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter(Boolean);
  if (!lines.length) return [];

  if (lines.some((l) => l.includes("\t"))) {
    const matrix = lines.map((l) => splitDelimitedLine(l, "\t"));
    const fromTsv = parseTableMatrix(matrix);
    if (fromTsv.length > 0) return fromTsv;
  }

  const csvLikely = lines.every((l) => {
    const cols = splitDelimitedLine(l, ",");
    return cols.length >= 3;
  });
  if (csvLikely) {
    const matrix = lines.map((l) => splitDelimitedLine(l, ","));
    const fromCsv = parseTableMatrix(matrix);
    if (fromCsv.length > 0) return fromCsv;
  }

  const out = [];
  for (const line of lines) {
    if (line.includes("\t") || splitDelimitedLine(line, ",").length >= 3) {
      const sep = line.includes("\t") ? "\t" : ",";
      const sub = parseTableMatrix([splitDelimitedLine(line, sep)]);
      if (sub.length) {
        out.push(...sub);
        continue;
      }
    }
    const parsed = parseNaturalHoldingLine(line);
    if (parsed) out.push(parsed);
  }
  return out;
}

function populateQuickPasteAccountSelector() {
  const sel = $("quick-paste-account");
  if (!sel) return;
  const prev = sel.value || "__new__";
  sel.replaceChildren(el("option", { value: "__new__", textContent: "+ New Account (Quick Paste)" }));
  for (const acc of state.overview?.accounts || []) {
    sel.append(
      el("option", {
        value: acc.id,
        textContent: `${acc.name}${acc.account_mask ? ` (${acc.account_mask})` : ""}`,
      }),
    );
  }
  if (Array.from(sel.options).some((o) => o.value === prev)) {
    sel.value = prev;
  }
}

function prefillHoldingModalFromRow(row) {
  if (!row) return;
  const filled = [];
  if (row.ticker) {
    $("hld-ticker").value = row.ticker;
    state.lastLookupTicker = row.ticker;
    filled.push($("hld-ticker"));
  }
  if (row.name) {
    $("hld-name").value = row.name;
    filled.push($("hld-name"));
  }
  if (row.shares != null && Number.isFinite(Number(row.shares))) {
    $("hld-shares").value = String(row.shares);
    filled.push($("hld-shares"));
  }
  if (row.price_usd != null && Number.isFinite(Number(row.price_usd))) {
    $("hld-price").value = String(row.price_usd);
    filled.push($("hld-price"));
  }
  if (row.market_value_usd != null && Number.isFinite(Number(row.market_value_usd))) {
    $("hld-value").value = String(row.market_value_usd);
    filled.push($("hld-value"));
  }
  if (row.cost_basis_usd != null && Number.isFinite(Number(row.cost_basis_usd))) {
    $("hld-basis").value = String(row.cost_basis_usd);
    filled.push($("hld-basis"));
  }
  if (row.is_cash != null) {
    $("hld-is-cash").checked = Boolean(row.is_cash);
  }
  if (row.has_short_term_lots != null) {
    $("hld-short-term").checked = Boolean(row.has_short_term_lots);
  }
  filled.forEach((field) => flashAutofilled(field));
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
            el("span", { className: "pill pill-info", textContent: formatSourceTypeLabel(imp.source_type) }),
            el("span", {
              className: `pill ${imp.status === "ready" ? "pill-ok" : imp.status === "error" ? "pill-danger" : "pill-warm"}`,
              textContent: titleCaseLabel(imp.status),
            }),
            redactions
              ? el("span", { className: "pill pill-ok", textContent: `PII Scrubbed Locally: ${redactions}` })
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
      const draftStatusEl = el("span", { className: "muted", style: { fontSize: "0.78rem" }, textContent: "" });
      const purgeChk = el("input", { type: "checkbox", checked: imp.delete_raw_on_commit });
      let saveDraftTimer = null;
      const scheduleSaveDraft = () => {
        draftStatusEl.textContent = "Saving draft...";
        window.clearTimeout(saveDraftTimer);
        saveDraftTimer = window.setTimeout(async () => {
          try {
            await api(`/api/imports/${imp.id}`, {
              method: "PATCH",
              body: {
                parsed_payload: payload,
                delete_raw_on_commit: purgeChk.checked,
              },
            });
            draftStatusEl.textContent = "Draft saved";
          } catch {
            draftStatusEl.textContent = "Draft save failed";
          }
        }, 450);
      };

      const commitBtn = el("button", {
        type: "button",
        className: "btn btn-primary",
      });

      const updateCommitBtn = () => {
        const includedCount = accounts.filter((a) => a.include_in_import !== false).length;
        commitBtn.disabled = includedCount === 0;
        commitBtn.textContent =
          includedCount === accounts.length
            ? `Confirm & Commit ${includedCount} Snapshot(s)`
            : `Confirm & Commit ${includedCount} of ${accounts.length} Account(s)`;
      };
      updateCommitBtn();

      if (payload.reconciliation_notes) {
        card.append(el("p", { className: "muted", style: { fontSize: "0.85rem" }, textContent: payload.reconciliation_notes }));
      }
      const existingAccounts = state.overview?.accounts || [];
      accounts.forEach((acct) => {
        if (acct.include_in_import === undefined) acct.include_in_import = true;
        const included = acct.include_in_import !== false;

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

        const includeLabelEl = el("strong", { textContent: included ? "Include in import" : "Skipped (will not be imported)" });
        const includeChk = el("input", { type: "checkbox", checked: included });
        includeChk.addEventListener("change", () => {
          acct.include_in_import = includeChk.checked;
          acctBox.style.opacity = includeChk.checked ? "1" : "0.55";
          includeLabelEl.textContent = includeChk.checked ? "Include in import" : "Skipped (will not be imported)";
          updateCommitBtn();
          scheduleSaveDraft();
        });

        const autoChk = el("input", { type: "checkbox", checked: Boolean(acct.is_auto_rebalancing) });
        autoChk.addEventListener("change", () => {
          acct.is_auto_rebalancing = autoChk.checked;
          scheduleSaveDraft();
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
          scheduleSaveDraft();
        });

        const nameIn = el("input", { type: "text", value: acct.account_name || "" });
        nameIn.addEventListener("input", () => {
          acct.account_name = nameIn.value;
          scheduleSaveDraft();
        });
        const dateIn = el("input", { type: "date", value: (acct.as_of_date || "").slice(0, 10) });
        dateIn.addEventListener("change", () => {
          acct.as_of_date = dateIn.value;
          scheduleSaveDraft();
        });
        const tbSel = el(
          "select",
          {},
          el("option", { value: "taxable", textContent: "Taxable" }),
          el("option", { value: "tax_deferred", textContent: "Tax-Deferred" }),
          el("option", { value: "tax_free", textContent: "Tax-Free" }),
        );
        tbSel.value = acct.tax_bucket || "taxable";
        tbSel.addEventListener("change", () => {
          acct.tax_bucket = tbSel.value;
          scheduleSaveDraft();
        });

        const reconcilePillEl = el("span", { className: "pill num" });
        const updateReconcileBadge = () => {
          const computed = (acct.holdings || []).reduce((s, h) => s + Number(h.market_value_usd || 0), 0);
          const reported =
            acct.reported_total_usd !== null && acct.reported_total_usd !== undefined
              ? Number(acct.reported_total_usd)
              : computed;
          const diff = computed - reported;
          const reconciled = Math.abs(diff) <= Math.max(1, Math.abs(reported) * 0.002);
          reconcilePillEl.className = `pill num ${reconciled ? "pill-ok" : "pill-warm"}`;
          reconcilePillEl.textContent = reconciled
            ? `Matches Total: ${fmtUsd(computed)}`
            : `Sum ${fmtUsd(computed)} vs. Reported ${fmtUsd(reported)} (${fmtUsd(diff, true)})`;
        };
        updateReconcileBadge();

        acctBox.append(
          el(
            "div",
            { className: "row-between" },
            el(
              "label",
              { className: "row-inline", style: { cursor: "pointer", fontSize: "0.88rem" } },
              includeChk,
              includeLabelEl,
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
            el("div", { className: "field" }, el("label", { textContent: "Reconciliation Check" }), reconcilePillEl),
          ),
        );

        const tbody = el("tbody");
        (acct.holdings || []).forEach((h) => {
          const tickerIn = el("input", {
            type: "text",
            value: h.ticker || "",
            placeholder: h.is_cash ? "CASH" : "Ticker",
            style: { maxWidth: "105px" },
          });
          tickerIn.addEventListener("input", () => {
            h.ticker = tickerIn.value.trim().toUpperCase();
            scheduleSaveDraft();
          });

          const secNameIn = el("input", {
            type: "text",
            value: h.name || "",
            placeholder: "Security name",
            style: { minWidth: "160px" },
          });
          secNameIn.addEventListener("input", () => {
            h.name = secNameIn.value;
            scheduleSaveDraft();
          });

          const sharesIn = el("input", {
            type: "number",
            step: "any",
            value: h.shares ?? "",
            placeholder: "—",
            style: { maxWidth: "100px" },
          });
          sharesIn.addEventListener("input", () => {
            h.shares = sharesIn.value === "" ? null : parseFloat(sharesIn.value);
            scheduleSaveDraft();
          });

          const mvIn = el("input", {
            type: "number",
            step: "0.01",
            value: h.market_value_usd ?? 0,
            style: { maxWidth: "120px" },
          });
          mvIn.addEventListener("input", () => {
            h.market_value_usd = parseFloat(mvIn.value) || 0;
            updateReconcileBadge();
            scheduleSaveDraft();
          });

          const basisIn = el("input", {
            type: "number",
            step: "0.01",
            value: h.cost_basis_usd ?? "",
            placeholder: "—",
            style: { maxWidth: "110px" },
          });
          basisIn.addEventListener("input", () => {
            h.cost_basis_usd = basisIn.value === "" ? null : parseFloat(basisIn.value);
            scheduleSaveDraft();
          });

          const cashChk = el("input", { type: "checkbox", checked: Boolean(h.is_cash), "aria-label": "Cash or money market" });
          cashChk.addEventListener("change", () => {
            h.is_cash = cashChk.checked;
            tickerIn.placeholder = h.is_cash ? "CASH" : "Ticker";
            scheduleSaveDraft();
          });

          const tr = el(
            "tr",
            {},
            el("td", {}, tickerIn),
            el("td", {}, secNameIn),
            el("td", {}, sharesIn),
            el("td", {}, mvIn),
            el("td", {}, basisIn),
            el("td", { style: { textAlign: "center" } }, cashChk),
            el(
              "td",
              { className: "actions-cell" },
              el("button", {
                type: "button",
                className: "btn btn-ghost btn-sm text-danger",
                textContent: "Remove",
                onClick: () => {
                  const curIdx = acct.holdings.indexOf(h);
                  if (curIdx !== -1) acct.holdings.splice(curIdx, 1);
                  tr.remove();
                  updateReconcileBadge();
                  scheduleSaveDraft();
                },
              }),
            ),
          );
          tbody.append(tr);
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
                  el("th", { textContent: "Shares" }),
                  el("th", { textContent: "Market Value ($)" }),
                  el("th", { textContent: "Cost Basis ($)" }),
                  el("th", { textContent: "Cash?" }),
                  el("th", { textContent: "" }),
                ),
              ),
              tbody,
            ),
          ),
        );
        card.append(acctBox);
      });

      purgeChk.addEventListener("change", () => scheduleSaveDraft());

      commitBtn.addEventListener("click", async () => {
        window.clearTimeout(saveDraftTimer);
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
            { tone: "ok" },
          );
        } catch (err) {
          showToast(err.message, true);
          updateCommitBtn();
        }
      });

      card.append(
        el(
          "div",
          { className: "row-between" },
          el(
            "div",
            { className: "row-inline" },
            el("label", { className: "row-inline", style: { cursor: "pointer", fontSize: "0.86rem" } }, purgeChk, "Purge raw statement file on commit"),
            draftStatusEl,
          ),
          commitBtn,
        ),
      );
    }

    sec.append(card);
  }
}

function renderHoldingsBucketFilterOptions() {
  const sel = $("holdings-bucket-filter");
  if (!sel) return;
  const prev = state.holdingsFilter.bucketId || "";
  sel.replaceChildren(el("option", { value: "", textContent: "All Buckets" }));
  const leaves = state.overview?.leaf_allocations || state.overview?.target_buckets || [];
  for (const b of leaves) {
    sel.append(el("option", { value: b.id, textContent: b.name }));
  }
  if (prev && leaves.some((b) => b.id === prev)) {
    sel.value = prev;
  } else {
    state.holdingsFilter.bucketId = "";
    sel.value = "";
  }
}

function matchesHoldingFilter(h, acc) {
  const { q, bucketId, taxBucket, flag } = state.holdingsFilter;
  if (bucketId) {
    const hasBucket = (h.splits || []).some((s) => s.bucket_id === bucketId);
    if (!hasBucket) return false;
  }
  if (taxBucket) {
    const tb = h.tax_bucket || acc?.tax_bucket || "";
    if (tb !== taxBucket) return false;
  }
  if (flag === "loss" && !(h.unrealized_gain_usd != null && Number(h.unrealized_gain_usd) < 0)) return false;
  if (flag === "core" && h.rebalance_policy === "attrition_only") return false;
  if (flag === "legacy" && h.rebalance_policy !== "attrition_only") return false;
  if (flag === "daf" && !h.daf_priority) return false;
  if (flag === "short_term" && !h.has_short_term_lots) return false;
  if (flag === "cash" && !(h.is_cash || h.asset_kind === "cash")) return false;
  if (flag === "unclassified" && (h.splits || []).length > 0) return false;

  if (q) {
    const bucketNames = (h.splits || []).map((s) => s.bucket_name || "").join(" ");
    const haystack = `${h.ticker || ""} ${h.name || ""} ${acc.name || ""} ${acc.institution || ""} ${bucketNames}`.toLowerCase();
    if (!haystack.includes(q)) return false;
  }
  return true;
}

function sortHoldingsList(holdings) {
  const arr = [...holdings];
  const mode = state.holdingsFilter.sort || "value_desc";
  if (mode === "value_asc") {
    arr.sort((a, b) => Number(a.effective_value_usd || 0) - Number(b.effective_value_usd || 0));
  } else if (mode === "gain_desc") {
    arr.sort((a, b) => Number(b.unrealized_gain_usd ?? -Infinity) - Number(a.unrealized_gain_usd ?? -Infinity));
  } else if (mode === "gain_asc") {
    arr.sort((a, b) => Number(a.unrealized_gain_usd ?? Infinity) - Number(b.unrealized_gain_usd ?? Infinity));
  } else if (mode === "ticker_asc") {
    arr.sort((a, b) => String(a.ticker || a.name || "").localeCompare(String(b.ticker || b.name || "")));
  } else {
    arr.sort((a, b) => Number(b.effective_value_usd || 0) - Number(a.effective_value_usd || 0));
  }
  return arr;
}

/**
 * P1: Cross-Account Consolidated Holdings View (merges tickers across accounts).
 */
function renderConsolidatedHoldings(container, accounts, isFiltered) {
  const totalPortfolioUsd = Number(state.overview?.total_value_usd || 0);

  // Precompute cross-account tax-advantaged tickers over ALL unfiltered holdings so wash-sale warnings stay accurate under Taxable/Loss filters
  const taxAdvAccountsByTicker = new Map();
  for (const acc of accounts) {
    if (acc.tax_bucket === "taxable") continue;
    for (const h of acc.holdings || []) {
      if (h.is_cash || h.asset_kind === "cash") continue;
      const tkr = String(h.ticker || "").trim().toUpperCase();
      if (!tkr) continue;
      if (!taxAdvAccountsByTicker.has(tkr)) taxAdvAccountsByTicker.set(tkr, new Set());
      taxAdvAccountsByTicker.get(tkr).add(acc.name);
    }
  }

  const allHoldings = [];
  for (const acc of accounts) {
    for (const h of acc.holdings || []) {
      if (matchesHoldingFilter(h, acc)) {
        allHoldings.push({ h, acc });
      }
    }
  }
  const totalHoldings = accounts.reduce((acc, a) => acc + (a.holdings || []).length, 0);

  const grouped = new Map();
  for (const { h, acc } of allHoldings) {
    const normTicker = String(h.ticker || "").trim().toUpperCase();
    const key = normTicker || (h.is_cash ? "CASH" : String(h.symbol_key || h.name || h.id).toUpperCase());
    if (!grouped.has(key)) {
      grouped.set(key, {
        key,
        ticker: normTicker || (h.is_cash ? "CASH" : "—"),
        name: h.name || normTicker || "Cash / Money Market",
        primaryHolding: h,
        is_cash: Boolean(h.is_cash || h.asset_kind === "cash"),
        splits: h.splits || [],
        effective_value_usd: 0,
        shares: 0,
        hasShares: false,
        cost_basis_usd: 0,
        basisLots: 0,
        basisShares: 0,
        basisUsdWithShares: 0,
        unrealized_gain_usd: 0,
        gainLots: 0,
        totalLots: 0,
        hasLegacy: false,
        hasDaf: false,
        hasShortTerm: false,
        taxableLoss: false,
        inTaxAdv: false,
        accounts: [],
      });
    }
    const g = grouped.get(key);
    const val = Number(h.effective_value_usd || 0);
    g.effective_value_usd += val;
    g.totalLots += 1;
    const hasValidShares = h.shares != null && Number.isFinite(Number(h.shares));
    const hasValidBasis = h.cost_basis_usd != null && Number.isFinite(Number(h.cost_basis_usd));
    if (hasValidShares) {
      g.shares += Number(h.shares);
      g.hasShares = true;
    }
    if (hasValidBasis) {
      g.cost_basis_usd += Number(h.cost_basis_usd);
      g.basisLots += 1;
      if (hasValidShares && Number(h.shares) > 0) {
        g.basisShares += Number(h.shares);
        g.basisUsdWithShares += Number(h.cost_basis_usd);
      }
    }
    if (h.unrealized_gain_usd != null && Number.isFinite(Number(h.unrealized_gain_usd))) {
      g.unrealized_gain_usd += Number(h.unrealized_gain_usd);
      g.gainLots += 1;
    }
    if (h.rebalance_policy === "attrition_only") g.hasLegacy = true;
    if (h.daf_priority) g.hasDaf = true;
    if (h.has_short_term_lots) g.hasShortTerm = true;
    if (acc.tax_bucket === "taxable" && h.unrealized_gain_usd != null && Number(h.unrealized_gain_usd) < -1) {
      g.taxableLoss = true;
    }
    if (acc.tax_bucket !== "taxable") g.inTaxAdv = true;

    const existingAcct = g.accounts.find((a) => a.id === acc.id);
    if (existingAcct) {
      existingAcct.value_usd += val;
    } else {
      g.accounts.push({
        id: acc.id,
        name: acc.name,
        tax_bucket: acc.tax_bucket,
        value_usd: val,
      });
    }
  }

  const rows = sortHoldingsList(
    Array.from(grouped.values()).map((g) => {
      const washAccounts =
        g.ticker && g.ticker !== "—" && taxAdvAccountsByTicker.has(g.ticker)
          ? Array.from(taxAdvAccountsByTicker.get(g.ticker))
          : [];
      return {
        ...g,
        shares: g.hasShares ? g.shares : null,
        cost_basis_usd: g.basisLots > 0 ? g.cost_basis_usd : null,
        basisPartial: g.basisLots > 0 && g.basisLots < g.totalLots,
        unrealized_gain_usd: g.gainLots > 0 ? g.unrealized_gain_usd : null,
        portfolio_pct: totalPortfolioUsd > 0 ? (g.effective_value_usd / totalPortfolioUsd) * 100 : 0,
        washAccounts,
        washOverlap: !g.is_cash && g.taxableLoss && (g.inTaxAdv || washAccounts.length > 0),
      };
    }),
  );

  const summaryEl = $("holdings-filter-summary");
  const clearBtn = $("holdings-filter-clear");
  const totalFilteredUsd = rows.reduce((s, r) => s + r.effective_value_usd, 0);
  if (summaryEl) {
    summaryEl.textContent = isFiltered
      ? `Showing ${rows.length} consolidated ticker(s) (${allHoldings.length} of ${totalHoldings} lots · ${fmtUsd(totalFilteredUsd)})`
      : `${rows.length} consolidated holding(s) (${totalHoldings} lots across ${accounts.length} account(s))`;
  }
  if (clearBtn) clearBtn.hidden = !isFiltered;

  if (!rows.length) {
    container.append(
      el(
        "div",
        { className: "card" },
        el("p", { className: "muted", textContent: "No holdings match your current search or filters." }),
      ),
    );
    return;
  }

  const tbody = el("tbody");
  for (const r of rows) {
    const splitsSummary = (r.splits || []).map((s) => `${s.bucket_name} ${Math.round(s.weight_pct)}%`).join(" / ");
    const blendedPerShare = r.basisShares > 0 ? r.basisUsdWithShares / r.basisShares : null;
    const gainPct = r.cost_basis_usd != null && r.cost_basis_usd > 0 && r.unrealized_gain_usd != null
      ? (r.unrealized_gain_usd / r.cost_basis_usd) * 100
      : null;

    const tags = el("div", { className: "row-inline", style: { marginTop: "0.2rem" } });
    if (r.hasLegacy) tags.append(el("span", { className: "pill pill-info", textContent: "Legacy" }));
    if (r.hasDaf) tags.append(el("span", { className: "pill pill-ok", textContent: "DAF ★" }));
    if (r.hasShortTerm) tags.append(el("span", { className: "pill pill-warm", textContent: "ST (<1yr)" }));
    if (r.washOverlap) {
      tags.append(
        el("span", {
          className: "pill pill-danger",
          title: r.washAccounts.length
            ? `Held at a taxable loss AND also held in ${r.washAccounts.join(", ")} (30-day IRA/Roth wash-sale risk)`
            : "Held at a taxable loss AND also held in a Tax-Deferred/Tax-Free account (30-day IRA/Roth wash-sale risk)",
          textContent: "Wash-Sale Overlap",
        }),
      );
    }

    const acctPills = el(
      "div",
      { className: "account-pills-wrap" },
      r.accounts
        .sort((a, b) => b.value_usd - a.value_usd)
        .map((a) =>
          el("button", {
            type: "button",
            className: `pill account-pill-btn num ${taxBucketPillClass(a.tax_bucket)}`,
            title: `${a.name} (${taxBucketLabel(a.tax_bucket)}): ${fmtUsd(a.value_usd)} — click to view by account`,
            textContent: `${a.name} (${fmtUsd(a.value_usd)})`,
            onClick: () => jumpToHoldingsFiltered({ q: r.ticker !== "—" ? r.ticker : r.name, view: "by_account" }),
          }),
        ),
    );

    tbody.append(
      el(
        "tr",
        {},
        el(
          "th",
          { scope: "row" },
          el("div", { className: "strong", textContent: r.ticker }),
          el("div", { className: "muted", style: { fontSize: "0.78rem", fontWeight: 400 }, textContent: r.name }),
          r.primaryHolding?.maturity_date
            ? el("div", {
                className: "muted num",
                style: { fontSize: "0.74rem", fontWeight: 500 },
                textContent: `Matures ${r.primaryHolding.maturity_date}${r.primaryHolding.coupon_pct != null ? ` · ${r.primaryHolding.coupon_pct}% coupon` : ""}`,
              })
            : null,
          tags.childNodes.length ? tags : null,
        ),
        el("td", { "data-label": "Accounts" }, acctPills),
        el(
          "td",
          { "data-label": "Look-Through" },
          el("button", {
            type: "button",
            className: "btn btn-sm lookthrough-btn",
            title: "Edit look-through asset-class splits",
            textContent: splitsSummary || "Classify...",
            onClick: () => openClassifyDialog(r.primaryHolding),
          }),
        ),
        el("td", { className: "num", "data-label": "Shares", textContent: r.shares != null ? Number(r.shares).toLocaleString("en-US", { maximumFractionDigits: 3 }) : "—" }),
        el(
          "td",
          { className: "num", "data-label": "Total Value & %" },
          el(
            "div",
            {},
            el("div", { className: "strong", textContent: fmtUsd(r.effective_value_usd) }),
            el("div", { className: "muted", style: { fontSize: "0.75rem" }, textContent: `${fmtPct(r.portfolio_pct)} of portfolio` }),
          ),
        ),
        el(
          "td",
          { className: "num", "data-label": "Blended Basis" },
          r.cost_basis_usd != null
            ? el(
                "div",
                {
                  title: r.basisPartial
                    ? `Cost basis tracked on ${r.basisLots} of ${r.totalLots} lots (per-share average uses tracked lots only)`
                    : undefined,
                },
                el("div", { textContent: `${fmtUsd(r.cost_basis_usd)}${r.basisPartial ? "*" : ""}` }),
                blendedPerShare != null
                  ? el("div", {
                      className: "muted",
                      style: { fontSize: "0.75rem" },
                      textContent: `${fmtUsd(blendedPerShare)}/sh avg${r.basisPartial ? " (tracked)" : ""}`,
                    })
                  : null,
              )
            : el("span", { className: "muted", textContent: "—" }),
        ),
        el(
          "td",
          { className: `num ${r.unrealized_gain_usd == null ? "muted" : r.unrealized_gain_usd >= 0 ? "text-ok" : "text-danger"}`, "data-label": "Combined G/L" },
          r.unrealized_gain_usd != null
            ? el(
                "div",
                {},
                el("div", { className: "strong", textContent: fmtUsd(r.unrealized_gain_usd, true) }),
                gainPct != null ? el("div", { style: { fontSize: "0.75rem" }, textContent: fmtPct(gainPct, true) }) : null,
              )
            : "—",
        ),
        el(
          "td",
          { className: "actions-cell", "data-label": "Actions" },
          el("button", {
            type: "button",
            className: "btn btn-ghost btn-sm ask-advisor-link",
            textContent: "Ask →",
            onClick: () => {
              const acctStr = r.accounts.map((a) => `${a.name} [${taxBucketLabel(a.tax_bucket)}] ${fmtUsd(a.value_usd)}`).join(", ");
              openAdvisorWithPrompt(
                `Analyze my consolidated ${r.ticker} position across accounts: total ${fmtUsd(r.effective_value_usd)} (${fmtPct(r.portfolio_pct)} of portfolio), combined unrealized G/L ${r.unrealized_gain_usd != null ? fmtUsd(r.unrealized_gain_usd, true) : "not tracked"}, held in ${acctStr}. Review cross-account tax placement, concentration, and any wash-sale overlap.`,
              );
            },
          }),
        ),
      ),
    );
  }

  container.append(
    el(
      "div",
      { className: "card" },
      el(
        "div",
        { className: "card-header" },
        el(
          "div",
          {},
          el("h3", { textContent: "Consolidated Portfolio Holdings" }),
          el("p", {
            className: "muted",
            style: { fontSize: "0.82rem", marginTop: "0.15rem" },
            textContent: "Tickers merged across all accounts for true concentration, blended basis, and wash-sale visibility. Click any account pill to edit lots.",
          }),
        ),
        el("strong", { className: "num", style: { fontSize: "1.05rem" }, textContent: fmtUsd(totalFilteredUsd) }),
      ),
      el(
        "div",
        { className: "table-wrapper stackable compact-table", tabIndex: 0, role: "region", "aria-label": "Consolidated holdings across all accounts" },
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
              el("th", { textContent: "Accounts" }),
              el("th", { textContent: "Look-Through" }),
              el("th", { className: "num", textContent: "Shares" }),
              el("th", { className: "num", textContent: "Total Value & %" }),
              el("th", { className: "num", textContent: "Blended Basis" }),
              el("th", { className: "num", textContent: "Combined G/L" }),
              el("th", { textContent: "" }),
            ),
          ),
          tbody,
        ),
      ),
    ),
  );
}

function renderAccountsList() {
  const container = $("accounts-list");
  container.replaceChildren();
  const accounts = state.overview?.accounts || [];
  const toolbar = $("holdings-toolbar");
  if (toolbar) toolbar.hidden = accounts.length === 0;

  const isConsolidated = state.holdingsFilter.view === "consolidated";
  $("holdings-view-account-btn")?.setAttribute("aria-pressed", isConsolidated ? "false" : "true");
  $("holdings-view-consolidated-btn")?.setAttribute("aria-pressed", isConsolidated ? "true" : "false");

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

  const isFiltered = Boolean(
    state.holdingsFilter.q || state.holdingsFilter.bucketId || state.holdingsFilter.taxBucket || state.holdingsFilter.flag,
  );
  if (isConsolidated) {
    renderConsolidatedHoldings(container, accounts, isFiltered);
    return;
  }

  const totalHoldings = accounts.reduce((acc, a) => acc + (a.holdings || []).length, 0);
  let shownHoldings = 0;
  let shownAccounts = 0;

  for (const acc of accounts) {
    const filteredHoldings = sortHoldingsList((acc.holdings || []).filter((h) => matchesHoldingFilter(h, acc)));
    if (isFiltered && filteredHoldings.length === 0) {
      continue;
    }
    shownAccounts += 1;
    shownHoldings += filteredHoldings.length;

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
    const metaParts = [];
    if (acc.institution) metaParts.push(acc.institution);
    if (acc.account_mask) metaParts.push(acc.account_mask);
    if (acc.as_of_date) metaParts.push(`As of ${acc.as_of_date}`);
    if (acc.is_stale) {
      badges.push(el("span", { className: "pill pill-warm", textContent: "Stale" }));
    }
    if (snap && snap.source_type === "interim_rebalance") {
      badges.push(el("span", { className: "pill pill-info", textContent: "Interim Rebalance" }));
    }
    if (metaParts.length) {
      badges.push(el("span", { className: "account-meta-inline muted num", textContent: metaParts.join(" · ") }));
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
        textContent: "History",
        title: "Inspect or delete dated snapshots for this account",
        onClick: () => openSnapshotsDialog(acc),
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
          const ok = await confirmAction({
            title: `Delete "${acc.name}"?`,
            body: "This permanently removes the account and all of its dated snapshots.",
            confirmLabel: "Delete Account",
            danger: true,
          });
          if (!ok) return;
          try {
            await api(`/api/accounts/${acc.id}`, { method: "DELETE" });
            await refreshOverview();
            showToast(`Deleted account "${acc.name}".`);
          } catch (err) {
            showToast(err.message, true);
          }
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

    if (!filteredHoldings.length) {
      card.append(el("p", { className: "muted", textContent: "No holdings recorded yet. Click + Holding or import a statement." }));
    } else {
      const tbody = el("tbody");
      for (const h of filteredHoldings) {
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
              { className: "row-inline", style: { flexWrap: "nowrap" } },
              el("button", {
                type: "button",
                className: `pill ${isLegacy ? "pill-info" : ""}`,
                title: "Click to toggle Legacy / Attrition-Only (exempt from auto-rebalancing sells)",
                textContent: isLegacy ? "Legacy" : "Core",
                onClick: async () => {
                  const nextPol = isLegacy ? "normal" : "attrition_only";
                  const patch = { rebalance_policy: nextPol };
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
              h.maturity_date
                ? el("div", {
                    className: "muted num",
                    style: { fontSize: "0.74rem", fontWeight: 500 },
                    textContent: `Matures ${h.maturity_date}${h.coupon_pct != null ? ` · ${h.coupon_pct}% coupon` : ""}`,
                  })
                : null,
            ),
            el(
              "td",
              { "data-label": "Look-Through" },
              el("button", {
                type: "button",
                className: "btn btn-sm lookthrough-btn",
                title: "Edit look-through asset-class splits",
                textContent: splitsSummary || "Classify...",
                onClick: () => openClassifyDialog(h),
              }),
            ),
            el("td", { "data-label": "Treatment / DAF" }, policyControls),
            el("td", { className: "num", "data-label": "Shares", textContent: h.shares != null ? Number(h.shares).toLocaleString("en-US", { maximumFractionDigits: 3 }) : "—" }),
            el(
              "td",
              { className: "num strong", "data-label": "Value" },
              el(
                "div",
                {},
                el("div", { textContent: fmtUsd(h.effective_value_usd) }),
                h.price_source === "live"
                  ? el("div", {
                      className: `num ${h.live_delta_usd >= 0 ? "text-ok" : "text-danger"}`,
                      style: { fontSize: "0.74rem", fontWeight: 500 },
                      textContent: `${fmtUsd(h.live_delta_usd, true)} live`,
                    })
                  : null,
              ),
            ),
            el(
              "td",
              { className: `num ${h.unrealized_gain_usd == null ? "muted" : h.unrealized_gain_usd >= 0 ? "text-ok" : "text-danger"}`, "data-label": "Unrealized G/L" },
              h.unrealized_gain_usd != null ? fmtUsd(h.unrealized_gain_usd, true) : "—",
            ),
            el("td", { "data-label": "Tax Lot" }, lotToggle),
            el(
              "td",
              { className: "actions-cell", "data-label": "Actions" },
              el(
                "div",
                { className: "row-inline", style: { flexWrap: "nowrap", justifyContent: "flex-end" } },
                el("button", {
                  type: "button",
                  className: "btn btn-ghost btn-sm ask-advisor-link",
                  textContent: "Ask →",
                  title: `Ask AI Advisor about ${h.ticker || h.name}`,
                  "aria-label": `Ask AI Advisor about ${h.ticker || h.name}`,
                  onClick: () => {
                    const gainStr = h.unrealized_gain_usd != null ? `unrealized G/L ${fmtUsd(h.unrealized_gain_usd, true)}` : "no cost basis recorded";
                    openAdvisorWithPrompt(
                      `Analyze my ${h.ticker || h.name} position (${fmtUsd(h.effective_value_usd)} in ${acc.name} [${taxBucketLabel(acc.tax_bucket)}], ${gainStr}). Review tax placement, concentration/overlap, and whether I should hold, trim, or gift it.`,
                    );
                  },
                }),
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
                    const snapId = h.snapshot_id || snap?.id;
                    const backup = {
                      ticker: h.ticker || "",
                      name: h.name,
                      shares: h.shares,
                      price_usd: h.price_usd,
                      market_value_usd: h.market_value_usd,
                      cost_basis_usd: h.cost_basis_usd,
                      is_cash: Boolean(h.is_cash),
                      has_short_term_lots: Boolean(h.has_short_term_lots),
                      rebalance_policy: h.rebalance_policy || "normal",
                      daf_priority: Boolean(h.daf_priority),
                      notes: h.notes || "",
                    };
                    try {
                      await api(`/api/holdings/${h.id}`, { method: "DELETE" });
                      await refreshOverview();
                      showToast(`Deleted ${h.ticker || h.name} from ${acc.name}`, {
                        tone: "warm",
                        durationMs: 5000,
                        onUndo: snapId
                          ? async () => {
                              await api(`/api/snapshots/${snapId}/holdings`, { method: "POST", body: backup });
                              await refreshOverview();
                              showToast(`Restored ${h.ticker || h.name}.`, { tone: "ok" });
                            }
                          : null,
                      });
                    } catch (err) {
                      showToast(err.message, true);
                    }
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
          { className: "table-wrapper stackable compact-table", tabIndex: 0, role: "region", "aria-label": `${acc.name} holdings` },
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
                el("th", { textContent: "Look-Through" }),
                el("th", { textContent: "Policy" }),
                el("th", { className: "num", textContent: "Shares" }),
                el("th", { className: "num", textContent: "Value" }),
                el("th", { className: "num", textContent: "Gain / Loss" }),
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

  const summaryEl = $("holdings-filter-summary");
  const clearBtn = $("holdings-filter-clear");
  if (summaryEl) {
    summaryEl.textContent = isFiltered
      ? `Showing ${shownHoldings} of ${totalHoldings} holding(s) across ${shownAccounts} account(s)`
      : `${totalHoldings} holding(s) across ${accounts.length} account(s)`;
  }
  if (clearBtn) clearBtn.hidden = !isFiltered;

  if (isFiltered && shownHoldings === 0) {
    container.append(
      el(
        "div",
        { className: "card" },
        el("p", { className: "muted", textContent: "No holdings match your current search or filters." }),
      ),
    );
  }
}

/**
 * P7: Account Snapshot History & Diff Inspector ("Compare vs Prior").
 */
async function openSnapshotsDialog(acc) {
  $("snapshots-dialog-title").textContent = `Snapshot History — ${acc.name}`;
  $("snapshots-dialog-sub").textContent = "Inspect dated statements or interim rebalance snapshots, compare per-ticker changes vs prior snapshots, or delete mistaken snapshots.";
  const wrap = $("snapshots-history-wrap");
  const diffWrap = $("snapshots-diff-wrap");
  wrap.replaceChildren(el("p", { className: "muted", textContent: "Loading snapshots..." }));
  if (diffWrap) {
    diffWrap.replaceChildren();
    diffWrap.hidden = true;
  }
  $("snapshots-dialog").showModal();

  const snapDetailCache = new Map();
  let activeCompareSnapId = "";

  const fetchSnapshotDetail = async (snapId) => {
    if (snapDetailCache.has(snapId)) return snapDetailCache.get(snapId);
    const data = await api(`/api/snapshots/${encodeURIComponent(snapId)}`);
    const snap = data.snapshot;
    snapDetailCache.set(snapId, snap);
    return snap;
  };

  const aggregateHoldingsMap = (holdings) => {
    const map = new Map();
    for (const h of holdings || []) {
      const sym = String(h.ticker || "").trim().toUpperCase();
      const key = String(h.symbol_key || sym || (h.is_cash ? "CASH" : h.name || h.id)).toUpperCase();
      if (!map.has(key)) {
        map.set(key, {
          key,
          ticker: sym || (h.is_cash ? "CASH" : "—"),
          name: h.name || sym || "Cash / Money Market",
          shares: 0,
          hasShares: false,
          value_usd: 0,
          is_cash: Boolean(h.is_cash),
        });
      }
      const rec = map.get(key);
      rec.value_usd += Number(h.market_value_usd || 0);
      if (h.shares != null && Number.isFinite(Number(h.shares))) {
        rec.shares += Number(h.shares);
        rec.hasShares = true;
      }
    }
    return map;
  };

  const fmtSharesDelta = (delta) => {
    if (delta == null || !Number.isFinite(delta)) return "—";
    if (Math.abs(delta) < 0.0005) return "0";
    const s = Math.abs(delta).toLocaleString("en-US", { maximumFractionDigits: 3 });
    return delta > 0 ? `+${s}` : `-${s}`;
  };

  const closeDiff = () => {
    activeCompareSnapId = "";
    if (diffWrap) {
      diffWrap.replaceChildren();
      diffWrap.hidden = true;
    }
    wrap.querySelectorAll("button[data-compare-snap]").forEach((b) => {
      b.setAttribute("aria-expanded", "false");
    });
  };

  const openDiff = async (currMeta, priorMeta) => {
    if (!diffWrap) return;
    if (activeCompareSnapId === currMeta.id && !diffWrap.hidden) {
      closeDiff();
      return;
    }
    activeCompareSnapId = currMeta.id;
    wrap.querySelectorAll("button[data-compare-snap]").forEach((b) => {
      b.setAttribute("aria-expanded", b.dataset.compareSnap === currMeta.id ? "true" : "false");
    });

    diffWrap.hidden = false;
    diffWrap.replaceChildren(
      el("div", { className: "snapshot-diff-panel" }, el("p", { className: "muted", textContent: "Loading snapshot holdings diff..." })),
    );

    try {
      const [currSnap, priorSnap] = await Promise.all([
        fetchSnapshotDetail(currMeta.id),
        priorMeta ? fetchSnapshotDetail(priorMeta.id) : Promise.resolve(null),
      ]);
      if (activeCompareSnapId !== currMeta.id) return;

      const curMap = aggregateHoldingsMap(currSnap.holdings);
      const prevMap = priorSnap ? aggregateHoldingsMap(priorSnap.holdings) : new Map();
      const allKeys = Array.from(new Set([...curMap.keys(), ...prevMap.keys()]));

      const diffRows = allKeys.map((k) => {
        const cur = curMap.get(k) || null;
        const prev = prevMap.get(k) || null;
        const curVal = cur ? cur.value_usd : 0;
        const prevVal = prev ? prev.value_usd : 0;
        const valDelta = curVal - prevVal;
        const curShares = cur?.hasShares ? cur.shares : null;
        const prevShares = prev?.hasShares ? prev.shares : null;
        let shareDelta = null;
        if (cur && prev) {
          if (curShares != null && prevShares != null) shareDelta = curShares - prevShares;
        } else if (cur && !prev) {
          shareDelta = curShares;
        } else if (!cur && prev) {
          shareDelta = prevShares != null ? -prevShares : null;
        }

        let status = "unchanged";
        if (!priorSnap) status = "initial";
        else if (cur && !prev) status = "added";
        else if (!cur && prev) status = "removed";
        else if (shareDelta != null && Math.abs(shareDelta) >= 0.001) status = shareDelta > 0 ? "increased" : "trimmed";
        else if (Math.abs(valDelta) >= 0.5) status = "market";

        return {
          ticker: (cur || prev).ticker,
          name: (cur || prev).name,
          status,
          prevVal,
          curVal,
          valDelta,
          prevShares,
          curShares,
          shareDelta,
        };
      });

      const orderRank = { added: 0, removed: 1, increased: 2, trimmed: 3, market: 4, initial: 5, unchanged: 6 };
      diffRows.sort((a, b) => {
        if (orderRank[a.status] !== orderRank[b.status]) return orderRank[a.status] - orderRank[b.status];
        return Math.abs(b.valDelta) - Math.abs(a.valDelta);
      });

      const statusMeta = (st) =>
        ({
          added: { cls: "pill-ok", label: "Added" },
          removed: { cls: "pill-danger", label: "Removed" },
          increased: { cls: "pill-info", label: "Shares +" },
          trimmed: { cls: "pill-warm", label: "Shares −" },
          market: { cls: "", label: "Market Move" },
          initial: { cls: "pill-info", label: "Initial" },
          unchanged: { cls: "", label: "Unchanged" },
        })[st] || { cls: "", label: st };

      const counts = {
        added: diffRows.filter((r) => r.status === "added").length,
        removed: diffRows.filter((r) => r.status === "removed").length,
        sharesChanged: diffRows.filter((r) => r.status === "increased" || r.status === "trimmed").length,
      };
      const totalDelta = priorSnap
        ? Number(currSnap.computed_total_usd || 0) - Number(priorSnap.computed_total_usd || 0)
        : Number(currSnap.computed_total_usd || 0);

      const tbody = el("tbody");
      for (const r of diffRows) {
        const sm = statusMeta(r.status);
        tbody.append(
          el(
            "tr",
            { className: r.status === "unchanged" ? "row-muted" : "" },
            el(
              "th",
              { scope: "row" },
              el("div", { className: "strong", textContent: r.ticker }),
              el("div", { className: "muted", style: { fontSize: "0.75rem", fontWeight: 400 }, textContent: r.name }),
            ),
            el("td", { "data-label": "Change" }, el("span", { className: `pill ${sm.cls}`, textContent: sm.label })),
            priorSnap ? el("td", { className: "num muted", "data-label": "Prior Value", textContent: r.status === "added" ? "—" : fmtUsd(r.prevVal) }) : null,
            el("td", { className: "num strong", "data-label": priorSnap ? "New Value" : "Value", textContent: r.status === "removed" ? "—" : fmtUsd(r.curVal) }),
            el(
              "td",
              {
                className: `num ${r.shareDelta == null || Math.abs(r.shareDelta) < 0.001 ? "muted" : r.shareDelta > 0 ? "text-ok" : "text-danger"}`,
                "data-label": priorSnap ? "Share Δ" : "Shares",
                textContent: priorSnap
                  ? fmtSharesDelta(r.shareDelta)
                  : r.curShares != null
                    ? Number(r.curShares).toLocaleString("en-US", { maximumFractionDigits: 3 })
                    : "—",
              },
            ),
            priorSnap
              ? el("td", {
                  className: `num strong ${Math.abs(r.valDelta) < 0.5 ? "muted" : r.valDelta > 0 ? "text-ok" : "text-danger"}`,
                  "data-label": "Value Δ",
                  textContent: fmtUsd(r.valDelta, true),
                })
              : null,
          ),
        );
      }

      const panel = el(
        "div",
        { className: "snapshot-diff-panel" },
        el(
          "div",
          { className: "row-between" },
          el(
            "div",
            {},
            el("strong", {
              textContent: priorSnap
                ? `Diff: ${currSnap.as_of_date} vs ${priorSnap.as_of_date}`
                : `Snapshot Holdings (${currSnap.as_of_date})`,
            }),
            el(
              "div",
              { className: "row-inline", style: { marginTop: "0.25rem" } },
              priorSnap
                ? el("span", {
                    className: `pill num ${totalDelta >= 0 ? "pill-ok" : "pill-danger"}`,
                    textContent: `Net Δ ${fmtUsd(totalDelta, true)}`,
                  })
                : null,
              counts.added > 0 ? el("span", { className: "pill pill-ok num", textContent: `+${counts.added} Added` }) : null,
              counts.removed > 0 ? el("span", { className: "pill pill-danger num", textContent: `-${counts.removed} Removed` }) : null,
              counts.sharesChanged > 0 ? el("span", { className: "pill pill-info num", textContent: `${counts.sharesChanged} Share Δ` }) : null,
            ),
          ),
          el("button", {
            type: "button",
            className: "btn btn-ghost btn-sm",
            textContent: "Close Diff",
            onClick: closeDiff,
          }),
        ),
        el(
          "div",
          { className: "table-wrapper stackable", tabIndex: 0, role: "region", "aria-label": "Snapshot holdings comparison" },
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
                el("th", { textContent: "Change" }),
                priorSnap ? el("th", { className: "num", textContent: "Prior Value" }) : null,
                el("th", { className: "num", textContent: priorSnap ? "New Value" : "Value" }),
                el("th", { className: "num", textContent: priorSnap ? "Share Δ" : "Shares" }),
                priorSnap ? el("th", { className: "num", textContent: "Value Δ" }) : null,
              ),
            ),
            tbody,
          ),
        ),
      );
      diffWrap.replaceChildren(panel);
      diffWrap.scrollIntoView({ behavior: "smooth", block: "nearest" });
    } catch (err) {
      diffWrap.replaceChildren(el("div", { className: "snapshot-diff-panel" }, el("p", { className: "text-danger", textContent: err.message })));
    }
  };

  const loadList = async () => {
    closeDiff();
    try {
      const data = await api(`/api/snapshots?account_id=${encodeURIComponent(acc.id)}`);
      const snaps = data.snapshots || [];
      wrap.replaceChildren();
      if (!snaps.length) {
        wrap.append(el("p", { className: "muted", textContent: "No snapshots recorded for this account yet." }));
        return;
      }
      const tbody = el("tbody");
      snaps.forEach((s, idx) => {
        const prior = idx < snaps.length - 1 ? snaps[idx + 1] : null;
        const deltaVsPrior = prior ? Number(s.computed_total_usd || 0) - Number(prior.computed_total_usd || 0) : null;
        tbody.append(
          el(
            "tr",
            {},
            el(
              "td",
              {},
              el("strong", { className: "num", textContent: s.as_of_date }),
              idx === 0 ? el("span", { className: "pill pill-ok", style: { marginLeft: "0.45rem" }, textContent: "Latest" }) : null,
            ),
            el("td", {}, el("span", { className: "pill", textContent: formatSourceTypeLabel(s.source_type) })),
            el("td", { className: "muted", style: { fontSize: "0.82rem" }, textContent: s.source_filename || s.notes || "—" }),
            el(
              "td",
              { className: "num" },
              el("div", { className: "strong", textContent: fmtUsd(s.computed_total_usd) }),
              deltaVsPrior != null
                ? el("div", {
                    className: deltaVsPrior >= 0 ? "text-ok" : "text-danger",
                    style: { fontSize: "0.75rem" },
                    textContent: `${fmtUsd(deltaVsPrior, true)} vs prior`,
                  })
                : null,
            ),
            el(
              "td",
              { className: "actions-cell" },
              el(
                "div",
                { className: "row-inline", style: { justifyContent: "flex-end", flexWrap: "nowrap" } },
                el("button", {
                  type: "button",
                  className: "btn btn-sm",
                  dataset: { compareSnap: s.id },
                  "aria-expanded": "false",
                  textContent: prior ? "Compare vs Prior" : "View Holdings",
                  onClick: () => void openDiff(s, prior),
                }),
                el("button", {
                  type: "button",
                  className: "btn btn-ghost btn-sm text-danger",
                  textContent: "Delete",
                  onClick: async () => {
                    const ok = await confirmAction({
                      title: `Delete ${s.as_of_date} snapshot?`,
                      body: `Remove this ${s.source_type} snapshot (${fmtUsd(s.computed_total_usd)}) from "${acc.name}"?`,
                      confirmLabel: "Delete Snapshot",
                      danger: true,
                    });
                    if (!ok) return;
                    try {
                      await api(`/api/snapshots/${s.id}`, { method: "DELETE" });
                      snapDetailCache.delete(s.id);
                      await refreshOverview();
                      await loadList();
                      showToast(`Deleted snapshot from ${s.as_of_date}.`);
                    } catch (err) {
                      showToast(err.message, true);
                    }
                  },
                }),
              ),
            ),
          ),
        );
      });
      wrap.append(
        el(
          "div",
          { className: "table-wrapper", tabIndex: 0, role: "region", "aria-label": `${acc.name} snapshot history` },
          el(
            "table",
            {},
            el(
              "thead",
              {},
              el(
                "tr",
                {},
                el("th", { textContent: "As-Of Date" }),
                el("th", { textContent: "Source" }),
                el("th", { textContent: "File / Notes" }),
                el("th", { className: "num", textContent: "Total" }),
                el("th", { textContent: "" }),
              ),
            ),
            tbody,
          ),
        ),
      );
    } catch (err) {
      wrap.replaceChildren(el("p", { className: "text-danger", textContent: err.message }));
    }
  };
  await loadList();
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
  state.lastLookupTicker = h && h.ticker ? String(h.ticker).trim().toUpperCase() : "";
  if ($("hld-lookup-status")) $("hld-lookup-status").textContent = "";
  if ($("hld-quick-status")) {
    $("hld-quick-status").textContent = "Press Ctrl/⌘+V or drop a brokerage screenshot, or paste a holding line into Ticker.";
  }
  $("holding-dialog").showModal();
}

function updateClassifySumPill() {
  const pill = $("cls-sum-pill");
  if (!pill) return;
  const rows = Array.from($("cls-splits-rows").querySelectorAll(".cls-split-row input[type='number']"));
  const total = rows.reduce((acc, inp) => acc + (parseFloat(inp.value) || 0), 0);
  const ok = Math.abs(total - 100) <= 0.5;
  pill.textContent = `Sum: ${total.toFixed(1)}% ${ok ? "✓" : ""}`;
  pill.className = `pill num ${ok ? "pill-ok" : "pill-warm"}`;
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
  updateClassifySumPill();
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
  pctIn.addEventListener("input", updateClassifySumPill);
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
      onClick: () => {
        row.remove();
        updateClassifySumPill();
      },
    }),
  );
  $("cls-splits-rows").append(row);
}

// ── Targets & Policy Tab ──────────────────────────────────────────────────────

function setSectionDirty(section, isDirty) {
  state.dirty[section] = Boolean(isDirty);
  const pill = $(`dirty-${section}-pill`);
  const btnMap = {
    targets: $("save-targets-btn"),
    policy: $("save-policy-btn"),
    context: $("save-context-btn"),
  };
  if (pill) pill.hidden = !isDirty;
  const btn = btnMap[section];
  if (btn) btn.classList.toggle("btn-dirty", Boolean(isDirty));
}

function renderReviewCadenceBar() {
  const rs = state.overview?.review_status;
  const bar = $("review-cadence-bar");
  const pill = $("review-status-pill");
  const textEl = $("review-status-text");
  if (!bar || !rs) return;
  const statusMap = {
    on_track: { cls: "pill-ok", label: `${rs.cadence_label} · On Track` },
    due_soon: { cls: "pill-warm", label: `${rs.cadence_label} · Due Soon` },
    overdue: { cls: "pill-danger", label: `${rs.cadence_label} · Overdue` },
    never_reviewed: { cls: "pill-info", label: `${rs.cadence_label} · Not Logged` },
  };
  const meta = statusMap[rs.status] || { cls: "", label: rs.cadence_label || "Cadence" };
  pill.className = `pill ${meta.cls}`;
  pill.textContent = meta.label;
  const staleNote =
    rs.stale_accounts && rs.stale_accounts.length
      ? ` · ${rs.stale_accounts.length} stale account(s)`
      : "";
  textEl.textContent = `${rs.message}${staleNote}`;
}

function wireTargetsAndPolicy() {
  $("add-bucket-btn").addEventListener("click", () => {
    const tempId = `tmp_bkt_${state.tempBucketSeq++}`;
    state.bucketsDraft.push({
      id: tempId,
      parent_id: null,
      slug: "",
      name: "New Bucket",
      target_pct: 0,
      is_flyer_sleeve: false,
      preferred_tax_bucket: "any",
      proxy_tickers: [],
      color: "#1e663b",
    });
    setSectionDirty("targets", true);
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
      setSectionDirty("targets", false);
      await refreshOverview();
      showToast("Saved target allocation buckets.", { tone: "ok" });
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("policy-form")?.addEventListener("input", () => setSectionDirty("policy", true));
  $("policy-form")?.addEventListener("change", () => setSectionDirty("policy", true));
  $("pol-ips")?.addEventListener("input", () => setSectionDirty("policy", true));

  $("mark-reviewed-btn")?.addEventListener("click", async () => {
    try {
      const res = await api("/api/portfolio/mark-reviewed", { method: "POST" });
      if (state.overview) {
        state.overview.policy = res.policy;
        state.overview.review_status = res.review_status;
        renderReviewCadenceBar();
      }
      showToast("Marked portfolio reviewed today.", { tone: "ok" });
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
      setSectionDirty("policy", false);
      await refreshOverview();
      showToast("Saved Investment Policy guardrails & tax settings.", { tone: "ok" });
    } catch (err) {
      showToast(err.message, true);
    }
  });

  ["ctx-age", "ctx-spending", "ctx-income"].forEach((id) => {
    $(id)?.addEventListener("input", () => setSectionDirty("context", true));
  });

  $("add-outside-asset-btn").addEventListener("click", () => {
    state.outsideAssetsDraft.push({
      id: "",
      name: "",
      category: "primary_residence",
      estimated_value_usd: 0,
      debt_usd: 0,
      annual_cashflow_usd: null,
      notes: "",
    });
    setSectionDirty("context", true);
    renderOutsideAssetsEditor();
  });

  $("save-context-btn").addEventListener("click", async () => {
    const rawAge = $("ctx-age").value.trim();
    const rawSpend = $("ctx-spending").value.trim();
    const rawInc = $("ctx-income").value.trim();
    const cleanAssets = state.outsideAssetsDraft
      .filter((a) => (a.name || "").trim().length > 0)
      .map((a) => ({
        id: a.id || "",
        name: (a.name || "").trim(),
        category: a.category || "primary_residence",
        estimated_value_usd: Math.max(0, Number(a.estimated_value_usd) || 0),
        debt_usd: Math.max(0, Number(a.debt_usd) || 0),
        annual_cashflow_usd: a.annual_cashflow_usd === "" || a.annual_cashflow_usd === null ? null : Number(a.annual_cashflow_usd),
        notes: (a.notes || "").trim(),
      }));
    try {
      await api("/api/policy", {
        method: "PATCH",
        body: {
          current_age: rawAge === "" ? null : parseInt(rawAge, 10),
          annual_spending_usd: rawSpend === "" ? null : parseFloat(rawSpend),
          other_annual_income_usd: rawInc === "" ? 0 : parseFloat(rawInc),
          outside_assets: cleanAssets,
        },
      });
      setSectionDirty("context", false);
      await refreshOverview();
      showToast("Saved life context & outside balance sheet.", { tone: "ok" });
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
  const list = el("div", { className: "bucket-editor-list", role: "region", "aria-label": "Target asset-class buckets" });

  // Ensure every bucket has an ID (persisted or client temp) so parent/child nesting works before first save
  state.bucketsDraft.forEach((b) => {
    if (!b.id) b.id = `tmp_bkt_${state.tempBucketSeq++}`;
  });

  state.bucketsDraft.forEach((b, idx) => {
    const colorIn = el("input", {
      type: "color",
      value: b.color || "#1e663b",
      className: "bucket-color-input",
      "aria-label": `${b.name || "Bucket"} swatch color`,
    });
    colorIn.addEventListener("input", () => {
      b.color = colorIn.value;
      setSectionDirty("targets", true);
    });

    const nameIn = el("input", { type: "text", value: b.name || "", placeholder: "Bucket name" });
    nameIn.addEventListener("input", () => {
      b.name = nameIn.value;
      setSectionDirty("targets", true);
      // Sync option label in other rows' parent selectors without losing focus
      wrap.querySelectorAll(`select[data-parent-sel] option[value="${CSS.escape(b.id)}"]`).forEach((opt) => {
        opt.textContent = b.name || "(Unnamed)";
      });
    });

    const hasChildren = state.bucketsDraft.some((other) => other.parent_id === b.id);
    const parentSel = el("select", { dataset: { parentSel: "1" } }, el("option", { value: "", textContent: "(Top-level)" }));
    if (!hasChildren) {
      state.bucketsDraft.forEach((cand) => {
        if (cand !== b && cand.id && !cand.parent_id) {
          parentSel.append(el("option", { value: cand.id, textContent: cand.name || "(Unnamed)" }));
        }
      });
    }
    parentSel.value = b.parent_id || "";
    parentSel.disabled = hasChildren;
    parentSel.title = hasChildren ? "Remove child buckets before nesting this parent" : "Optional parent bucket";
    parentSel.addEventListener("change", () => {
      b.parent_id = parentSel.value || null;
      setSectionDirty("targets", true);
      renderTargetsEditor();
    });

    const pctIn = el("input", { type: "number", step: "0.5", min: "0", max: "100", value: b.target_pct ?? 0 });
    pctIn.addEventListener("input", () => {
      b.target_pct = parseFloat(pctIn.value) || 0;
      setSectionDirty("targets", true);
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
    taxSel.addEventListener("change", () => {
      b.preferred_tax_bucket = taxSel.value;
      setSectionDirty("targets", true);
    });

    const proxyIn = el("input", { type: "text", value: (b.proxy_tickers || []).join(", "), placeholder: "VTI, FSKAX" });
    proxyIn.addEventListener("input", () => {
      b.proxy_tickers = proxyIn.value.split(",").map((s) => s.trim().toUpperCase()).filter(Boolean);
      setSectionDirty("targets", true);
    });

    const flyerChk = el("input", { type: "checkbox", checked: Boolean(b.is_flyer_sleeve) });
    flyerChk.addEventListener("change", () => {
      b.is_flyer_sleeve = flyerChk.checked;
      setSectionDirty("targets", true);
    });

    const moveRow = (delta) => {
      const targetIdx = idx + delta;
      if (targetIdx < 0 || targetIdx >= state.bucketsDraft.length) return;
      const [item] = state.bucketsDraft.splice(idx, 1);
      state.bucketsDraft.splice(targetIdx, 0, item);
      setSectionDirty("targets", true);
      renderTargetsEditor();
    };

    const rowCard = el(
      "div",
      { className: `bucket-editor-row${b.parent_id ? " is-child" : ""}` },
      el(
        "div",
        { className: "bucket-editor-top" },
        colorIn,
        el("div", { className: "field bucket-field-name" }, el("label", { textContent: "Bucket Name" }), nameIn),
        el("div", { className: "field bucket-field-pct" }, el("label", { textContent: "Target %" }), pctIn),
        el(
          "div",
          { className: "bucket-row-actions" },
          el("button", {
            type: "button",
            className: "btn btn-ghost btn-sm",
            textContent: "↑",
            disabled: idx === 0,
            "aria-label": `Move ${b.name} up`,
            onClick: () => moveRow(-1),
          }),
          el("button", {
            type: "button",
            className: "btn btn-ghost btn-sm",
            textContent: "↓",
            disabled: idx === state.bucketsDraft.length - 1,
            "aria-label": `Move ${b.name} down`,
            onClick: () => moveRow(1),
          }),
          el("button", {
            type: "button",
            className: "btn btn-ghost btn-sm text-danger",
            textContent: "✕",
            "aria-label": `Remove ${b.name}`,
            onClick: () => {
              const removedId = b.id;
              state.bucketsDraft.splice(idx, 1);
              state.bucketsDraft.forEach((other) => {
                if (other.parent_id === removedId) other.parent_id = null;
              });
              setSectionDirty("targets", true);
              renderTargetsEditor();
            },
          }),
        ),
      ),
      el(
        "div",
        { className: "bucket-editor-bottom" },
        el("div", { className: "field" }, el("label", { textContent: "Parent" }), parentSel),
        el("div", { className: "field" }, el("label", { textContent: "Preferred Tax" }), taxSel),
        el("div", { className: "field bucket-field-proxies" }, el("label", { textContent: "Proxy Tickers" }), proxyIn),
        el(
          "label",
          { className: "row-inline bucket-flyer-toggle" },
          flyerChk,
          el("span", { textContent: "Flyer Sleeve" }),
        ),
      ),
    );
    list.append(rowCard);
  });

  wrap.append(list);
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
  $("ctx-age").value = p.current_age != null ? String(p.current_age) : "";
  $("ctx-spending").value = p.annual_spending_usd != null ? String(p.annual_spending_usd) : "";
  $("ctx-income").value = p.other_annual_income_usd ? String(p.other_annual_income_usd) : "";
}

function updateOutsideEquityPill() {
  const pill = $("outside-equity-pill");
  if (!pill) return;
  const netEq = (state.outsideAssetsDraft || []).reduce(
    (acc, a) => acc + Math.max(0, Number(a.estimated_value_usd || 0) - Number(a.debt_usd || 0)),
    0,
  );
  pill.textContent = `Outside Equity: ${fmtUsd(netEq)}`;
}

function renderOutsideAssetsEditor() {
  const wrap = $("outside-assets-wrap");
  if (!wrap) return;
  wrap.replaceChildren();
  updateOutsideEquityPill();

  if (!state.outsideAssetsDraft.length) {
    wrap.append(
      el("p", {
        className: "muted",
        style: { fontSize: "0.84rem" },
        textContent: "No outside real estate or illiquid assets listed yet. Click '+ Add Real Estate / Asset' above (or ask the AI Advisor to add them for you).",
      }),
    );
    return;
  }

  const list = el("div", { className: "outside-asset-list", role: "region", "aria-label": "Outside real estate and illiquid assets" });
  state.outsideAssetsDraft.forEach((a, idx) => {
    const nameIn = el("input", { type: "text", value: a.name || "", placeholder: "e.g. Primary Home, Condo" });
    nameIn.addEventListener("input", () => {
      a.name = nameIn.value;
      setSectionDirty("context", true);
    });

    const catSel = el(
      "select",
      {},
      el("option", { value: "primary_residence", textContent: "Primary Residence" }),
      el("option", { value: "secondary_residence", textContent: "Second Home / Condo" }),
      el("option", { value: "investment_real_estate", textContent: "Investment Real Estate" }),
      el("option", { value: "private_equity", textContent: "Private Equity / Business" }),
      el("option", { value: "other", textContent: "Other Illiquid Asset" }),
    );
    catSel.value = a.category || "primary_residence";
    catSel.addEventListener("change", () => {
      a.category = catSel.value;
      setSectionDirty("context", true);
    });

    const valIn = el("input", { type: "number", step: "10000", min: "0", value: a.estimated_value_usd ?? "", placeholder: "Est. Value" });
    valIn.addEventListener("input", () => {
      a.estimated_value_usd = parseFloat(valIn.value) || 0;
      setSectionDirty("context", true);
      updateOutsideEquityPill();
    });

    const debtIn = el("input", { type: "number", step: "5000", min: "0", value: a.debt_usd ?? 0, placeholder: "0" });
    debtIn.addEventListener("input", () => {
      a.debt_usd = parseFloat(debtIn.value) || 0;
      setSectionDirty("context", true);
      updateOutsideEquityPill();
    });

    const cfIn = el("input", {
      type: "number",
      step: "1000",
      value: a.annual_cashflow_usd ?? "",
      placeholder: "-tax/HOA or +rent",
    });
    cfIn.addEventListener("input", () => {
      a.annual_cashflow_usd = cfIn.value === "" ? null : parseFloat(cfIn.value);
      setSectionDirty("context", true);
    });

    const noteIn = el("input", { type: "text", value: a.notes || "", placeholder: "Paid off, HOA/tax note..." });
    noteIn.addEventListener("input", () => {
      a.notes = noteIn.value;
      setSectionDirty("context", true);
    });

    list.append(
      el(
        "div",
        { className: "outside-asset-row" },
        el(
          "div",
          { className: "outside-asset-top" },
          el("div", { className: "field" }, el("label", { textContent: "Asset" }), nameIn),
          el("div", { className: "field" }, el("label", { textContent: "Category" }), catSel),
          el("button", {
            type: "button",
            className: "btn btn-ghost btn-sm text-danger outside-asset-del",
            textContent: "✕",
            "aria-label": `Remove ${a.name || "asset"}`,
            onClick: () => {
              state.outsideAssetsDraft.splice(idx, 1);
              setSectionDirty("context", true);
              renderOutsideAssetsEditor();
            },
          }),
        ),
        el(
          "div",
          { className: "outside-asset-bottom" },
          el("div", { className: "field" }, el("label", { textContent: "Est. Value ($)" }), valIn),
          el("div", { className: "field" }, el("label", { textContent: "Debt ($)" }), debtIn),
          el("div", { className: "field" }, el("label", { textContent: "Annual Cashflow ($)" }), cfIn),
          el("div", { className: "field outside-field-notes" }, el("label", { textContent: "Notes" }), noteIn),
        ),
      ),
    );
  });

  wrap.append(list);
}

// ── Persistent Execution To-Do Checklists ────────────────────────────────────

function updateRebalanceTodoBadge() {
  const badge = $("badge-rebalance-todo");
  const tab = $("tab-rebalance");
  if (!badge) return;
  const openCount = (state.rebalancePlans || []).reduce(
    (sum, plan) => sum + (plan.actions || []).filter((a) => !a.is_completed).length,
    0,
  );
  if (openCount > 0) {
    const label = `${openCount} open ${openCount === 1 ? "trade" : "trades"} to execute`;
    badge.replaceChildren(
      document.createTextNode(String(openCount)),
      el("span", { className: "visually-hidden", textContent: ` open ${openCount === 1 ? "trade" : "trades"} to execute` }),
    );
    badge.title = label;
    badge.hidden = false;
    if (tab) tab.title = label;
  } else {
    badge.textContent = "0";
    badge.removeAttribute("title");
    badge.hidden = true;
    if (tab) tab.removeAttribute("title");
  }
}

function populateTradeAccountSelector() {
  const sel = $("trd-account");
  if (!sel) return;
  const prev = sel.value;
  sel.replaceChildren(el("option", { value: "", textContent: "(Select or general brokerage)" }));
  for (const acc of state.overview?.accounts || []) {
    sel.append(el("option", { value: acc.id, textContent: `${acc.name} (${taxBucketLabel(acc.tax_bucket)})` }));
  }
  if (prev && Array.from(sel.options).some((o) => o.value === prev)) {
    sel.value = prev;
  }
}

function openTradeDialog(act) {
  populateTradeAccountSelector();
  $("trade-dialog-title").textContent = act ? `Edit Trade — ${act.ticker}` : "Add Trade to Checklist";
  $("trd-edit-id").value = act ? act.id : "";
  $("trd-account").value = act?.account_id || "";
  $("trd-action").value = act?.action || "buy";
  $("trd-ticker").value = act?.ticker || "";
  $("trd-amount").value = act?.amount_usd != null ? String(act.amount_usd) : "";
  $("trd-bucket").value = act?.bucket_name || "";
  $("trd-rationale").value = act?.rationale || "";
  $("trd-tax-note").value = act?.tax_note || "";
  $("trd-notes").value = act?.notes || "";
  $("trade-dialog").showModal();
}

function wireRebalanceControls() {
  $("plan-with-ai-btn").addEventListener("click", () => {
    setAdvisorOpen(true);
    $("advisor-input").value =
      "Review my current drift, unrealized gains/losses, and accounts (respecting my IPS, Legacy/DAF holdings, individual bonds, and auto-rebalancing accounts) and propose a practical set of trades to add to my Execution To-Do Checklist.";
    $("advisor-input").focus();
  });

  $("new-empty-plan-btn").addEventListener("click", async () => {
    const label = await promptAction({
      title: "New Execution Checklist",
      label: "Optional checklist name",
      placeholder: "Leave blank for today's date",
      confirmLabel: "Create Checklist",
    });
    if (label === null) return;
    try {
      const data = await api("/api/rebalance/plans", {
        method: "POST",
        body: { title: label.trim(), empty: true, pricing_mode: state.pricingMode },
      });
      state.selectedPlanId = data.plan.id;
      await refreshRebalancePlans();
      showToast(`Created checklist: ${data.plan.title}`, { tone: "ok" });
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("add-trade-btn")?.addEventListener("click", () => {
    if (!state.selectedPlanId) return;
    openTradeDialog(null);
  });

  $("trade-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const editId = $("trd-edit-id").value;
    const accId = $("trd-account").value;
    const acc = (state.overview?.accounts || []).find((a) => a.id === accId);
    const amount = parseFloat($("trd-amount").value);
    const ticker = $("trd-ticker").value.trim().toUpperCase();
    if (!ticker || !Number.isFinite(amount) || amount <= 0) {
      showToast("Enter a valid ticker and positive dollar amount.", true);
      return;
    }
    try {
      if (editId) {
        await api(`/api/rebalance/actions/${editId}`, {
          method: "PATCH",
          body: {
            account_id: acc ? acc.id : null,
            action: $("trd-action").value,
            ticker,
            amount_usd: amount,
            bucket_name: $("trd-bucket").value.trim(),
            rationale: $("trd-rationale").value.trim(),
            tax_note: $("trd-tax-note").value.trim(),
            notes: $("trd-notes").value.trim(),
          },
        });
        showToast(`Updated ${ticker} trade.`, { tone: "ok" });
      } else {
        await api(`/api/rebalance/plans/${state.selectedPlanId}/actions`, {
          method: "POST",
          body: {
            account_id: acc ? acc.id : null,
            account_name: acc ? acc.name : "Brokerage Account",
            institution: acc ? acc.institution : "Brokerage",
            tax_bucket: acc ? acc.tax_bucket : "taxable",
            action: $("trd-action").value,
            ticker,
            bucket_name: $("trd-bucket").value.trim(),
            amount_usd: amount,
            rationale: $("trd-rationale").value.trim(),
            tax_note: $("trd-tax-note").value.trim(),
            notes: $("trd-notes").value.trim(),
          },
        });
        showToast(`Added ${ticker} to checklist.`, { tone: "ok" });
      }
      $("trade-dialog").close();
      await refreshRebalancePlans();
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
    const ok = await confirmAction({
      title: "Apply completed trades as interim snapshot?",
      body: "Creates interim snapshots dated today reflecting your checked-off trades. Your original broker statements remain untouched in snapshot history.",
      confirmLabel: "Apply Interim Snapshot",
    });
    if (!ok) return;
    try {
      const res = await api(`/api/rebalance/plans/${state.selectedPlanId}/apply-interim`, { method: "POST" });
      await Promise.all([refreshOverview(), refreshRebalancePlans()]);
      showToast(`Applied completed trades to ${res.snapshots.length} interim account snapshot(s).`, { tone: "ok" });
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("delete-plan-btn").addEventListener("click", async () => {
    if (!state.selectedPlanId) return;
    const ok = await confirmAction({
      title: "Delete this rebalance checklist?",
      body: "This removes the checklist and all its trade items permanently.",
      confirmLabel: "Delete Checklist",
      danger: true,
    });
    if (!ok) return;
    try {
      await api(`/api/rebalance/plans/${state.selectedPlanId}`, { method: "DELETE" });
      state.selectedPlanId = "";
      await refreshRebalancePlans();
      showToast("Deleted checklist.");
    } catch (err) {
      showToast(err.message, true);
    }
  });
}

function actionPillMeta(action) {
  if (action === "buy") return { cls: "pill-ok", label: "Buy" };
  if (action === "donate_daf") return { cls: "pill-info", label: "Donate to DAF" };
  return { cls: "pill-warm", label: "Sell" };
}

async function refreshRebalancePlans() {
  const data = await api("/api/rebalance/plans");
  state.rebalancePlans = data.plans || [];
  updateRebalanceTodoBadge();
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
  if ($("add-trade-btn")) $("add-trade-btn").hidden = !plan;
  $("apply-interim-btn").hidden = !plan;
  $("delete-plan-btn").hidden = !plan;

  if (!plan) {
    container.append(
      el("p", {
        className: "muted",
        textContent:
          "No checklists yet. Click 'Plan Trades with AI Advisor' above to collaborate on a tax-aware trade list, or promote an idea from What-If Lab.",
      }),
    );
    return;
  }

  const actions = plan.actions || [];
  const doneCount = actions.filter((a) => a.is_completed).length;
  $("apply-interim-btn").disabled = doneCount === 0;

  const totalBuys = actions.filter((a) => a.action === "buy").reduce((s, a) => s + Number(a.amount_usd || 0), 0);
  const totalSells = actions.filter((a) => a.action === "sell").reduce((s, a) => s + Number(a.amount_usd || 0), 0);
  const totalDaf = actions.filter((a) => a.action === "donate_daf").reduce((s, a) => s + Number(a.amount_usd || 0), 0);
  const summaryParts = [];
  if (totalBuys > 0) summaryParts.push(`Buys ${fmtUsd(totalBuys)}`);
  if (totalSells > 0) summaryParts.push(`Sells ${fmtUsd(totalSells)}`);
  if (totalDaf > 0) summaryParts.push(`DAF ${fmtUsd(totalDaf)}`);

  container.append(
    el(
      "div",
      { className: "row-between", style: { marginBottom: "0.75rem" } },
      el(
        "div",
        { className: "row-inline" },
        el("strong", { textContent: `${doneCount} of ${actions.length} trades completed` }),
        plan.interim_applied_at
          ? el("span", { className: "pill pill-ok", textContent: `Interim Snapshot Applied ${plan.interim_applied_at.slice(0, 10)}` })
          : null,
      ),
      el("span", { className: "muted num", textContent: summaryParts.join(" · ") || "Empty checklist" }),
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
        try {
          await api(`/api/rebalance/actions/${act.id}`, {
            method: "PATCH",
            body: { is_completed: chk.checked },
          });
          await refreshRebalancePlans();
        } catch (err) {
          chk.checked = !chk.checked;
          showToast(err.message, true);
        }
      });

      const execIn = el("input", {
        type: "number",
        step: "0.01",
        className: "checklist-inline-input checklist-exec-input",
        placeholder: `Executed (${fmtUsd(act.amount_usd)})`,
        value: act.executed_amount_usd ?? "",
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
        className: "checklist-inline-input checklist-note-input",
        placeholder: "Execution notes (order #, settled date...)",
        value: act.notes || "",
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
                  className: "btn btn-ghost btn-sm ask-advisor-link",
                  textContent: "Ask →",
                  title: `Ask AI Advisor about this ${act.ticker} trade`,
                  "aria-label": `Ask AI Advisor about ${actionPillMeta(act.action).label} ${act.ticker}`,
                  onClick: () => {
                    openAdvisorWithPrompt(
                      `Review this planned rebalance trade: ${actionPillMeta(act.action).label} ${act.ticker} (${fmtUsd(act.amount_usd)}) in ${act.account_name || "Brokerage Account"} (${taxBucketLabel(act.tax_bucket)})${act.bucket_name ? ` for ${act.bucket_name}` : ""}. Check tax impact, wash-sale risks, and whether a better lot or account exists.`,
                    );
                  },
                }),
                el("button", {
                  type: "button",
                  className: "btn btn-ghost btn-sm",
                  textContent: "Edit",
                  onClick: () => openTradeDialog(act),
                }),
                el("button", {
                  type: "button",
                  className: "btn btn-ghost btn-sm text-danger",
                  title: "Remove this item from the checklist",
                  "aria-label": `Remove ${act.action} ${act.ticker}`,
                  textContent: "✕",
                  onClick: async () => {
                    const backup = {
                      account_id: act.account_id || null,
                      account_name: act.account_name || "",
                      institution: act.institution || "",
                      tax_bucket: act.tax_bucket || "taxable",
                      action: act.action || "buy",
                      ticker: act.ticker,
                      target_ticker: act.target_ticker || "",
                      bucket_id: act.bucket_id || "",
                      bucket_name: act.bucket_name || "",
                      amount_usd: Number(act.amount_usd || 0),
                      est_shares: act.est_shares,
                      est_price_usd: act.est_price_usd,
                      rationale: act.rationale || "",
                      tax_note: act.tax_note || "",
                      est_tax_usd: Number(act.est_tax_usd || 0),
                      notes: act.notes || "",
                    };
                    try {
                      await api(`/api/rebalance/actions/${act.id}`, { method: "DELETE" });
                      await refreshRebalancePlans();
                      showToast(`Removed ${act.ticker} from checklist`, {
                        tone: "warm",
                        durationMs: 5000,
                        onUndo: async () => {
                          await api(`/api/rebalance/plans/${plan.id}/actions`, { method: "POST", body: backup });
                          await refreshRebalancePlans();
                          showToast(`Restored ${act.ticker} trade.`, { tone: "ok" });
                        },
                      });
                    } catch (err) {
                      showToast(err.message, true);
                    }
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

  $("wif-ticker").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      if (e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      runWhatIfAnalysis(true);
    }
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

  $("whatif-compare-advisor-btn")?.addEventListener("click", () => {
    if (!state.whatifScenarios.length) return;
    const lines = state.whatifScenarios.slice(0, 8).map((sc) => {
      const res = sc.last_result || {};
      const rm = res.risk_metrics || {};
      const stress50 = (res.stress_tests || []).find((s) => Number(s.move_pct) === -50);
      const grStatus = summarizeGuardrailsStatus(res.guardrails).label;
      return `- ${sc.name} (${sc.ticker}, ${whatifFundingLabel(sc.funding_source)}${res.target_account?.name ? `, ${res.target_account.name}` : ""}): Size ${res.trade_usd != null ? fmtUsd(res.trade_usd) : sc.sizing_value}, Effective ${res.overlap?.total_effective_pct != null ? fmtPct(res.overlap.total_effective_pct, false, 2) : "n/a"}, Vol Δ ${rm.available ? fmtPct(rm.portfolio_vol_delta_pct, true, 2) : "n/a"}, Corr ${rm.correlation_to_portfolio != null ? Number(rm.correlation_to_portfolio).toFixed(2) : "n/a"}, -50% Stress ${stress50 ? fmtUsd(stress50.flyer_delta_usd, true) : "n/a"}, Guardrails: ${grStatus}`;
    });
    openAdvisorWithPrompt(
      `Compare my saved What-If flyer scenarios side-by-side and tell me which one (if any) offers the cleanest risk/reward, tax placement, and lowest hidden overlap:\n${lines.join("\n")}`,
    );
  });
}

function whatifFundingLabel(src) {
  return (
    {
      new_cash: "New Cash",
      account_cash: "Account Cash",
      trim_holding: "Trim Holding",
    }[src] || src || "—"
  );
}

function summarizeGuardrailsStatus(guardrails) {
  if (!Array.isArray(guardrails) || !guardrails.length) return { cls: "", label: "—" };
  if (guardrails.some((g) => g.status === "breach")) return { cls: "pill-danger", label: "Breach" };
  if (guardrails.some((g) => g.status === "warn")) return { cls: "pill-warm", label: "Warn" };
  return { cls: "pill-ok", label: "Pass" };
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
            el("div", { className: "row-between" }, el("strong", { textContent: g.label }), el("span", { className: `pill ${pillCls}`, textContent: guardrailStatusLabel(g.status) })),
            el("span", { className: "muted num", textContent: g.detail }),
          );
        }),
      ),
    ),
  );

  // P5: Before / After Allocation Impact Table
  if (Array.isArray(r.allocation_impact) && r.allocation_impact.length > 0) {
    const absBand = Number(state.overview?.policy?.drift_abs_threshold_pct || 3.0);
    const relBand = Number(state.overview?.policy?.drift_rel_threshold_pct || 25.0);
    area.append(
      el(
        "div",
        { className: "card" },
        el(
          "div",
          { className: "row-between" },
          el("h3", { textContent: "Before vs. After Bucket Allocation Impact" }),
          el("span", { className: "muted num", style: { fontSize: "0.8rem" }, textContent: `Post-trade basis: ${fmtUsd(r.post_total_usd)}` }),
        ),
        el(
          "div",
          { className: "table-wrapper stackable", tabIndex: 0, role: "region", "aria-label": "Before and after bucket allocation impact" },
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
                el("th", { className: "num", textContent: "Target %" }),
                el("th", { className: "num", textContent: "Before %" }),
                el("th", { className: "num", textContent: "After %" }),
                el("th", { className: "num", textContent: "Delta" }),
                el("th", { className: "num", textContent: "Post-Trade Drift" }),
              ),
            ),
            el(
              "tbody",
              {},
              r.allocation_impact.map((row) => {
                const delta = Number(row.delta_pct || 0);
                const drift = Number(row.after_drift_pct || 0);
                const tgt = Number(row.target_pct || 0);
                const relDrift = tgt > 0 ? (Math.abs(drift) / tgt) * 100 : 0;
                const breached = Math.abs(drift) >= absBand || (tgt > 0 && relDrift >= relBand);
                const driftPillCls = breached ? (drift > 0 ? "pill-warm" : "pill-info") : "pill-ok";
                return el(
                  "tr",
                  {},
                  el(
                    "th",
                    { scope: "row" },
                    el(
                      "div",
                      { className: "row-inline", style: { flexWrap: "nowrap" } },
                      el("span", { className: "swatch", style: { background: row.color || "var(--accent)" } }),
                      el("span", { textContent: row.name }),
                      row.is_flyer_sleeve ? el("span", { className: "pill pill-warm", textContent: "Flyer" }) : null,
                    ),
                  ),
                  el("td", { className: "num muted", "data-label": "Target %", textContent: fmtPct(tgt) }),
                  el("td", { className: "num", "data-label": "Before %", textContent: fmtPct(row.before_pct, false, 2) }),
                  el("td", { className: "num strong", "data-label": "After %", textContent: fmtPct(row.after_pct, false, 2) }),
                  el("td", {
                    className: `num ${Math.abs(delta) < 0.005 ? "muted" : delta > 0 ? "text-ok" : "text-warm"}`,
                    "data-label": "Delta",
                    textContent: Math.abs(delta) < 0.005 ? "0.00%" : fmtPct(delta, true, 2),
                  }),
                  el(
                    "td",
                    { className: "num", "data-label": "Post-Trade Drift" },
                    el("span", { className: `pill num ${driftPillCls}`, textContent: fmtPct(drift, true, 2) }),
                  ),
                );
              }),
            ),
          ),
        ),
      ),
    );
  }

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
        { className: "table-wrapper compact-table", tabIndex: 0, role: "region", "aria-label": "Indirect ETF overlap" },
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

  area.append(el("div", { className: "grid-2 grid-2-wide" }, overlapCard, stressCard));

  // Sizing Comparison Ladder
  area.append(
    el(
      "div",
      { className: "card" },
      el("h3", { textContent: "Sizing Comparison Ladder" }),
      el(
        "div",
        { className: "table-wrapper stackable compact-table", tabIndex: 0, role: "region", "aria-label": "Position sizing ladder" },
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
                el("th", { scope: "row", className: "num strong", textContent: `${fmtPct(row.pct_of_portfolio, false, 2)} Portfolio` }),
                el("td", { className: "num", "data-label": "Dollar Size", textContent: fmtUsd(row.amount_usd) }),
                el("td", { className: "num muted", "data-label": "Est. Shares", textContent: row.est_shares != null ? row.est_shares.toFixed(1) : "—" }),
                el("td", { className: "num text-danger", "data-label": "If Drops -50%", textContent: fmtUsd(row.down_50_usd, true) }),
                el("td", { className: "num text-ok", "data-label": "If Doubles (+100%)", textContent: fmtUsd(row.up_100_usd, true) }),
                el("td", { "data-label": "Policy Check" }, el("span", { className: `pill ${row.policy_status === "pass" ? "pill-ok" : "pill-danger"}`, textContent: row.policy_status === "pass" ? "Within Caps" : "Breaches Cap" })),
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
  const compareBtn = $("whatif-compare-advisor-btn");
  list.replaceChildren();
  if (!state.whatifScenarios.length) {
    card.hidden = true;
    if (compareBtn) compareBtn.hidden = true;
    return;
  }
  card.hidden = false;
  if (compareBtn) compareBtn.hidden = state.whatifScenarios.length < 1;

  const accountsById = new Map((state.overview?.accounts || []).map((a) => [a.id, a]));
  const tbody = el("tbody");

  for (const sc of state.whatifScenarios) {
    const res = sc.last_result || {};
    const rm = res.risk_metrics || {};
    const overlap = res.overlap || {};
    const stress50 = (res.stress_tests || []).find((s) => Number(s.move_pct) === -50);
    const grMeta = summarizeGuardrailsStatus(res.guardrails);
    const acctObj = res.target_account || accountsById.get(sc.target_account_id) || null;
    const acctTag = acctObj ? `${acctObj.name} (${taxBucketLabel(acctObj.tax_bucket)})` : "";

    tbody.append(
      el(
        "tr",
        {},
        el(
          "th",
          { scope: "row" },
          el("div", { className: "strong", textContent: sc.name }),
          el("div", {
            className: "muted",
            style: { fontSize: "0.76rem", fontWeight: 400 },
            textContent: `${sc.ticker} · ${whatifFundingLabel(sc.funding_source)}${acctTag ? ` · ${acctTag}` : ""}`,
          }),
        ),
        el(
          "td",
          { className: "num", "data-label": "Size ($ / %)" },
          res.trade_usd != null
            ? el(
                "div",
                {},
                el("div", { className: "strong", textContent: fmtUsd(res.trade_usd) }),
                res.trade_pct_portfolio != null
                  ? el("div", { className: "muted", style: { fontSize: "0.75rem" }, textContent: fmtPct(res.trade_pct_portfolio, false, 2) })
                  : null,
              )
            : el("span", { className: "muted", textContent: `${sc.sizing_value ?? "—"}` }),
        ),
        el(
          "td",
          { className: "num", "data-label": "Effective % (w/ ETFs)" },
          overlap.total_effective_pct != null
            ? el(
                "div",
                {},
                el("div", { className: "strong", textContent: fmtPct(overlap.total_effective_pct, false, 2) }),
                Number(overlap.indirect_etf_usd || 0) > 0
                  ? el("div", { className: "muted", style: { fontSize: "0.75rem" }, textContent: `+${fmtUsd(overlap.indirect_etf_usd)} ETFs` })
                  : null,
              )
            : el("span", { className: "muted", textContent: "—" }),
        ),
        el("td", {
          className: `num ${rm.available ? (Number(rm.portfolio_vol_delta_pct || 0) > 0.25 ? "text-warm" : "") : "muted"}`,
          "data-label": "Vol Δ",
          textContent: rm.available ? fmtPct(rm.portfolio_vol_delta_pct, true, 2) : "—",
        }),
        el("td", {
          className: "num",
          "data-label": "Corr",
          textContent: rm.correlation_to_portfolio != null ? Number(rm.correlation_to_portfolio).toFixed(2) : "—",
        }),
        el("td", {
          className: `num ${stress50 ? "text-danger strong" : "muted"}`,
          "data-label": "-50% Stress $",
          textContent: stress50 ? fmtUsd(stress50.flyer_delta_usd, true) : "—",
        }),
        el(
          "td",
          { "data-label": "Guardrails" },
          grMeta.cls ? el("span", { className: `pill ${grMeta.cls}`, textContent: grMeta.label }) : el("span", { className: "muted", textContent: grMeta.label }),
        ),
        el(
          "td",
          { className: "actions-cell", "data-label": "Actions" },
          el(
            "div",
            { className: "row-inline", style: { justifyContent: "flex-end", flexWrap: "nowrap" } },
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
              "aria-label": `Delete scenario ${sc.name}`,
              onClick: async () => {
                const backup = {
                  name: sc.name,
                  ticker: sc.ticker,
                  funding_source: sc.funding_source,
                  target_account_id: sc.target_account_id || "",
                  trim_holding_id: sc.trim_holding_id || "",
                  sizing_mode: sc.sizing_mode || "pct_portfolio",
                  sizing_value: Number(sc.sizing_value || 1.5),
                  notes: sc.notes || "",
                  last_result: sc.last_result || {},
                };
                try {
                  await api(`/api/whatif/scenarios/${sc.id}`, { method: "DELETE" });
                  await refreshWhatIfScenarios();
                  showToast(`Deleted scenario "${sc.name}"`, {
                    tone: "warm",
                    durationMs: 5000,
                    onUndo: async () => {
                      await api("/api/whatif/scenarios", { method: "POST", body: backup });
                      await refreshWhatIfScenarios();
                      showToast(`Restored scenario "${sc.name}".`, { tone: "ok" });
                    },
                  });
                } catch (err) {
                  showToast(err.message, true);
                }
              },
            }),
          ),
        ),
      ),
    );
  }

  list.append(
    el(
      "div",
      { className: "table-wrapper stackable compact-table", tabIndex: 0, role: "region", "aria-label": "Saved What-If scenarios comparison matrix" },
      el(
        "table",
        {},
        el(
          "thead",
          {},
          el(
            "tr",
            {},
            el("th", { textContent: "Scenario" }),
            el("th", { className: "num", textContent: "Size" }),
            el("th", { className: "num", textContent: "Eff. % (ETFs)" }),
            el("th", { className: "num", textContent: "Vol Δ" }),
            el("th", { className: "num", textContent: "Corr" }),
            el("th", { className: "num", textContent: "-50% Stress" }),
            el("th", { textContent: "Guardrails" }),
            el("th", { textContent: "" }),
          ),
        ),
        tbody,
      ),
    ),
  );
}

// ── AI Advisor Sidebar & 1-Click Proposals ────────────────────────────────────

function wireAdvisorSidebar() {
  advisorSplitPane = wireAdvisorSplitPane("portfolio");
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
    const ok = await confirmAction({
      title: "Delete this advisor thread?",
      body: "All messages and proposal cards in this thread will be removed permanently.",
      confirmLabel: "Delete Thread",
      danger: true,
    });
    if (!ok) return;
    try {
      const data = await api(`/api/chat/threads/${state.activeThreadId}`, { method: "DELETE" });
      state.activeThreadId = data.thread?.id || "";
      state.chatThreads = data.threads || [];
      state.chatMessages = data.messages || [];
      renderThreadSelector();
      renderChatMessages();
      showToast("Deleted thread.");
    } catch (err) {
      showToast(err.message, true);
    }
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
  const usesNativeFieldSizing = CSS.supports("field-sizing", "content");
  const autoResizeAdvisorInput = () => {
    if (usesNativeFieldSizing) return;
    advisorInput.style.height = "auto";
    advisorInput.style.height = `${Math.min(220, Math.max(76, advisorInput.scrollHeight))}px`;
  };
  if (!usesNativeFieldSizing) {
    advisorInput.addEventListener("input", autoResizeAdvisorInput);
  }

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

  // Allow pasting copied Schwab/Excel web tables OR screenshots (Ctrl/Cmd+V) directly into the AI Advisor box
  advisorInput.addEventListener("paste", async (e) => {
    // Check HTML tables BEFORE clipboard files so Excel/Sheets bitmap fallbacks don't hijack table paste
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
    setTimeout(autoResizeAdvisorInput, 0);
  });

  // Allow dragging images/notes directly onto the AI Advisor pane
  const advisorPane = $("advisor-pane");
  advisorPane.addEventListener("dragover", (e) => {
    if (e.dataTransfer?.types?.includes("Files")) {
      e.preventDefault();
      advisorPane.style.outline = "2px dashed var(--accent)";
    }
  });
  advisorPane.addEventListener("dragleave", () => {
    advisorPane.style.outline = "";
  });
  advisorPane.addEventListener("drop", async (e) => {
    advisorPane.style.outline = "";
    const files = Array.from(e.dataTransfer?.files || []);
    if (files.length) {
      e.preventDefault();
      await uploadAdvisorFiles(files);
    }
  });

  // IME-safe Enter submit (pairs isComposing with keyCode === 229 for Safari WebKit bug 165004)
  advisorInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      if (e.isComposing || e.keyCode === 229) return;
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
    if (!usesNativeFieldSizing) {
      $("advisor-input").style.height = "";
    }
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

function updateAdvisorModelSubtitle(modelName) {
  const sub = $("advisor-model-subtitle");
  if (!sub) return;
  sub.textContent = modelName ? `Sandboxed agy · ${modelName}` : "Sandboxed agy · Live context";
}

async function loadChatThread(threadId = "") {
  const targetId = threadId || state.activeThreadId;
  const qs = targetId ? `?thread_id=${encodeURIComponent(targetId)}` : "";
  const data = await api(`/api/chat/thread${qs}`);
  state.activeThreadId = data.thread?.id || "";
  state.chatThreads = data.threads || [];
  state.chatMessages = data.messages || [];
  if (data.default_model) {
    state.defaultModel = data.default_model;
    updateAdvisorModelSubtitle(state.defaultModel);
  }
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
    isActive() {
      return autoScroll;
    },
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

function parseUserMessageAttachments(rawContent) {
  const text = String(rawContent || "");
  const m = text.match(/\r?\n\r?\n_?\(Attached:\s*([^)]+)\)_?\s*$/);
  if (!m) {
    return { body: text, attachments: [] };
  }
  const body = text.slice(0, m.index).trimEnd();
  const attachments = m[1]
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
  return { body, attachments };
}

function buildUserMessageEl(rawContent) {
  const { body, attachments } = parseUserMessageAttachments(rawContent);
  const msgEl = el("div", { className: "chat-msg user" });
  if (body) {
    msgEl.append(el("div", { style: { whiteSpace: "pre-wrap", overflowX: "auto" }, textContent: body }));
  }
  if (attachments.length) {
    msgEl.append(
      el(
        "div",
        { className: "chat-user-attachments" },
        attachments.map((name) => el("span", { className: "attach-chip", textContent: `📎 ${name}` })),
      ),
    );
  }
  return msgEl;
}

function buildPendingProposalCard(count, titles) {
  const titleHint = titles.length
    ? titles.join(" · ")
    : `${Math.max(1, count)} clickable action(s) finishing up...`;
  return el(
    "div",
    { className: "proposal-card proposal-pending" },
    el(
      "div",
      { className: "proposal-pending-head" },
      el("span", { className: "pulse-dot", "aria-hidden": "true" }),
      el("strong", { textContent: "Building 1-Click Proposal" }),
    ),
    el("p", { textContent: titleHint }),
  );
}

function renderProposalPayloadPreview(prop) {
  const p = prop.payload || {};
  const ptype = prop.proposal_type;
  const rows = [];

  if (ptype === "update_targets" && Array.isArray(p.buckets)) {
    for (const b of p.buckets) {
      const parentTag = b.parent_slug ? ` ↳ ${b.parent_slug}` : "";
      const flyerTag = b.is_flyer_sleeve ? " [Flyer]" : "";
      rows.push([`${b.name || b.slug}${parentTag}${flyerTag}`, `${Number(b.target_pct || 0).toFixed(1)}%`]);
    }
  } else if (ptype === "update_policy") {
    const labelMap = {
      review_cadence: "Review Cadence",
      drift_abs_threshold_pct: "Abs Drift Band",
      drift_rel_threshold_pct: "Rel Drift Band",
      max_flyer_sleeve_pct: "Max Flyer Sleeve",
      max_single_stock_pct: "Max Single Stock",
      max_sector_pct: "Max Sector",
      default_ltcg_rate_pct: "LTCG Rate",
      default_stcg_rate_pct: "STCG Rate",
      min_trade_usd: "Min Trade",
      legacy_handling_mode: "Legacy Mode",
      whatif_basis: "What-If Basis",
      current_age: "Age",
      annual_spending_usd: "Annual Spending",
      other_annual_income_usd: "Other Income",
      ips_notes: "IPS Notes",
    };
    for (const [k, v] of Object.entries(p)) {
      if (k === "outside_assets" && Array.isArray(v)) {
        rows.push(["Outside Assets", `${v.length} item(s): ${v.map((a) => a.name).filter(Boolean).join(", ")}`]);
      } else if (v !== undefined && v !== null) {
        const display =
          k.endsWith("_pct")
            ? `${v}%`
            : k.endsWith("_usd")
              ? fmtUsd(v)
              : String(v).length > 80
                ? `${String(v).slice(0, 77)}…`
                : String(v);
        rows.push([labelMap[k] || k, display]);
      }
    }
  } else if (ptype === "classify_holding") {
    rows.push(["Security", `${p.symbol_key || ""} (${p.asset_kind || "etf"})`]);
    if (p.sector) rows.push(["Sector", p.sector]);
    if (Array.isArray(p.splits)) {
      rows.push(["Splits", p.splits.map((s) => `${s.bucket_slug || s.bucket_id} ${s.weight_pct}%`).join(" / ")]);
    }
  } else if (ptype === "create_whatif") {
    rows.push(["Ticker", String(p.ticker || "").toUpperCase()]);
    rows.push(["Size", `${p.sizing_value ?? ""} (${p.sizing_mode || "pct_portfolio"})`]);
    if (p.funding_source) rows.push(["Funding", p.funding_source]);
  } else if (ptype === "add_rebalance_action") {
    rows.push(["Trade", `${String(p.action || "buy").toUpperCase()} ${String(p.ticker || "").toUpperCase()}`]);
    rows.push(["Amount", fmtUsd(p.amount_usd)]);
    if (p.account_name || p.account_id) rows.push(["Account", p.account_name || p.account_id]);
    if (p.bucket_name) rows.push(["Bucket", p.bucket_name]);
  } else if (ptype === "update_rebalance_action") {
    rows.push(["Action ID", String(p.action_id || "")]);
    if (p.ticker) rows.push(["Ticker", String(p.ticker).toUpperCase()]);
    if (p.amount_usd != null) rows.push(["Amount", fmtUsd(p.amount_usd)]);
    if (p.action) rows.push(["Action", String(p.action).toUpperCase()]);
    if (p.is_completed != null) rows.push(["Completed", p.is_completed ? "Yes" : "No"]);
  } else if (ptype === "remove_rebalance_action") {
    const ids = [...(p.action_id ? [p.action_id] : []), ...(Array.isArray(p.action_ids) ? p.action_ids : [])];
    rows.push(["Remove Checklist Item(s)", ids.join(", ") || "1 item"]);
  }

  const wrap = el("div", { style: { display: "flex", flexDirection: "column", gap: "0.35rem" } });
  if (rows.length) {
    wrap.append(
      el(
        "div",
        { className: "proposal-preview" },
        rows.map(([k, v]) =>
          el(
            "div",
            { className: "proposal-preview-row" },
            el("span", { className: "muted", textContent: k }),
            el("strong", { className: "num", textContent: v }),
          ),
        ),
      ),
    );
  }
  wrap.append(
    el(
      "details",
      { className: "proposal-raw-details" },
      el("summary", { textContent: "Inspect full payload" }),
      el("pre", {}, el("code", { textContent: JSON.stringify(p, null, 2) })),
    ),
  );
  return wrap;
}

function renderChatMessages({ preserveScroll = false } = {}) {
  const box = $("advisor-messages");
  const prevTop = box.scrollTop;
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

  let lastAssistantIdx = -1;
  state.chatMessages.forEach((msg, i) => {
    if (msg.role === "assistant") lastAssistantIdx = i;
  });

  state.chatMessages.forEach((m, msgIdx) => {
    if (m.role === "user") {
      box.append(buildUserMessageEl(m.content));
      return;
    }

    const msgEl = el("div", { className: `chat-msg ${m.role}` });
    const steps = m.steps || [];
    const parsed = sanitizeStreamingProposals(m.content, "portfolio-proposal", { isFinal: true });

    if (steps.length > 0) {
      const det = el(
        "details",
        {},
        el("summary", {
          className: "muted",
          style: { fontSize: "0.76rem", cursor: "pointer" },
          textContent: `Verified with ${steps.length} tool step(s)`,
        }),
        el(
          "ul",
          { className: "chat-step-log" },
          steps.map((st) => el("li", { textContent: friendlyToolStep(st) })),
        ),
      );
      msgEl.append(det);
    }

    const mdWrap = el("div", { className: "chat-md" });
    renderMarkdown(mdWrap, parsed.text);
    msgEl.append(mdWrap);

    for (const rawBlock of parsed.malformedBlocks || []) {
      msgEl.append(
        el(
          "details",
          { className: "proposal-malformed" },
          el("summary", { textContent: "Unparsed proposal block (click to inspect)" }),
          el("pre", {}, el("code", { textContent: rawBlock })),
        ),
      );
    }

    const proposals = m.proposals || [];
    const pendingProps = proposals.filter((p) => p.status === "pending");
    if (pendingProps.length >= 2) {
      const applyAllBtn = el("button", {
        type: "button",
        className: "btn btn-primary btn-sm",
        textContent: `Apply All (${pendingProps.length})`,
      });
      const dismissAllBtn = el("button", {
        type: "button",
        className: "btn btn-sm",
        textContent: "Dismiss All",
      });

      applyAllBtn.addEventListener("click", async () => {
        applyAllBtn.disabled = true;
        dismissAllBtn.disabled = true;
        let appliedCount = 0;
        try {
          for (const p of pendingProps) {
            applyAllBtn.textContent = `Applying (${appliedCount + 1}/${pendingProps.length})...`;
            await api(`/api/chat/proposals/${p.id}/apply`, { method: "POST" });
            appliedCount += 1;
          }
          await Promise.all([refreshOverview(), refreshRebalancePlans(), refreshWhatIfScenarios(), loadChatThread()]);
          showToast(`Applied ${appliedCount} proposal(s).`, { tone: "ok" });
        } catch (err) {
          showToast(err.message, true);
          await Promise.all([refreshOverview(), refreshRebalancePlans(), refreshWhatIfScenarios(), loadChatThread()]);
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
          await loadChatThread();
          showToast(`Dismissed ${pendingProps.length} proposal(s).`);
        } catch (err) {
          showToast(err.message, true);
          await loadChatThread();
        }
      });

      msgEl.append(
        el(
          "div",
          { className: "proposal-bulk-bar" },
          el("strong", { textContent: `${pendingProps.length} pending proposals` }),
          el("div", { className: "row-inline" }, applyAllBtn, dismissAllBtn),
        ),
      );
    }

    for (const prop of proposals) {
      const statusPill =
        prop.status === "applied"
          ? el("span", { className: "pill pill-ok", textContent: "Applied ✓" })
          : prop.status === "dismissed"
            ? el("span", { className: "pill muted", textContent: "Dismissed" })
            : null;

      const propCard = el(
        "div",
        { className: "proposal-card" },
        el("div", { className: "row-between" }, el("strong", { textContent: prop.title }), statusPill || el("span", { className: "pill pill-info", textContent: formatProposalTypeLabel(prop.proposal_type) })),
        prop.summary ? el("p", { className: "muted", style: { fontSize: "0.82rem" }, textContent: prop.summary }) : null,
        renderProposalPayloadPreview(prop),
      );

      if (prop.status === "pending") {
        const applyBtn = el("button", {
          type: "button",
          className: "btn btn-primary btn-sm",
          textContent: "Apply Change",
        });
        const dismissBtn = el("button", {
          type: "button",
          className: "btn btn-sm",
          textContent: "Dismiss",
        });

        applyBtn.addEventListener("click", async () => {
          applyBtn.disabled = true;
          dismissBtn.disabled = true;
          applyBtn.textContent = "Applying...";
          try {
            await api(`/api/chat/proposals/${prop.id}/apply`, { method: "POST" });
            await Promise.all([refreshOverview(), refreshRebalancePlans(), refreshWhatIfScenarios(), loadChatThread()]);
            showToast(`Applied: ${prop.title}`, { tone: "ok" });
          } catch (err) {
            showToast(err.message, true);
            applyBtn.disabled = false;
            dismissBtn.disabled = false;
            applyBtn.textContent = "Apply Change";
          }
        });

        dismissBtn.addEventListener("click", async () => {
          applyBtn.disabled = true;
          dismissBtn.disabled = true;
          dismissBtn.textContent = "Dismissing...";
          try {
            await api(`/api/chat/proposals/${prop.id}/dismiss`, { method: "POST" });
            await loadChatThread();
          } catch (err) {
            showToast(err.message, true);
            applyBtn.disabled = false;
            dismissBtn.disabled = false;
            dismissBtn.textContent = "Dismiss";
          }
        });

        propCard.append(el("div", { className: "row-inline" }, applyBtn, dismissBtn));
      }
      msgEl.append(propCard);
    }

    // Chat Action Bar (§5.7): Copy reply, Retry (latest or error turn), active model pill
    const actionsLeft = el("div", { className: "row-inline" });
    const copyBtn = el("button", {
      type: "button",
      className: "chat-action-btn",
      textContent: "Copy",
      onClick: async () => {
        const ok = await copyToClipboard(parsed.text || "");
        if (ok) {
          copyBtn.textContent = "Copied ✓";
          announceToast("Copied response to clipboard", false);
          window.setTimeout(() => {
            copyBtn.textContent = "Copy";
          }, 1600);
        } else {
          showToast("Unable to copy to clipboard.", true);
        }
      },
    });
    actionsLeft.append(copyBtn);

    const canRetry = msgIdx === lastAssistantIdx || Boolean(m.isError);
    if (canRetry) {
      let prevUserText = m.retryMessage || "";
      if (!prevUserText) {
        for (let j = msgIdx - 1; j >= 0; j -= 1) {
          if (state.chatMessages[j].role === "user") {
            prevUserText = parseUserMessageAttachments(state.chatMessages[j].content).body;
            break;
          }
        }
      }
      if (prevUserText) {
        actionsLeft.append(
          el("button", {
            type: "button",
            className: "chat-action-btn",
            disabled: state.chatStreaming,
            textContent: "Retry",
            onClick: () => {
              if (!state.chatStreaming) sendAdvisorMessage(prevUserText);
            },
          }),
        );
      }
    }

    const modelLabel = m.context?.model || state.defaultModel;
    const actionsBar = el(
      "div",
      { className: "chat-actions" },
      actionsLeft,
      modelLabel ? el("span", { className: "chat-model-pill", textContent: modelLabel }) : null,
    );
    msgEl.append(actionsBar);

    box.append(msgEl);
  });
  box.scrollTop = preserveScroll ? prevTop : box.scrollHeight;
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
    ? `${message}\n\n_(Attached: ${pendingAttachments.map((a) => a.filename).join(", ")})_`
    : message;

  const box = $("advisor-messages");
  if (!state.chatMessages.length) {
    box.replaceChildren();
  }

  // Append user bubble + ONE live assistant turn bubble (never full-list replaceChildren on deltas!)
  state.chatMessages.push({ role: "user", content: userDisplay, steps: [], proposals: [] });
  box.append(buildUserMessageEl(userDisplay));

  const liveMsg = {
    role: "assistant",
    content: "",
    steps: [],
    proposals: [],
    streaming: true,
    serverProposalEvent: null,
  };
  state.chatMessages.push(liveMsg);

  const activityTextEl = el("span", { className: "chat-live-text", textContent: "Thinking in sandboxed agy..." });
  const elapsedEl = el("span", { className: "muted num", textContent: "0s" });
  const activityBar = el(
    "div",
    { className: "chat-live-activity" },
    el(
      "span",
      { className: "chat-live-main" },
      el("span", { className: "pulse-dot", "aria-hidden": "true" }),
      activityTextEl,
    ),
    elapsedEl,
  );
  const stepsSummaryEl = el("summary", {
    className: "muted",
    style: { fontSize: "0.76rem", cursor: "pointer" },
  });
  const stepsListEl = el("ul", { className: "chat-step-log" });
  const stepsDetailsEl = el("details", { hidden: true }, stepsSummaryEl, stepsListEl);
  const mdWrapEl = el("div", { className: "chat-md", hidden: true });
  const pendingWrapEl = el("div", { hidden: true });
  const liveBubbleEl = el("div", { className: "chat-msg assistant" }, activityBar, stepsDetailsEl, mdWrapEl, pendingWrapEl);
  box.append(liveBubbleEl);

  const scrollCtrl = attachScrollYieldingAutoScroll(box);
  scrollCtrl.scrollToBottomIfActive();

  let renderedStepCount = 0;
  let lastRenderedText = "";
  let lastPendingKey = "";
  let userToggledSteps = false;
  stepsSummaryEl.addEventListener("click", () => {
    userToggledSteps = true;
  });

  const renderLiveBubble = ({ elapsedSec } = {}) => {
    if (elapsedSec !== undefined) {
      elapsedEl.textContent = `${elapsedSec}s`;
    }
    const parsed = sanitizeStreamingProposals(liveMsg.content, "portfolio-proposal", { isFinal: false });
    const srvProp = liveMsg.serverProposalEvent;
    const isBuildingProposal = Boolean(
      parsed.buildingProposal || parsed.pendingProposals > 0 || srvProp?.building,
    );
    const pendingCount = Math.max(parsed.pendingProposals, Number(srvProp?.count || 0));
    const pendingTitles = Array.from(
      new Set([...(srvProp?.titles || []), ...(parsed.titles || [])].filter(Boolean)),
    );
    const hasProse = parsed.text.trim().length > 0;

    let statusLabel = "Thinking in sandboxed agy...";
    if (isBuildingProposal) {
      statusLabel = "Preparing 1-click Apply proposal...";
    } else if (hasProse) {
      statusLabel = "Writing response...";
    } else if (liveMsg.steps.length > 0) {
      statusLabel = friendlyToolStep(liveMsg.steps[liveMsg.steps.length - 1]);
    }
    activityTextEl.textContent = statusLabel;
    $("advisor-status").textContent = isBuildingProposal
      ? "Building proposal..."
      : hasProse
        ? "Writing response..."
        : statusLabel;

    if (liveMsg.steps.length > 0) {
      stepsDetailsEl.hidden = false;
      stepsSummaryEl.textContent = `Working (${liveMsg.steps.length} tool step${liveMsg.steps.length === 1 ? "" : "s"} so far)`;
      while (renderedStepCount < liveMsg.steps.length) {
        stepsListEl.append(el("li", { textContent: friendlyToolStep(liveMsg.steps[renderedStepCount]) }));
        renderedStepCount += 1;
      }
      if (!userToggledSteps) {
        stepsDetailsEl.open = !hasProse;
      }
    }

    if (hasProse && parsed.text !== lastRenderedText) {
      mdWrapEl.hidden = false;
      renderMarkdown(mdWrapEl, parsed.text);
      lastRenderedText = parsed.text;
    }

    if (isBuildingProposal) {
      const nextKey = `${pendingCount}|${pendingTitles.join("||")}`;
      if (nextKey !== lastPendingKey) {
        pendingWrapEl.hidden = false;
        pendingWrapEl.replaceChildren(buildPendingProposalCard(pendingCount, pendingTitles));
        lastPendingKey = nextKey;
      }
    } else if (lastPendingKey) {
      pendingWrapEl.hidden = true;
      pendingWrapEl.replaceChildren();
      lastPendingKey = "";
    }

    scrollCtrl.scrollToBottomIfActive();
  };

  const liveCtrl = createLiveTurnController(renderLiveBubble);
  liveCtrl.startElapsed((sec) => {
    elapsedEl.textContent = `${sec}s`;
  });

  try {
    const resp = await fetch("/api/chat/stream", {
      method: "POST",
      credentials: "same-origin",
      headers: tzHeaders({ "Content-Type": "application/json" }),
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
    let sawDone = false;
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
        if (evName === "init" && payload.model) {
          state.defaultModel = payload.model;
          updateAdvisorModelSubtitle(payload.model);
        } else if (evName === "delta") {
          liveMsg.content += payload.text || "";
          liveCtrl.scheduleRender();
        } else if (evName === "proposal_building") {
          liveMsg.serverProposalEvent = payload;
          liveCtrl.scheduleRender();
        } else if (evName === "step") {
          liveMsg.steps.push(payload.step);
          liveCtrl.scheduleRender();
        } else if (evName === "error") {
          liveMsg.errorMessage = payload.error || "Advisor error";
          showToast(liveMsg.errorMessage, true);
        } else if (evName === "done") {
          sawDone = true;
          liveCtrl.finish();
          const keepScroll = !scrollCtrl.isActive();
          scrollCtrl.detach();
          liveMsg.streaming = false;
          const data = await api(`/api/chat/thread${state.activeThreadId ? `?thread_id=${encodeURIComponent(state.activeThreadId)}` : ""}`);
          state.activeThreadId = data.thread?.id || "";
          state.chatThreads = data.threads || [];
          state.chatMessages = data.messages || [];
          if (data.default_model) {
            state.defaultModel = data.default_model;
            updateAdvisorModelSubtitle(state.defaultModel);
          }
          renderThreadSelector();
          renderChatMessages({ preserveScroll: keepScroll });
        }
      }
    }
    if (!sawDone) {
      await loadChatThread();
      if (liveMsg.errorMessage) {
        state.chatMessages.push({
          role: "assistant",
          content: `**Turn failed:** ${liveMsg.errorMessage}`,
          steps: liveMsg.steps,
          proposals: [],
          isError: true,
          retryMessage: message,
          context: { model: state.defaultModel },
        });
        renderChatMessages();
      }
    }
  } catch (err) {
    showToast(err.message, true);
    await loadChatThread();
    state.chatMessages.push({
      role: "assistant",
      content: `**Turn failed:** ${err.message}`,
      steps: liveMsg.steps,
      proposals: [],
      isError: true,
      retryMessage: message,
      context: { model: state.defaultModel },
    });
    renderChatMessages();
  } finally {
    liveCtrl.finish();
    scrollCtrl.detach();
    liveMsg.streaming = false;
    state.chatStreaming = false;
    $("chat-send-btn").disabled = false;
    $("chat-cancel-btn").hidden = true;
    $("advisor-status").textContent = "Ready";
  }
}

syncTimezoneCookie();
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible") syncTimezoneCookie();
});
bootstrap();
