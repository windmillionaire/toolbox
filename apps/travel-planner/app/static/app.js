import {
  detectClientTimezone,
  diffPlainDays,
  formatDateRange,
  formatMoney,
  formatPlainDate,
  getTripTimingStatus,
  parsePlainDate,
  syncTimezoneCookie,
} from "/static/dates.js?v=13";
import { renderMarkdown } from "/static/markdown.js?v=13";
import { invalidateMapSize } from "/static/map_view.js?v=13";
import { renderStageBoard } from "/static/boards.js?v=13";
import { renderScheduleStage } from "/static/schedule.js?v=13";
import {
  buildItineraryDigest,
  buildStarterChecklistPayload,
  copyText,
  flashCopyButtonState,
  flashTemporaryLabel,
} from "/static/travel_utils.js?v=13";

const BOOT = JSON.parse(document.getElementById("travel-boot")?.textContent || "{}");

if (BOOT.sentryDsn && window.Sentry) {
  window.Sentry.init({
    dsn: BOOT.sentryDsn,
    environment: BOOT.sentryEnvironment || "production",
    release: BOOT.sentryRelease || "travel-planner@0.1.0",
    tracesSampleRate: 0.1,
  });
}

const state = {
  me: null,
  trips: [],
  activeTripId: "",
  tripDetail: null,
  activeStage: "destinations",
  activeArtifactId: "",
  viewMode: "list",
  scheduleSubTab: "timeline",
  scheduleFilter: "all",
  scheduleMapDay: "all",
  scheduleMapShowStays: true,
  scheduleMapShowIdeas: true,
  checklistHideChecked: false,
  selectedModel: null,
  pendingAttachments: [],
  eventSource: null,
  liveTurnId: "",
  scrollController: null,
  streamingTurns: new Map(),
  completedTurnIds: new Set(),
};

const MODEL_STORAGE_KEY = "travel.selectedModel";
const EXPANDED_STORAGE_KEY = "travel.boardExpanded";

// DOM references
const authView = document.getElementById("auth-view");
const appShell = document.getElementById("app-shell");
const authError = document.getElementById("auth-error");
const googleSlot = document.getElementById("google-signin-slot");

const topbarEl = document.querySelector(".topbar");
const activeTripTitleEl = document.getElementById("active-trip-title");
const stageBar = document.getElementById("stage-bar");
const mobileStageBar = document.getElementById("mobile-stage-bar");
const offlinePlanLink = document.getElementById("offline-plan-link");
const mobileTopbarPlanLink = document.getElementById("mobile-topbar-plan-link");
const mobileOfflinePlanLink = document.getElementById("mobile-offline-plan-link");
const topbarQuotaPill = document.getElementById("topbar-quota-pill");
const adminUsageBtn = document.getElementById("admin-usage-btn");
const mobileUsageBtn = document.getElementById("mobile-usage-btn");
const userBadge = document.getElementById("user-badge");
const mobileUserBadge = document.getElementById("mobile-user-badge");

const sidebar = document.getElementById("sidebar");
const sidebarScrim = document.getElementById("sidebar-scrim");
const sidebarToggleBtn = document.getElementById("sidebar-toggle-btn");
const newTripBtn = document.getElementById("new-trip-btn");
const emptyNewTripBtn = document.getElementById("empty-new-trip-btn");
const tripListEl = document.getElementById("trip-list");
const sidebarActiveGroup = document.getElementById("sidebar-active-trip-group");
const sidebarTripName = document.getElementById("sidebar-active-trip-name");
const sidebarTripMeta = document.getElementById("sidebar-trip-meta");
const sidebarTripCost = document.getElementById("sidebar-trip-cost");
const sidebarParticipants = document.getElementById("sidebar-participants");
const editTripBtn = document.getElementById("edit-trip-btn");
const deleteTripBtn = document.getElementById("delete-trip-btn");
const sidebarArtifactList = document.getElementById("sidebar-artifact-list");
const uploadListEl = document.getElementById("upload-list");
const memberQuotaCard = document.getElementById("member-quota-card");
const memberQuotaPct = document.getElementById("member-quota-pct");
const memberQuotaFill = document.getElementById("member-quota-fill");
const memberQuotaDetail = document.getElementById("member-quota-detail");

const chatBar = document.getElementById("chat-bar");
const modelSelect = document.getElementById("model-select");
const liveSyncPill = document.getElementById("live-sync-pill");
const chatEmptyState = document.getElementById("chat-empty-state");
const emptyStateCopy = document.getElementById("empty-state-copy");
const activeSpeakerBanner = document.getElementById("active-speaker-banner");
const chatScroll = document.getElementById("chat-scroll");
const starterCards = document.getElementById("starter-cards");
const turnListEl = document.getElementById("turn-list");
const composerForm = document.getElementById("composer");
const promptInput = document.getElementById("prompt-input");
const pendingAttachEl = document.getElementById("pending-attachments");
const fileInput = document.getElementById("file-input");
const uploadStatus = document.getElementById("upload-status");
const sendBtn = document.getElementById("send-btn");
const stopBtn = document.getElementById("stop-btn");
const mobileChatCount = document.getElementById("mobile-chat-count");

const boardPaneBar = document.getElementById("board-pane-bar");
const boardPaneLabel = document.getElementById("board-pane-label");
const boardCostChip = document.getElementById("board-cost-chip");
const boardExpandBtn = document.getElementById("board-expand-btn");
const boardEmpty = document.getElementById("board-empty");
const pendingUpdatesHost = document.getElementById("pending-updates-host");
const boardPaneScroll = document.querySelector(".board-pane-scroll");
const boardContent = document.getElementById("board-content");
const workspaceEl = document.querySelector(".workspace");

function resetBoardScroll() {
  if (boardPaneScroll) boardPaneScroll.scrollTop = 0;
}

// ── 5-Second Undo Toast (§5.4) & Native Confirm Dialog (§5.3) ───────────
let _activeToastDismiss = null;
let _pendingCommitFn = null;

function flushPendingToastCommit() {
  if (typeof _pendingCommitFn === "function") {
    const fn = _pendingCommitFn;
    _pendingCommitFn = null;
    if (_activeToastDismiss) _activeToastDismiss({ commit: false });
    try {
      return Promise.resolve(fn({ keepalive: true }));
    } catch {
      return Promise.resolve();
    }
  }
  return Promise.resolve();
}
window.addEventListener("pagehide", () => { flushPendingToastCommit(); });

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

function showToast(
  message,
  { undoLabel = "Undo", onUndo = null, onCommit = null, durationMs = 5000, tone = "info" } = {},
) {
  const region = document.getElementById("toast-region");
  if (!region) return;

  const openModal = document.querySelector("dialog:modal");
  if (openModal) {
    openModal.addEventListener(
      "close",
      () => showToast(message, { undoLabel, onUndo, onCommit, durationMs, tone }),
      { once: true },
    );
    return;
  }

  if (_activeToastDismiss) _activeToastDismiss({ commit: true });

  const priorFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  const toast = document.createElement("div");
  toast.className = "toast-item";
  toast.dataset.tone = tone;
  toast.setAttribute("popover", "manual");

  const msgSpan = document.createElement("span");
  msgSpan.className = "toast-msg";
  msgSpan.textContent = message;
  toast.append(msgSpan);

  let remaining = typeof onUndo === "function" ? Math.max(durationMs, 5000) : durationMs;
  let startedAt = Date.now();
  let timer = null;
  let closed = false;
  let committedOrUndone = false;

  const runCommit = (opts = {}) => {
    if (committedOrUndone) return Promise.resolve();
    committedOrUndone = true;
    if (_pendingCommitFn === runCommit) _pendingCommitFn = null;
    if (typeof onCommit === "function") {
      return Promise.resolve(onCommit(opts)).catch((err) => {
        if (err?.message) showToast(err.message, { tone: "danger" });
      });
    }
    return Promise.resolve();
  };
  if (typeof onCommit === "function") {
    _pendingCommitFn = runCommit;
  }

  const dismiss = ({ restoreFocus = false, commit = true } = {}) => {
    if (closed) return;
    closed = true;
    window.clearTimeout(timer);
    const hadFocus = toast.contains(document.activeElement);
    try { toast.hidePopover?.(); } catch { /* ignore */ }
    toast.classList.remove(":popover-open");
    toast.remove();
    if (_activeToastDismiss === dismiss) _activeToastDismiss = null;
    if (commit) runCommit();
    if ((restoreFocus || hadFocus) && priorFocus?.isConnected) priorFocus.focus();
  };

  if (typeof onUndo === "function") {
    const undoBtn = document.createElement("button");
    undoBtn.type = "button";
    undoBtn.className = "toast-undo-btn";
    undoBtn.textContent = undoLabel;
    undoBtn.addEventListener("click", async () => {
      committedOrUndone = true;
      if (_pendingCommitFn === runCommit) _pendingCommitFn = null;
      dismiss({ restoreFocus: true, commit: false });
      await onUndo();
    });
    toast.append(undoBtn);
  }

  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.className = "toast-close-btn";
  closeBtn.setAttribute("aria-label", "Dismiss notification");
  closeBtn.textContent = "✕";
  closeBtn.addEventListener("click", () => dismiss({ restoreFocus: true, commit: true }));
  toast.append(closeBtn);

  const startTimer = () => {
    if (closed || remaining <= 0) return;
    startedAt = Date.now();
    timer = window.setTimeout(() => dismiss({ commit: true }), remaining);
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

function confirmAction({
  title = "Confirm action",
  body = "",
  confirmLabel = "Confirm",
  cancelLabel = "Cancel",
  danger = false,
} = {}) {
  const dialog = document.getElementById("confirm-dialog");
  if (!dialog) return Promise.resolve(false);

  document.getElementById("confirm-dialog-title").textContent = title;
  document.getElementById("confirm-dialog-body").textContent = body;
  const cancelBtn = document.getElementById("confirm-dialog-cancel");
  const okBtn = document.getElementById("confirm-dialog-ok");
  cancelBtn.textContent = cancelLabel;
  okBtn.textContent = confirmLabel;
  okBtn.classList.toggle("btn-danger", Boolean(danger));
  okBtn.classList.toggle("primary-btn", !danger);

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

function copyTextToClipboard(text) {
  return copyText(text);
}

// ── URL Hash Persistence (§5.5) ─────────────────────────────────────────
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

function syncUrlHash({ replace = true } = {}) {
  if (!state.activeTripId) {
    writeHashState({}, { replace: true });
    return;
  }
  const art = (state.tripDetail?.artifacts || []).find((a) => a.id === state.activeArtifactId);
  const next = {
    trip: state.activeTripId,
    stage: state.activeStage,
  };
  if (state.activeStage === "schedule") {
    if (state.scheduleSubTab && state.scheduleSubTab !== "timeline") {
      next.sub = state.scheduleSubTab;
    }
  } else if (art?.slug) {
    next.board = art.slug;
  }
  writeHashState(next, { replace });
}

function wireAnchoredPopoverFallbacks(btnId, popId, { alignEnd = false } = {}) {
  const btn = document.getElementById(btnId);
  const pop = document.getElementById(popId);
  if (!btn || !pop || pop.dataset.popWired === "1") return;
  pop.dataset.popWired = "1";

  const positionFallback = () => {
    const r = btn.getBoundingClientRect();
    const popW = Math.min(280, window.innerWidth - 16);
    const rawLeft = alignEnd ? r.right - popW : r.left;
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

function setCurrencySelectValue(sel, currencyCode) {
  if (!sel) return;
  const code = String(currencyCode || "USD").trim().toUpperCase().slice(0, 8) || "USD";
  if (!Array.from(sel.options).some((o) => o.value === code)) {
    sel.append(new Option(code, code));
  }
  sel.value = code;
}

// Safari fallback for <dialog closedby="any">
function installDialogLightDismissFallback() {
  if ("closedBy" in HTMLDialogElement.prototype) return;
  const isOutside = (event, dialog) => {
    const r = dialog.getBoundingClientRect();
    return event.clientX < r.left || event.clientX > r.right || event.clientY < r.top || event.clientY > r.bottom;
  };
  for (const dialog of document.querySelectorAll('dialog[closedby="any"]')) {
    let pressedOutside = false;
    dialog.addEventListener("pointerdown", (event) => {
      pressedOutside = isOutside(event, dialog);
    });
    dialog.addEventListener("pointerup", (event) => {
      if (pressedOutside && isOutside(event, dialog)) dialog.close("cancel");
      pressedOutside = false;
    });
  }
}

async function apiFetch(url, options = {}) {
  const headers = new Headers(options.headers || {});
  headers.set("X-Requested-With", "TravelPlanner");
  const tz = detectClientTimezone();
  if (tz && !headers.has("X-Timezone")) {
    headers.set("X-Timezone", tz);
  }
  if (options.body && !(options.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const resp = await fetch(url, { credentials: "same-origin", ...options, headers });
  if (resp.status === 401) {
    showAuthView();
    throw new Error("Sign in required.");
  }
  if (!resp.ok) {
    let detail = `Request failed (${resp.status})`;
    try {
      const data = await resp.json();
      if (data.detail) detail = data.detail;
    } catch {
      // ignore
    }
    throw new Error(detail);
  }
  return resp;
}

async function apiJson(url, options = {}) {
  const resp = await apiFetch(url, options);
  return resp.json();
}

function initSuiteSwitcherFallbacks() {
  wireAnchoredPopoverFallbacks("suite-switcher-btn", "suite-switcher-popover", { alignEnd: false });
}

function closeSuiteSwitcherPopover() {
  const pop = document.getElementById("suite-switcher-popover");
  if (!pop) return;
  if (typeof pop.hidePopover === "function") {
    try {
      if (pop.matches(":popover-open")) pop.hidePopover();
    } catch {
      // ignore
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

function renderSuiteSwitcher(suite, { allowMobileMenu = Boolean(state.me?.user) } = {}) {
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

function showAuthView(message = "") {
  closeSuiteSwitcherPopover();
  updateSuiteAccountUser("");
  closeEventSource();
  clearStreamingControllers();
  const switcherBtn = document.getElementById("suite-switcher-btn");
  if (switcherBtn) {
    switcherBtn.hidden = true;
    switcherBtn.classList.remove("suite-switcher-mobile-only");
  }
  appShell.hidden = true;
  authView.hidden = false;
  if (message) {
    authError.textContent = message;
    authError.hidden = false;
  } else {
    authError.hidden = true;
  }
  renderGoogleButton();
}

const darkSchemeMedia = window.matchMedia("(prefers-color-scheme: dark)");
let googleButtonInitialized = false;

function paintGoogleButton() {
  if (!window.google?.accounts?.id || authView.hidden) return;
  googleSlot.replaceChildren();
  window.google.accounts.id.renderButton(googleSlot, {
    theme: darkSchemeMedia.matches ? "filled_black" : "outline",
    size: "large",
    width: 280,
  });
}

darkSchemeMedia.addEventListener("change", () => {
  if (!authView.hidden) paintGoogleButton();
});

function renderGoogleButton() {
  if (!BOOT.googleClientId) {
    authError.textContent = "Google Sign-In Client ID is not configured on this server.";
    authError.hidden = false;
    return;
  }
  if (!window.google?.accounts?.id) {
    setTimeout(renderGoogleButton, 250);
    return;
  }
  if (!googleButtonInitialized) {
    window.google.accounts.id.initialize({
      client_id: BOOT.googleClientId,
      callback: async (response) => {
        try {
          authError.hidden = true;
          await apiJson("/api/auth/google", {
            method: "POST",
            body: JSON.stringify({ credential: response.credential }),
          });
          await bootstrapApp();
        } catch (err) {
          authError.textContent = err.message || "Sign-in failed.";
          authError.hidden = false;
        }
      },
    });
    googleButtonInitialized = true;
  }
  paintGoogleButton();
}

async function logout() {
  closeSuiteSwitcherPopover();
  await flushPendingToastCommit();
  try {
    await apiJson("/api/auth/logout", { method: "POST" });
  } catch {
    // ignore
  }
  // Clear cached private trip plans & offline checklist overrides on sign-out
  try {
    localStorage.removeItem("travel_offline_saved_trips_v1");
    localStorage.removeItem("travel_plan_checklist_state_v1");
    localStorage.removeItem("travel_plan_checklist_queue_v1");
    const reg = await navigator.serviceWorker?.ready;
    (reg?.active || navigator.serviceWorker?.controller)?.postMessage({ type: "CLEAR_USER_CACHES" });
  } catch {
    // ignore
  }
  state.me = null;
  state.trips = [];
  state.tripDetail = null;
  state.activeTripId = "";
  showAuthView();
}

function populateModels() {
  const models = state.me?.available_models || [];
  modelSelect.replaceChildren(new Option("Auto (by task)", ""));
  for (const m of models) {
    modelSelect.append(new Option(m.label, m.id));
  }
  const validIds = new Set(["", ...models.map((m) => m.id)]);
  try {
    const saved = localStorage.getItem(MODEL_STORAGE_KEY);
    if (saved !== null && validIds.has(saved)) {
      state.selectedModel = saved;
      modelSelect.value = saved;
    } else if (state.selectedModel !== null && validIds.has(state.selectedModel)) {
      modelSelect.value = state.selectedModel;
    }
  } catch {
    if (state.selectedModel !== null && validIds.has(state.selectedModel)) {
      modelSelect.value = state.selectedModel;
    }
  }
}

function modelLabelFor(modelId) {
  if (!modelId) return "";
  const hit = (state.me?.available_models || []).find((m) => m.id === modelId);
  return hit ? hit.label : modelId;
}

function formatCompactTokens(n) {
  const v = Number(n || 0);
  if (v >= 1_000_000) return `${(v / 1_000_000).toFixed(1)}M`;
  if (v >= 1_000) return `${Math.round(v / 1_000)}k`;
  return String(v);
}

function renderMemberQuota() {
  if (!memberQuotaCard || !topbarQuotaPill) return;
  const me = state.me;
  if (!me || me.user?.role === "admin") {
    memberQuotaCard.hidden = true;
    topbarQuotaPill.hidden = true;
    return;
  }
  const usage = me.usage || {};
  const lim = me.limits || {};
  const usedTokens = Number(usage.input_tokens || 0) + Number(usage.output_tokens || 0);
  const usedUsd = Number(usage.estimated_cost_usd || 0);
  const usdCap = Number(lim.member_monthly_usd_limit || 0);
  const tokCap = Number(lim.member_monthly_token_limit || me.monthly_limit || 0);

  let pct = 0;
  let detailText = "";
  let topbarText = "";
  if (usdCap > 0) {
    pct = Math.min(100, Math.round((usedUsd / usdCap) * 100));
    detailText = `$${usedUsd.toFixed(2)} / $${usdCap.toFixed(2)} this month (${formatCompactTokens(usedTokens)} tok)`;
    topbarText = `Quota $${usedUsd.toFixed(2)}/$${usdCap.toFixed(2)}`;
  } else if (tokCap > 0) {
    pct = Math.min(100, Math.round((usedTokens / tokCap) * 100));
    detailText = `${formatCompactTokens(usedTokens)} / ${formatCompactTokens(tokCap)} tokens this month`;
    topbarText = `Quota ${pct}%`;
  } else {
    detailText = `${formatCompactTokens(usedTokens)} tokens · $${usedUsd.toFixed(2)} this month`;
  }

  const tone = pct >= 95 ? "danger" : (pct >= 80 ? "warm" : "");
  memberQuotaPct.textContent = (usdCap > 0 || tokCap > 0) ? `${pct}%` : `${usage.turns || 0} turns`;
  memberQuotaFill.style.width = `${(usdCap > 0 || tokCap > 0) ? pct : 0}%`;
  memberQuotaFill.className = `quota-bar-fill ${tone}`.trim();
  memberQuotaDetail.textContent = detailText;
  memberQuotaCard.hidden = false;

  if (topbarText) {
    topbarQuotaPill.textContent = topbarText;
    topbarQuotaPill.className = `tag-chip num ${tone}`.trim();
    topbarQuotaPill.title = detailText;
    topbarQuotaPill.hidden = false;
  } else {
    topbarQuotaPill.hidden = true;
  }
}

async function refreshMemberQuota() {
  if (!state.me || state.me.user?.role === "admin") return;
  try {
    const fresh = await apiJson("/api/me");
    state.me.usage = fresh.usage;
    state.me.limits = fresh.limits;
    state.me.monthly_limit = fresh.monthly_limit;
    renderMemberQuota();
  } catch {
    // ignore background refresh error
  }
}

async function bootstrapApp() {
  try {
    state.me = await apiJson("/api/me");
  } catch {
    showAuthView();
    return;
  }
  authView.hidden = true;
  appShell.hidden = false;

  const u = state.me.user;
  const isAdmin = u.role === "admin";
  const badgeText = `${u.name || u.email} (${u.role})`;
  userBadge.textContent = badgeText;
  mobileUserBadge.textContent = badgeText;
  updateSuiteAccountUser(u.email || u.name);
  adminUsageBtn.hidden = !isAdmin;
  mobileUsageBtn.hidden = !isAdmin;
  newTripBtn.hidden = !isAdmin;
  emptyNewTripBtn.hidden = !isAdmin;
  editTripBtn.hidden = !isAdmin;
  deleteTripBtn.hidden = !isAdmin;
  if (!isAdmin) {
    emptyStateCopy.textContent = "Trips your admin invites you to will appear in the sidebar. Select one to explore, chat, comment, and approve options together.";
  }

  renderSuiteSwitcher(state.me.suite);
  renderMemberQuota();
  populateModels();
  await loadTrips();

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => {});
  }
}

async function loadTrips(selectId = "") {
  const data = await apiJson("/api/trips");
  state.trips = data.trips || [];
  renderTripList();

  const hash = readHashState();
  const hashTrip = hash.trip && state.trips.some((t) => t.id === hash.trip) ? hash.trip : "";
  const targetId = selectId || state.activeTripId || hashTrip || state.trips[0]?.id || "";
  if (targetId && state.trips.some((t) => t.id === targetId)) {
    const useHash = !selectId && !state.activeTripId && Boolean(hashTrip);
    await selectTrip(targetId, { fromHash: useHash ? hash : null, pushHash: false });
  } else {
    state.activeTripId = "";
    state.tripDetail = null;
    closeEventSource();
    renderActiveTrip();
    syncUrlHash({ replace: true });
  }
}

function renderTripList() {
  tripListEl.replaceChildren();
  if (!state.trips.length) {
    const li = document.createElement("li");
    li.className = "muted-small";
    li.textContent = state.me?.user?.role === "admin" ? "No trips yet. Click '+ New Trip'." : "No trips shared with you yet.";
    tripListEl.append(li);
    return;
  }
  for (const t of state.trips) {
    const li = document.createElement("li");
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `trip-item-btn ${t.id === state.activeTripId ? "active" : ""}`;
    const title = document.createElement("strong");
    title.textContent = t.title;
    const previewLegs = t.legs_preview || [];
    const legsTxt = previewLegs.map((l) => l.name).filter(Boolean).join(" → ");
    const sub = document.createElement("span");
    sub.className = "trip-item-sub";
    sub.textContent = legsTxt || `Stage: ${t.current_stage}`;
    btn.append(title, sub);

    const firstStart = previewLegs.find((l) => l.start_date)?.start_date || "";
    const lastEnd = [...previewLegs].reverse().find((l) => l.end_date)?.end_date || "";
    const dateRange = formatDateRange(firstStart, lastEnd);
    const timing = getTripTimingStatus({ legs: previewLegs });
    if (dateRange || timing) {
      const datesRow = document.createElement("span");
      datesRow.className = "trip-item-dates-row";
      if (dateRange) {
        const dSpan = document.createElement("span");
        dSpan.className = "trip-item-sub num";
        dSpan.textContent = dateRange;
        datesRow.append(dSpan);
      }
      if (timing) {
        const pill = document.createElement("span");
        pill.className = `trip-countdown-pill num ${timing.mode}`;
        pill.textContent = timing.label;
        datesRow.append(pill);
      }
      btn.append(datesRow);
    }

    btn.addEventListener("click", () => {
      closeDrawer();
      selectTrip(t.id, { pushHash: true });
    });
    li.append(btn);
    tripListEl.append(li);
  }
}

const VALID_STAGES = new Set(["destinations", "flights", "accommodations", "schedule"]);

async function selectTrip(tripId, { fromHash = null, pushHash = false } = {}) {
  await flushPendingToastCommit();
  state.activeTripId = tripId;
  state.pendingAttachments = [];
  clearStreamingControllers();
  state.completedTurnIds.clear();
  renderTripList();
  try {
    state.tripDetail = await apiJson(`/api/trips/${encodeURIComponent(tripId)}`);
  } catch (err) {
    showToast(err.message);
    return;
  }
  const hashStage = fromHash?.stage && VALID_STAGES.has(fromHash.stage) ? fromHash.stage : "";
  state.activeStage = hashStage || state.tripDetail.trip.current_stage || "destinations";
  state.activeArtifactId = "";
  state.viewMode = "list";
  state.scheduleSubTab = "timeline";
  state.scheduleFilter = "all";
  state.scheduleMapDay = "all";
  state.checklistHideChecked = false;

  if (fromHash?.board) {
    const matchedArt = (state.tripDetail.artifacts || []).find(
      (a) => a.slug === fromHash.board || a.id === fromHash.board,
    );
    if (matchedArt) {
      state.activeArtifactId = matchedArt.id;
      if (!hashStage) state.activeStage = matchedArt.stage;
      if (matchedArt.stage === "schedule") state.scheduleSubTab = `art:${matchedArt.id}`;
    }
  }
  if (state.activeStage === "schedule" && fromHash?.sub) {
    if (["timeline", "ideas", "map"].includes(fromHash.sub) || fromHash.sub.startsWith("art:")) {
      state.scheduleSubTab = fromHash.sub;
      if (fromHash.sub.startsWith("art:")) state.activeArtifactId = fromHash.sub.slice(4);
    }
  }

  connectEventSource(tripId);
  renderActiveTrip();
  resetBoardScroll();
  syncUrlHash({ replace: !pushHash });
}

async function applyHashState() {
  if (!state.me || !state.trips.length) return;
  const hash = readHashState();
  if (hash.trip && hash.trip !== state.activeTripId && state.trips.some((t) => t.id === hash.trip)) {
    await selectTrip(hash.trip, { fromHash: hash, pushHash: false });
    return;
  }
  if (!state.tripDetail) return;
  let changed = false;
  const nextStage = (hash.stage && VALID_STAGES.has(hash.stage))
    ? hash.stage
    : (state.tripDetail.trip?.current_stage || "destinations");
  if (nextStage !== state.activeStage) {
    state.activeStage = nextStage;
    state.viewMode = "list";
    changed = true;
  }
  if (state.activeStage === "schedule") {
    const rawSub = hash.sub || "";
    const validSub = ["timeline", "ideas", "map"].includes(rawSub) || rawSub.startsWith("art:");
    const nextSub = validSub ? rawSub : "timeline";
    if (nextSub !== state.scheduleSubTab) {
      state.scheduleSubTab = nextSub;
      changed = true;
    }
    const nextArtId = nextSub.startsWith("art:") ? nextSub.slice(4) : "";
    if (nextArtId !== state.activeArtifactId) {
      state.activeArtifactId = nextArtId;
      changed = true;
    }
  } else {
    const stageArts = (state.tripDetail.artifacts || []).filter((a) => a.stage === state.activeStage);
    const matched = hash.board
      ? stageArts.find((a) => a.slug === hash.board || a.id === hash.board)
      : null;
    const nextArtId = matched ? matched.id : (stageArts[0]?.id || "");
    if (nextArtId !== state.activeArtifactId) {
      state.activeArtifactId = nextArtId;
      changed = true;
    }
  }
  if (changed) {
    renderStageBar();
    renderSidebarArtifacts();
    renderBoardPane();
  }
}

function closeEventSource() {
  if (state.eventSource) {
    state.eventSource.close();
    state.eventSource = null;
  }
}

function connectEventSource(tripId) {
  closeEventSource();
  const es = new EventSource(`/api/trips/${encodeURIComponent(tripId)}/events`);
  state.eventSource = es;

  es.addEventListener("connected", () => {
    liveSyncPill.textContent = "Live";
    liveSyncPill.classList.remove("reconnecting");
  });

  es.onerror = () => {
    liveSyncPill.textContent = "Reconnecting…";
    liveSyncPill.classList.add("reconnecting");
  };

  es.addEventListener("access_revoked", () => {
    showToast("Your access to this trip was updated.");
    closeEventSource();
    loadTrips();
  });

  es.addEventListener("trip_updated", (ev) => {
    if (!state.tripDetail) return;
    const { trip } = JSON.parse(ev.data);
    state.tripDetail.trip = trip;
    const idx = state.trips.findIndex((t) => t.id === trip.id);
    if (idx >= 0) state.trips[idx] = trip;
    renderTripList();
    renderTripHeaderAndSidebar();
  });

  es.addEventListener("artifact_updated", (ev) => {
    if (!state.tripDetail) return;
    const { artifact } = JSON.parse(ev.data);
    const list = state.tripDetail.artifacts || [];
    const idx = list.findIndex((a) => a.id === artifact.id);
    if (idx >= 0) list[idx] = artifact;
    else list.unshift(artifact);
    renderSidebarArtifacts();
    renderBoardPane();
  });

  es.addEventListener("artifact_deleted", (ev) => {
    if (!state.tripDetail) return;
    const { artifact_id } = JSON.parse(ev.data);
    state.tripDetail.artifacts = (state.tripDetail.artifacts || []).filter((a) => a.id !== artifact_id);
    if (state.activeArtifactId === artifact_id) state.activeArtifactId = "";
    renderSidebarArtifacts();
    renderBoardPane();
  });

  es.addEventListener("comment_added", (ev) => {
    if (!state.tripDetail) return;
    const { artifact_id, comment } = JSON.parse(ev.data);
    const art = (state.tripDetail.artifacts || []).find((a) => a.id === artifact_id);
    if (art && !(art.comments || []).some((c) => c.id === comment.id)) {
      art.comments.push(comment);
      renderBoardPane();
    }
  });

  es.addEventListener("comment_deleted", (ev) => {
    if (!state.tripDetail) return;
    const { artifact_id, comment_id } = JSON.parse(ev.data);
    const art = (state.tripDetail.artifacts || []).find((a) => a.id === artifact_id);
    if (art) {
      art.comments = (art.comments || []).filter((c) => c.id !== comment_id);
      renderBoardPane();
    }
  });

  es.addEventListener("approval_toggled", (ev) => {
    if (!state.tripDetail) return;
    const { artifact_id, approvals } = JSON.parse(ev.data);
    const art = (state.tripDetail.artifacts || []).find((a) => a.id === artifact_id);
    if (art) {
      art.approvals = approvals;
      renderBoardPane();
    }
  });

  es.addEventListener("decision_updated", (ev) => {
    if (!state.tripDetail) return;
    applyScheduleBundle(JSON.parse(ev.data));
  });

  es.addEventListener("schedule_updated", (ev) => {
    if (!state.tripDetail) return;
    applyScheduleBundle(JSON.parse(ev.data));
  });

  es.addEventListener("pending_updates_changed", (ev) => {
    if (!state.tripDetail) return;
    state.tripDetail.pending_plan_updates = JSON.parse(ev.data).pending_plan_updates || [];
    renderPendingUpdates();
  });

  es.addEventListener("uploads_updated", (ev) => {
    if (!state.tripDetail) return;
    state.tripDetail.uploads = JSON.parse(ev.data).uploads || [];
    renderUploads();
  });

  // Live streaming of another participant's AI turn
  es.addEventListener("turn_started", (ev) => {
    const payload = JSON.parse(ev.data);
    if (state.streamingTurns.has(payload.turn_id)) return;
    handleTurnStarted(payload, { isMine: false });
  });
  es.addEventListener("turn_delta", (ev) => {
    const payload = JSON.parse(ev.data);
    if (payload.turn_id === state.liveTurnId) return;
    handleTurnDelta(payload);
  });
  es.addEventListener("turn_step", (ev) => {
    const payload = JSON.parse(ev.data);
    if (payload.turn_id === state.liveTurnId) return;
    handleTurnStep(payload);
  });
  es.addEventListener("turn_done", (ev) => {
    const payload = JSON.parse(ev.data);
    if (payload.turn_id === state.liveTurnId) return;
    handleTurnDone(payload);
  });
}

function applyScheduleBundle(bundle) {
  if (!state.tripDetail) return;
  if (bundle.legs) {
    state.tripDetail.legs = bundle.legs;
    const tripEntry = state.trips.find((t) => t.id === state.activeTripId);
    if (tripEntry) {
      tripEntry.legs_preview = bundle.legs;
      renderTripList();
    }
  }
  if (bundle.decisions) state.tripDetail.decisions = bundle.decisions;
  if (bundle.schedule_items) state.tripDetail.schedule_items = bundle.schedule_items;
  if (bundle.days) state.tripDetail.days = bundle.days;
  if (bundle.ideas_pool) state.tripDetail.ideas_pool = bundle.ideas_pool;
  if (bundle.cost_rollup) state.tripDetail.cost_rollup = bundle.cost_rollup;
  renderTripHeaderAndSidebar();
  renderStageBar();
  renderBoardPane();
}

function setBoardExpanded(expanded, { persist = true } = {}) {
  const next = Boolean(expanded);
  appShell.classList.toggle("board-expanded", next);
  boardExpandBtn.textContent = next ? "Split view" : "Expand";
  boardExpandBtn.setAttribute("aria-pressed", String(next));
  if (persist) {
    try {
      localStorage.setItem(EXPANDED_STORAGE_KEY, next ? "1" : "0");
    } catch {
      // ignore
    }
  }
  invalidateMapSize();
}

function renderActiveTrip() {
  const detail = state.tripDetail;
  if (!detail) {
    setBoardExpanded(false, { persist: false });
    topbarEl?.classList.remove("has-active-trip");
    activeTripTitleEl.textContent = "";
    stageBar.hidden = true;
    mobileStageBar.hidden = true;
    sidebarActiveGroup.hidden = true;
    chatBar.hidden = true;
    chatScroll.hidden = true;
    composerForm.hidden = true;
    chatEmptyState.hidden = false;
    boardPaneBar.hidden = true;
    boardEmpty.hidden = false;
    pendingUpdatesHost.hidden = true;
    pendingUpdatesHost.replaceChildren();
    boardContent.hidden = true;
    offlinePlanLink.href = "/plan";
    if (mobileTopbarPlanLink) mobileTopbarPlanLink.href = "/plan";
    mobileOfflinePlanLink.href = "/plan";
    return;
  }

  try {
    setBoardExpanded(localStorage.getItem(EXPANDED_STORAGE_KEY) === "1", { persist: false });
  } catch {
    setBoardExpanded(false, { persist: false });
  }

  topbarEl?.classList.add("has-active-trip");
  stageBar.hidden = false;
  mobileStageBar.hidden = false;
  sidebarActiveGroup.hidden = false;
  chatBar.hidden = false;
  chatScroll.hidden = false;
  composerForm.hidden = false;
  chatEmptyState.hidden = true;
  boardPaneBar.hidden = false;
  boardEmpty.hidden = true;
  boardContent.hidden = false;

  const planUrl = `/plan/${encodeURIComponent(detail.trip.id)}`;
  offlinePlanLink.href = planUrl;
  if (mobileTopbarPlanLink) mobileTopbarPlanLink.href = planUrl;
  mobileOfflinePlanLink.href = planUrl;

  if (state.selectedModel !== null) {
    modelSelect.value = state.selectedModel;
  } else {
    modelSelect.value = detail.trip.model || "";
  }

  renderTripHeaderAndSidebar();
  renderStageBar();
  renderTurns();
  renderPendingAttachments();
  renderPendingUpdates();
  renderBoardPane();
  updateRunningState(detail.active_turn);
}

const STAGE_BADGE_LABELS = {
  destinations: "Destination",
  flights: "Flight / Transit",
  accommodations: "Stay",
  schedule: "Schedule",
};

function renderPendingUpdates() {
  pendingUpdatesHost.replaceChildren();
  const detail = state.tripDetail;
  const list = detail?.pending_plan_updates || [];
  if (!detail || !list.length) {
    pendingUpdatesHost.hidden = true;
    return;
  }
  const isAdmin = state.me?.user?.role === "admin";
  const tid = detail.trip.id;

  for (const upd of list) {
    const card = document.createElement("section");
    card.className = "pending-update-card";

    const head = document.createElement("div");
    head.className = "pending-update-head";

    const titleWrap = document.createElement("div");
    const kicker = document.createElement("span");
    kicker.className = "kicker";
    kicker.textContent = "Pending Confirmed Plan Update";
    const h3 = document.createElement("h3");
    h3.textContent = upd.summary || "Proposed trip plan update";
    const sub = document.createElement("div");
    sub.className = "muted-small";
    sub.textContent = `Proposed by ${upd.proposed_by_name || upd.proposed_by_email}`;
    titleWrap.append(kicker, h3, sub);

    const actions = document.createElement("div");
    actions.className = "pending-update-actions";
    if (isAdmin) {
      const approveBtn = document.createElement("button");
      approveBtn.type = "button";
      approveBtn.className = "primary-btn small";
      approveBtn.textContent = "✓ Approve & Apply";
      approveBtn.addEventListener("click", async () => {
        approveBtn.disabled = true;
        try {
          const res = await apiJson(
            `/api/trips/${encodeURIComponent(tid)}/pending-updates/${encodeURIComponent(upd.id)}/approve`,
            { method: "POST" },
          );
          state.tripDetail.pending_plan_updates = res.pending_plan_updates || [];
          if (res.trip) state.tripDetail.trip = res.trip;
          applyScheduleBundle(res);
          if (res.applied?.current_stage) {
            state.activeStage = res.applied.current_stage;
            renderStageBar();
            renderBoardPane();
          }
          renderPendingUpdates();
          showToast(`Applied: ${res.applied?.summary || "trip update"}`);
        } catch (err) {
          approveBtn.disabled = false;
          showToast(err.message);
        }
      });

      const dismissBtn = document.createElement("button");
      dismissBtn.type = "button";
      dismissBtn.className = "ghost-btn small";
      dismissBtn.textContent = "Dismiss";
      dismissBtn.addEventListener("click", async () => {
        dismissBtn.disabled = true;
        try {
          const res = await apiJson(
            `/api/trips/${encodeURIComponent(tid)}/pending-updates/${encodeURIComponent(upd.id)}/dismiss`,
            { method: "POST" },
          );
          state.tripDetail.pending_plan_updates = res.pending_plan_updates || [];
          renderPendingUpdates();
          showToast("Pending update dismissed.");
        } catch (err) {
          dismissBtn.disabled = false;
          showToast(err.message);
        }
      });
      actions.append(approveBtn, dismissBtn);
    } else {
      const pill = document.createElement("span");
      pill.className = "tag-chip warm";
      pill.textContent = "Pending Admin Approval";
      actions.append(pill);
    }
    head.append(titleWrap, actions);
    card.append(head);

    const itemsUl = document.createElement("ul");
    itemsUl.className = "pending-update-list";
    const p = upd.payload || {};

    for (const leg of p.legs || []) {
      const li = document.createElement("li");
      const badge = document.createElement("span");
      badge.className = "mini-chip";
      badge.textContent = "Stop";
      const dates = leg.start_date
        ? ` · ${formatDateRange(leg.start_date, leg.end_date)}`
        : leg.nights
          ? ` · ${leg.nights}n`
          : "";
      li.append(badge, document.createTextNode(` ${leg.name}${dates}${leg.notes ? ` — ${leg.notes}` : ""}`));
      itemsUl.append(li);
    }

    for (const dec of p.decisions || []) {
      const li = document.createElement("li");
      const badge = document.createElement("span");
      badge.className = "mini-chip";
      badge.textContent = STAGE_BADGE_LABELS[dec.stage] || dec.stage;
      const bits = [dec.title];
      if (dec.confirmation_code) bits.push(`Conf: ${dec.confirmation_code}`);
      if (dec.summary) bits.push(dec.summary);
      li.append(badge, document.createTextNode(` ${bits.join(" · ")}`));
      if (dec.attachment_filename) {
        const a = document.createElement("a");
        a.className = "tag-chip";
        a.href = `/api/trips/${encodeURIComponent(tid)}/uploads/${encodeURIComponent(dec.attachment_filename)}`;
        a.target = "_blank";
        a.textContent = `📎 ${dec.attachment_filename}`;
        li.append(document.createTextNode(" "), a);
      }
      itemsUl.append(li);
    }

    for (const it of p.schedule_items || []) {
      const li = document.createElement("li");
      const badge = document.createElement("span");
      badge.className = "mini-chip";
      badge.textContent = it.day_date ? formatPlainDate(it.day_date) : "Schedule";
      const bits = [it.title];
      if (it.start_time) bits.push(it.start_time);
      if (it.confirmation_code) bits.push(`Conf: ${it.confirmation_code}`);
      li.append(badge, document.createTextNode(` ${bits.join(" · ")}`));
      itemsUl.append(li);
    }

    if (itemsUl.childElementCount) card.append(itemsUl);
    pendingUpdatesHost.append(card);
  }
  pendingUpdatesHost.hidden = false;
}

function renderTripCostSummary() {
  const rollup = state.tripDetail?.cost_rollup || {};
  const entries = Object.entries(rollup).filter(([, totals]) => Number(totals?.total || 0) > 0);
  if (sidebarTripCost) {
    sidebarTripCost.replaceChildren();
    for (const [cur, totals] of entries) {
      const chip = document.createElement("span");
      chip.className = "mini-chip num";
      chip.textContent = `Est. ${formatMoney(totals.total, cur)}`;
      chip.title = `Flights ${formatMoney(totals.flights, cur) || 0} · Stays ${formatMoney(totals.accommodations, cur) || 0} · Activities ${formatMoney(totals.activities, cur) || 0}`;
      sidebarTripCost.append(chip);
    }
    sidebarTripCost.hidden = entries.length === 0;
  }
  if (boardCostChip) {
    if (!entries.length) {
      boardCostChip.hidden = true;
      boardCostChip.textContent = "";
    } else {
      boardCostChip.textContent = `Est. ${entries.map(([cur, totals]) => formatMoney(totals.total, cur)).join(" + ")}`;
      boardCostChip.title = entries
        .map(([cur, totals]) => `${cur}: Flights ${formatMoney(totals.flights, cur) || 0} · Stays ${formatMoney(totals.accommodations, cur) || 0} · Activities ${formatMoney(totals.activities, cur) || 0}`)
        .join(" | ");
      boardCostChip.hidden = false;
    }
  }
}

function renderTripHeaderAndSidebar() {
  const trip = state.tripDetail?.trip;
  if (!trip) return;
  activeTripTitleEl.textContent = trip.title;
  sidebarTripName.textContent = trip.title;
  const legs = state.tripDetail?.legs || [];
  const days = state.tripDetail?.days || [];
  const firstStart = legs.find((l) => l.start_date)?.start_date || days.find((d) => d.day_date)?.day_date || "";
  const lastEnd = [...legs].reverse().find((l) => l.end_date)?.end_date || [...days].reverse().find((d) => d.day_date)?.day_date || "";
  const dateRange = formatDateRange(firstStart, lastEnd);
  const timing = getTripTimingStatus({ days, legs });
  sidebarTripMeta.textContent = [
    dateRange,
    timing ? timing.longLabel : "",
    trip.home_origin ? `From ${trip.home_origin}` : "",
    trip.budget_notes,
  ].filter(Boolean).join(" · ");
  renderTripCostSummary();

  sidebarParticipants.replaceChildren();
  for (const m of trip.members || []) {
    const chip = document.createElement("span");
    chip.className = "mini-chip";
    chip.textContent = m.name || m.email;
    chip.title = m.email;
    sidebarParticipants.append(chip);
  }
  if (!(trip.members || []).length) {
    const chip = document.createElement("span");
    chip.className = "muted-small";
    chip.textContent = "Admin only (no members invited yet)";
    sidebarParticipants.append(chip);
  }

  renderSidebarArtifacts();
  renderUploads();
}

function renderStageBar() {
  const detail = state.tripDetail;
  if (!detail) return;
  const decidedStages = new Set((detail.decisions || []).map((d) => d.stage));
  const hasSchedule = (detail.schedule_items || []).some((it) => it.day_date || it.day_index !== null);

  for (const btn of document.querySelectorAll(".stage-pill")) {
    const st = btn.dataset.stage;
    btn.classList.toggle("active", st === state.activeStage);
    const isDecided = st === "schedule" ? hasSchedule : decidedStages.has(st);
    btn.classList.toggle("decided", isDecided);
    const statusEl = btn.querySelector(`[data-stage-status="${st}"]`);
    if (statusEl) {
      statusEl.textContent = isDecided ? "✓" : "";
    }
  }
}

function renderSidebarArtifacts() {
  sidebarArtifactList.replaceChildren();
  const arts = state.tripDetail?.artifacts || [];
  if (!arts.length) {
    const li = document.createElement("li");
    li.className = "muted-small";
    li.textContent = "No boards yet";
    sidebarArtifactList.append(li);
    return;
  }
  for (const a of arts) {
    const li = document.createElement("li");
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `sidebar-art-btn ${a.id === state.activeArtifactId ? "active" : ""}`;
    const strong = document.createElement("strong");
    strong.textContent = a.title;
    const sub = document.createElement("span");
    sub.className = "trip-item-sub";
    sub.textContent = `${a.stage} · v${a.version}`;
    btn.append(strong, sub);
    btn.addEventListener("click", () => {
      state.activeStage = a.stage;
      state.activeArtifactId = a.id;
      if (a.stage === "schedule") state.scheduleSubTab = `art:${a.id}`;
      closeDrawer();
      setMobilePanel("board");
      renderStageBar();
      renderSidebarArtifacts();
      renderBoardPane();
      resetBoardScroll();
      syncUrlHash({ replace: false });
    });
    li.append(btn);
    sidebarArtifactList.append(li);
  }
}

function fileTypeBadgeText(filename, mimeType = "") {
  const mime = String(mimeType || "").toLowerCase();
  if (mime === "application/pdf") return "PDF";
  if (mime.startsWith("image/")) return "IMG";
  if (mime === "text/calendar") return "ICS";
  const ext = String(filename || "").split(".").pop()?.toUpperCase().replace(/[^A-Z0-9]/g, "") || "";
  if (ext && ext.length <= 4) return ext;
  return "FILE";
}

function renderUploads() {
  uploadListEl.replaceChildren();
  const uploads = state.tripDetail?.uploads || [];
  if (!uploads.length) {
    const li = document.createElement("li");
    li.className = "muted-small";
    li.textContent = "No files yet — drop images or PDFs here";
    uploadListEl.append(li);
    return;
  }
  for (const u of uploads) {
    const li = document.createElement("li");
    li.className = "upload-row";
    const fileUrl = `/api/trips/${encodeURIComponent(state.activeTripId)}/uploads/${encodeURIComponent(u.filename)}`;
    if (u.mime_type?.startsWith("image/")) {
      const thumb = document.createElement("img");
      thumb.className = "upload-thumb";
      thumb.src = fileUrl;
      thumb.alt = "";
      thumb.loading = "lazy";
      li.append(thumb);
    } else {
      const badge = document.createElement("span");
      badge.className = "file-type-badge";
      badge.textContent = fileTypeBadgeText(u.original_name || u.filename, u.mime_type);
      li.append(badge);
    }

    const a = document.createElement("a");
    a.className = "upload-name";
    a.href = fileUrl;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    a.textContent = u.original_name || u.filename;
    a.title = `${u.original_name} (${Math.round(u.size_bytes / 1024)} KB)`;

    const offlineBtn = document.createElement("button");
    offlineBtn.type = "button";
    offlineBtn.className = `upload-offline-btn ${u.offline_include ? "is-saved" : ""}`;
    offlineBtn.textContent = u.offline_include ? "Saved Offline ✓" : "Save Offline";
    offlineBtn.setAttribute("aria-pressed", String(Boolean(u.offline_include)));
    offlineBtn.title = u.offline_include
      ? "Included in offline /plan cache (click to remove)"
      : "Include this file in offline /plan cache";
    offlineBtn.addEventListener("click", async () => {
      try {
        await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/uploads/${encodeURIComponent(u.id)}`, {
          method: "PATCH",
          body: JSON.stringify({ offline_include: !u.offline_include }),
        });
      } catch (err) {
        showToast(err.message);
      }
    });

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "text-btn";
    delBtn.textContent = "✕";
    delBtn.title = "Delete file";
    delBtn.setAttribute("aria-label", `Delete ${u.original_name || u.filename}`);
    delBtn.addEventListener("click", () => {
      const tripIdSnapshot = state.activeTripId;
      const prevUploads = [...(state.tripDetail?.uploads || [])];
      state.tripDetail.uploads = prevUploads.filter((x) => x.id !== u.id);
      renderUploads();
      showToast(`Deleted "${u.original_name || u.filename}"`, {
        tone: "warm",
        onUndo: () => {
          if (state.activeTripId === tripIdSnapshot && state.tripDetail) {
            state.tripDetail.uploads = prevUploads;
            renderUploads();
          }
        },
        onCommit: async ({ keepalive = false } = {}) => {
          await apiFetch(`/api/trips/${encodeURIComponent(tripIdSnapshot)}/uploads/${encodeURIComponent(u.id)}`, {
            method: "DELETE",
            keepalive,
          });
        },
      });
    });

    li.append(a, offlineBtn, delBtn);
    uploadListEl.append(li);
  }
}

const GUARDED_FENCE_TAGS = ["plan_updates", "travel-proposal", "artifact", "json"];
const TRAVEL_JSON_KEY_RE = /"(?:template_type|schedule_items|booking_status|plan_updates|decisions|confirmed_plans|day_plan_proposal)"/i;

function sanitizeTravelStreamMarkdown(rawText, { isFinal = false } = {}) {
  const src = String(rawText || "");
  const collapsedBlocks = [];
  let buildingStructured = false;

  const completeRe = /```(plan_updates|travel-proposal|artifact|json)(?:[ \t]*(?:\r?\n|\{))[\s\S]*?```/gi;
  let cleaned = src.replace(completeRe, (match, tagRaw) => {
    const tag = String(tagRaw || "").toLowerCase();
    const isTravelBlock = tag !== "json" || TRAVEL_JSON_KEY_RE.test(match);
    if (isTravelBlock) {
      collapsedBlocks.push(match);
      return "";
    }
    return match;
  });

  const openRe = /```(plan_updates|travel-proposal|artifact|json)(?:[ \t]*(?:\r?\n|\{|$))/i;
  const openIdx = cleaned.search(openRe);
  if (openIdx !== -1) {
    const tail = cleaned.slice(openIdx);
    const openMatch = tail.match(openRe);
    const tag = String(openMatch?.[1] || "").toLowerCase();
    if (isFinal) {
      if (tag !== "json" || TRAVEL_JSON_KEY_RE.test(tail)) {
        collapsedBlocks.push(tail);
        cleaned = cleaned.slice(0, openIdx);
      }
    } else {
      buildingStructured = true;
      cleaned = cleaned.slice(0, openIdx);
    }
  } else if (!isFinal) {
    const lower = cleaned.toLowerCase();
    let bestHold = 0;
    for (const tag of GUARDED_FENCE_TAGS) {
      const marker = `\`\`\`${tag}`;
      const maxLen = Math.min(marker.length, cleaned.length);
      for (let k = maxLen; k >= 1; k -= 1) {
        if (marker.startsWith(lower.slice(-k))) {
          if (k > bestHold) bestHold = k;
          if (k >= Math.min(6, marker.length)) buildingStructured = true;
          break;
        }
      }
    }
    if (bestHold > 0) {
      cleaned = cleaned.slice(0, cleaned.length - bestHold);
    }
  }

  return {
    text: cleaned.trimEnd(),
    buildingStructured,
    collapsedBlocks,
  };
}

function narrateToolStep(step) {
  if (!step) return "Researching trip details…";
  const tool = String(step.tool || "").toLowerCase();
  const detail = String(step.detail || "").trim();
  const detailLow = detail.toLowerCase();

  if (tool.includes("search_web") || tool.includes("web_search")) {
    return detail ? `Searching: ${detail.slice(0, 64)}` : "Searching the web…";
  }
  if (tool.includes("read_url") || tool.includes("fetch")) {
    return "Reading travel reference page…";
  }
  if (tool.includes("read_file") || tool.includes("view_file")) {
    if (detailLow.includes("trip_state.json")) return "Reviewing trip state & votes…";
    if (detailLow.includes("chat_transcript")) return "Catching up on group chat…";
    if (detailLow.includes("uploads/")) return "Inspecting uploaded file…";
    if (detailLow.includes("artifacts/")) return "Reviewing existing stage board…";
    return "Reading trip workspace…";
  }
  if (tool.includes("write") || tool.includes("edit") || tool.includes("replace")) {
    if (detailLow.includes("plan_updates.json")) return "Saving confirmed trip details…";
    if (detailLow.includes("artifacts/")) return "Building structured stage board…";
    return "Updating trip workspace…";
  }
  if (tool.includes("find") || tool.includes("grep") || tool.includes("list")) {
    return "Checking workspace files…";
  }
  return "Researching trip details…";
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
    reset() {
      autoScroll = true;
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

function clearStreamingControllers() {
  for (const rec of state.streamingTurns.values()) {
    rec.controller?.finish();
  }
  state.streamingTurns.clear();
  if (state.scrollController) {
    state.scrollController.detach();
    state.scrollController = null;
  }
}

function renderAssistantContent(mdWrap, pendingHost, rawMarkdown, { isFinal = false } = {}) {
  const { text, buildingStructured, collapsedBlocks } = sanitizeTravelStreamMarkdown(rawMarkdown, { isFinal });
  if (text) {
    renderMarkdown(mdWrap, text);
  } else {
    mdWrap.replaceChildren();
  }

  if (pendingHost) {
    pendingHost.replaceChildren();
    if (!isFinal && buildingStructured) {
      const card = document.createElement("div");
      card.className = "proposal-card proposal-pending";
      const head = document.createElement("div");
      head.className = "proposal-pending-head";
      const dot = document.createElement("span");
      dot.className = "pulse-dot";
      dot.setAttribute("aria-hidden", "true");
      const label = document.createElement("strong");
      label.textContent = "Formatting structured travel data…";
      head.append(dot, label);
      const hint = document.createElement("p");
      hint.textContent = "Structured updates apply cleanly once the turn finishes.";
      card.append(head, hint);
      pendingHost.append(card);
    }
  }

  if (isFinal && collapsedBlocks.length) {
    for (const block of collapsedBlocks) {
      const det = document.createElement("details");
      det.className = "proposal-malformed";
      const sum = document.createElement("summary");
      sum.textContent = "Structured data block (hidden)";
      const pre = document.createElement("pre");
      const code = document.createElement("code");
      code.textContent = block;
      pre.append(code);
      det.append(sum, pre);
      mdWrap.append(det);
    }
  }

  return { hasVisibleText: Boolean(text), buildingStructured };
}

function attachStreamingTurnRecord(turnId, elNode, initialBuffer = "", initialSteps = []) {
  if (!state.scrollController) {
    state.scrollController = attachScrollYieldingAutoScroll(chatScroll);
  } else {
    state.scrollController.reset();
  }

  const mdEl = elNode.querySelector(".md-body");
  const pendingHost = elNode.querySelector(".pending-proposal-host");
  const liveActivityEl = elNode.querySelector(".chat-live-activity");
  const liveTextEl = elNode.querySelector(".chat-live-text");
  const liveElapsedEl = elNode.querySelector(".chat-live-elapsed");
  const stepsDetails = elNode.querySelector(".steps-details");
  const stepsSummary = elNode.querySelector(".steps-details summary");
  const stepsList = elNode.querySelector(".step-list");

  const rec = {
    el: elNode,
    mdEl,
    pendingHost,
    liveActivityEl,
    liveTextEl,
    liveElapsedEl,
    stepsDetails,
    stepsSummary,
    stepsList,
    buffer: initialBuffer,
    steps: [...initialSteps],
    hasProse: Boolean(initialBuffer && initialBuffer.trim()),
    controller: null,
  };

  const controller = createLiveTurnController(() => {
    const { hasVisibleText, buildingStructured } = renderAssistantContent(
      rec.mdEl,
      rec.pendingHost,
      rec.buffer,
      { isFinal: false },
    );
    if (rec.liveTextEl) {
      if (buildingStructured) {
        rec.liveTextEl.textContent = "Preparing structured update…";
      } else if (hasVisibleText) {
        rec.liveTextEl.textContent = "Writing response…";
      }
    }
    if (hasVisibleText && rec.stepsDetails && rec.stepsDetails.open) {
      rec.stepsDetails.open = false;
    }
    state.scrollController?.scrollToBottomIfActive();
  });

  controller.startElapsed((sec) => {
    if (rec.liveElapsedEl) rec.liveElapsedEl.textContent = `${sec}s`;
  });

  rec.controller = controller;
  state.streamingTurns.set(turnId, rec);
  return rec;
}

function renderTurns() {
  turnListEl.replaceChildren();
  clearStreamingControllers();
  const turns = state.tripDetail?.turns || [];
  starterCards.hidden = turns.length > 0;
  mobileChatCount.textContent = String(turns.length);
  mobileChatCount.hidden = turns.length === 0;

  turns.forEach((t, idx) => {
    const elNode = createTurnElement(t, { isLatest: idx === turns.length - 1 });
    turnListEl.append(elNode);
    if (t.status === "RUNNING") {
      attachStreamingTurnRecord(t.id, elNode, t.response_md || "", t.steps || []);
    }
  });
  chatScroll.scrollTop = chatScroll.scrollHeight;
}

function createTurnElement(turn, { isLatest = false } = {}) {
  const wrap = document.createElement("article");
  wrap.className = "turn-block";
  wrap.dataset.turnId = turn.id;

  const userBubble = document.createElement("div");
  userBubble.className = "msg-user";
  const meta = document.createElement("div");
  meta.className = "msg-meta";
  const who = document.createElement("strong");
  who.textContent = turn.user_name || turn.user_email || "Traveler";
  const badge = document.createElement("span");
  badge.textContent = `· ${turn.stage_context || "trip"}`;
  meta.append(who, badge);
  const promptEl = document.createElement("div");
  promptEl.className = "msg-prompt";
  promptEl.textContent = turn.user_prompt || turn.display_prompt || "";
  userBubble.append(meta, promptEl);

  const attachments = Array.isArray(turn.attachments) ? turn.attachments.filter(Boolean) : [];
  if (attachments.length && state.activeTripId) {
    const attachRow = document.createElement("div");
    attachRow.className = "msg-attachments";
    for (const fname of attachments) {
      const link = document.createElement("a");
      link.className = "msg-attach-chip";
      link.href = `/api/trips/${encodeURIComponent(state.activeTripId)}/uploads/${encodeURIComponent(fname)}`;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = `📎 ${fname}`;
      attachRow.append(link);
    }
    userBubble.append(attachRow);
  }
  wrap.append(userBubble);

  const asst = document.createElement("div");
  asst.className = "msg-assistant";

  if (turn.status === "RUNNING") {
    const liveBar = document.createElement("div");
    liveBar.className = "chat-live-activity";
    liveBar.setAttribute("role", "status");
    liveBar.setAttribute("aria-live", "polite");
    const liveMain = document.createElement("span");
    liveMain.className = "chat-live-main";
    const dot = document.createElement("span");
    dot.className = "pulse-dot";
    dot.setAttribute("aria-hidden", "true");
    const liveText = document.createElement("span");
    liveText.className = "chat-live-text";
    liveText.textContent = (turn.steps && turn.steps.length)
      ? narrateToolStep(turn.steps[turn.steps.length - 1])
      : "Thinking…";
    liveMain.append(dot, liveText);
    const liveElapsed = document.createElement("span");
    liveElapsed.className = "muted-small num chat-live-elapsed";
    liveElapsed.textContent = "0s";
    liveBar.append(liveMain, liveElapsed);
    asst.append(liveBar);
  }

  const stepsWrap = document.createElement("details");
  stepsWrap.className = "steps-details";
  stepsWrap.hidden = !(turn.steps && turn.steps.length);
  if (turn.status === "RUNNING" && turn.steps?.length && !turn.response_md) {
    stepsWrap.open = true;
  }
  const summary = document.createElement("summary");
  summary.textContent = `Research steps (${(turn.steps || []).length})`;
  const ul = document.createElement("ul");
  ul.className = "step-list";
  for (const s of turn.steps || []) {
    const li = document.createElement("li");
    li.className = "step-row";
    li.textContent = `${s.tool}${s.detail ? `: ${s.detail}` : ""}`;
    ul.append(li);
  }
  stepsWrap.append(summary, ul);

  const mdWrap = document.createElement("div");
  mdWrap.className = "md-body";
  const pendingHost = document.createElement("div");
  pendingHost.className = "pending-proposal-host";

  if (turn.response_md) {
    renderAssistantContent(mdWrap, pendingHost, turn.response_md, { isFinal: turn.status !== "RUNNING" });
  } else if (turn.error) {
    mdWrap.textContent = `Error: ${turn.error}`;
  }

  asst.append(stepsWrap, mdWrap, pendingHost);
  if (turn.status !== "RUNNING") {
    renderTurnFooterAndActions(asst, turn, { isLatest });
  }
  wrap.append(asst);
  return wrap;
}

async function retryTurn(turn) {
  if (!state.activeTripId || !turn?.user_prompt || sendBtn.disabled) return;
  try {
    await consumeSsePost(`/api/trips/${encodeURIComponent(state.activeTripId)}/turns`, {
      prompt: turn.user_prompt,
      attachments: Array.isArray(turn.attachments) ? turn.attachments : [],
      stage_context: turn.stage_context || state.activeStage,
      viewing_context: getViewingContext(),
      model: modelSelect.value || null,
    });
  } catch (err) {
    showToast(err.message);
  }
}

function renderTurnFooterAndActions(asstEl, turn, { isLatest = false } = {}) {
  if (!asstEl || !turn) return;
  asstEl.querySelector(".turn-footer-row")?.remove();

  const cleanText = turn.response_md
    ? sanitizeTravelStreamMarkdown(turn.response_md, { isFinal: true }).text
    : "";
  const canCopy = Boolean(cleanText);
  const canRetry = Boolean(turn.user_prompt) && (isLatest || turn.status === "ERROR" || Boolean(turn.error));
  const hasMeta = Boolean(turn.model || turn.duration_seconds);

  if (!canCopy && !canRetry && !hasMeta) return;

  const row = document.createElement("div");
  row.className = "turn-footer-row";

  const meta = document.createElement("div");
  meta.className = "turn-model-meta";
  if (turn.model) {
    const pill = document.createElement("span");
    pill.className = "tag-chip";
    pill.textContent = modelLabelFor(turn.model);
    meta.append(pill);
  }
  if (turn.duration_seconds) {
    const dur = document.createElement("span");
    dur.className = "muted-small num";
    dur.textContent = `${turn.duration_seconds}s`;
    meta.append(dur);
  }

  const actions = document.createElement("div");
  actions.className = "chat-actions";

  if (canCopy) {
    const copyBtn = document.createElement("button");
    copyBtn.type = "button";
    copyBtn.className = "chat-action-btn";
    copyBtn.textContent = "Copy";
    copyBtn.setAttribute("aria-label", "Copy response");
    copyBtn.addEventListener("click", async () => {
      await copyTextToClipboard(cleanText);
      copyBtn.textContent = "Copied ✓";
      announceToast("Copied response to clipboard", false);
      window.setTimeout(() => {
        if (copyBtn.isConnected) copyBtn.textContent = "Copy";
      }, 1600);
    });
    actions.append(copyBtn);
  }

  if (canRetry) {
    const retryBtn = document.createElement("button");
    retryBtn.type = "button";
    retryBtn.className = "chat-action-btn chat-retry-btn";
    retryBtn.dataset.turnError = (turn.status === "ERROR" || turn.error) ? "1" : "0";
    retryBtn.textContent = "Retry";
    retryBtn.disabled = sendBtn.disabled;
    retryBtn.setAttribute("aria-label", "Retry this prompt");
    retryBtn.addEventListener("click", () => retryTurn(turn));
    actions.append(retryBtn);
  }

  row.append(meta, actions);
  asstEl.append(row);
}

function updateRunningState(activeTurn) {
  const running = Boolean(activeTurn);
  sendBtn.disabled = running;
  for (const btn of turnListEl.querySelectorAll(".chat-retry-btn")) {
    btn.disabled = running;
  }
  const isAdmin = state.me?.user?.role === "admin";
  const isSpeaker = Boolean(
    activeTurn && state.me?.user?.email && activeTurn.user_email === state.me.user.email,
  );
  stopBtn.hidden = !(running && (isAdmin || isSpeaker));
  if (running) {
    const name = activeTurn.user_name || activeTurn.user_email || "Someone";
    activeSpeakerBanner.textContent = `${name} is running an AI research turn…`;
    activeSpeakerBanner.hidden = false;
  } else {
    activeSpeakerBanner.hidden = true;
  }
}

function handleTurnStarted(payload, { isMine }) {
  if (!state.tripDetail) return;
  if (state.streamingTurns.has(payload.turn_id) || state.tripDetail.turns.some((t) => t.id === payload.turn_id)) {
    if (isMine) state.liveTurnId = payload.turn_id;
    return;
  }
  starterCards.hidden = true;
  const turnStub = {
    id: payload.turn_id,
    seq: payload.seq,
    user_email: payload.user_email,
    user_name: payload.user_name,
    stage_context: payload.stage_context,
    user_prompt: payload.display_prompt,
    attachments: payload.attachments || [],
    response_md: "",
    steps: [],
    status: "RUNNING",
  };
  state.tripDetail.turns.push(turnStub);
  mobileChatCount.textContent = String(state.tripDetail.turns.length);
  mobileChatCount.hidden = false;

  const elNode = createTurnElement(turnStub);
  turnListEl.append(elNode);
  attachStreamingTurnRecord(payload.turn_id, elNode, "", []);
  state.scrollController?.scrollToBottomIfActive();

  if (isMine) state.liveTurnId = payload.turn_id;
  updateRunningState({
    turn_id: payload.turn_id,
    user_email: payload.user_email,
    user_name: payload.user_name,
  });
}

function handleTurnDelta(payload) {
  const rec = state.streamingTurns.get(payload.turn_id);
  if (!rec) return;
  const delta = payload.text || "";
  if (!delta) return;
  rec.buffer += delta;
  if (!rec.hasProse && rec.buffer.trim()) {
    rec.hasProse = true;
    if (rec.stepsDetails) rec.stepsDetails.open = false;
  }
  rec.controller?.scheduleRender();
}

function handleTurnStep(payload) {
  const rec = state.streamingTurns.get(payload.turn_id);
  if (!rec || !payload.step) return;
  const s = payload.step;
  const idx = rec.steps.findIndex((x) => x.index === s.index);
  if (idx >= 0) rec.steps[idx] = s;
  else rec.steps.push(s);
  rec.stepsDetails.hidden = false;
  if (!rec.hasProse) rec.stepsDetails.open = true;
  rec.stepsSummary.textContent = `Research steps (${rec.steps.length})`;
  rec.stepsList.replaceChildren();
  for (const st of rec.steps) {
    const li = document.createElement("li");
    li.className = "step-row";
    li.textContent = `${st.tool}${st.detail ? `: ${st.detail}` : ""}`;
    rec.stepsList.append(li);
  }
  if (rec.liveTextEl && !rec.hasProse) {
    rec.liveTextEl.textContent = narrateToolStep(s);
  }
  state.scrollController?.scrollToBottomIfActive();
}

function handleTurnDone(payload) {
  if (state.completedTurnIds.has(payload.turn_id)) return;
  state.completedTurnIds.add(payload.turn_id);

  const rec = state.streamingTurns.get(payload.turn_id);
  const turnObj = state.tripDetail?.turns?.find((x) => x.id === payload.turn_id) || null;
  if (turnObj) {
    turnObj.status = payload.status;
    turnObj.response_md = payload.response || rec?.buffer || "";
    turnObj.error = payload.error || "";
    turnObj.steps = payload.steps || rec?.steps || [];
    if (payload.model) turnObj.model = payload.model;
    if (payload.duration_seconds) turnObj.duration_seconds = payload.duration_seconds;
  }

  if (rec) {
    rec.controller?.finish();
    rec.liveActivityEl?.remove();
    if (rec.stepsDetails) {
      rec.stepsDetails.open = false;
      const finalSteps = payload.steps || rec.steps;
      if (finalSteps.length) {
        rec.stepsDetails.hidden = false;
        rec.stepsSummary.textContent = `Research steps (${finalSteps.length})`;
        rec.stepsList.replaceChildren();
        for (const st of finalSteps) {
          const li = document.createElement("li");
          li.className = "step-row";
          li.textContent = `${st.tool}${st.detail ? `: ${st.detail}` : ""}`;
          rec.stepsList.append(li);
        }
      }
    }
    const finalText = payload.response || rec.buffer || "";
    if (finalText) {
      renderAssistantContent(rec.mdEl, rec.pendingHost, finalText, { isFinal: true });
    } else if (payload.error) {
      rec.pendingHost?.replaceChildren();
      rec.mdEl.textContent = `Error: ${payload.error}`;
    }
    // Remove Retry from earlier non-error turns now that a newer turn finished
    for (const prevRetry of turnListEl.querySelectorAll('.chat-retry-btn[data-turn-error="0"]')) {
      prevRetry.remove();
    }
    const asstEl = rec.el.querySelector(".msg-assistant");
    renderTurnFooterAndActions(
      asstEl,
      turnObj || {
        id: payload.turn_id,
        status: payload.status,
        response_md: finalText,
        error: payload.error || "",
        model: payload.model,
        duration_seconds: payload.duration_seconds,
      },
      { isLatest: true },
    );
    state.streamingTurns.delete(payload.turn_id);
    state.scrollController?.scrollToBottomIfActive();
  }
  if (state.streamingTurns.size === 0 && state.scrollController) {
    state.scrollController.detach();
    state.scrollController = null;
  }
  if (state.liveTurnId === payload.turn_id) state.liveTurnId = "";

  if (state.tripDetail) {
    if (!rec) renderTurns();
    mobileChatCount.textContent = String(state.tripDetail.turns.length);
    mobileChatCount.hidden = state.tripDetail.turns.length === 0;
    if (Array.isArray(payload.artifacts)) {
      state.tripDetail.artifacts = payload.artifacts;
      renderSidebarArtifacts();
    }
    if (payload.trip) {
      state.tripDetail.trip = payload.trip;
      const idx = state.trips.findIndex((x) => x.id === payload.trip.id);
      if (idx >= 0) state.trips[idx] = payload.trip;
      renderTripList();
      renderTripHeaderAndSidebar();
    }
    if (payload.schedule_bundle) {
      applyScheduleBundle(payload.schedule_bundle);
    }
    if (payload.plan_applied) {
      if (payload.plan_applied.current_stage) {
        state.activeStage = payload.plan_applied.current_stage;
        if (state.activeStage === "schedule") state.scheduleSubTab = "timeline";
        renderStageBar();
        renderBoardPane();
        syncUrlHash({ replace: true });
      }
      showToast(`Trip plan updated: ${payload.plan_applied.summary}`);
    }
    if (Array.isArray(payload.pending_plan_updates)) {
      state.tripDetail.pending_plan_updates = payload.pending_plan_updates;
      renderPendingUpdates();
      if (payload.pending_update_created) {
        showToast("Confirmed details queued for admin approval.");
      }
    }
    if (payload.open_artifact_id) {
      const opened = state.tripDetail.artifacts.find((a) => a.id === payload.open_artifact_id);
      if (opened) {
        state.activeStage = opened.stage;
        state.activeArtifactId = opened.id;
        if (opened.stage === "schedule") state.scheduleSubTab = `art:${opened.id}`;
        renderStageBar();
        renderSidebarArtifacts();
        renderBoardPane();
        syncUrlHash({ replace: true });
      }
    }
  }
  updateRunningState(null);
  refreshMemberQuota();
}

async function consumeSsePost(url, bodyObj) {
  const resp = await apiFetch(url, {
    method: "POST",
    body: JSON.stringify(bodyObj),
  });
  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buf = "";

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      let sep;
      while ((sep = buf.indexOf("\n\n")) !== -1) {
        const chunk = buf.slice(0, sep);
        buf = buf.slice(sep + 2);
        let eventName = "message";
        let dataStr = "";
        for (const line of chunk.split("\n")) {
          if (line.startsWith("event:")) eventName = line.slice(6).trim();
          else if (line.startsWith("data:")) dataStr += line.slice(5).trim();
        }
        if (!dataStr) continue;
        const payload = JSON.parse(dataStr);
        if (eventName === "turn_started") handleTurnStarted(payload, { isMine: true });
        else if (eventName === "delta") handleTurnDelta(payload);
        else if (eventName === "step") handleTurnStep(payload);
        else if (eventName === "done") handleTurnDone(payload);
        else if (eventName === "error") showToast(payload.error || "Agent error");
      }
    }
  } finally {
    if (state.liveTurnId) {
      const leftover = state.streamingTurns.get(state.liveTurnId);
      if (leftover) {
        leftover.controller?.finish();
        leftover.liveActivityEl?.remove();
        state.streamingTurns.delete(state.liveTurnId);
      }
      if (state.streamingTurns.size === 0 && state.scrollController) {
        state.scrollController.detach();
        state.scrollController = null;
      }
      state.liveTurnId = "";
      updateRunningState(null);
    }
  }
}

function getViewingContext() {
  if (!state.tripDetail) return "";
  const art = (state.tripDetail.artifacts || []).find((a) => a.id === state.activeArtifactId);
  if (art) return `Stage=${state.activeStage}, Open Board="${art.title}" (slug=${art.slug}, template=${art.template_type})`;
  return `Stage=${state.activeStage}`;
}

function renderPendingAttachments() {
  pendingAttachEl.replaceChildren();
  pendingAttachEl.hidden = state.pendingAttachments.length === 0;
  const uploadMap = new Map((state.tripDetail?.uploads || []).map((u) => [u.filename, u]));
  for (const fname of state.pendingAttachments) {
    const chip = document.createElement("span");
    chip.className = "mini-chip";
    const meta = uploadMap.get(fname);
    if (meta?.mime_type?.startsWith("image/") && state.activeTripId) {
      const thumb = document.createElement("img");
      thumb.className = "attach-chip-thumb";
      thumb.src = `/api/trips/${encodeURIComponent(state.activeTripId)}/uploads/${encodeURIComponent(fname)}`;
      thumb.alt = "";
      chip.append(thumb);
    } else {
      const badge = document.createElement("span");
      badge.className = "file-type-badge";
      badge.textContent = fileTypeBadgeText(meta?.original_name || fname, meta?.mime_type);
      chip.append(badge);
    }
    const label = document.createElement("span");
    label.textContent = meta?.original_name || fname;
    const rm = document.createElement("button");
    rm.type = "button";
    rm.className = "text-btn";
    rm.textContent = "✕";
    rm.setAttribute("aria-label", `Remove ${meta?.original_name || fname}`);
    rm.addEventListener("click", () => {
      state.pendingAttachments = state.pendingAttachments.filter((f) => f !== fname);
      renderPendingAttachments();
    });
    chip.append(label, rm);
    pendingAttachEl.append(chip);
  }
}

async function handleFileUpload(fileList, { attachToComposer = true } = {}) {
  if (!state.activeTripId || !fileList?.length) return;
  const form = new FormData();
  const titleHint = state.tripDetail?.trip?.title || "upload";
  for (const f of fileList) {
    form.append("files", normalizeScreenshotFile(f, titleHint));
  }
  uploadStatus.textContent = "Uploading…";
  try {
    const res = await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/uploads`, {
      method: "POST",
      body: form,
    });
    if (Array.isArray(res.uploads) && state.tripDetail) {
      const existing = state.tripDetail.uploads || [];
      const seen = new Set(existing.map((x) => x.id));
      for (const u of res.uploads) {
        if (!seen.has(u.id)) existing.unshift(u);
      }
      state.tripDetail.uploads = existing;
      renderUploads();
    }
    if (attachToComposer) {
      for (const u of res.uploads || []) {
        if (!state.pendingAttachments.includes(u.filename)) state.pendingAttachments.push(u.filename);
      }
      renderPendingAttachments();
    }
    const count = (res.uploads || []).length;
    uploadStatus.textContent = `Uploaded ${count} file(s)`;
    if (!attachToComposer) showToast(`Uploaded ${count} file(s) to trip.`);
    setTimeout(() => { uploadStatus.textContent = ""; }, 2500);
  } catch (err) {
    uploadStatus.textContent = "";
    showToast(err.message);
  }
}

// ── Board & Schedule Render Wiring ──────────────────────────────────────

const boardCallbacks = {
  selectArtifact(id) {
    state.activeArtifactId = id;
    renderSidebarArtifacts();
    renderBoardPane();
    syncUrlHash({ replace: false });
  },
  goToStage(stage) {
    if (!stage || !VALID_STAGES.has(stage) || !state.tripDetail) return;
    state.activeStage = stage;
    state.viewMode = "list";
    const stageArt = (state.tripDetail.artifacts || []).find((a) => a.stage === stage);
    state.activeArtifactId = stage === "schedule" ? "" : (stageArt ? stageArt.id : "");
    if (stage === "schedule") state.scheduleSubTab = "timeline";
    renderStageBar();
    renderSidebarArtifacts();
    renderBoardPane();
    resetBoardScroll();
    syncUrlHash({ replace: false });
  },
  toggleViewMode(mode) {
    state.viewMode = mode;
    renderBoardPane();
  },
  setScheduleSubTab(tab, artId = "") {
    state.scheduleSubTab = tab;
    if (artId) state.activeArtifactId = artId;
    renderBoardPane();
    syncUrlHash({ replace: true });
  },
  setScheduleFilter(filter) {
    state.scheduleFilter = filter || "all";
    renderBoardPane();
  },
  setScheduleMapOptions({ day, showStays, showIdeas } = {}) {
    if (day !== undefined) state.scheduleMapDay = day;
    if (showStays !== undefined) state.scheduleMapShowStays = Boolean(showStays);
    if (showIdeas !== undefined) state.scheduleMapShowIdeas = Boolean(showIdeas);
    renderBoardPane();
  },
  toggleChecklistHideChecked() {
    state.checklistHideChecked = !state.checklistHideChecked;
    renderBoardPane();
  },
  async copyValue(value, label = "") {
    const ok = await copyText(value);
    showToast(
      ok
        ? `Copied ${label ? `${label}: ` : ""}${value}`
        : "Copy failed — please select and copy manually.",
      { tone: ok ? "ok" : "danger", durationMs: 2600 },
    );
    return ok;
  },
  async copyItinerary(triggerBtn = null) {
    if (!state.tripDetail) return;
    const digest = buildItineraryDigest(state.tripDetail);
    const ok = await copyText(digest);
    if (triggerBtn) {
      flashCopyButtonState(triggerBtn, ok);
      if (ok) {
        flashTemporaryLabel(triggerBtn, "Copied ✓", 1600);
      }
    }
    showToast(
      ok ? "Copied itinerary digest to clipboard." : "Copy failed — please try again.",
      { tone: ok ? "ok" : "danger", durationMs: 2800 },
    );
  },
  async createStarterChecklist(presetKey) {
    if (!state.activeTripId) return;
    const payload = buildStarterChecklistPayload(presetKey);
    if (!payload) return;
    try {
      const res = await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/artifacts`, {
        method: "POST",
        body: JSON.stringify(payload),
      });
      const art = res.artifact;
      if (art && state.tripDetail) {
        const list = state.tripDetail.artifacts || [];
        const idx = list.findIndex((a) => a.id === art.id);
        if (idx >= 0) list[idx] = art;
        else list.unshift(art);
        state.tripDetail.artifacts = list;
        state.activeStage = "schedule";
        state.activeArtifactId = art.id;
        state.scheduleSubTab = `art:${art.id}`;
        state.checklistHideChecked = false;
        setMobilePanel("board");
        renderStageBar();
        renderSidebarArtifacts();
        renderBoardPane();
        syncUrlHash({ replace: false });
        showToast(`Created "${art.title}" (ready offline in /plan).`, { tone: "ok" });
      }
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    }
  },
  openGenerateArtifact({ stage = state.activeStage, templateType = "", artifact = null } = {}) {
    openArtifactDialog({ stage, templateType, artifact });
  },
  openManualOptionDialog(artifact, opts = {}) {
    openManualOptionDialog(artifact, opts);
  },
  openDecisionDialog({ stage = state.activeStage, artifact = null, option = null, decision = null } = {}) {
    openDecisionDialog({ stage, artifact, option, decision });
  },
  openLegDialog(leg) {
    openLegDialog(leg);
  },
  openScheduleDialog(itemOrDefaults) {
    openScheduleDialog(itemOrDefaults);
  },
  openScheduleDialogFromOption(artifact, opt) {
    openScheduleDialog({
      title: opt.name || opt.title || "",
      category: opt.category || "sight",
      time_slot: opt.best_time || "anytime",
      location_name: opt.neighborhood || "",
      address: opt.address || "",
      lat: opt.lat,
      lng: opt.lng,
      notes: [opt.why_go, opt.tips].filter(Boolean).join(" — "),
      booking_status: opt.reservation_needed ? "to_book" : "idea",
      booking_url: opt.booking_url || "",
      estimated_cost: opt.estimated_cost,
      currency: opt.currency || "USD",
      source_artifact_id: artifact.id,
      source_option_id: opt.id,
    });
  },
  async toggleApproval(artifactId, optionId, vote = "yes") {
    try {
      const res = await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/artifacts/${encodeURIComponent(artifactId)}/approvals/toggle`, {
        method: "POST",
        body: JSON.stringify({ option_id: optionId, vote }),
      });
      const art = state.tripDetail.artifacts.find((a) => a.id === artifactId);
      if (art) {
        art.approvals = res.approvals;
        renderBoardPane();
      }
    } catch (err) {
      showToast(err.message);
    }
  },
  async addComment(artifactId, optionId, body) {
    try {
      const res = await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/artifacts/${encodeURIComponent(artifactId)}/comments`, {
        method: "POST",
        body: JSON.stringify({ option_id: optionId, body }),
      });
      const art = state.tripDetail.artifacts.find((a) => a.id === artifactId);
      if (art && !art.comments.some((c) => c.id === res.comment.id)) {
        art.comments.push(res.comment);
        renderBoardPane();
      }
    } catch (err) {
      showToast(err.message);
    }
  },
  async deleteComment(artifactId, commentId) {
    try {
      await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/artifacts/${encodeURIComponent(artifactId)}/comments/${encodeURIComponent(commentId)}`, {
        method: "DELETE",
      });
      const art = state.tripDetail.artifacts.find((a) => a.id === artifactId);
      if (art) {
        art.comments = art.comments.filter((c) => c.id !== commentId);
        renderBoardPane();
      }
    } catch (err) {
      showToast(err.message);
    }
  },
  async deleteArtifact(artifactId) {
    const art = (state.tripDetail?.artifacts || []).find((a) => a.id === artifactId);
    const ok = await confirmAction({
      title: "Delete stage board?",
      body: `Delete "${art?.title || "this board"}" and all its comments and approvals? This cannot be undone.`,
      confirmLabel: "Delete board",
      danger: true,
    });
    if (!ok) return;
    try {
      await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/artifacts/${encodeURIComponent(artifactId)}`, {
        method: "DELETE",
      });
      state.tripDetail.artifacts = state.tripDetail.artifacts.filter((a) => a.id !== artifactId);
      if (state.activeArtifactId === artifactId) state.activeArtifactId = "";
      renderSidebarArtifacts();
      renderBoardPane();
      syncUrlHash({ replace: true });
      showToast(`Deleted "${art?.title || "board"}".`);
    } catch (err) {
      showToast(err.message);
    }
  },
  async deleteDecision(decisionId) {
    const dec = (state.tripDetail?.decisions || []).find((d) => d.id === decisionId);
    const ok = await confirmAction({
      title: "Remove saved decision?",
      body: `Unlock and remove "${dec?.title || "this saved decision"}" from the trip plan?`,
      confirmLabel: "Remove decision",
      danger: true,
    });
    if (!ok) return;
    try {
      const bundle = await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/decisions/${encodeURIComponent(decisionId)}`, {
        method: "DELETE",
      });
      applyScheduleBundle(bundle);
      showToast("Decision removed.");
    } catch (err) {
      showToast(err.message);
    }
  },
  async toggleChecklistItem(artifact, groupId, itemId, checked) {
    try {
      const res = await apiJson(
        `/api/trips/${encodeURIComponent(state.activeTripId)}/artifacts/${encodeURIComponent(artifact.id)}/checklist-item`,
        {
          method: "PATCH",
          body: JSON.stringify({ group_id: groupId, item_id: itemId, checked: Boolean(checked) }),
        },
      );
      const idx = state.tripDetail.artifacts.findIndex((a) => a.id === artifact.id);
      if (idx >= 0) state.tripDetail.artifacts[idx] = res.artifact;
      renderBoardPane();
    } catch (err) {
      showToast(err.message);
    }
  },
  deleteChecklistItem(artifact, groupId, item) {
    if (!state.tripDetail || !state.activeTripId || !item) return;
    const tripId = state.activeTripId;
    const artIdx = state.tripDetail.artifacts.findIndex((a) => a.id === artifact.id);
    if (artIdx < 0) return;
    const prevData = structuredClone(state.tripDetail.artifacts[artIdx].data || {});
    const nextData = structuredClone(prevData);
    for (const grp of nextData.groups || []) {
      if (grp.id === groupId) {
        grp.items = (grp.items || []).filter((it) => it.id !== item.id);
      }
    }
    state.tripDetail.artifacts[artIdx].data = nextData;
    renderBoardPane();
    showToast(`Removed "${item.text || "checklist item"}"`, {
      tone: "warm",
      durationMs: 5000,
      onUndo() {
        const idx = state.tripDetail?.artifacts?.findIndex((a) => a.id === artifact.id) ?? -1;
        if (state.activeTripId === tripId && idx >= 0) {
          state.tripDetail.artifacts[idx].data = prevData;
          renderBoardPane();
        }
      },
      async onCommit({ keepalive = false } = {}) {
        const res = await apiJson(
          `/api/trips/${encodeURIComponent(tripId)}/artifacts/${encodeURIComponent(artifact.id)}`,
          { method: "PATCH", body: JSON.stringify({ data: nextData }), keepalive: Boolean(keepalive) },
        );
        if (!keepalive && state.activeTripId === tripId && state.tripDetail) {
          const idx = state.tripDetail.artifacts.findIndex((a) => a.id === artifact.id);
          if (idx >= 0) state.tripDetail.artifacts[idx] = res.artifact;
          renderBoardPane();
        }
      },
    });
  },
  deleteBoardOption(artifact, opt) {
    if (!state.tripDetail || !state.activeTripId || !opt) return;
    const tripId = state.activeTripId;
    const artIdx = state.tripDetail.artifacts.findIndex((a) => a.id === artifact.id);
    if (artIdx < 0) return;
    const prevData = structuredClone(state.tripDetail.artifacts[artIdx].data || {});
    const nextData = structuredClone(prevData);
    nextData.options = (nextData.options || []).filter((o) => o.id !== opt.id);
    state.tripDetail.artifacts[artIdx].data = nextData;
    renderBoardPane();
    const label = opt.name || opt.title || opt.route_label || "option";
    showToast(`Removed "${label}"`, {
      tone: "warm",
      durationMs: 5000,
      onUndo() {
        const idx = state.tripDetail?.artifacts?.findIndex((a) => a.id === artifact.id) ?? -1;
        if (state.activeTripId === tripId && idx >= 0) {
          state.tripDetail.artifacts[idx].data = prevData;
          renderBoardPane();
        }
      },
      async onCommit({ keepalive = false } = {}) {
        const res = await apiJson(
          `/api/trips/${encodeURIComponent(tripId)}/artifacts/${encodeURIComponent(artifact.id)}`,
          { method: "PATCH", body: JSON.stringify({ data: nextData }), keepalive: Boolean(keepalive) },
        );
        if (!keepalive && state.activeTripId === tripId && state.tripDetail) {
          const idx = state.tripDetail.artifacts.findIndex((a) => a.id === artifact.id);
          if (idx >= 0) state.tripDetail.artifacts[idx] = res.artifact;
          renderBoardPane();
        }
      },
    });
  },
  async reorderLegs(legIds) {
    if (!state.activeTripId || !Array.isArray(legIds) || !legIds.length) return;
    try {
      const bundle = await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/legs/reorder`, {
        method: "POST",
        body: JSON.stringify({ leg_ids: legIds }),
      });
      applyScheduleBundle(bundle);
    } catch (err) {
      showToast(err.message);
    }
  },
  async applyProposal(artifactId, dayId, replaceUnbooked) {
    try {
      const bundle = await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/schedule/apply-proposal`, {
        method: "POST",
        body: JSON.stringify({ artifact_id: artifactId, day_id: dayId, replace_unbooked: replaceUnbooked }),
      });
      applyScheduleBundle(bundle);
      state.activeStage = "schedule";
      state.scheduleSubTab = "timeline";
      renderStageBar();
      renderBoardPane();
      syncUrlHash({ replace: false });
      showToast(`Added ${bundle.added_count} item(s) to schedule.`);
    } catch (err) {
      showToast(err.message);
    }
  },
  async shiftTripStartDate(startDate, shiftScheduleItems = false) {
    try {
      const bundle = await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/legs/shift-dates`, {
        method: "POST",
        body: JSON.stringify({ start_date: startDate, shift_schedule_items: Boolean(shiftScheduleItems) }),
      });
      applyScheduleBundle(bundle);
      const shiftedCount = Number(bundle.shifted_items_count || 0);
      showToast(
        shiftedCount > 0
          ? `Updated trip leg dates and shifted ${shiftedCount} dated schedule item(s).`
          : "Updated trip leg dates.",
      );
    } catch (err) {
      showToast(err.message);
    }
  },
  async toggleScheduleApproval(itemId, vote = "yes") {
    try {
      const bundle = await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/schedule/items/${encodeURIComponent(itemId)}/approvals/toggle`, {
        method: "POST",
        body: JSON.stringify({ vote }),
      });
      applyScheduleBundle(bundle);
    } catch (err) {
      showToast(err.message);
    }
  },
  async addScheduleComment(itemId, body) {
    try {
      const bundle = await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/schedule/items/${encodeURIComponent(itemId)}/comments`, {
        method: "POST",
        body: JSON.stringify({ body }),
      });
      applyScheduleBundle(bundle);
    } catch (err) {
      showToast(err.message);
    }
  },
  async deleteScheduleComment(itemId, commentId) {
    try {
      const bundle = await apiJson(
        `/api/trips/${encodeURIComponent(state.activeTripId)}/schedule/items/${encodeURIComponent(itemId)}/comments/${encodeURIComponent(commentId)}`,
        { method: "DELETE" },
      );
      applyScheduleBundle(bundle);
    } catch (err) {
      showToast(err.message);
    }
  },
  async reorderScheduleItems(itemIds) {
    if (!state.activeTripId || !Array.isArray(itemIds) || !itemIds.length) return;
    try {
      const bundle = await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/schedule/reorder`, {
        method: "POST",
        body: JSON.stringify({ item_ids: itemIds }),
      });
      applyScheduleBundle(bundle);
    } catch (err) {
      showToast(err.message);
    }
  },
  deleteScheduleItem(itemOrId) {
    if (!state.tripDetail || !state.activeTripId) return;
    const itemId = typeof itemOrId === "string" ? itemOrId : itemOrId?.id;
    if (!itemId) return;
    const itemObj = typeof itemOrId === "object"
      ? itemOrId
      : (state.tripDetail.schedule_items || []).find((it) => it.id === itemId);
    const title = itemObj?.title || "schedule item";
    const tripId = state.activeTripId;

    const snapshot = {
      schedule_items: [...(state.tripDetail.schedule_items || [])],
      days: (state.tripDetail.days || []).map((d) => ({ ...d, items: [...(d.items || [])] })),
      ideas_pool: [...(state.tripDetail.ideas_pool || [])],
    };

    state.tripDetail.schedule_items = snapshot.schedule_items.filter((it) => it.id !== itemId);
    state.tripDetail.days = snapshot.days.map((d) => ({ ...d, items: d.items.filter((it) => it.id !== itemId) }));
    state.tripDetail.ideas_pool = snapshot.ideas_pool.filter((it) => it.id !== itemId);
    renderBoardPane();

    showToast(`Removed "${title}"`, {
      tone: "warm",
      durationMs: 5000,
      onUndo() {
        if (state.activeTripId === tripId && state.tripDetail) {
          state.tripDetail.schedule_items = snapshot.schedule_items;
          state.tripDetail.days = snapshot.days;
          state.tripDetail.ideas_pool = snapshot.ideas_pool;
          renderBoardPane();
        }
      },
      async onCommit({ keepalive = false } = {}) {
        const bundle = await apiJson(
          `/api/trips/${encodeURIComponent(tripId)}/schedule/items/${encodeURIComponent(itemId)}`,
          { method: "DELETE", keepalive: Boolean(keepalive) },
        );
        if (!keepalive && state.activeTripId === tripId) {
          applyScheduleBundle(bundle);
        }
      },
    });
  },
  async quickCreateScheduleItem(parsed) {
    if (!state.activeTripId || !parsed?.title) return false;
    try {
      const bundle = await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/schedule/items`, {
        method: "POST",
        body: JSON.stringify({
          title: parsed.title,
          leg_id: parsed.leg_id || "",
          day_date: parsed.day_date || "",
          day_index: parsed.day_index ?? null,
          time_slot: parsed.time_slot || "anytime",
          start_time: parsed.start_time || "",
          end_time: parsed.end_time || "",
          category: parsed.category || "sight",
          booking_status: parsed.booking_status || "idea",
          location_name: parsed.location_name || "",
          confirmation_code: parsed.confirmation_code || "",
          estimated_cost: parsed.estimated_cost ?? null,
          currency: parsed.currency || "USD",
        }),
      });
      applyScheduleBundle(bundle);
      const verb = parsed.booking_status === "booked" ? "Booked" : "Added";
      if (parsed.day_date) showToast(`${verb} "${parsed.title}" on ${formatPlainDate(parsed.day_date)}.`);
      else if (parsed.day_index !== null) showToast(`${verb} "${parsed.title}" on Day ${parsed.day_index}.`);
      else showToast(`Added "${parsed.title}" to Ideas Pool.`);
      return true;
    } catch (err) {
      showToast(err.message);
      return false;
    }
  },
  async moveScheduleItemToDay(item, targetVal, orderedIdsAfterMove = null) {
    await this.quickMoveScheduleItem(item, targetVal);
    if (Array.isArray(orderedIdsAfterMove) && orderedIdsAfterMove.length > 1) {
      await this.reorderScheduleItems(orderedIdsAfterMove);
    }
  },
  async quickMoveScheduleItem(item, targetVal) {
    const body = {};
    if (targetVal === "pool") {
      body.clear_day = true;
    } else if (targetVal.startsWith("date:")) {
      const [, dd, legId] = targetVal.split(":");
      body.day_date = dd;
      if (legId) body.leg_id = legId;
    } else if (targetVal.startsWith("idx:")) {
      const [, idx, legId] = targetVal.split(":");
      body.day_date = "";
      body.day_index = Number(idx);
      if (legId) body.leg_id = legId;
    }
    try {
      const bundle = await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/schedule/items/${encodeURIComponent(item.id)}`, {
        method: "PATCH",
        body: JSON.stringify(body),
      });
      applyScheduleBundle(bundle);
      if (targetVal === "pool") showToast(`Moved "${item.title}" to Ideas Pool.`);
      else if (body.day_date) showToast(`Moved "${item.title}" to ${formatPlainDate(body.day_date)}.`);
      else if (body.day_index !== undefined) showToast(`Moved "${item.title}" to Day ${body.day_index}.`);
    } catch (err) {
      showToast(err.message);
    }
  },
  async sendQuickPrompt(promptText, { artifact = null } = {}) {
    if (!state.activeTripId || !promptText?.trim()) return;
    if (appShell.classList.contains("board-expanded")) {
      setBoardExpanded(false);
    }
    setMobilePanel("chat");
    const viewCtx = artifact
      ? `Stage=${state.activeStage}, Open Board="${artifact.title}" (slug=${artifact.slug}, template=${artifact.template_type})`
      : getViewingContext();
    try {
      await consumeSsePost(`/api/trips/${encodeURIComponent(state.activeTripId)}/turns`, {
        prompt: promptText.trim(),
        attachments: [],
        stage_context: state.activeStage,
        viewing_context: viewCtx,
        model: modelSelect.value || null,
      });
    } catch (err) {
      showToast(err.message);
    }
  },
  suggestForDay(day) {
    const label = day.day_date ? `Day ${day.day_index} (${formatPlainDate(day.day_date)})` : `Day ${day.day_index}`;
    const stay = (day.stays || [])[0]?.title;
    if (appShell.classList.contains("board-expanded")) {
      setBoardExpanded(false);
    }
    promptInput.value = `Suggest 3–4 great exploratory ideas (sights, food, or neighborhood walks) for ${label} in ${day.leg_name || "this stop"}${stay ? ` near ${stay}` : ""}, factoring in what's already on our schedule.`;
    syncPromptHeight();
    setMobilePanel("chat");
    promptInput.focus();
  },
};

function renderBoardPane() {
  const detail = state.tripDetail;
  if (!detail) return;
  const stageLabels = {
    destinations: "Stage 1 · Destinations",
    flights: "Stage 2 · Flights & Transit",
    accommodations: "Stage 3 · Accommodations",
    schedule: "Stage 4 · Schedule & Reservations",
  };
  boardPaneLabel.textContent = stageLabels[state.activeStage] || "Stage Workspace";
  const viewState = {
    stage: state.activeStage,
    user: state.me?.user,
    trip: detail.trip,
    legs: detail.legs || [],
    decisions: detail.decisions || [],
    artifacts: detail.artifacts || [],
    scheduleItems: detail.schedule_items || [],
    days: detail.days || [],
    ideasPool: detail.ideas_pool || [],
    costRollup: detail.cost_rollup || {},
    activeArtifactId: state.activeArtifactId,
    viewMode: state.viewMode,
    scheduleSubTab: state.scheduleSubTab,
    scheduleFilter: state.scheduleFilter,
    scheduleMapDay: state.scheduleMapDay,
    scheduleMapShowStays: state.scheduleMapShowStays,
    scheduleMapShowIdeas: state.scheduleMapShowIdeas,
    checklistHideChecked: state.checklistHideChecked,
  };
  if (state.activeStage === "schedule") {
    renderScheduleStage(boardContent, viewState, boardCallbacks);
  } else {
    renderStageBoard(boardContent, viewState, boardCallbacks);
  }
}

// ── Dialogs ─────────────────────────────────────────────────────────────

const tripDialog = document.getElementById("trip-dialog");
const tripForm = document.getElementById("trip-form");
let editingTripId = "";

async function openTripDialog(existingTrip = null) {
  editingTripId = existingTrip?.id || "";
  document.getElementById("trip-dialog-title").textContent = existingTrip ? "Trip Settings & Access" : "New Trip";
  document.getElementById("trip-title-input").value = existingTrip?.title || "";
  document.getElementById("trip-origin-input").value = existingTrip?.home_origin || "";
  document.getElementById("trip-stage-select").value = existingTrip?.current_stage || "destinations";
  document.getElementById("trip-budget-input").value = existingTrip?.budget_notes || "";
  document.getElementById("trip-desc-input").value = existingTrip?.description || "";

  const checklist = document.getElementById("trip-members-checklist");
  checklist.replaceChildren("Loading allowlist…");
  tripDialog.showModal();

  try {
    const { entries } = await apiJson("/api/allowlist");
    const assigned = new Set((existingTrip?.members || []).map((m) => m.email));
    checklist.replaceChildren();
    const membersOnly = entries.filter((e) => e.role !== "admin");
    if (!membersOnly.length) {
      const p = document.createElement("div");
      p.className = "muted-small";
      const wakeOrigin = String(state.me?.suite?.wake_origin || BOOT.wakeOrigin || "").trim().replace(/\/+$/, "");
      if (wakeOrigin) {
        p.append(document.createTextNode("No non-admin members in the app allowlist yet (manage members at "));
        const link = document.createElement("a");
        link.href = `${wakeOrigin}/admin`;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        link.textContent = "Wake Hub Admin ↗";
        p.append(link, document.createTextNode(")."));
      } else {
        p.textContent = "No non-admin members in the app allowlist yet (manage members in Wake Hub Admin).";
      }
      checklist.append(p);
      return;
    }
    for (const entry of membersOnly) {
      const row = document.createElement("label");
      row.className = "member-check-row";
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.name = "member_email";
      cb.value = entry.email;
      cb.checked = assigned.has(entry.email);
      const span = document.createElement("span");
      span.textContent = entry.name ? `${entry.name} (${entry.email})` : `${entry.email} (not signed in yet)`;
      row.append(cb, span);
      checklist.append(row);
    }
  } catch (err) {
    checklist.textContent = err.message;
  }
}

tripDialog.addEventListener("close", async () => {
  const rv = tripDialog.returnValue;
  tripDialog.returnValue = "";
  if (rv !== "save") return;
  const memberEmails = Array.from(tripForm.querySelectorAll('input[name="member_email"]:checked')).map((el) => el.value);
  const payload = {
    title: document.getElementById("trip-title-input").value.trim(),
    home_origin: document.getElementById("trip-origin-input").value.trim(),
    current_stage: document.getElementById("trip-stage-select").value,
    budget_notes: document.getElementById("trip-budget-input").value.trim(),
    description: document.getElementById("trip-desc-input").value.trim(),
    member_emails: memberEmails,
  };
  if (!payload.title) return;
  try {
    if (editingTripId) {
      await apiJson(`/api/trips/${encodeURIComponent(editingTripId)}`, {
        method: "PATCH",
        body: JSON.stringify(payload),
      });
      await loadTrips(editingTripId);
      showToast("Trip updated.");
    } else {
      const res = await apiJson("/api/trips", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      await loadTrips(res.trip.id);
      showToast("Trip created.");
    }
  } catch (err) {
    showToast(err.message);
  }
});

// Generate / Refine Artifact Dialog
const artifactDialog = document.getElementById("artifact-dialog");
const artTemplateSelect = document.getElementById("art-template-select");
const artTemplateDesc = document.getElementById("art-template-desc");
const artLegSelect = document.getElementById("art-leg-select");
let refiningArtifact = null;

function openArtifactDialog({ stage = state.activeStage, templateType = "", artifact = null } = {}) {
  refiningArtifact = artifact;
  const templates = state.me?.templates || [];
  artTemplateSelect.replaceChildren();
  for (const t of templates) {
    const opt = new Option(`${t.label} (${t.stage})`, t.id);
    artTemplateSelect.append(opt);
  }
  const chosen = artifact?.template_type || templateType || templates.find((t) => t.stage === stage)?.id || templates[0]?.id || "";
  artTemplateSelect.value = chosen;
  artTemplateSelect.disabled = Boolean(artifact);
  updateArtTemplateMeta();

  artLegSelect.replaceChildren(new Option("All / Trip-wide", ""));
  for (const leg of state.tripDetail?.legs || []) {
    artLegSelect.append(new Option(leg.name, leg.id));
  }
  artLegSelect.value = artifact?.leg_id || "";

  document.getElementById("artifact-dialog-title").textContent = artifact ? `Refine "${artifact.title}"` : "Generate Travel Board";
  document.getElementById("artifact-dialog-subtitle").textContent = artifact
    ? "Updates this board in place while preserving participant comments & approvals on unchanged options."
    : "Choose a structured template and constraints. The AI will research and populate the board.";
  document.getElementById("art-submit-btn").textContent = artifact ? "Refine with AI" : "Generate with AI";
  document.getElementById("art-focus-input").value = "";
  artifactDialog.showModal();
}

function updateArtTemplateMeta() {
  const templates = state.me?.templates || [];
  const meta = templates.find((t) => t.id === artTemplateSelect.value);
  artTemplateDesc.textContent = meta?.description || "";
  document.getElementById("art-count-wrap").hidden = ["day_plan_proposal", "prep_checklist"].includes(artTemplateSelect.value);
  const starterBox = document.getElementById("art-starter-checklist-box");
  if (starterBox) {
    starterBox.hidden = Boolean(refiningArtifact) || artTemplateSelect.value !== "prep_checklist";
  }
}
artTemplateSelect.addEventListener("change", updateArtTemplateMeta);

for (const presetBtn of document.querySelectorAll("[data-checklist-preset]")) {
  presetBtn.addEventListener("click", () => {
    const presetKey = presetBtn.dataset.checklistPreset;
    if (!presetKey) return;
    artifactDialog.close("cancel");
    boardCallbacks.createStarterChecklist(presetKey);
  });
}

artifactDialog.addEventListener("close", async () => {
  const rv = artifactDialog.returnValue;
  artifactDialog.returnValue = "";
  if (rv !== "generate" || !state.activeTripId) return;
  const body = {
    template_type: artTemplateSelect.value,
    stage: refiningArtifact ? refiningArtifact.stage : state.activeStage,
    leg_id: artLegSelect.value,
    artifact_id: refiningArtifact ? refiningArtifact.id : "",
    option_count: Number(document.getElementById("art-count-select").value || 4),
    focus: document.getElementById("art-focus-input").value.trim(),
    model: modelSelect.value || null,
  };
  setMobilePanel("chat");
  try {
    await consumeSsePost(`/api/trips/${encodeURIComponent(state.activeTripId)}/artifacts/generate`, body);
  } catch (err) {
    showToast(err.message);
  }
});

// Manual Add / Edit Option & Checklist Item Dialog
const optionDialog = document.getElementById("option-dialog");
let optionDialogCtx = { artifact: null, option: null, groupId: "", item: null };

function openManualOptionDialog(artifact, { option = null, groupId = "", item = null } = {}) {
  optionDialogCtx = { artifact, option, groupId, item };
  const tpl = artifact.template_type;
  const isChecklist = tpl === "prep_checklist";
  const isEdit = Boolean(option || item);

  document.getElementById("option-dialog-title").textContent = isChecklist
    ? (isEdit ? "Edit Checklist Item" : `Add Item to "${artifact.title}"`)
    : (isEdit ? `Edit Option in "${artifact.title}"` : `Add Option to "${artifact.title}"`);
  document.getElementById("opt-submit-btn").textContent = isEdit
    ? "Save Changes"
    : (isChecklist ? "Add Item" : "Add to Board");

  const subLabels = {
    prep_checklist: "Timing / due (optional)",
    destination_comparison: "Country / region",
    route_options: "Pacing (e.g. Balanced, Relaxed)",
    flight_transit_matrix: "Carrier / airline / transit",
    stay_comparison: "Neighborhood / area",
  };
  document.getElementById("opt-sub-label").textContent = subLabels[tpl] || "Subtitle / location / carrier";

  const groupWrap = document.getElementById("opt-group-wrap");
  const groupSel = document.getElementById("opt-group-select");
  groupWrap.hidden = !isChecklist;
  if (isChecklist) {
    const groups = artifact.data?.groups || [];
    groupSel.replaceChildren();
    if (groups.length) {
      for (const g of groups) groupSel.append(new Option(g.name || g.id, g.id));
    } else {
      groupSel.append(new Option("Added Items", "grp-custom"));
    }
    groupSel.value = groupId || groups[0]?.id || "grp-custom";
  }

  const priceWrap = document.getElementById("opt-price-wrap");
  priceWrap.hidden = isChecklist || tpl === "route_options";

  if (isChecklist) {
    document.getElementById("opt-name-input").value = item?.text || "";
    document.getElementById("opt-sub-input").value = item?.due_timing || "";
    document.getElementById("opt-price-input").value = "";
    document.getElementById("opt-url-input").value = item?.link || "";
    document.getElementById("opt-notes-input").value = item?.notes || "";
  } else {
    document.getElementById("opt-name-input").value = option?.name || option?.title || option?.route_label || "";
    document.getElementById("opt-sub-input").value =
      option?.country || option?.pacing || option?.carrier || option?.neighborhood || "";
    let initPrice = "";
    if (tpl === "destination_comparison") {
      const m = String(option?.estimated_budget_pp || "").match(/^\s*\$?\s*(\d+(?:\.\d+)?)\s*$/);
      initPrice = m ? m[1] : "";
    } else if (tpl === "flight_transit_matrix") {
      initPrice = option?.estimated_price ?? "";
    } else if (tpl === "stay_comparison") {
      initPrice = option?.nightly_rate ?? "";
    } else {
      initPrice = option?.estimated_cost ?? "";
    }
    document.getElementById("opt-price-input").value = initPrice;
    setCurrencySelectValue(document.getElementById("opt-currency-select"), option?.currency || "USD");
    document.getElementById("opt-url-input").value = option?.booking_url || option?.links?.[0]?.url || "";
    document.getElementById("opt-notes-input").value =
      option?.tagline || option?.summary || option?.why_go || option?.notes || "";
  }
  optExtractor.reset();
  optionDialog.showModal();
}

optionDialog.addEventListener("close", async () => {
  const rv = optionDialog.returnValue;
  optionDialog.returnValue = "";
  optExtractor.reset();
  const { artifact: art, option: existingOpt, groupId: origGroupId, item: existingItem } = optionDialogCtx;
  if (rv !== "save" || !art || !state.activeTripId) return;
  const name = document.getElementById("opt-name-input").value.trim();
  if (!name) return;
  const sub = document.getElementById("opt-sub-input").value.trim();
  const priceRaw = document.getElementById("opt-price-input").value;
  const price = priceRaw !== "" ? Number(priceRaw) : null;
  const currency = document.getElementById("opt-currency-select").value || "USD";
  const url = document.getElementById("opt-url-input").value.trim();
  const notes = document.getElementById("opt-notes-input").value.trim();

  const nextData = structuredClone(art.data || {});
  const tpl = art.template_type;
  const isEdit = Boolean(existingOpt || existingItem);

  if (tpl === "prep_checklist") {
    nextData.groups = nextData.groups || [];
    const targetGroupId = document.getElementById("opt-group-select").value || "grp-custom";
    let targetGroup = nextData.groups.find((g) => g.id === targetGroupId);
    if (!targetGroup) {
      targetGroup = { id: targetGroupId, name: "Added Items", items: [] };
      nextData.groups.push(targetGroup);
    }
    targetGroup.items = targetGroup.items || [];
    if (existingItem) {
      const updated = { ...existingItem, text: name, due_timing: sub, notes, link: url };
      if (origGroupId && origGroupId !== targetGroupId) {
        const oldGrp = nextData.groups.find((g) => g.id === origGroupId);
        if (oldGrp) oldGrp.items = (oldGrp.items || []).filter((it) => it.id !== existingItem.id);
        targetGroup.items.push(updated);
      } else {
        const idx = targetGroup.items.findIndex((it) => it.id === existingItem.id);
        if (idx >= 0) targetGroup.items[idx] = updated;
        else targetGroup.items.push(updated);
      }
    } else {
      const id = `manual-${Date.now().toString(36)}`;
      targetGroup.items.push({ id, text: name, due_timing: sub, checked: false, notes, link: url });
    }
  } else {
    nextData.options = nextData.options || [];
    const buildUpdatedFields = (base = {}) => {
      if (tpl === "destination_comparison") {
        const nextBudget = price !== null
          ? (formatMoney(price, currency) || `${currency} ${price}`)
          : (base.estimated_budget_pp || "");
        const nextLinks = url
          ? [{ label: base.links?.[0]?.label || "Link", url }, ...(base.links || []).slice(1)]
          : (base.links || []).slice(1);
        return { ...base, name, country: sub, tagline: notes, estimated_budget_pp: nextBudget, currency, links: nextLinks };
      }
      if (tpl === "route_options") {
        return { ...base, title: name, pacing: sub, summary: notes, legs: base.legs || [] };
      }
      if (tpl === "flight_transit_matrix") {
        return { ...base, route_label: name, carrier: sub, estimated_price: price, currency, booking_url: url, notes };
      }
      if (tpl === "stay_comparison") {
        return { ...base, name, neighborhood: sub, nightly_rate: price, currency, booking_url: url, notes };
      }
      return { ...base, name, neighborhood: sub, estimated_cost: price, currency, booking_url: url, why_go: notes };
    };

    if (existingOpt) {
      const idx = nextData.options.findIndex((o) => o.id === existingOpt.id);
      if (idx >= 0) nextData.options[idx] = buildUpdatedFields(nextData.options[idx]);
      else nextData.options.push(buildUpdatedFields({ id: existingOpt.id }));
    } else {
      const id = `manual-${Date.now().toString(36)}`;
      nextData.options.push(buildUpdatedFields({ id }));
    }
  }

  try {
    const res = await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/artifacts/${encodeURIComponent(art.id)}`, {
      method: "PATCH",
      body: JSON.stringify({ data: nextData }),
    });
    const idx = state.tripDetail.artifacts.findIndex((a) => a.id === art.id);
    if (idx >= 0) state.tripDetail.artifacts[idx] = res.artifact;
    renderBoardPane();
    showToast(isEdit ? "Changes saved." : (tpl === "prep_checklist" ? "Checklist item added." : "Option added."));
  } catch (err) {
    showToast(err.message);
  }
});

// Lock / Edit Decision Dialog
const decisionDialog = document.getElementById("decision-dialog");
let decisionCtx = {};

function fillAttachmentSelect(selectEl, current = "") {
  selectEl.replaceChildren(new Option("None", ""));
  for (const u of state.tripDetail?.uploads || []) {
    selectEl.append(new Option(u.original_name || u.filename, u.filename));
  }
  selectEl.value = current || "";
}

const EXTRACTABLE_MIMES = new Set(["image/png", "image/jpeg", "image/webp", "image/gif", "image/heic", "image/heif", "application/pdf"]);
const EXTRACTABLE_EXT_RE = /\.(png|jpe?g|webp|gif|heic|heif|pdf)$/i;

function isExtractableFile(file) {
  if (!file) return false;
  if (file.type && (file.type.startsWith("image/") || file.type === "application/pdf")) return true;
  return EXTRACTABLE_EXT_RE.test(file.name || "");
}

function isExtractableUploadFilename(filename) {
  if (!filename) return false;
  const hit = (state.tripDetail?.uploads || []).find((u) => u.filename === filename);
  if (hit?.mime_type && EXTRACTABLE_MIMES.has(hit.mime_type)) return true;
  return EXTRACTABLE_EXT_RE.test(filename);
}

function normalizeScreenshotFile(file, titleHint = "") {
  const rawName = (file.name || "").trim();
  const isGeneric = !rawName || /^image\.(png|jpe?g|webp|gif)$/i.test(rawName);
  if (!isGeneric) return file;
  const extFromType = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/webp": "webp",
    "image/gif": "gif",
    "image/heic": "heic",
    "image/heif": "heif",
    "application/pdf": "pdf",
  }[file.type] || (rawName.split(".").pop() || "png").toLowerCase();
  const slug = (titleHint || "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 40);
  const stamp = new Date().toISOString().replace(/[-:T]/g, "").slice(0, 14);
  const name = slug ? `${slug}-conf.${extFromType}` : `booking-${stamp}.${extFromType}`;
  try {
    return new File([file], name, { type: file.type || "image/png" });
  } catch {
    return file;
  }
}

function flashAutofilled(elements) {
  for (const el of elements) {
    if (!el) continue;
    el.classList.remove("autofilled-flash");
    void el.offsetWidth;
    el.classList.add("autofilled-flash");
  }
}

function createScreenshotExtractor({
  dialog,
  prefix,
  attachSelectEl = null,
  snippetInputEl = null,
  snippetBtnEl = null,
  target,
  getStage,
  getTemplateType = null,
  getExistingTitle,
  onExtracted,
}) {
  const zone = document.getElementById(`${prefix}-extract-zone`);
  const thumb = document.getElementById(`${prefix}-extract-thumb`);
  const browseBtn = document.getElementById(`${prefix}-extract-browse-btn`);
  const attachBtn = document.getElementById(`${prefix}-extract-attach-btn`);
  const fileEl = document.getElementById(`${prefix}-extract-file-input`);
  const loadingEl = document.getElementById(`${prefix}-extract-loading`);
  const statusEl = document.getElementById(`${prefix}-extract-status`);
  const errorEl = document.getElementById(`${prefix}-extract-error`);

  let abortCtrl = null;
  let previewUrl = "";
  let dragDepth = 0;

  function revokePreview() {
    if (previewUrl) {
      URL.revokeObjectURL(previewUrl);
      previewUrl = "";
    }
  }

  function syncAttachBtn() {
    if (attachBtn && attachSelectEl) {
      attachBtn.hidden = !isExtractableUploadFilename(attachSelectEl.value);
    }
  }

  function setBusy(busy) {
    loadingEl.hidden = !busy;
    browseBtn.disabled = busy;
    if (attachBtn) attachBtn.disabled = busy;
    if (snippetBtnEl) snippetBtnEl.disabled = busy;
    if (snippetInputEl) snippetInputEl.disabled = busy;
    zone.classList.toggle("is-busy", busy);
  }

  function showPreviewForFile(file) {
    revokePreview();
    if (file && file.type && file.type.startsWith("image/")) {
      previewUrl = URL.createObjectURL(file);
      thumb.src = previewUrl;
      thumb.hidden = false;
    } else {
      thumb.hidden = true;
      thumb.removeAttribute("src");
    }
  }

  function showPreviewForUpload(filename) {
    revokePreview();
    const hit = (state.tripDetail?.uploads || []).find((u) => u.filename === filename);
    if (filename && state.activeTripId && hit?.mime_type?.startsWith("image/")) {
      thumb.src = `/api/trips/${encodeURIComponent(state.activeTripId)}/uploads/${encodeURIComponent(filename)}`;
      thumb.hidden = false;
    } else {
      thumb.hidden = true;
      thumb.removeAttribute("src");
    }
  }

  function reset() {
    if (abortCtrl) {
      abortCtrl.abort();
      abortCtrl = null;
    }
    dragDepth = 0;
    zone.classList.remove("drag-over", "is-busy");
    revokePreview();
    thumb.hidden = true;
    thumb.removeAttribute("src");
    loadingEl.hidden = true;
    statusEl.hidden = true;
    statusEl.textContent = "";
    errorEl.hidden = true;
    errorEl.textContent = "";
    browseBtn.disabled = false;
    if (attachBtn) attachBtn.disabled = false;
    if (snippetBtnEl) snippetBtnEl.disabled = false;
    if (snippetInputEl) {
      snippetInputEl.disabled = false;
      snippetInputEl.value = "";
    }
    fileEl.value = "";
    syncAttachBtn();
  }

  async function runExtraction({ file = null, existingFilename = "", snippetText = "" }) {
    if (!state.activeTripId) return;
    if (abortCtrl) abortCtrl.abort();
    abortCtrl = new AbortController();

    errorEl.hidden = true;
    errorEl.textContent = "";
    statusEl.hidden = true;
    statusEl.textContent = "";

    const form = new FormData();
    form.append("target", target);
    form.append("stage", getStage ? getStage() : "");
    if (getTemplateType) form.append("template_type", getTemplateType() || "");
    form.append("existing_title", getExistingTitle ? getExistingTitle() : "");
    const cleanSnippet = String(snippetText || "").trim();
    if (file) {
      const named = normalizeScreenshotFile(file, getExistingTitle ? getExistingTitle() : "");
      form.append("file", named);
      showPreviewForFile(named);
    } else if (existingFilename) {
      form.append("existing_filename", existingFilename);
      showPreviewForUpload(existingFilename);
    } else if (cleanSnippet) {
      form.append("snippet_text", cleanSnippet.slice(0, 8000));
      revokePreview();
      thumb.hidden = true;
      thumb.removeAttribute("src");
    } else {
      return;
    }

    setBusy(true);
    try {
      const res = await apiJson(
        `/api/trips/${encodeURIComponent(state.activeTripId)}/extract-booking`,
        { method: "POST", body: form, signal: abortCtrl.signal },
      );
      if (Array.isArray(res.uploads) && state.tripDetail) {
        state.tripDetail.uploads = res.uploads;
        renderUploads();
        if (attachSelectEl) {
          const selectedName = res.upload?.filename || attachSelectEl.value;
          fillAttachmentSelect(attachSelectEl, selectedName);
          syncAttachBtn();
        }
      }
      const filled = onExtracted(res.extracted || {}, res.upload || null) || [];
      flashAutofilled(filled.map((f) => f.el));
      const labels = filled.map((f) => f.label).filter(Boolean);
      const attachNote = res.upload?.filename ? ` · Attached ${res.upload.filename}` : "";
      const sourceLabel = cleanSnippet && !file && !existingFilename ? "Snippet" : "Screenshot";
      statusEl.textContent = labels.length
        ? `✓ Filled by Gemini Helium: ${labels.join(", ")}${attachNote}`
        : `✓ ${sourceLabel} read by Gemini Helium${attachNote} — no new fields found to fill.`;
      statusEl.hidden = false;
    } catch (err) {
      if (err?.name === "AbortError") return;
      errorEl.textContent = err?.message || "Could not extract details.";
      errorEl.hidden = false;
    } finally {
      setBusy(false);
    }
  }

  browseBtn.addEventListener("click", () => fileEl.click());
  fileEl.addEventListener("change", () => {
    const f = fileEl.files?.[0];
    fileEl.value = "";
    if (f) runExtraction({ file: f });
  });
  attachSelectEl?.addEventListener("change", syncAttachBtn);
  attachBtn?.addEventListener("click", () => {
    if (attachSelectEl?.value) runExtraction({ existingFilename: attachSelectEl.value });
  });
  if (snippetBtnEl && snippetInputEl) {
    const triggerSnippet = () => {
      const txt = snippetInputEl.value.trim();
      if (!txt) {
        snippetInputEl.focus();
        return;
      }
      runExtraction({ snippetText: txt });
    };
    snippetBtnEl.addEventListener("click", triggerSnippet);
    snippetInputEl.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        if (event.isComposing || event.keyCode === 229) return;
        event.preventDefault();
        triggerSnippet();
      }
    });
  }

  function isZoneDisabled() {
    return !zone || zone.hidden || Boolean(zone.closest("[hidden]"));
  }

  function ensureZoneDisclosed() {
    const parentDetails = zone?.closest("details");
    if (parentDetails && !parentDetails.open) {
      parentDetails.open = true;
    }
  }

  window.addEventListener("paste", (event) => {
    if (!dialog.open || isZoneDisabled()) return;
    const dt = event.clipboardData;
    if (!dt) return;
    let imageFile = null;
    for (const item of dt.items || []) {
      if (item.kind === "file") {
        const candidate = item.getAsFile();
        if (isExtractableFile(candidate)) {
          imageFile = candidate;
          break;
        }
      }
    }
    if (!imageFile) {
      for (const candidate of dt.files || []) {
        if (isExtractableFile(candidate)) {
          imageFile = candidate;
          break;
        }
      }
    }
    const plainText = (dt.getData("text/plain") || "").trim();
    if (!imageFile) {
      if (
        snippetInputEl
        && plainText.length >= 8
        && zone.contains(event.target)
        && event.target !== snippetInputEl
      ) {
        ensureZoneDisclosed();
        event.preventDefault();
        snippetInputEl.value = plainText.slice(0, 2000);
        runExtraction({ snippetText: plainText.slice(0, 2000) });
      }
      return;
    }
    if (plainText && !zone.contains(event.target)) return;
    ensureZoneDisclosed();
    event.preventDefault();
    runExtraction({ file: imageFile });
  });

  dialog.addEventListener("dragenter", (event) => {
    if (isZoneDisabled()) return;
    if (!Array.from(event.dataTransfer?.types || []).includes("Files")) return;
    event.preventDefault();
    dragDepth += 1;
    zone.classList.add("drag-over");
  });
  dialog.addEventListener("dragover", (event) => {
    if (isZoneDisabled()) return;
    if (!Array.from(event.dataTransfer?.types || []).includes("Files")) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = "copy";
  });
  dialog.addEventListener("dragleave", (event) => {
    if (isZoneDisabled()) return;
    if (!Array.from(event.dataTransfer?.types || []).includes("Files")) return;
    dragDepth = Math.max(0, dragDepth - 1);
    if (dragDepth === 0) zone.classList.remove("drag-over");
  });
  dialog.addEventListener("drop", (event) => {
    if (isZoneDisabled()) return;
    const files = event.dataTransfer?.files;
    if (!files?.length) return;
    event.preventDefault();
    dragDepth = 0;
    zone.classList.remove("drag-over");
    ensureZoneDisclosed();
    const candidate = Array.from(files).find(isExtractableFile);
    if (candidate) {
      runExtraction({ file: candidate });
    } else {
      errorEl.textContent = "Please drop an image screenshot (PNG, JPEG, WebP, HEIC) or PDF confirmation.";
      errorEl.hidden = false;
    }
  });

  return { reset, syncAttachBtn };
}

const optExtractor = createScreenshotExtractor({
  dialog: optionDialog,
  prefix: "opt",
  snippetInputEl: document.getElementById("opt-snippet-input"),
  snippetBtnEl: document.getElementById("opt-extract-text-btn"),
  target: "option",
  getStage: () => optionDialogCtx.artifact?.stage || state.activeStage,
  getTemplateType: () => optionDialogCtx.artifact?.template_type || "",
  getExistingTitle: () => document.getElementById("opt-name-input").value.trim(),
  onExtracted(ext) {
    const filled = [];
    const nameEl = document.getElementById("opt-name-input");
    const subEl = document.getElementById("opt-sub-input");
    const priceWrap = document.getElementById("opt-price-wrap");
    const priceEl = document.getElementById("opt-price-input");
    const curEl = document.getElementById("opt-currency-select");
    const urlEl = document.getElementById("opt-url-input");
    const notesEl = document.getElementById("opt-notes-input");

    if (ext.title && !nameEl.value.trim()) {
      nameEl.value = ext.title;
      filled.push({ el: nameEl, label: "Name" });
    }
    const subVal = ext.subtitle || ext.location || "";
    if (subVal && !subEl.value.trim()) {
      subEl.value = subVal;
      filled.push({ el: subEl, label: "Subtitle" });
    }
    if (!priceWrap.hidden && ext.estimated_cost !== null && ext.estimated_cost !== undefined) {
      priceEl.value = String(ext.estimated_cost);
      filled.push({ el: priceEl, label: "Price" });
    }
    if (!priceWrap.hidden && ext.currency) {
      setCurrencySelectValue(curEl, ext.currency);
      filled.push({ el: curEl, label: "Currency" });
    }
    if (ext.booking_url && !urlEl.value.trim()) {
      urlEl.value = ext.booking_url;
      filled.push({ el: urlEl, label: "URL" });
    }
    const noteBits = [];
    if (ext.location && ext.location !== subVal && !(ext.notes || "").includes(ext.location)) {
      noteBits.push(ext.location);
    }
    if (ext.notes) noteBits.push(ext.notes);
    const noteText = noteBits.join(" · ").slice(0, 400);
    if (noteText) {
      const existing = notesEl.value.trim();
      if (!existing) {
        notesEl.value = noteText;
        filled.push({ el: notesEl, label: "Notes" });
      } else if (!existing.includes(noteText)) {
        notesEl.value = `${noteText} · ${existing}`.slice(0, 400);
        filled.push({ el: notesEl, label: "Notes" });
      }
    }
    return filled;
  },
});

const decExtractor = createScreenshotExtractor({
  dialog: decisionDialog,
  prefix: "dec",
  attachSelectEl: document.getElementById("dec-attach-select"),
  target: "decision",
  getStage: () => decisionCtx.stage || state.activeStage,
  getExistingTitle: () => document.getElementById("dec-title-input").value.trim(),
  onExtracted(ext) {
    cancelDecisionHeliumPrefill();
    const filled = [];
    const titleEl = document.getElementById("dec-title-input");
    const summaryEl = document.getElementById("dec-summary-input");
    const legEl = document.getElementById("dec-leg-select");
    const statusEl = document.getElementById("dec-status-select");
    const confEl = document.getElementById("dec-conf-input");
    const costEl = document.getElementById("dec-cost-input");
    const urlEl = document.getElementById("dec-url-input");

    if (ext.title && !titleEl.value.trim()) {
      titleEl.value = ext.title;
      filled.push({ el: titleEl, label: "Title" });
    }
    if (ext.summary) {
      const cur = summaryEl.value.trim();
      if (!cur) {
        summaryEl.value = ext.summary;
        filled.push({ el: summaryEl, label: "Summary" });
      } else if (!cur.includes(ext.summary)) {
        summaryEl.value = `${ext.summary} · ${cur}`.slice(0, 300);
        filled.push({ el: summaryEl, label: "Summary" });
      }
    }
    if (ext.leg_name && !legEl.value) {
      const targetLeg = ext.leg_name.trim().toLowerCase();
      const match = (state.tripDetail?.legs || []).find((l) => {
        const ln = (l.name || "").trim().toLowerCase();
        return ln === targetLeg || ln.includes(targetLeg) || targetLeg.includes(ln);
      });
      if (match) {
        legEl.value = match.id;
        filled.push({ el: legEl, label: "Stop" });
      }
    }
    if (ext.booking_status && ["decided", "to_book", "booked"].includes(ext.booking_status)) {
      statusEl.value = ext.booking_status;
      filled.push({ el: statusEl, label: "Status" });
    }
    if (ext.confirmation_code) {
      confEl.value = ext.confirmation_code;
      filled.push({ el: confEl, label: "Confirmation code" });
    }
    if (ext.estimated_cost !== null && ext.estimated_cost !== undefined) {
      costEl.value = String(ext.estimated_cost);
      filled.push({ el: costEl, label: "Cost" });
    }
    if (ext.currency) {
      decisionCtx.extractedCurrency = ext.currency;
      const curSel = document.getElementById("dec-currency-select");
      setCurrencySelectValue(curSel, ext.currency);
      filled.push({ el: curSel, label: "Currency" });
    }
    if (ext.booking_url && !urlEl.value.trim()) {
      urlEl.value = ext.booking_url;
      filled.push({ el: urlEl, label: "Booking URL" });
    }
    decisionCtx.extractedDetails = {
      ...(decisionCtx.extractedDetails || {}),
      ...(ext.date ? { date: ext.date } : {}),
      ...(ext.address ? { address: ext.address } : {}),
    };
    return filled;
  },
});

const decForm = document.getElementById("decision-form");
const decPrefillBar = document.getElementById("dec-prefill-bar");
const decPrefillDot = document.getElementById("dec-prefill-dot");
const decPrefillStatus = document.getElementById("dec-prefill-status");
const decPrefillBtn = document.getElementById("dec-prefill-btn");
const decApplyLegsBox = document.getElementById("dec-apply-legs-box");
const decApplyLegsCheck = document.getElementById("dec-apply-legs-check");
const decStartDateWrap = document.getElementById("dec-start-date-wrap");
const decMetaRow = document.getElementById("dec-meta-row");
const decStatusSelect = document.getElementById("dec-status-select");
const decBookingDetails = document.getElementById("dec-booking-details");

let decPrefillAbort = null;
const decDirtyFields = new Set();

function escapeRegExp(str) {
  return String(str || "").replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function inferLegIdForDecision(legs = [], { stage = "", artifact = null, option = null } = {}) {
  if (stage === "destinations" || !Array.isArray(legs) || !legs.length) return "";
  if (artifact?.leg_id && legs.some((l) => l.id === artifact.leg_id)) {
    return artifact.leg_id;
  }
  const optText = [
    option?.address,
    option?.neighborhood,
    option?.name,
    option?.title,
    option?.direction_or_leg,
    option?.route_label,
  ]
    .filter(Boolean)
    .join(" ")
    .toLowerCase();
  const fullText = [optText, artifact?.title, artifact?.summary].filter(Boolean).join(" ").toLowerCase();

  const sortedLegs = [...legs]
    .filter((l) => l?.id && String(l.name || "").trim())
    .sort((a, b) => String(b.name || "").length - String(a.name || "").length);

  for (const hay of [optText, fullText]) {
    if (!hay) continue;
    for (const leg of sortedLegs) {
      const name = String(leg.name || "").trim().toLowerCase();
      if (name.length < 2) continue;
      const rx = new RegExp(`(^|[^\\p{L}\\p{N}])${escapeRegExp(name)}([^\\p{L}\\p{N}]|$)`, "u");
      if (rx.test(hay)) return leg.id;
    }
    for (const leg of sortedLegs) {
      const name = String(leg.name || "").trim().toLowerCase();
      if (name.length >= 3 && hay.includes(name)) return leg.id;
    }
  }
  if (stage === "accommodations" && sortedLegs.length === 1) {
    return sortedLegs[0].id;
  }
  return "";
}

function computeFallbackOptionCost(option, matchedLeg) {
  if (!option) return "";
  if (option.total_estimate !== null && option.total_estimate !== undefined && option.total_estimate !== "") {
    return option.total_estimate;
  }
  if (option.estimated_price !== null && option.estimated_price !== undefined && option.estimated_price !== "") {
    return option.estimated_price;
  }
  if (option.nightly_rate !== null && option.nightly_rate !== undefined && option.nightly_rate !== "") {
    const rate = Number(option.nightly_rate);
    const nights = Number(matchedLeg?.nights || 0);
    if (Number.isFinite(rate) && rate > 0 && Number.isFinite(nights) && nights > 0) {
      return Math.round(rate * nights * 100) / 100;
    }
    return option.nightly_rate;
  }
  return "";
}

function cancelDecisionHeliumPrefill() {
  if (decPrefillAbort) {
    decPrefillAbort.abort();
    decPrefillAbort = null;
  }
  if (decPrefillDot) decPrefillDot.hidden = true;
  if (decPrefillBtn) decPrefillBtn.disabled = false;
}

async function runDecisionHeliumPrefill({ force = false } = {}) {
  if (!state.activeTripId || !decisionDialog.open) return;
  cancelDecisionHeliumPrefill();
  const ctrl = new AbortController();
  decPrefillAbort = ctrl;

  const isDestinationStage = decisionCtx.stage === "destinations";
  if (decPrefillBar) {
    decPrefillBar.hidden = false;
    decPrefillBar.classList.remove("is-ready");
  }
  if (decPrefillDot) decPrefillDot.hidden = false;
  if (decPrefillStatus) {
    decPrefillStatus.textContent = "Auto-filling decision from trip context with Gemini Helium…";
  }
  if (decPrefillBtn) {
    decPrefillBtn.disabled = true;
    decPrefillBtn.textContent = "Filling…";
  }

  try {
    const res = await apiJson(
      `/api/trips/${encodeURIComponent(state.activeTripId)}/decisions/prefill`,
      {
        method: "POST",
        signal: ctrl.signal,
        body: JSON.stringify({
          stage: decisionCtx.stage || state.activeStage,
          artifact_id: decisionCtx.artifact?.id || "",
          option_id: decisionCtx.option?.id || "",
          decision_id: decisionCtx.decision?.id || "",
          title_hint: document.getElementById("dec-title-input").value.trim(),
          summary_hint: document.getElementById("dec-summary-input").value.trim(),
        }),
      },
    );
    if (ctrl.signal.aborted || !decisionDialog.open) return;

    const pf = res?.prefill || {};
    const filled = [];
    const canFill = (el) => Boolean(el && (force || !decDirtyFields.has(el.id)));

    const titleEl = document.getElementById("dec-title-input");
    const summaryEl = document.getElementById("dec-summary-input");
    const legEl = document.getElementById("dec-leg-select");
    const statusEl = decStatusSelect;
    const confEl = document.getElementById("dec-conf-input");
    const costEl = document.getElementById("dec-cost-input");
    const curEl = document.getElementById("dec-currency-select");
    const urlEl = document.getElementById("dec-url-input");
    const attachEl = document.getElementById("dec-attach-select");
    const startDateEl = document.getElementById("dec-start-date-input");

    if (pf.title && canFill(titleEl) && (force || !titleEl.value.trim())) {
      if (titleEl.value.trim() !== pf.title) {
        titleEl.value = pf.title;
        filled.push({ el: titleEl, label: "Title" });
      }
    }
    if (pf.summary && canFill(summaryEl) && summaryEl.value.trim() !== pf.summary) {
      summaryEl.value = pf.summary;
      filled.push({ el: summaryEl, label: "Summary" });
    }

    if (isDestinationStage) {
      if (
        pf.trip_start_date
        && canFill(startDateEl)
        && decStartDateWrap
        && !decStartDateWrap.hidden
        && startDateEl.value !== pf.trip_start_date
      ) {
        startDateEl.value = pf.trip_start_date;
        filled.push({ el: startDateEl, label: "Start date" });
      }
    } else {
      if (
        pf.leg_id
        && canFill(legEl)
        && Array.from(legEl.options).some((o) => o.value === pf.leg_id)
        && legEl.value !== pf.leg_id
      ) {
        legEl.value = pf.leg_id;
        filled.push({ el: legEl, label: "Stop" });
      }
      if (
        pf.booking_status
        && ["decided", "to_book", "booked"].includes(pf.booking_status)
        && canFill(statusEl)
        && statusEl.value !== pf.booking_status
      ) {
        statusEl.value = pf.booking_status;
        filled.push({ el: statusEl, label: "Status" });
      }
      let revealBookingDetails = pf.booking_status === "booked";
      if (pf.confirmation_code && canFill(confEl) && confEl.value.trim() !== pf.confirmation_code) {
        confEl.value = pf.confirmation_code;
        filled.push({ el: confEl, label: "Confirmation code" });
        revealBookingDetails = true;
      }
      if (
        pf.estimated_cost !== null
        && pf.estimated_cost !== undefined
        && canFill(costEl)
        && String(pf.estimated_cost) !== costEl.value
      ) {
        costEl.value = String(pf.estimated_cost);
        filled.push({ el: costEl, label: "Cost" });
      }
      if (pf.currency && canFill(curEl) && curEl.value !== pf.currency) {
        setCurrencySelectValue(curEl, pf.currency);
        filled.push({ el: curEl, label: "Currency" });
      }
      if (pf.booking_url && canFill(urlEl) && urlEl.value.trim() !== pf.booking_url) {
        urlEl.value = pf.booking_url;
        filled.push({ el: urlEl, label: "Booking URL" });
      }
      if (
        pf.attachment_filename
        && canFill(attachEl)
        && Array.from(attachEl.options).some((o) => o.value === pf.attachment_filename)
        && attachEl.value !== pf.attachment_filename
      ) {
        attachEl.value = pf.attachment_filename;
        decExtractor.syncAttachBtn();
        filled.push({ el: attachEl, label: "Attachment" });
        revealBookingDetails = true;
      }
      if (revealBookingDetails && decBookingDetails && !decBookingDetails.hidden) {
        decBookingDetails.open = true;
      }
    }

    decisionCtx.extractedDetails = {
      ...(decisionCtx.extractedDetails || {}),
      ...(pf.date ? { date: pf.date } : {}),
      ...(pf.address ? { address: pf.address } : {}),
    };

    flashAutofilled(filled.map((f) => f.el));
    const labels = filled.map((f) => f.label).filter(Boolean);
    if (decPrefillBar) decPrefillBar.classList.add("is-ready");
    if (decPrefillDot) decPrefillDot.hidden = true;
    if (decPrefillStatus) {
      decPrefillStatus.textContent = labels.length
        ? `✓ Filled by Gemini Helium: ${labels.join(", ")}`
        : "✓ Verified by Gemini Helium from trip context";
    }
    if (decPrefillBtn) {
      decPrefillBtn.disabled = false;
      decPrefillBtn.textContent = "↻ Re-fill";
    }
  } catch (err) {
    if (err?.name === "AbortError" || ctrl.signal.aborted) return;
    if (decPrefillDot) decPrefillDot.hidden = true;
    if (decPrefillStatus) {
      decPrefillStatus.textContent = "Using local trip defaults — click Fill with Helium to retry.";
    }
    if (decPrefillBtn) {
      decPrefillBtn.disabled = false;
      decPrefillBtn.textContent = "✦ Fill with Helium";
    }
  } finally {
    if (decPrefillAbort === ctrl) decPrefillAbort = null;
  }
}

decForm?.addEventListener("input", (event) => {
  const id = event.target?.id;
  if (id) decDirtyFields.add(id);
});
decForm?.addEventListener("change", (event) => {
  const id = event.target?.id;
  if (id) decDirtyFields.add(id);
});
decPrefillBtn?.addEventListener("click", () => {
  runDecisionHeliumPrefill({ force: true });
});

decApplyLegsCheck?.addEventListener("change", () => {
  if (decStartDateWrap) decStartDateWrap.hidden = !decApplyLegsCheck.checked;
});

decStatusSelect?.addEventListener("change", () => {
  if (decStatusSelect.value === "booked" && decBookingDetails && !decBookingDetails.hidden) {
    decBookingDetails.open = true;
  }
});

decForm?.addEventListener(
  "invalid",
  (event) => {
    if (decBookingDetails && !decBookingDetails.hidden && !decBookingDetails.open && decBookingDetails.contains(event.target)) {
      decBookingDetails.open = true;
    }
  },
  true,
);

function openDecisionDialog({ stage = state.activeStage, artifact = null, option = null, decision = null } = {}) {
  cancelDecisionHeliumPrefill();
  decDirtyFields.clear();
  const resolvedStage = decision?.stage || stage;
  const isDestinationStage = resolvedStage === "destinations";
  const legs = state.tripDetail?.legs || [];
  decisionCtx = {
    stage: resolvedStage,
    artifact,
    option,
    decision,
    extractedCurrency: decision?.currency || option?.currency || "",
    extractedDetails: {},
  };
  document.getElementById("decision-dialog-title").textContent = decision ? "Edit Saved Decision" : "Save Trip Decision";

  const legSel = document.getElementById("dec-leg-select");
  legSel.replaceChildren(new Option("Trip-wide", ""));
  for (const l of legs) {
    legSel.append(new Option(l.name, l.id));
  }

  const title = decision?.title || option?.name || option?.title || option?.route_label || "";
  const summary = decision?.summary || option?.tagline || option?.summary || option?.neighborhood || option?.carrier || "";
  document.getElementById("dec-title-input").value = title;
  document.getElementById("dec-summary-input").value = summary;

  if (decMetaRow) decMetaRow.hidden = isDestinationStage;
  if (decBookingDetails) decBookingDetails.hidden = isDestinationStage;

  if (isDestinationStage) {
    legSel.value = "";
    decStatusSelect.value = "decided";
    document.getElementById("dec-conf-input").value = "";
    document.getElementById("dec-cost-input").value = "";
    setCurrencySelectValue(document.getElementById("dec-currency-select"), "USD");
    document.getElementById("dec-url-input").value = "";
    fillAttachmentSelect(document.getElementById("dec-attach-select"), "");
    if (decBookingDetails) decBookingDetails.open = false;
  } else {
    const inferredLegId = decision?.leg_id || inferLegIdForDecision(legs, { stage: resolvedStage, artifact, option });
    const matchedLeg = legs.find((l) => l.id === inferredLegId) || null;
    legSel.value = inferredLegId;
    decStatusSelect.value = decision?.booking_status || "decided";
    document.getElementById("dec-conf-input").value = decision?.confirmation_code || "";
    document.getElementById("dec-cost-input").value =
      decision?.estimated_cost ?? computeFallbackOptionCost(option, matchedLeg);
    setCurrencySelectValue(document.getElementById("dec-currency-select"), decision?.currency || option?.currency || "USD");
    document.getElementById("dec-url-input").value = decision?.booking_url || option?.booking_url || "";
    fillAttachmentSelect(document.getElementById("dec-attach-select"), decision?.attachment_filename || "");
    // Exploratory option from a board starts collapsed; editing a saved decision or adding manually starts expanded.
    if (decBookingDetails) decBookingDetails.open = Boolean(decision) || !option;
  }

  const canApplyLegs = Boolean(
    !decision
    && isDestinationStage
    && artifact
    && ["destination_comparison", "route_options"].includes(artifact.template_type),
  );
  decApplyLegsBox.hidden = !canApplyLegs;
  decApplyLegsCheck.checked = canApplyLegs;
  if (decStartDateWrap) decStartDateWrap.hidden = !decApplyLegsCheck.checked;
  document.getElementById("dec-start-date-input").value =
    canApplyLegs ? (legs.find((l) => l.start_date)?.start_date || "") : "";

  decExtractor.reset();
  decisionDialog.showModal();

  if (decPrefillBar) {
    decPrefillBar.hidden = false;
    decPrefillBar.classList.remove("is-ready");
  }
  if (!decision && option) {
    runDecisionHeliumPrefill({ force: false });
  } else {
    if (decPrefillDot) decPrefillDot.hidden = true;
    if (decPrefillStatus) {
      decPrefillStatus.textContent = decision
        ? "Refresh details from your trip & chat with Gemini Helium."
        : "Already decided in chat? Let Gemini Helium fill this from trip context.";
    }
    if (decPrefillBtn) {
      decPrefillBtn.disabled = false;
      decPrefillBtn.textContent = "✦ Fill with Helium";
    }
  }
}

decisionDialog.addEventListener("close", async () => {
  const rv = decisionDialog.returnValue;
  decisionDialog.returnValue = "";
  cancelDecisionHeliumPrefill();
  decExtractor.reset();
  if (rv !== "save" || !state.activeTripId) return;
  const isDestinationStage = decisionCtx.stage === "destinations";
  const prev = decisionCtx.decision;
  const costVal = document.getElementById("dec-cost-input").value;
  const extraDetails = decisionCtx.extractedDetails || {};
  const mergedDetails = Object.keys(extraDetails).length
    ? { ...(prev?.details || {}), ...extraDetails }
    : undefined;
  let base;
  if (isDestinationStage) {
    base = prev
      ? {
          title: document.getElementById("dec-title-input").value.trim(),
          summary: document.getElementById("dec-summary-input").value.trim(),
          leg_id: prev.leg_id || "",
          booking_status: prev.booking_status || "decided",
          confirmation_code: prev.confirmation_code || "",
          estimated_cost: prev.estimated_cost ?? null,
          currency: prev.currency || "USD",
          booking_url: prev.booking_url || "",
          attachment_filename: prev.attachment_filename || "",
        }
      : {
          title: document.getElementById("dec-title-input").value.trim(),
          summary: document.getElementById("dec-summary-input").value.trim(),
          leg_id: "",
          booking_status: "decided",
          confirmation_code: "",
          estimated_cost: null,
          currency: "USD",
          booking_url: "",
          attachment_filename: "",
        };
  } else {
    base = {
      title: document.getElementById("dec-title-input").value.trim(),
      summary: document.getElementById("dec-summary-input").value.trim(),
      leg_id: document.getElementById("dec-leg-select").value,
      booking_status: document.getElementById("dec-status-select").value,
      confirmation_code: document.getElementById("dec-conf-input").value.trim(),
      estimated_cost: costVal !== "" ? Number(costVal) : null,
      currency: document.getElementById("dec-currency-select").value || "USD",
      booking_url: document.getElementById("dec-url-input").value.trim(),
      attachment_filename: document.getElementById("dec-attach-select").value,
      ...(mergedDetails ? { details: mergedDetails } : {}),
    };
  }
  const applyLegs = !decApplyLegsBox.hidden && decApplyLegsCheck.checked;
  try {
    let bundle;
    if (prev) {
      bundle = await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/decisions/${encodeURIComponent(prev.id)}`, {
        method: "PATCH",
        body: JSON.stringify(base),
      });
    } else {
      bundle = await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/decisions`, {
        method: "POST",
        body: JSON.stringify({
          ...base,
          stage: decisionCtx.stage,
          artifact_id: decisionCtx.artifact?.id || "",
          option_id: decisionCtx.option?.id || "",
          replace_existing: decisionCtx.stage !== "flights",
          apply_legs: applyLegs,
          trip_start_date: applyLegs ? document.getElementById("dec-start-date-input").value : "",
        }),
      });
    }
    applyScheduleBundle(bundle);
    showToast("Decision saved.");
  } catch (err) {
    showToast(err.message);
  }
});

// Leg Dialog
const legDialog = document.getElementById("leg-dialog");
const legStartInput = document.getElementById("leg-start-input");
const legEndInput = document.getElementById("leg-end-input");
const legNightsInput = document.getElementById("leg-nights-input");
const legDeleteBtn = document.getElementById("leg-delete-btn");
let editingLeg = null;

function formatUtcIsoDate(ms) {
  const d = new Date(ms);
  const y = d.getUTCFullYear();
  const m = String(d.getUTCMonth() + 1).padStart(2, "0");
  const day = String(d.getUTCDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

function addPlainDays(iso, deltaDays) {
  const parts = parsePlainDate(iso);
  if (!parts) return "";
  const ms = Date.UTC(parts.year, parts.month - 1, parts.day) + Math.round(Number(deltaDays)) * 86400000;
  return formatUtcIsoDate(ms);
}

legStartInput.addEventListener("change", () => {
  const start = legStartInput.value;
  if (!parsePlainDate(start)) return;
  const end = legEndInput.value;
  const diff = diffPlainDays(start, end);
  if (diff !== null && diff >= 0) {
    legNightsInput.value = String(diff);
    return;
  }
  const nights = Number(legNightsInput.value);
  if (legNightsInput.value !== "" && Number.isFinite(nights) && nights >= 0) {
    legEndInput.value = addPlainDays(start, nights);
  }
});

legEndInput.addEventListener("change", () => {
  const start = legStartInput.value;
  const end = legEndInput.value;
  const diff = diffPlainDays(start, end);
  if (diff !== null && diff >= 0) {
    legNightsInput.value = String(diff);
  } else if (parsePlainDate(end) && !start) {
    const nights = Number(legNightsInput.value);
    if (legNightsInput.value !== "" && Number.isFinite(nights) && nights > 0) {
      legStartInput.value = addPlainDays(end, -nights);
    }
  }
});

legNightsInput.addEventListener("input", () => {
  const start = legStartInput.value;
  const nights = Number(legNightsInput.value);
  if (parsePlainDate(start) && legNightsInput.value !== "" && Number.isFinite(nights) && nights >= 0) {
    legEndInput.value = addPlainDays(start, nights);
  }
});

legDeleteBtn.addEventListener("click", async () => {
  const leg = editingLeg;
  if (!leg || !state.activeTripId) return;
  legDialog.close("cancel");
  const ok = await confirmAction({
    title: `Delete stop "${leg.name}"?`,
    body: "Remove this stop from the trip itinerary? Linked schedule items will stay in your trip.",
    confirmLabel: "Delete stop",
    danger: true,
  });
  if (!ok) return;
  try {
    const bundle = await apiJson(
      `/api/trips/${encodeURIComponent(state.activeTripId)}/legs/${encodeURIComponent(leg.id)}`,
      { method: "DELETE" },
    );
    applyScheduleBundle(bundle);
    showToast(`Removed stop "${leg.name}".`);
  } catch (err) {
    showToast(err.message);
  }
});

function openLegDialog(leg) {
  editingLeg = leg;
  document.getElementById("leg-dialog-title").textContent = leg ? `Edit Stop: ${leg.name}` : "Add Trip Stop / Leg";
  document.getElementById("leg-name-input").value = leg?.name || "";
  document.getElementById("leg-country-input").value = leg?.country || "";
  const legTzInput = document.getElementById("leg-tz-input");
  if (legTzInput) legTzInput.value = leg?.timezone || "";
  legStartInput.value = leg?.start_date || "";
  legEndInput.value = leg?.end_date || "";
  legNightsInput.value = leg?.nights ?? 3;
  document.getElementById("leg-notes-input").value = leg?.notes || "";
  legDeleteBtn.hidden = !leg;
  legDialog.showModal();
}

legDialog.addEventListener("close", async () => {
  const rv = legDialog.returnValue;
  legDialog.returnValue = "";
  if (rv !== "save" || !state.activeTripId) return;
  const payload = {
    name: document.getElementById("leg-name-input").value.trim(),
    country: document.getElementById("leg-country-input").value.trim(),
    timezone: (document.getElementById("leg-tz-input")?.value || "").trim(),
    start_date: legStartInput.value,
    end_date: legEndInput.value,
    nights: Number(legNightsInput.value || 0),
    notes: document.getElementById("leg-notes-input").value.trim(),
  };
  if (!payload.name) return;
  try {
    const bundle = editingLeg
      ? await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/legs/${encodeURIComponent(editingLeg.id)}`, { method: "PATCH", body: JSON.stringify(payload) })
      : await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/legs`, { method: "POST", body: JSON.stringify(payload) });
    applyScheduleBundle(bundle);
    showToast("Stop saved.");
  } catch (err) {
    showToast(err.message);
  }
});

// Schedule Item Dialog
const scheduleDialog = document.getElementById("schedule-dialog");
let editingScheduleItem = null;
let scheduleSeedMeta = {};

function ensureDayOption(daySel, isoDate) {
  if (!isoDate) return "";
  const prefix = `date:${isoDate}:`;
  const existing = Array.from(daySel.options).find((opt) => opt.value.startsWith(prefix));
  if (existing) return existing.value;
  const matchingLeg = (state.tripDetail?.legs || []).find(
    (l) => l.start_date && l.end_date && l.start_date <= isoDate && isoDate <= l.end_date,
  );
  const legId = matchingLeg?.id || "";
  const val = `date:${isoDate}:${legId}`;
  const label = matchingLeg
    ? `${formatPlainDate(isoDate)} (${matchingLeg.name})`
    : formatPlainDate(isoDate);
  daySel.append(new Option(label, val));
  return val;
}

const schedExtractor = createScreenshotExtractor({
  dialog: scheduleDialog,
  prefix: "sched",
  attachSelectEl: document.getElementById("sched-attach-select"),
  target: "schedule",
  getStage: () => "schedule",
  getExistingTitle: () => document.getElementById("sched-title-input").value.trim(),
  onExtracted(ext) {
    const filled = [];
    const titleEl = document.getElementById("sched-title-input");
    const dayEl = document.getElementById("sched-day-select");
    const slotEl = document.getElementById("sched-slot-select");
    const startEl = document.getElementById("sched-start-input");
    const endEl = document.getElementById("sched-end-input");
    const catEl = document.getElementById("sched-category-select");
    const statusEl = document.getElementById("sched-status-select");
    const locEl = document.getElementById("sched-loc-input");
    const addrEl = document.getElementById("sched-addr-input");
    const confEl = document.getElementById("sched-conf-input");
    const costEl = document.getElementById("sched-cost-input");
    const urlEl = document.getElementById("sched-url-input");
    const notesEl = document.getElementById("sched-notes-input");

    const wasBlankForm = !titleEl.value.trim();

    if (ext.title && wasBlankForm) {
      titleEl.value = ext.title;
      filled.push({ el: titleEl, label: "Title" });
    }
    if (ext.day_date) {
      const optVal = ensureDayOption(dayEl, ext.day_date);
      if (optVal) {
        dayEl.value = optVal;
        filled.push({ el: dayEl, label: "Day" });
      }
    }
    if (ext.time_slot && ["morning", "afternoon", "evening", "dinner", "anytime"].includes(ext.time_slot)) {
      if (ext.time_slot !== "anytime" || slotEl.value === "anytime") {
        slotEl.value = ext.time_slot;
        if (ext.time_slot !== "anytime") filled.push({ el: slotEl, label: "Time block" });
      }
    }
    if (ext.start_time) {
      startEl.value = ext.start_time;
      filled.push({ el: startEl, label: "Start time" });
    }
    if (ext.end_time) {
      endEl.value = ext.end_time;
      filled.push({ el: endEl, label: "End time" });
    }
    if (ext.category && Array.from(catEl.options).some((o) => o.value === ext.category)) {
      if (wasBlankForm || (catEl.value === "sight" && ext.category !== "sight")) {
        catEl.value = ext.category;
        filled.push({ el: catEl, label: "Category" });
      }
    }
    if (ext.booking_status && ["idea", "to_book", "booked"].includes(ext.booking_status)) {
      statusEl.value = ext.booking_status;
      filled.push({ el: statusEl, label: ext.booking_status === "booked" ? "Booked" : "Status" });
    }
    if (ext.location_name && (wasBlankForm || !locEl.value.trim())) {
      locEl.value = ext.location_name;
      filled.push({ el: locEl, label: "Venue" });
    }
    if (ext.address && (wasBlankForm || !addrEl.value.trim())) {
      addrEl.value = ext.address;
      filled.push({ el: addrEl, label: "Address" });
    }
    if (ext.confirmation_code) {
      confEl.value = ext.confirmation_code;
      filled.push({ el: confEl, label: "Confirmation code" });
    }
    if (ext.estimated_cost !== null && ext.estimated_cost !== undefined) {
      costEl.value = String(ext.estimated_cost);
      filled.push({ el: costEl, label: "Cost" });
    }
    if (ext.currency) {
      scheduleSeedMeta = { ...scheduleSeedMeta, currency: ext.currency };
      const curSel = document.getElementById("sched-currency-select");
      setCurrencySelectValue(curSel, ext.currency);
      filled.push({ el: curSel, label: "Currency" });
    }
    if (ext.booking_url && !urlEl.value.trim()) {
      urlEl.value = ext.booking_url;
      filled.push({ el: urlEl, label: "Link" });
    }
    if (ext.notes) {
      const existing = notesEl.value.trim();
      if (!existing) {
        notesEl.value = ext.notes.slice(0, 400);
        filled.push({ el: notesEl, label: "Notes" });
      } else if (!existing.includes(ext.notes)) {
        notesEl.value = `${ext.notes}\n${existing}`.slice(0, 400);
        filled.push({ el: notesEl, label: "Notes" });
      }
    }
    return filled;
  },
});

function openScheduleDialog(itemOrDefaults = null) {
  const isExisting = Boolean(itemOrDefaults?.id);
  editingScheduleItem = isExisting ? itemOrDefaults : null;
  scheduleSeedMeta = itemOrDefaults ? { ...itemOrDefaults } : {};

  document.getElementById("schedule-dialog-title").textContent = isExisting ? "Edit Schedule Item" : "Add Schedule Item";
  const daySel = document.getElementById("sched-day-select");
  daySel.replaceChildren(new Option("Ideas Pool (unscheduled)", "pool"));
  for (const d of state.tripDetail?.days || []) {
    const val = d.day_date ? `date:${d.day_date}:${d.leg_id || ""}` : `idx:${d.day_index}:${d.leg_id || ""}`;
    const label = d.day_date
      ? `Day ${d.day_index} · ${formatPlainDate(d.day_date)} (${d.leg_name || ""})`
      : `Day ${d.day_index} (${d.leg_name || ""})`;
    daySel.append(new Option(label, val));
  }

  let selectedDay = "pool";
  if (scheduleSeedMeta.day_date) {
    selectedDay = ensureDayOption(daySel, scheduleSeedMeta.day_date) || "pool";
  } else if (scheduleSeedMeta.day_index !== null && scheduleSeedMeta.day_index !== undefined) {
    const match = (state.tripDetail?.days || []).find((d) => d.day_index === scheduleSeedMeta.day_index);
    if (match) selectedDay = match.day_date ? `date:${match.day_date}:${match.leg_id || ""}` : `idx:${match.day_index}:${match.leg_id || ""}`;
  }
  daySel.value = selectedDay;

  document.getElementById("sched-title-input").value = scheduleSeedMeta.title || "";
  document.getElementById("sched-slot-select").value = scheduleSeedMeta.time_slot || "anytime";
  document.getElementById("sched-start-input").value = scheduleSeedMeta.start_time || "";
  document.getElementById("sched-end-input").value = scheduleSeedMeta.end_time || "";
  const catSel = document.getElementById("sched-category-select");
  catSel.value = Array.from(catSel.options).some((o) => o.value === scheduleSeedMeta.category)
    ? scheduleSeedMeta.category
    : "sight";
  document.getElementById("sched-status-select").value = scheduleSeedMeta.booking_status || "idea";
  document.getElementById("sched-loc-input").value = scheduleSeedMeta.location_name || "";
  document.getElementById("sched-addr-input").value = scheduleSeedMeta.address || "";
  document.getElementById("sched-conf-input").value = scheduleSeedMeta.confirmation_code || "";
  document.getElementById("sched-cost-input").value = scheduleSeedMeta.estimated_cost ?? "";
  setCurrencySelectValue(document.getElementById("sched-currency-select"), scheduleSeedMeta.currency || "USD");
  document.getElementById("sched-url-input").value = scheduleSeedMeta.booking_url || "";
  document.getElementById("sched-notes-input").value = scheduleSeedMeta.notes || "";
  fillAttachmentSelect(document.getElementById("sched-attach-select"), scheduleSeedMeta.attachment_filename || "");

  schedExtractor.reset();
  scheduleDialog.showModal();
  if (scheduleSeedMeta._flashPrefill) {
    flashAutofilled([
      document.getElementById("sched-title-input"),
      daySel,
      scheduleSeedMeta.start_time ? document.getElementById("sched-start-input") : null,
      scheduleSeedMeta.confirmation_code ? document.getElementById("sched-conf-input") : null,
      scheduleSeedMeta.estimated_cost !== null && scheduleSeedMeta.estimated_cost !== undefined
        ? document.getElementById("sched-cost-input")
        : null,
    ]);
  }
}

scheduleDialog.addEventListener("close", async () => {
  const rv = scheduleDialog.returnValue;
  scheduleDialog.returnValue = "";
  schedExtractor.reset();
  if (rv !== "save" || !state.activeTripId) return;
  const target = document.getElementById("sched-day-select").value;
  let day_date = "";
  let day_index = null;
  let leg_id = scheduleSeedMeta.leg_id || "";
  let clear_day = false;
  if (target === "pool") {
    clear_day = true;
  } else if (target.startsWith("date:")) {
    const [, dd, lid] = target.split(":");
    day_date = dd;
    if (lid) leg_id = lid;
  } else if (target.startsWith("idx:")) {
    const [, idx, lid] = target.split(":");
    day_index = Number(idx);
    if (lid) leg_id = lid;
  }

  const costRaw = document.getElementById("sched-cost-input").value;
  const payload = {
    title: document.getElementById("sched-title-input").value.trim(),
    leg_id,
    day_date,
    day_index,
    time_slot: document.getElementById("sched-slot-select").value,
    start_time: document.getElementById("sched-start-input").value,
    end_time: document.getElementById("sched-end-input").value,
    category: document.getElementById("sched-category-select").value,
    booking_status: document.getElementById("sched-status-select").value,
    location_name: document.getElementById("sched-loc-input").value.trim(),
    address: document.getElementById("sched-addr-input").value.trim(),
    confirmation_code: document.getElementById("sched-conf-input").value.trim(),
    estimated_cost: costRaw !== "" ? Number(costRaw) : null,
    currency: document.getElementById("sched-currency-select").value || "USD",
    booking_url: document.getElementById("sched-url-input").value.trim(),
    attachment_filename: document.getElementById("sched-attach-select").value,
    notes: document.getElementById("sched-notes-input").value.trim(),
    lat: scheduleSeedMeta.lat ?? null,
    lng: scheduleSeedMeta.lng ?? null,
    source_artifact_id: scheduleSeedMeta.source_artifact_id || "",
    source_option_id: scheduleSeedMeta.source_option_id || "",
  };
  if (!payload.title) return;

  try {
    const bundle = editingScheduleItem
      ? await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/schedule/items/${encodeURIComponent(editingScheduleItem.id)}`, {
          method: "PATCH",
          body: JSON.stringify({ ...payload, clear_day }),
        })
      : await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/schedule/items`, {
          method: "POST",
          body: JSON.stringify(payload),
        });
    applyScheduleBundle(bundle);
    const verb = payload.booking_status === "booked" ? "Booked" : "Scheduled";
    if (day_date) showToast(`${verb} "${payload.title}" on ${formatPlainDate(day_date)}.`);
    else if (day_index !== null) showToast(`${verb} "${payload.title}" on Day ${day_index}.`);
    else showToast(`Saved "${payload.title}" to Ideas Pool.`);
  } catch (err) {
    showToast(err.message);
  }
});

// Admin Usage Dialog
const usageDialog = document.getElementById("usage-dialog");
async function openUsageDialog() {
  const wrap = document.getElementById("usage-table-wrap");
  wrap.textContent = "Loading…";
  usageDialog.showModal();
  try {
    const data = await apiJson("/api/usage/summary");
    const users = data.users || [];
    const lim = data.limits || {};
    const appUse = data.app_api_usage || {};
    const summaryParts = [];
    if (appUse.estimated_cost_usd !== undefined) {
      summaryParts.push(`App API spend this month: $${Number(appUse.estimated_cost_usd).toFixed(2)}`);
    }
    if (lim.app_monthly_usd_limit > 0) summaryParts.push(`App cap: $${Number(lim.app_monthly_usd_limit).toFixed(2)}/mo`);
    if (lim.member_monthly_usd_limit > 0) summaryParts.push(`Per-member cap: $${Number(lim.member_monthly_usd_limit).toFixed(2)}/mo`);
    if (lim.member_monthly_token_limit > 0) summaryParts.push(`Per-member tokens: ${Number(lim.member_monthly_token_limit).toLocaleString()}/mo`);
    if (lim.app_monthly_token_limit > 0) summaryParts.push(`App tokens: ${Number(lim.app_monthly_token_limit).toLocaleString()}/mo`);

    const note = document.createElement("p");
    note.className = "muted-small";
    const wakeOrigin = String(state.me?.suite?.wake_origin || BOOT.wakeOrigin || "").trim().replace(/\/+$/, "");
    const prefixText = summaryParts.length ? `${summaryParts.join(" · ")} · ` : "No monthly API caps set · ";
    if (wakeOrigin) {
      note.append(document.createTextNode(prefixText));
      const link = document.createElement("a");
      link.href = `${wakeOrigin}/admin`;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = "Manage limits at Wake Hub Admin ↗";
      note.append(link);
    } else {
      note.textContent = `${prefixText}Manage limits in Wake Hub Admin.`;
    }

    const table = document.createElement("table");
    table.innerHTML = "<thead><tr><th>User</th><th>Role</th><th>Turns</th><th>In</th><th>Out</th><th>Est. API USD</th></tr></thead>";
    const tbody = document.createElement("tbody");
    for (const u of users) {
      const tr = document.createElement("tr");
      for (const val of [u.name || u.email, u.role, u.turns, u.input_tokens.toLocaleString(), u.output_tokens.toLocaleString(), `$${u.estimated_cost_usd.toFixed(2)}`]) {
        const td = document.createElement("td");
        td.textContent = String(val);
        tr.append(td);
      }
      tbody.append(tr);
    }
    table.append(tbody);
    wrap.replaceChildren(note, table);
  } catch (err) {
    wrap.textContent = err.message;
  }
}

// Flexible Group B Studio Split-Pane (Collapsible Sidebar + Draggable Resizer + Tablet Drawer)
function wireStudioSplitPane(appPrefix, defaultChatPct) {
  const ws = workspaceEl;
  const resizer = document.getElementById("pane-resizer");
  const toggleBtn = sidebarToggleBtn;
  const scrim = sidebarScrim;
  if (!ws) return { setSidebarOpen() {}, closeDrawer() {} };

  const SIDEBAR_KEY = `${appPrefix}.sidebarCollapsed`;
  const PCT_KEY = `${appPrefix}.chatPanePct`;
  const TABLET_BP = 1180;
  const MOBILE_BP = 820;
  const MIN_PCT = 32;
  const MAX_PCT = 68;
  const isTablet = () => window.innerWidth <= TABLET_BP;
  const isMobileFilesView = () => window.innerWidth <= MOBILE_BP && ws.dataset.mobileView === "files";

  const setSidebarOpen = (open, { persist = true } = {}) => {
    const next = Boolean(open);
    if (isMobileFilesView()) {
      ws.classList.remove("drawer-open");
      if (scrim) scrim.hidden = true;
      toggleBtn?.setAttribute("aria-expanded", "false");
      return;
    }
    if (next && appShell.classList.contains("board-expanded") && window.innerWidth > MOBILE_BP) {
      setBoardExpanded(false);
    }
    if (isTablet()) {
      ws.classList.toggle("drawer-open", next);
      if (scrim) scrim.hidden = !next;
    } else {
      ws.classList.remove("drawer-open");
      ws.classList.toggle("sidebar-collapsed", !next);
      if (scrim) scrim.hidden = true;
      if (persist) {
        try {
          localStorage.setItem(SIDEBAR_KEY, next ? "0" : "1");
        } catch {
          // ignore
        }
      }
    }
    toggleBtn?.setAttribute("aria-expanded", next ? "true" : "false");
    invalidateMapSize();
  };

  const closeDrawer = () => {
    if (isTablet()) setSidebarOpen(false, { persist: false });
  };

  const applyPct = (pct, { persist = false } = {}) => {
    const clamped = Math.max(MIN_PCT, Math.min(MAX_PCT, Math.round(pct)));
    ws.style.setProperty("--chat-pane-pct", String(clamped));
    if (resizer) {
      resizer.setAttribute("aria-valuemin", String(MIN_PCT));
      resizer.setAttribute("aria-valuemax", String(MAX_PCT));
      resizer.setAttribute("aria-valuenow", String(clamped));
    }
    if (persist) {
      try {
        localStorage.setItem(PCT_KEY, String(clamped));
      } catch {
        // ignore
      }
    }
    return clamped;
  };

  // Restore saved preferences
  try {
    const savedPct = parseInt(localStorage.getItem(PCT_KEY) || "", 10);
    applyPct(Number.isFinite(savedPct) ? savedPct : defaultChatPct);
    const collapsed = localStorage.getItem(SIDEBAR_KEY) === "1";
    setSidebarOpen(isTablet() ? false : !collapsed, { persist: false });
  } catch {
    applyPct(defaultChatPct);
    setSidebarOpen(!isTablet(), { persist: false });
  }

  toggleBtn?.addEventListener("click", () => {
    if (isMobileFilesView()) return;
    if (appShell.classList.contains("board-expanded") && window.innerWidth > MOBILE_BP) {
      setBoardExpanded(false);
      setSidebarOpen(true);
      return;
    }
    const openNow = isTablet()
      ? ws.classList.contains("drawer-open")
      : !ws.classList.contains("sidebar-collapsed");
    setSidebarOpen(!openNow);
  });
  scrim?.addEventListener("click", () => setSidebarOpen(false, { persist: false }));

  if (resizer) {
    let dragging = false;
    const calcPctFromPointer = (clientX) => {
      const wsRect = ws.getBoundingClientRect();
      const sidebarW = isTablet() || ws.classList.contains("sidebar-collapsed")
        ? 0
        : (sidebar?.getBoundingClientRect().width || 265);
      const avail = Math.max(1, wsRect.width - sidebarW - 1);
      return ((clientX - wsRect.left - sidebarW) / avail) * 100;
    };

    resizer.addEventListener("pointerdown", (e) => {
      if (e.button !== 0 || window.innerWidth <= MOBILE_BP) return;
      dragging = true;
      resizer.classList.add("dragging");
      resizer.setPointerCapture(e.pointerId);
      document.body.style.cursor = "col-resize";
      document.body.style.userSelect = "none";
    });
    resizer.addEventListener("pointermove", (e) => {
      if (!dragging) return;
      applyPct(calcPctFromPointer(e.clientX));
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
        // ignore
      }
      const cur = parseInt(ws.style.getPropertyValue("--chat-pane-pct"), 10);
      if (Number.isFinite(cur)) applyPct(cur, { persist: true });
      invalidateMapSize();
    };
    resizer.addEventListener("pointerup", endDrag);
    resizer.addEventListener("pointercancel", endDrag);
    resizer.addEventListener("dblclick", () => {
      try {
        localStorage.removeItem(PCT_KEY);
      } catch {
        // ignore
      }
      applyPct(defaultChatPct);
      invalidateMapSize();
    });
    resizer.addEventListener("keydown", (e) => {
      if (window.innerWidth <= MOBILE_BP) return;
      const cur = parseInt(ws.style.getPropertyValue("--chat-pane-pct"), 10) || defaultChatPct;
      const step = e.shiftKey ? 5 : 2;
      if (e.key === "ArrowLeft") { e.preventDefault(); applyPct(cur - step, { persist: true }); invalidateMapSize(); }
      if (e.key === "ArrowRight") { e.preventDefault(); applyPct(cur + step, { persist: true }); invalidateMapSize(); }
      if (e.key === "Home") { e.preventDefault(); applyPct(MIN_PCT, { persist: true }); invalidateMapSize(); }
      if (e.key === "End") { e.preventDefault(); applyPct(MAX_PCT, { persist: true }); invalidateMapSize(); }
    });
  }

  document.addEventListener("keydown", (e) => {
    if (appShell.hidden || document.querySelector("dialog:modal, dialog[open]")) return;
    if ((e.metaKey || e.ctrlKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === "b") {
      e.preventDefault();
      if (isMobileFilesView()) return;
      if (appShell.classList.contains("board-expanded") && window.innerWidth > MOBILE_BP) {
        setBoardExpanded(false);
        setSidebarOpen(true);
        return;
      }
      const openNow = isTablet()
        ? ws.classList.contains("drawer-open")
        : !ws.classList.contains("sidebar-collapsed");
      setSidebarOpen(!openNow);
    } else if (e.key === "Escape" && isTablet() && ws.classList.contains("drawer-open")) {
      setSidebarOpen(false, { persist: false });
      toggleBtn?.focus();
    }
  });

  window.addEventListener("resize", () => {
    if (!isTablet()) {
      if (scrim) scrim.hidden = true;
      ws.classList.remove("drawer-open");
      const collapsed = ws.classList.contains("sidebar-collapsed");
      toggleBtn?.setAttribute("aria-expanded", collapsed ? "false" : "true");
    } else if (isMobileFilesView()) {
      ws.classList.remove("drawer-open");
      if (scrim) scrim.hidden = true;
      toggleBtn?.setAttribute("aria-expanded", "false");
    } else {
      const openNow = ws.classList.contains("drawer-open");
      if (scrim) scrim.hidden = !openNow;
      toggleBtn?.setAttribute("aria-expanded", openNow ? "true" : "false");
    }
  }, { passive: true });

  return { setSidebarOpen, closeDrawer, applyPct };
}

const studioSplit = wireStudioSplitPane("travel", 42);
function closeDrawer() {
  studioSplit.closeDrawer();
}
function setMobilePanel(panel) {
  closeDrawer();
  workspaceEl.dataset.mobileView = panel;
  for (const btn of document.querySelectorAll(".mobile-tabs .tab-btn")) {
    const active = btn.dataset.mobilePanel === panel;
    btn.classList.toggle("active", active);
    if (active) btn.setAttribute("aria-current", "page");
    else btn.removeAttribute("aria-current");
  }
}

// ── Event Listeners ─────────────────────────────────────────────────────

document.getElementById("logout-btn").addEventListener("click", logout);
document.getElementById("mobile-logout-btn").addEventListener("click", logout);
document.getElementById("suite-logout-btn")?.addEventListener("click", logout);
adminUsageBtn.addEventListener("click", openUsageDialog);
mobileUsageBtn.addEventListener("click", () => { closeDrawer(); openUsageDialog(); });

newTripBtn.addEventListener("click", () => { closeDrawer(); openTripDialog(null); });
emptyNewTripBtn.addEventListener("click", () => openTripDialog(null));
editTripBtn.addEventListener("click", () => { closeDrawer(); openTripDialog(state.tripDetail?.trip); });
deleteTripBtn.addEventListener("click", async () => {
  if (!state.activeTripId) return;
  const tripTitle = state.tripDetail?.trip?.title || "this trip";
  const ok = await confirmAction({
    title: `Delete "${tripTitle}"?`,
    body: "This permanently removes the trip, all stage boards, shared chat history, schedule items, and uploaded files.",
    confirmLabel: "Delete trip",
    danger: true,
  });
  if (!ok) return;
  try {
    await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}`, { method: "DELETE" });
    state.activeTripId = "";
    await loadTrips();
    showToast(`Deleted "${tripTitle}".`);
  } catch (err) {
    showToast(err.message);
  }
});

document.getElementById("sidebar-new-artifact-btn").addEventListener("click", () => {
  closeDrawer();
  openArtifactDialog({ stage: state.activeStage });
});
document.getElementById("composer-generate-btn").addEventListener("click", () => {
  openArtifactDialog({ stage: state.activeStage });
});
document.getElementById("sidebar-upload-btn").addEventListener("click", () => fileInput.click());
document.getElementById("attach-btn").addEventListener("click", () => fileInput.click());
fileInput.addEventListener("change", () => {
  handleFileUpload(fileInput.files);
  fileInput.value = "";
});

// Stage Bar navigation
for (const btn of document.querySelectorAll(".stage-pill")) {
  btn.addEventListener("click", () => {
    const st = btn.dataset.stage;
    if (!st || !state.tripDetail) return;
    state.activeStage = st;
    state.viewMode = "list";
    const stageArt = (state.tripDetail.artifacts || []).find((a) => a.stage === st);
    state.activeArtifactId = stageArt ? stageArt.id : "";
    renderStageBar();
    renderSidebarArtifacts();
    renderBoardPane();
    resetBoardScroll();
    syncUrlHash({ replace: false });
  });
}

// Clickable [Open Board](artifact://slug) buttons inside chat Markdown
turnListEl.addEventListener("click", (ev) => {
  const btn = ev.target.closest(".inline-artifact-link");
  if (!btn || !state.tripDetail) return;
  const slug = btn.dataset.artifactSlug;
  const art = (state.tripDetail.artifacts || []).find((a) => a.slug === slug);
  if (art) {
    state.activeStage = art.stage;
    state.activeArtifactId = art.id;
    if (art.stage === "schedule") state.scheduleSubTab = `art:${art.id}`;
    setMobilePanel("board");
    renderStageBar();
    renderSidebarArtifacts();
    renderBoardPane();
    resetBoardScroll();
    syncUrlHash({ replace: false });
  }
});

// Starter cards
for (const card of document.querySelectorAll(".starter-card")) {
  card.addEventListener("click", () => {
    const kind = card.dataset.starter;
    if (kind === "destinations") openArtifactDialog({ stage: "destinations", templateType: "destination_comparison" });
    else if (kind === "route") openArtifactDialog({ stage: "destinations", templateType: "route_options" });
    else if (kind === "stays") openArtifactDialog({ stage: "accommodations", templateType: "stay_comparison" });
  });
}

// Textarea auto-grow fallback when CSS field-sizing: content is unsupported (§5.7)
function syncPromptHeight() {
  if (CSS.supports?.("field-sizing", "content")) return;
  promptInput.style.height = "auto";
  promptInput.style.height = `${Math.min(promptInput.scrollHeight, 220)}px`;
}
promptInput.addEventListener("input", syncPromptHeight);

// Convert copied HTML tables into clean Markdown tables for the trip AI chat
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

// Paste screenshots OR copied HTML tables (Ctrl/Cmd+V) directly into chat composer
promptInput.addEventListener("paste", async (event) => {
  if (!state.activeTripId || document.querySelector("dialog[open]")) return;
  const dt = event.clipboardData;
  if (!dt) return;

  const html = dt.getData("text/html") || "";
  const mdTable = htmlTableToMarkdown(html);
  if (mdTable) {
    event.preventDefault();
    const start = promptInput.selectionStart ?? promptInput.value.length;
    const end = promptInput.selectionEnd ?? promptInput.value.length;
    const prefix = start > 0 && !promptInput.value.slice(0, start).endsWith("\n") ? "\n" : "";
    const insert = `${prefix}${mdTable}\n`;
    promptInput.value = promptInput.value.slice(0, start) + insert + promptInput.value.slice(end);
    const pos = start + insert.length;
    promptInput.selectionStart = promptInput.selectionEnd = pos;
    syncPromptHeight();
    showToast("Formatted pasted table as Markdown.");
    return;
  }

  const files = [];
  for (const item of dt.items || []) {
    if (item.kind === "file") {
      const f = item.getAsFile();
      if (f) files.push(f);
    }
  }
  if (!files.length && dt.files?.length) {
    for (const f of dt.files) files.push(f);
  }
  if (files.length) {
    event.preventDefault();
    await handleFileUpload(files, { attachToComposer: true });
    return;
  }
  window.setTimeout(syncPromptHeight, 0);
});

function wireFileDropzone(targetEl, { attachToComposer = true } = {}) {
  if (!targetEl) return;
  let depth = 0;
  const hasFiles = (ev) => Array.from(ev.dataTransfer?.types || []).includes("Files");
  targetEl.addEventListener("dragenter", (ev) => {
    if (!state.activeTripId || !hasFiles(ev)) return;
    ev.preventDefault();
    depth += 1;
    targetEl.classList.add("dropzone-active");
  });
  targetEl.addEventListener("dragover", (ev) => {
    if (!state.activeTripId || !hasFiles(ev)) return;
    ev.preventDefault();
    ev.dataTransfer.dropEffect = "copy";
  });
  targetEl.addEventListener("dragleave", (ev) => {
    if (!hasFiles(ev)) return;
    depth = Math.max(0, depth - 1);
    if (depth === 0) targetEl.classList.remove("dropzone-active");
  });
  targetEl.addEventListener("drop", async (ev) => {
    const files = ev.dataTransfer?.files;
    depth = 0;
    targetEl.classList.remove("dropzone-active");
    if (!state.activeTripId || !files?.length) return;
    ev.preventDefault();
    await handleFileUpload(files, { attachToComposer });
  });
}

wireFileDropzone(composerForm, { attachToComposer: true });
wireFileDropzone(document.getElementById("sidebar-uploads-section"), { attachToComposer: false });

// IME-safe Enter-to-submit on chat composer
promptInput.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    if (event.isComposing || event.keyCode === 229) return;
    event.preventDefault();
    composerForm.requestSubmit();
  }
});

composerForm.addEventListener("submit", async (ev) => {
  ev.preventDefault();
  if (!state.activeTripId) return;
  const prompt = promptInput.value.trim();
  if (!prompt) return;
  const attachments = [...state.pendingAttachments];
  promptInput.value = "";
  syncPromptHeight();
  state.pendingAttachments = [];
  renderPendingAttachments();
  try {
    await consumeSsePost(`/api/trips/${encodeURIComponent(state.activeTripId)}/turns`, {
      prompt,
      attachments,
      stage_context: state.activeStage,
      viewing_context: getViewingContext(),
      model: modelSelect.value || null,
    });
  } catch (err) {
    showToast(err.message);
  }
});

stopBtn.addEventListener("click", async () => {
  if (!state.activeTripId) return;
  try {
    await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/cancel`, { method: "POST" });
  } catch (err) {
    showToast(err.message);
  }
});

modelSelect.addEventListener("change", () => {
  state.selectedModel = modelSelect.value;
  try {
    localStorage.setItem(MODEL_STORAGE_KEY, state.selectedModel);
  } catch {
    // ignore
  }
});

document.getElementById("drawer-close").addEventListener("click", closeDrawer);
for (const btn of document.querySelectorAll(".mobile-tabs .tab-btn")) {
  btn.addEventListener("click", () => setMobilePanel(btn.dataset.mobilePanel));
}

boardExpandBtn.addEventListener("click", () => {
  setBoardExpanded(!appShell.classList.contains("board-expanded"));
});

function isTypingInField(target) {
  if (!target || !(target instanceof Element)) return false;
  if (target.isContentEditable) return true;
  return Boolean(target.closest("input, textarea, select, [contenteditable]"));
}

const STAGE_ORDER = ["destinations", "flights", "accommodations", "schedule"];

window.addEventListener("keydown", (event) => {
  if (appShell.hidden || document.querySelector("dialog:modal, dialog[open]")) return;
  if (event.key === "Escape") {
    if (workspaceEl.classList.contains("drawer-open")) return;
    if (appShell.classList.contains("board-expanded")) {
      setBoardExpanded(false);
    }
    return;
  }
  if (event.ctrlKey || event.metaKey || event.altKey) return;
  if (isTypingInField(event.target)) return;

  if (event.key === "?") {
    const pop = document.getElementById("shortcuts-popover");
    const btn = document.getElementById("shortcuts-btn");
    if (!pop) return;
    event.preventDefault();
    if (typeof pop.togglePopover === "function") {
      pop.togglePopover();
    } else {
      btn?.click();
    }
    return;
  }

  if (event.key === "/") {
    if (!state.activeTripId || composerForm.hidden) return;
    event.preventDefault();
    if (appShell.classList.contains("board-expanded")) {
      setBoardExpanded(false);
    }
    setMobilePanel("chat");
    promptInput.focus();
    return;
  }

  if (["1", "2", "3", "4"].includes(event.key) && state.tripDetail) {
    const nextStage = STAGE_ORDER[Number(event.key) - 1];
    if (!nextStage) return;
    event.preventDefault();
    state.activeStage = nextStage;
    state.viewMode = "list";
    const stageArt = (state.tripDetail.artifacts || []).find((a) => a.stage === nextStage);
    state.activeArtifactId = stageArt ? stageArt.id : "";
    renderStageBar();
    renderSidebarArtifacts();
    renderBoardPane();
    resetBoardScroll();
    syncUrlHash({ replace: false });
  }
});

syncTimezoneCookie();
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible") syncTimezoneCookie();
});
window.addEventListener("hashchange", applyHashState);
wireAnchoredPopoverFallbacks("shortcuts-btn", "shortcuts-popover", { alignEnd: true });
installDialogLightDismissFallback();
bootstrapApp();
