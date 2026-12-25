import { renderMarkdown } from "/static/markdown.js?v=10";

const boot = JSON.parse(document.getElementById("studio-boot").textContent || "{}");

if (boot.sentryDsn && window.Sentry) {
  const isProd = boot.sentryEnvironment === "production";
  window.Sentry.init({
    dsn: boot.sentryDsn,
    environment: boot.sentryEnvironment || "development",
    release: boot.sentryRelease || undefined,
    integrations: [
      window.Sentry.browserTracingIntegration(),
      window.Sentry.replayIntegration(),
    ],
    tracesSampleRate: isProd ? 0.2 : 1.0,
    tracePropagationTargets: [/^\//, boot.studyOrigin].filter(Boolean),
    replaysSessionSampleRate: isProd ? 0.1 : 0.0,
    replaysOnErrorSampleRate: 1.0,
  });
}

const state = {
  user: null,
  topics: [],
  activeTopicId: null,
  activeTopic: null,
  turns: [],
  uploads: [],
  artifacts: [],
  availableModels: [],
  usage: null,
  limits: null,
  monthlyLimit: 0,
  artifactToken: "",
  artifactOrigin: boot.artifactOrigin || "",
  wakeOrigin: String(boot.wakeOrigin || "").trim().replace(/\/+$/, ""),
  activePreviewPath: "",
  artifactContext: "",
  activeTestDraft: null,
  pendingAttachments: [],
  stagedFiles: [],
  topicSearchQuery: "",
  searchResults: null,
  selectionSnippet: "",
  streaming: false,
  bgRunning: false,
  creatingTopic: false,
  dialogMode: "create",
  showAllTopics: false,
};

const $ = (id) => document.getElementById(id);

const els = {
  authView: $("auth-view"),
  authError: $("auth-error"),
  googleSlot: $("google-signin-slot"),
  appShell: $("app-shell"),
  workspace: document.querySelector(".workspace"),
  sidebar: $("sidebar"),
  sidebarToggleBtn: $("sidebar-toggle-btn"),
  drawerClose: $("drawer-close"),
  drawerScrim: $("drawer-scrim"),
  paneResizer: $("pane-resizer"),
  activeTopicTitle: $("active-topic-title"),
  userBadge: $("user-badge"),
  mobileUserBadge: $("mobile-user-badge"),
  adminUsageBtn: $("admin-usage-btn"),
  mobileUsageBtn: $("mobile-usage-btn"),
  shortcutsBtn: $("shortcuts-btn"),
  shortcutsPopover: $("shortcuts-popover"),
  logoutBtn: $("logout-btn"),
  mobileLogoutBtn: $("mobile-logout-btn"),
  newTopicBtn: $("new-topic-btn"),
  mobileNewTopicBtn: $("mobile-new-topic-btn"),
  emptyNewTopicBtn: $("empty-new-topic-btn"),
  topicSearchInput: $("topic-search-input"),
  topicList: $("topic-list"),
  searchResultsPanel: $("search-results-panel"),
  sidebarActiveTopicGroup: $("sidebar-active-topic-group"),
  sidebarActiveTopicName: $("sidebar-active-topic-name"),
  sidebarActiveTopicDesc: $("sidebar-active-topic-desc"),
  exportTopicBtn: $("export-topic-btn"),
  printTopicBtn: $("print-topic-btn"),
  sidebarTestsSection: $("sidebar-tests-section"),
  sidebarTestMastery: $("sidebar-test-mastery"),
  sidebarTestList: $("sidebar-test-list"),
  newTestBtn: $("new-test-btn"),
  sidebarArtifactsSection: $("sidebar-artifacts-section"),
  newArtifactBtn: $("new-artifact-btn"),
  newArtifactPopover: $("new-artifact-popover"),
  sidebarArtifactList: $("sidebar-artifact-list"),
  sidebarFilesSection: $("sidebar-files-section"),
  sidebarUploadBtn: $("sidebar-upload-btn"),
  uploadList: $("upload-list"),
  quotaMeter: $("quota-meter"),
  quotaMeterLabel: $("quota-meter-label"),
  quotaMeterValue: $("quota-meter-value"),
  quotaBarTrack: $("quota-bar-track"),
  quotaBarFill: $("quota-bar-fill"),
  topicBar: $("topic-bar"),
  pinnedTurnsBtn: $("pinned-turns-btn"),
  pinnedTurnsCount: $("pinned-turns-count"),
  pinnedTurnsPopover: $("pinned-turns-popover"),
  pinnedTurnsList: $("pinned-turns-list"),
  exportPinnedBtn: $("export-pinned-btn"),
  openStudyToolsBtn: $("open-study-tools-btn"),
  modelSelect: $("model-select"),
  levelSelect: $("level-select"),
  effortSelect: $("effort-select"),
  renameTopicBtn: $("rename-topic-btn"),
  deleteTopicBtn: $("delete-topic-btn"),
  emptyState: $("empty-state"),
  chatPane: document.querySelector(".chat-pane"),
  chatScroll: $("chat-scroll"),
  starterCards: $("starter-cards"),
  turnList: $("turn-list"),
  bgRunningBanner: $("bg-running-banner"),
  bgRunningText: $("bg-running-text"),
  bgRunningElapsed: $("bg-running-elapsed"),
  composer: $("composer"),
  pendingAttachments: $("pending-attachments"),
  attachmentQuickActions: $("attachment-quick-actions"),
  promptInput: $("prompt-input"),
  cameraBtn: $("camera-btn"),
  attachBtn: $("attach-btn"),
  cameraInput: $("camera-input"),
  fileInput: $("file-input"),
  uploadStatus: $("upload-status"),
  sendBtn: $("send-btn"),
  stopBtn: $("stop-btn"),
  artifactTabs: $("artifact-tabs"),
  artifactAttachBtn: $("artifact-attach-btn"),
  artifactDownloadBtn: $("artifact-download-btn"),
  artifactPrintBtn: $("artifact-print-btn"),
  artifactExpandBtn: $("artifact-expand-btn"),
  artifactReloadBtn: $("artifact-reload-btn"),
  artifactCollapseBtn: $("artifact-collapse-btn"),
  artifactEmpty: $("artifact-empty"),
  artifactCreateChips: $("artifact-create-chips"),
  artifactFrame: $("artifact-frame"),
  selectionAskPopover: $("selection-ask-popover"),
  mobileArtifactCount: $("mobile-artifact-count"),
  mobileFilesCount: $("mobile-files-count"),
  topicDialog: $("topic-dialog"),
  topicDialogTitle: $("topic-dialog-title"),
  topicTitleInput: $("topic-title-input"),
  topicLevelSelect: $("topic-level-select"),
  topicDescInput: $("topic-desc-input"),
  practiceTestDialog: $("practice-test-dialog"),
  practiceTestDialogTopic: $("practice-test-dialog-topic"),
  testCountSelect: $("test-count-select"),
  testDifficultySelect: $("test-difficulty-select"),
  testMixSelect: $("test-mix-select"),
  testFocusInput: $("test-focus-input"),
  usageDialog: $("usage-dialog"),
  usageMonthSelect: $("usage-month-select"),
  usageExportCsvBtn: $("usage-export-csv-btn"),
  usageTableWrap: $("usage-table-wrap"),
  confirmDialog: $("confirm-dialog"),
  toastRegion: $("toast-region"),
  toastSr: $("toast-sr"),
};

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
  dialog.addEventListener("pointerdown", (e) => { pressedOutside = isOutside(e); });
  dialog.addEventListener("pointerup", (e) => {
    if (pressedOutside && isOutside(e)) dialog.close("");
    pressedOutside = false;
  });
}

for (const dialog of document.querySelectorAll('dialog[closedby="any"]')) {
  initDialogClosedByFallback(dialog);
}

function confirmAction({
  title = "Confirm action",
  body = "",
  confirmLabel = "Confirm",
  cancelLabel = "Cancel",
  danger = false,
} = {}) {
  const dialog = els.confirmDialog;
  if (!dialog) return Promise.resolve(false);
  initDialogClosedByFallback(dialog);

  $("confirm-dialog-title").textContent = title;
  $("confirm-dialog-body").textContent = body;
  const cancelBtn = $("confirm-dialog-cancel");
  const okBtn = $("confirm-dialog-ok");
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

function closeSuiteSwitcherPopover() {
  const pop = $("suite-switcher-popover");
  if (!pop) return;
  if (typeof pop.hidePopover === "function") {
    try {
      if (pop.matches(":popover-open")) pop.hidePopover();
    } catch { /* ignore */ }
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
  } catch { /* ignore */ }
  return tz;
}

function tzHeaders(extra = {}) {
  const tz = detectClientTimezone();
  return tz ? { "X-Timezone": tz, ...extra } : { ...extra };
}

async function api(path, options = {}) {
  const headers = tzHeaders({ "X-Requested-With": "StudyStudio", ...(options.headers || {}) });
  if (options.body && !(options.body instanceof FormData) && !headers["Content-Type"]) {
    headers["Content-Type"] = "application/json";
  }
  const resp = await fetch(path, { ...options, headers, credentials: "same-origin" });
  if (!resp.ok) {
    let msg = `Request failed (${resp.status})`;
    try {
      const data = await resp.json();
      if (data.detail) msg = data.detail;
    } catch { /* ignore */ }
    throw new Error(msg);
  }
  return resp.json();
}

function previewUrl(relPath, cacheBust = "", { embed = false } = {}) {
  if (!state.artifactToken || !relPath) return "";
  const base = `${state.artifactOrigin}/p/${encodeURIComponent(state.artifactToken)}/${relPath}`;
  const params = new URLSearchParams();
  if (embed) params.set("embed", "1");
  if (cacheBust) params.set("v", String(cacheBust));
  const qs = params.toString();
  return qs ? `${base}?${qs}` : base;
}

function setMobileView(panel) {
  setDrawerOpen(false);
  els.workspace.dataset.mobileView = panel;
  els.appShell.classList.toggle("mobile-view-files", panel === "files");
  for (const btn of document.querySelectorAll("[data-mobile-panel]")) {
    const active = btn.dataset.mobilePanel === panel;
    btn.classList.toggle("active", active);
    if (active) {
      btn.setAttribute("aria-current", "page");
    } else {
      btn.removeAttribute("aria-current");
    }
  }
}

function truncateAtWord(text, maxLen = 34) {
  const clean = String(text || "").trim();
  if (clean.length <= maxLen) return { text: clean, truncated: false };
  const slice = clean.slice(0, maxLen);
  const lastSpace = slice.lastIndexOf(" ");
  const cut = (lastSpace >= Math.floor(maxLen * 0.55) ? slice.slice(0, lastSpace) : slice)
    .replace(/[\s,;:\-–—]+$/, "");
  return { text: `${cut || slice}…`, truncated: true };
}

function updateComposerPlaceholder() {
  if (!state.activeTopic) {
    els.promptInput.placeholder = "Ask a question, paste an image, or request a study helper…";
    return;
  }
  const { text: shortTitle, truncated } = truncateAtWord(state.activeTopic.title || "this topic", 34);
  els.promptInput.placeholder = state.turns.length > 0
    ? (truncated ? `Reply in "${shortTitle}"` : `Reply in "${shortTitle}"…`)
    : `Ask in "${shortTitle}" — question, photo, or study tool…`;
}

function setDrawerOpen(open) {
  const isTablet = window.innerWidth <= 1180;
  if (!isTablet) return;
  if (open && window.innerWidth <= 960 && els.workspace.dataset.mobileView === "files") {
    return;
  }
  const wasOpen = els.workspace.classList.contains("drawer-open");
  els.workspace.classList.toggle("drawer-open", open);
  els.drawerScrim.hidden = !open;
  els.sidebarToggleBtn?.setAttribute("aria-expanded", String(open));
  if (!open && wasOpen) {
    els.sidebarToggleBtn?.focus();
  }
}

function setArtifactPaneCollapsed(collapsed) {
  const next = Boolean(collapsed);
  if (next && els.appShell.classList.contains("artifact-expanded")) {
    setArtifactExpanded(false);
  }
  els.workspace.classList.toggle("artifact-collapsed", next);
}

function wireStudioSplitPane(appPrefix, defaultChatPct) {
  const ws = els.workspace;
  const resizer = els.paneResizer;
  const toggleBtn = els.sidebarToggleBtn;
  const scrim = els.drawerScrim;
  if (!ws) return;

  const SIDEBAR_KEY = `${appPrefix}.sidebarCollapsed`;
  const PCT_KEY = `${appPrefix}.chatPanePct`;
  const TABLET_BP = 1180;
  const MOBILE_BP = 960;
  const MIN_PCT = 32;
  const MAX_PCT = 68;
  const isTablet = () => window.innerWidth <= TABLET_BP;
  const isInlineFilesView = () => window.innerWidth <= MOBILE_BP && ws.dataset.mobileView === "files";

  const setSidebarOpen = (open, { persist = true } = {}) => {
    const next = Boolean(open);
    if (isInlineFilesView()) {
      ws.classList.remove("drawer-open");
      if (scrim) scrim.hidden = true;
      toggleBtn?.setAttribute("aria-expanded", "false");
      return;
    }
    if (isTablet()) {
      const wasOpen = ws.classList.contains("drawer-open");
      ws.classList.toggle("drawer-open", next);
      if (scrim) scrim.hidden = !next;
      if (!next && wasOpen) toggleBtn?.focus();
    } else {
      ws.classList.remove("drawer-open");
      ws.classList.toggle("sidebar-collapsed", !next);
      if (scrim) scrim.hidden = true;
      if (persist) {
        try { localStorage.setItem(SIDEBAR_KEY, next ? "0" : "1"); } catch { /* ignore */ }
      }
    }
    toggleBtn?.setAttribute("aria-expanded", next ? "true" : "false");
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
      try { localStorage.setItem(PCT_KEY, String(clamped)); } catch { /* ignore */ }
    }
    return clamped;
  };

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
    if (isInlineFilesView()) return;
    const openNow = isTablet()
      ? ws.classList.contains("drawer-open")
      : !ws.classList.contains("sidebar-collapsed");
    setSidebarOpen(!openNow);
  });
  els.drawerClose?.addEventListener("click", () => setSidebarOpen(false, { persist: false }));
  scrim?.addEventListener("click", () => setSidebarOpen(false, { persist: false }));

  if (resizer) {
    let dragging = false;
    const calcPctFromPointer = (clientX) => {
      const wsRect = ws.getBoundingClientRect();
      const sidebarW = isTablet() || ws.classList.contains("sidebar-collapsed") ? 0 : 260;
      const avail = Math.max(1, wsRect.width - sidebarW - 1);
      return ((clientX - wsRect.left - sidebarW) / avail) * 100;
    };

    resizer.addEventListener("pointerdown", (e) => {
      if (e.button !== 0 || window.innerWidth <= MOBILE_BP) return;
      dragging = true;
      resizer.classList.add("dragging");
      ws.classList.add("resizing");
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
      ws.classList.remove("resizing");
      document.body.style.cursor = "";
      document.body.style.userSelect = "";
      try { resizer.releasePointerCapture(e.pointerId); } catch { /* ignore */ }
      const cur = parseInt(ws.style.getPropertyValue("--chat-pane-pct"), 10);
      if (Number.isFinite(cur)) applyPct(cur, { persist: true });
    };
    resizer.addEventListener("pointerup", endDrag);
    resizer.addEventListener("pointercancel", endDrag);
    resizer.addEventListener("dblclick", () => {
      try { localStorage.removeItem(PCT_KEY); } catch { /* ignore */ }
      applyPct(defaultChatPct);
    });
    resizer.addEventListener("keydown", (e) => {
      if (window.innerWidth <= MOBILE_BP) return;
      const cur = parseInt(ws.style.getPropertyValue("--chat-pane-pct"), 10) || defaultChatPct;
      const step = e.shiftKey ? 5 : 2;
      if (e.key === "ArrowLeft")  { e.preventDefault(); applyPct(cur - step, { persist: true }); }
      if (e.key === "ArrowRight") { e.preventDefault(); applyPct(cur + step, { persist: true }); }
      if (e.key === "Home")       { e.preventDefault(); applyPct(MIN_PCT, { persist: true }); }
      if (e.key === "End")        { e.preventDefault(); applyPct(MAX_PCT, { persist: true }); }
    });
  }

  document.addEventListener("keydown", (e) => {
    if (els.appShell.hidden || document.querySelector("dialog[open]")) return;
    if ((e.metaKey || e.ctrlKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === "b") {
      e.preventDefault();
      if (isInlineFilesView()) return;
      const openNow = isTablet()
        ? ws.classList.contains("drawer-open")
        : !ws.classList.contains("sidebar-collapsed");
      setSidebarOpen(!openNow);
    } else if (e.key === "Escape") {
      if (document.querySelector('[popover]:is(:popover-open, .\\:popover-open)')) return;
      if (isTablet() && ws.classList.contains("drawer-open")) {
        setSidebarOpen(false, { persist: false });
      } else if (els.appShell.classList.contains("artifact-expanded")) {
        setArtifactExpanded(false);
      }
    }
  });

  window.addEventListener("resize", () => {
    if (!isTablet()) {
      if (scrim) scrim.hidden = true;
      ws.classList.remove("drawer-open");
      const openDesktop = !ws.classList.contains("sidebar-collapsed");
      toggleBtn?.setAttribute("aria-expanded", openDesktop ? "true" : "false");
    } else if (isInlineFilesView()) {
      if (scrim) scrim.hidden = true;
      ws.classList.remove("drawer-open");
      toggleBtn?.setAttribute("aria-expanded", "false");
    } else {
      const openDrawer = ws.classList.contains("drawer-open");
      toggleBtn?.setAttribute("aria-expanded", openDrawer ? "true" : "false");
    }
  }, { passive: true });
}

wireStudioSplitPane("study", 50);

const _darkSchemeMedia = window.matchMedia("(prefers-color-scheme: dark)");

function renderGoogleSignInButton(slotEl) {
  if (!slotEl || !window.google?.accounts?.id) return;
  slotEl.replaceChildren();
  window.google.accounts.id.renderButton(slotEl, {
    type: "standard",
    size: "large",
    width: 280,
    theme: _darkSchemeMedia.matches ? "filled_black" : "outline",
  });
}

function mountGoogleSignInButton(slotEl) {
  renderGoogleSignInButton(slotEl);
  if (!slotEl || slotEl.dataset.gsiThemeBound === "1") return;
  slotEl.dataset.gsiThemeBound = "1";
  _darkSchemeMedia.addEventListener("change", () => {
    if (slotEl.isConnected && !slotEl.closest("[hidden]")) {
      renderGoogleSignInButton(slotEl);
    }
  });
}

function closePopover(pop) {
  if (!pop) return;
  try {
    if (typeof pop.hidePopover === "function" && pop.matches(":popover-open")) {
      pop.hidePopover();
    }
  } catch { /* ignore */ }
  pop.classList.remove(":popover-open");
}

function wireAnchoredPopover(btn, pop, cssPrefix, { alignEnd = false, maxWidth = 320 } = {}) {
  if (!btn || !pop || pop.dataset.anchoredWired === "1") return;
  pop.dataset.anchoredWired = "1";

  const positionFallback = () => {
    const r = btn.getBoundingClientRect();
    const popW = Math.min(maxWidth, window.innerWidth - 16);
    const rawLeft = alignEnd ? r.right - popW : r.left;
    const left = Math.max(8, Math.min(rawLeft, window.innerWidth - popW - 8));
    const estH = Math.min(pop.offsetHeight || 220, window.innerHeight - 16);
    const belowTop = r.bottom + 6;
    const top = belowTop + estH <= window.innerHeight - 8
      ? belowTop
      : Math.max(8, r.top - estH - 6);
    pop.style.setProperty(`--${cssPrefix}-top`, `${Math.round(top)}px`);
    pop.style.setProperty(`--${cssPrefix}-left`, `${Math.round(left)}px`);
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

function showAuthView(errorMsg = "") {
  closeSuiteSwitcherPopover();
  updateSuiteAccountUser("");
  selectTopicSeq += 1;
  stopRunningTopicPoll();
  state.user = null;
  renderSuiteSwitcher(null, { allowMobileMenu: false });
  state.searchResults = null;
  hideSelectionPopover();
  if (els.searchResultsPanel) {
    els.searchResultsPanel.replaceChildren();
    els.searchResultsPanel.hidden = true;
  }
  if (els.pinnedTurnsBtn) els.pinnedTurnsBtn.hidden = true;
  closePopover(els.pinnedTurnsPopover);
  closePopover(els.newArtifactPopover);
  els.appShell.hidden = true;
  els.authView.hidden = false;
  if (errorMsg) {
    els.authError.textContent = errorMsg;
    els.authError.hidden = false;
  } else {
    els.authError.hidden = true;
  }
  initGoogleButton();
}

function initGoogleButton() {
  if (!boot.googleClientId) {
    els.authError.textContent = "GOOGLE_OAUTH_CLIENT_ID is not configured yet.";
    els.authError.hidden = false;
    return;
  }
  const render = () => {
    if (!window.google?.accounts?.id) {
      setTimeout(render, 200);
      return;
    }
    window.google.accounts.id.initialize({
      client_id: boot.googleClientId,
      callback: async ({ credential }) => {
        try {
          els.authError.hidden = true;
          await api("/api/auth/google", {
            method: "POST",
            body: JSON.stringify({ credential }),
          });
          await bootAuthenticated();
        } catch (err) {
          showAuthView(err.message);
        }
      },
    });
    mountGoogleSignInButton(els.googleSlot);
  };
  render();
}

const VISIBLE_TOPICS_LIMIT = 5;

function formatRelativeTime(iso) {
  if (!iso) return "";
  const ts = Date.parse(iso.endsWith("Z") || iso.includes("+") ? iso : `${iso}Z`);
  if (Number.isNaN(ts)) return "";
  const diffSec = Math.max(0, Math.floor((Date.now() - ts) / 1000));
  if (diffSec < 60) return "now";
  const mins = Math.floor(diffSec / 60);
  if (mins < 60) return `${mins}m`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs}h`;
  const days = Math.floor(hrs / 24);
  if (days < 14) return `${days}d`;
  return `${Math.floor(days / 7)}w`;
}

async function deleteTopicById(topicId, title) {
  if (!topicId) return;
  const ok = await confirmAction({
    title: "Delete topic?",
    body: `Delete topic "${title || "this topic"}" and all its uploaded files and study tools? This cannot be undone.`,
    confirmLabel: "Delete topic",
    cancelLabel: "Cancel",
    danger: true,
  });
  if (!ok) return;
  await flushPendingToastCommit();
  try {
    await api(`/api/topics/${topicId}`, { method: "DELETE" });
    const deletedActive = topicId === state.activeTopicId;
    if (deletedActive) {
      selectTopicSeq += 1;
      stopRunningTopicPoll();
      state.activeTopicId = null;
      state.activeTopic = null;
      state.activeTestDraft = null;
    }
    const list = await api("/api/topics");
    state.topics = list.topics;
    renderTopicList();
    if (deletedActive) {
      if (state.topics.length > 0) {
        await selectTopic(state.topics[0].id, { force: true });
      } else {
        els.emptyState.hidden = false;
        els.topicBar.hidden = false;
        els.chatScroll.hidden = true;
        els.composer.hidden = false;
        els.sidebarActiveTopicGroup.hidden = true;
        els.sidebarActiveTopicName.textContent = "";
        if (els.sidebarActiveTopicDesc) {
          els.sidebarActiveTopicDesc.textContent = "";
          els.sidebarActiveTopicDesc.hidden = true;
        }
        state.artifacts = [];
        state.uploads = [];
        state.turns = [];
        state.pendingAttachments = [];
        clearStagedFiles();
        state.activePreviewPath = "";
        state.artifactContext = "";
        els.activeTopicTitle.textContent = "";
        document.title = "Study Studio";
        els.appShell.classList.remove("has-active-topic");
        syncUrlHash({ replace: true });
        updateComposerPlaceholder();
        renderPendingAttachments();
        renderPinnedPopover();
        renderArtifacts();
        renderUploads();
      }
    }
  } catch (err) {
    showToast(err.message || "Failed to delete topic.", { tone: "danger" });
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

function syncUrlHash({ replace = true } = {}) {
  if (!state.activeTopicId) {
    writeHashState({}, { replace });
    return;
  }
  writeHashState(
    {
      topic: state.activeTopicId,
      preview: state.activePreviewPath || "",
    },
    { replace },
  );
}

function isTypingTarget(el) {
  if (!el || !(el instanceof HTMLElement)) return false;
  return Boolean(el.closest("input, textarea, select, [contenteditable='true'], [contenteditable='']"));
}

function initShortcutsPopover() {
  const btn = els.shortcutsBtn;
  const pop = els.shortcutsPopover;
  if (!btn || !pop || pop.dataset.shortcutsWired === "1") return;
  pop.dataset.shortcutsWired = "1";

  const positionFallback = () => {
    const r = btn.getBoundingClientRect();
    const popW = Math.min(320, window.innerWidth - 16);
    const left = Math.max(8, Math.min(r.right - popW, window.innerWidth - popW - 8));
    const top = Math.min(r.bottom + 6, window.innerHeight - 160);
    pop.style.setProperty("--shortcuts-pop-top", `${Math.round(top)}px`);
    pop.style.setProperty("--shortcuts-pop-left", `${Math.round(left)}px`);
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
  } else {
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

  document.addEventListener("keydown", (e) => {
    if (els.appShell.hidden || document.querySelector("dialog[open]")) return;
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    if (isTypingTarget(e.target)) return;

    if (e.key === "?") {
      e.preventDefault();
      if (typeof pop.togglePopover === "function") {
        pop.togglePopover();
      } else {
        const next = !pop.classList.contains(":popover-open");
        pop.classList.toggle(":popover-open", next);
        if (next) positionFallback();
      }
      return;
    }

    if (e.key === "/") {
      e.preventDefault();
      const inSidebar = Boolean(document.activeElement?.closest?.("#sidebar"));
      if (inSidebar && els.topicSearchInput && !els.workspace.classList.contains("sidebar-collapsed")) {
        els.topicSearchInput.focus();
        els.topicSearchInput.select();
      } else if (els.promptInput && !els.composer.hidden) {
        els.promptInput.focus();
      } else if (els.topicSearchInput) {
        els.topicSearchInput.focus();
      }
    }
  });
}

initShortcutsPopover();
wireAnchoredPopover(els.pinnedTurnsBtn, els.pinnedTurnsPopover, "pinned-pop", { alignEnd: true, maxWidth: 360 });
wireAnchoredPopover(els.newArtifactBtn, els.newArtifactPopover, "artifact-pop", { alignEnd: false, maxWidth: 300 });

async function copyTextToClipboard(text) {
  const value = String(text || "");
  if (!value) return false;
  if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
    try {
      await navigator.clipboard.writeText(value);
      return true;
    } catch {
      // Fallback below
    }
  }
  try {
    const ta = document.createElement("textarea");
    disableAutofill(ta);
    ta.value = value;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    ta.style.pointerEvents = "none";
    document.body.append(ta);
    ta.select();
    const ok = document.execCommand("copy");
    ta.remove();
    return ok;
  } catch {
    return false;
  }
}

function formatModelLabel(modelId) {
  const clean = String(modelId || "").trim();
  if (!clean) return "";
  const match = (state.availableModels || []).find((m) => m.id === clean);
  if (match && match.label) return match.label;
  return clean;
}

function renderMemberQuota() {
  if (!els.quotaMeter) return;
  if (!state.user || state.user.role === "admin") {
    els.quotaMeter.hidden = true;
    return;
  }
  const usage = state.usage || {};
  const lim = state.limits || {};
  const usdUsed = Number(usage.estimated_cost_usd || 0);
  const tokUsed = Number(usage.input_tokens || 0) + Number(usage.output_tokens || 0);
  const usdLimit = Number(lim.member_monthly_usd_limit || 0);
  const tokLimit = Number(lim.member_monthly_token_limit || state.monthlyLimit || 0);

  let pct = null;
  if (usdLimit > 0) {
    pct = Math.min(100, Math.round((usdUsed / usdLimit) * 100));
    els.quotaMeterLabel.textContent = "Monthly quota";
    els.quotaMeterValue.textContent = `$${usdUsed.toFixed(2)} / $${usdLimit.toFixed(2)}`;
  } else if (tokLimit > 0) {
    pct = Math.min(100, Math.round((tokUsed / tokLimit) * 100));
    const fmtTok = (n) => (n >= 1_000_000 ? `${(n / 1_000_000).toFixed(1)}M` : n >= 1000 ? `${Math.round(n / 1000)}K` : String(n));
    els.quotaMeterLabel.textContent = "Monthly tokens";
    els.quotaMeterValue.textContent = `${fmtTok(tokUsed)} / ${fmtTok(tokLimit)}`;
  } else {
    els.quotaMeterLabel.textContent = "This month";
    const turns = Number(usage.turns || 0);
    els.quotaMeterValue.textContent = `${turns} turn${turns === 1 ? "" : "s"}`;
  }

  if (pct !== null && els.quotaBarTrack && els.quotaBarFill) {
    els.quotaBarTrack.hidden = false;
    els.quotaBarFill.style.width = `${pct}%`;
    els.quotaBarFill.classList.toggle("danger", pct >= 95);
    els.quotaBarFill.classList.toggle("warm", pct >= 75 && pct < 95);
  } else if (els.quotaBarTrack) {
    els.quotaBarTrack.hidden = true;
  }
  els.quotaMeter.hidden = false;
}

async function refreshMemberQuota() {
  if (!state.user || state.user.role === "admin") return;
  try {
    const me = await api("/api/me");
    state.usage = me.usage || state.usage;
    state.limits = me.limits || state.limits;
    state.monthlyLimit = me.monthly_limit || 0;
    renderMemberQuota();
  } catch { /* ignore */ }
}

function renderTopicList() {
  els.topicList.replaceChildren();
  const query = String(state.topicSearchQuery || "").trim().toLowerCase();
  const filtered = query
    ? state.topics.filter((t) =>
      String(t.title || "").toLowerCase().includes(query)
      || String(t.description || "").toLowerCase().includes(query))
    : state.topics;

  if (query && filtered.length === 0) {
    const hasRemoteHits = Boolean(
      state.searchResults
      && state.searchResults.query.toLowerCase() === query
      && ((state.searchResults.turns?.length || 0) > 0 || (state.searchResults.uploads?.length || 0) > 0),
    );
    if (!hasRemoteHits) {
      const emptyLi = document.createElement("li");
      emptyLi.className = "sidebar-empty-hint";
      emptyLi.textContent = state.searchResults?.loading ? "Searching…" : "No matching topics";
      els.topicList.append(emptyLi);
    }
    return;
  }

  const total = filtered.length;
  let visible = (query || state.showAllTopics) ? filtered : filtered.slice(0, VISIBLE_TOPICS_LIMIT);
  if (!query && !state.showAllTopics && state.activeTopicId && !visible.some((t) => t.id === state.activeTopicId)) {
    const active = filtered.find((t) => t.id === state.activeTopicId);
    if (active) visible = [...visible, active];
  }

  for (const t of visible) {
    const li = document.createElement("li");
    li.className = "topic-row" + (t.id === state.activeTopicId ? " active" : "");

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "topic-item";
    btn.title = `${t.title} — ${t.turn_count || 0} turns · ${t.upload_count || 0} files`;

    const titleSpan = document.createElement("span");
    titleSpan.className = "topic-title";
    titleSpan.textContent = t.title;
    btn.append(titleSpan);

    const timeText = formatRelativeTime(t.updated_at || t.created_at);
    if (timeText) {
      const timeSpan = document.createElement("span");
      timeSpan.className = "topic-time";
      timeSpan.textContent = timeText;
      btn.append(timeSpan);
    }

    btn.addEventListener("click", async () => {
      const switched = await selectTopic(t.id, { pushHistory: true });
      if (switched) {
        setDrawerOpen(false);
        setMobileView("chat");
      }
    });

    li.append(btn);
    els.topicList.append(li);
  }

  const hiddenCount = total - visible.length;
  if (!query && (hiddenCount > 0 || (state.showAllTopics && total > VISIBLE_TOPICS_LIMIT))) {
    const toggleLi = document.createElement("li");
    const toggleBtn = document.createElement("button");
    toggleBtn.type = "button";
    toggleBtn.className = "topics-toggle-btn";
    toggleBtn.textContent = state.showAllTopics ? "Show less" : `Show ${hiddenCount} More`;
    toggleBtn.addEventListener("click", () => {
      state.showAllTopics = !state.showAllTopics;
      renderTopicList();
    });
    toggleLi.append(toggleBtn);
    els.topicList.append(toggleLi);
  }
}

let searchDebounceTimer = null;
let searchRequestSeq = 0;

function appendHighlightedText(container, text, query) {
  const raw = String(text || "");
  const q = String(query || "").replace(/\s+/g, " ").trim();
  if (!q) {
    container.append(document.createTextNode(raw));
    return;
  }
  const lower = raw.toLowerCase();
  const qLower = q.toLowerCase();
  let pos = 0;
  while (pos < raw.length) {
    const idx = lower.indexOf(qLower, pos);
    if (idx === -1) {
      container.append(document.createTextNode(raw.slice(pos)));
      break;
    }
    if (idx > pos) {
      container.append(document.createTextNode(raw.slice(pos, idx)));
    }
    const mark = document.createElement("mark");
    mark.textContent = raw.slice(idx, idx + q.length);
    container.append(mark);
    pos = idx + q.length;
  }
}

function cleanPreviewText(raw) {
  return String(raw || "")
    .replace(/\*\*|__|~~/g, "")
    .replace(/\\[,;! ]/g, " ")
    .replace(/\\quad\b/g, " ")
    .replace(/\$+/g, "")
    .replace(/\s+/g, " ")
    .trim();
}

function renderSearchResults() {
  const panel = els.searchResultsPanel;
  if (!panel) return;
  panel.replaceChildren();
  const res = state.searchResults;
  const q = String(state.topicSearchQuery || "").trim();
  if (!q || q.length < 2 || !res || res.query.toLowerCase() !== q.toLowerCase()) {
    panel.hidden = true;
    return;
  }
  const turns = Array.isArray(res.turns) ? res.turns : [];
  const uploads = Array.isArray(res.uploads) ? res.uploads : [];
  if (turns.length === 0 && uploads.length === 0) {
    panel.hidden = true;
    return;
  }

  if (turns.length > 0) {
    const group = document.createElement("div");
    group.className = "search-group";
    const lbl = document.createElement("div");
    lbl.className = "search-group-label";
    lbl.textContent = `Messages (${turns.length})`;
    group.append(lbl);
    for (const hit of turns) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "search-hit-btn";
      const topicEl = document.createElement("span");
      topicEl.className = "search-hit-topic";
      topicEl.textContent = `${hit.is_pinned ? "★ " : ""}${hit.topic_title || "Topic"}`;
      const snipEl = document.createElement("span");
      snipEl.className = "search-hit-snippet";
      appendHighlightedText(snipEl, cleanPreviewText(hit.snippet || ""), q);
      btn.append(topicEl, snipEl);
      btn.addEventListener("click", async () => {
        if (state.activeTopic?.id !== hit.topic_id) {
          const switched = await selectTopic(hit.topic_id, { pushHistory: true });
          if (!switched) return;
        }
        if (state.activeTopic?.id !== hit.topic_id) return;
        setDrawerOpen(false);
        setMobileView("chat");
        scrollToAndHighlightTurn(hit.id);
      });
      group.append(btn);
    }
    panel.append(group);
  }

  if (uploads.length > 0) {
    const group = document.createElement("div");
    group.className = "search-group";
    const lbl = document.createElement("div");
    lbl.className = "search-group-label";
    lbl.textContent = `Files (${uploads.length})`;
    group.append(lbl);
    for (const hit of uploads) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "search-hit-btn";
      const topicEl = document.createElement("span");
      topicEl.className = "search-hit-topic";
      topicEl.textContent = hit.topic_title || "Topic";
      const fileEl = document.createElement("span");
      fileEl.className = "search-hit-snippet";
      appendHighlightedText(fileEl, hit.original_name || hit.filename || "", q);
      btn.append(topicEl, fileEl);
      btn.addEventListener("click", async () => {
        const relPath = `uploads/${hit.filename}`;
        if (state.activeTopic?.id !== hit.topic_id) {
          const switched = await selectTopic(hit.topic_id, { initialPreview: relPath, pushHistory: true });
          if (!switched) return;
        } else {
          const opened = await openPreview(relPath, hit.filename);
          if (!opened) return;
        }
        if (state.activeTopic?.id !== hit.topic_id) return;
        setDrawerOpen(false);
        setMobileView("artifact");
      });
      group.append(btn);
    }
    panel.append(group);
  }

  panel.hidden = false;
}

function scheduleFullTextSearch(rawQuery) {
  if (searchDebounceTimer !== null) {
    clearTimeout(searchDebounceTimer);
    searchDebounceTimer = null;
  }
  const trimmed = String(rawQuery || "").trim();
  if (trimmed.length < 2) {
    searchRequestSeq += 1;
    state.searchResults = null;
    renderSearchResults();
    renderTopicList();
    return;
  }
  const reqId = ++searchRequestSeq;
  state.searchResults = { query: trimmed, topics: [], turns: [], uploads: [], loading: true };
  renderTopicList();
  searchDebounceTimer = setTimeoutsyncTimezoneCookie();
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible") syncTimezoneCookie();
});

(async () => {
    searchDebounceTimer = null;
    if (!state.user || reqId !== searchRequestSeq) return;
    try {
      const data = await api(`/api/search?q=${encodeURIComponent(trimmed)}`);
      if (reqId !== searchRequestSeq) return;
      state.searchResults = {
        query: trimmed,
        topics: Array.isArray(data.topics) ? data.topics : [],
        turns: Array.isArray(data.turns) ? data.turns : [],
        uploads: Array.isArray(data.uploads) ? data.uploads : [],
        loading: false,
      };
      renderSearchResults();
      renderTopicList();
    } catch {
      if (reqId !== searchRequestSeq) return;
      state.searchResults = null;
      renderSearchResults();
      renderTopicList();
    }
  }, 220);
}

els.topicSearchInput?.addEventListener("input", () => {
  state.topicSearchQuery = els.topicSearchInput.value || "";
  renderTopicList();
  scheduleFullTextSearch(state.topicSearchQuery);
});

function renderUploads() {
  els.sidebarActiveTopicGroup.hidden = !state.activeTopicId;
  els.uploadList.replaceChildren();
  els.mobileFilesCount.textContent = String(state.uploads.length);
  els.mobileFilesCount.hidden = state.uploads.length === 0;

  if (state.uploads.length === 0) {
    const emptyLi = document.createElement("li");
    emptyLi.className = "sidebar-empty-hint";
    emptyLi.textContent = "None yet";
    els.uploadList.append(emptyLi);
    return;
  }

  for (const u of state.uploads) {
    const li = document.createElement("li");
    li.className = "upload-row";
    const nameBtn = document.createElement("button");
    nameBtn.type = "button";
    nameBtn.className = "upload-name";
    nameBtn.textContent = u.filename;
    nameBtn.title = `${u.original_name} (${Math.round(u.size_bytes / 1024)} KB)`;
    nameBtn.addEventListener("click", async () => {
      const opened = await openPreview(`uploads/${u.filename}`, u.filename);
      if (opened) {
        setDrawerOpen(false);
        setMobileView("artifact");
      }
    });

    const attachBtn = document.createElement("button");
    attachBtn.type = "button";
    attachBtn.className = "text-btn";
    attachBtn.textContent = "+";
    attachBtn.title = "Attach to next message";
    attachBtn.addEventListener("click", () => {
      if (!state.pendingAttachments.includes(u.filename)) {
        state.pendingAttachments.push(u.filename);
        renderPendingAttachments();
      }
    });

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "upload-del";
    delBtn.textContent = "✕";
    delBtn.title = "Delete file";
    delBtn.setAttribute("aria-label", `Delete ${u.filename}`);
    delBtn.addEventListener("click", () => {
      const topicId = state.activeTopicId;
      const origIdx = state.uploads.findIndex((x) => x.id === u.id);
      if (origIdx < 0 || !topicId) return;
      const wasAttached = state.pendingAttachments.includes(u.filename);
      const removedUpload = state.uploads[origIdx];

      state.uploads = state.uploads.filter((x) => x.id !== u.id);
      state.pendingAttachments = state.pendingAttachments.filter((n) => n !== u.filename);
      renderUploads();
      renderPendingAttachments();

      const restoreFile = () => {
        if (state.activeTopicId !== topicId) return;
        if (!state.uploads.some((x) => x.id === removedUpload.id)) {
          const insertAt = Math.min(origIdx, state.uploads.length);
          state.uploads.splice(insertAt, 0, removedUpload);
        }
        if (wasAttached && !state.pendingAttachments.includes(removedUpload.filename)) {
          state.pendingAttachments.push(removedUpload.filename);
        }
        renderUploads();
        renderPendingAttachments();
      };

      showToast(`Deleted "${removedUpload.filename}"`, {
        undoLabel: "Undo",
        durationMs: 5000,
        tone: "warm",
        onUndo: () => {
          restoreFile();
          showToast(`Restored "${removedUpload.filename}"`, { tone: "ok", durationMs: 2600 });
        },
        onCommit: async () => {
          try {
            await api(`/api/topics/${topicId}/uploads/${removedUpload.id}`, {
              method: "DELETE",
              keepalive: true,
            });
            if (state.activeTopicId === topicId && state.activePreviewPath === `uploads/${removedUpload.filename}`) {
              state.activePreviewPath = "";
              state.artifactContext = "";
              syncUrlHash({ replace: true });
              renderArtifacts();
            }
          } catch (err) {
            restoreFile();
            showToast(err.message || "Failed to delete file.", { tone: "danger" });
          }
        },
      });
    });

    li.append(nameBtn, attachBtn, delBtn);
    els.uploadList.append(li);
  }
}

function clearStagedFiles() {
  for (const item of state.stagedFiles) {
    if (item.previewUrl) URL.revokeObjectURL(item.previewUrl);
  }
  state.stagedFiles = [];
}

function inferTopicTitle(promptText = "", filenames = []) {
  const cleanedChars = String(promptText || "").replace(/[`*_#>[\]()]+/g, " ");
  const segments = cleanedChars
    .split(/[\r\n?!.]+/)
    .map((s) => s.replace(/\s+/g, " ").trim())
    .filter(Boolean);
  if (segments.length > 0) {
    const firstSentence = segments[0];
    const stripped = firstSentence
      .replace(
        /^(?:(?:hi|hey|hello|please|can you|could you|would you|help me|i need help with|i want to|walk me through|explain|review|summarize|build|create|make|generate|write)\b[\s,:-]*)+/i,
        "",
      )
      .replace(/^[\s:\-–—"']+|[\s:\-–—"']+$/g, "");
    let candidate = stripped.length >= 4 ? stripped : firstSentence;
    if (candidate.length > 56) {
      const cut = candidate.slice(0, 56).replace(/\s+\S*$/, "").replace(/[\s,;:-]+$/, "");
      candidate = `${cut || candidate.slice(0, 56)}…`;
    }
    if (candidate) {
      return candidate[0].toUpperCase() + candidate.slice(1);
    }
  }
  const genericRe = /^(?:image|photo|img|screenshot|pasted[-_ ]?(?:image|note)?)[-_ ]*\d*$/i;
  for (const fname of filenames || []) {
    const base = String(fname || "").split(/[\\/]/).pop() || "";
    const dot = base.lastIndexOf(".");
    const stem = (dot > 0 ? base.slice(0, dot) : base).trim();
    if (!stem || genericRe.test(stem)) continue;
    const pretty = stem.replace(/[-_]+/g, " ").replace(/\s+/g, " ").trim();
    if (pretty) {
      const titled = pretty === pretty.toLowerCase()
        ? pretty.replace(/\b\w/g, (c) => c.toUpperCase())
        : pretty;
      return titled.slice(0, 56);
    }
  }
  return "Study Session";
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

function isImageFilename(name) {
  return /\.(?:png|jpe?g|webp|gif)$/i.test(String(name || ""));
}

function renderPendingAttachments() {
  els.pendingAttachments.replaceChildren();
  const totalCount = state.stagedFiles.length + state.pendingAttachments.length;
  els.pendingAttachments.hidden = totalCount === 0;
  if (els.attachmentQuickActions) {
    els.attachmentQuickActions.hidden = totalCount === 0;
  }

  for (const staged of state.stagedFiles) {
    const chip = document.createElement("span");
    chip.className = "file-chip";
    if (staged.previewUrl) {
      const thumb = document.createElement("img");
      thumb.className = "file-chip-thumb";
      thumb.src = staged.previewUrl;
      thumb.alt = "";
      chip.append(thumb);
    }
    const label = document.createElement("span");
    label.className = "file-chip-name";
    label.textContent = staged.name;
    label.title = staged.name;
    const rm = document.createElement("button");
    rm.type = "button";
    rm.className = "upload-del";
    rm.textContent = "✕";
    rm.setAttribute("aria-label", `Remove ${staged.name}`);
    rm.addEventListener("click", () => {
      if (staged.previewUrl) URL.revokeObjectURL(staged.previewUrl);
      state.stagedFiles = state.stagedFiles.filter((s) => s.id !== staged.id);
      renderPendingAttachments();
    });
    chip.append(label, rm);
    els.pendingAttachments.append(chip);
  }

  for (const name of state.pendingAttachments) {
    const chip = document.createElement("span");
    chip.className = "file-chip";
    if (isImageFilename(name)) {
      const url = previewUrl(`uploads/${name}`);
      if (url) {
        const thumb = document.createElement("img");
        thumb.className = "file-chip-thumb";
        thumb.src = url;
        thumb.alt = "";
        chip.append(thumb);
      }
    }
    const label = document.createElement("span");
    label.className = "file-chip-name";
    label.textContent = name;
    label.title = name;
    const rm = document.createElement("button");
    rm.type = "button";
    rm.className = "upload-del";
    rm.textContent = "✕";
    rm.setAttribute("aria-label", `Remove ${name}`);
    rm.addEventListener("click", () => {
      state.pendingAttachments = state.pendingAttachments.filter((n) => n !== name);
      renderPendingAttachments();
    });
    chip.append(label, rm);
    els.pendingAttachments.append(chip);
  }
  syncUploadPreviewActions();
}

async function deleteArtifactOrTest(art) {
  if (!state.activeTopicId || !art || !art.slug) return;
  const isTest = art.kind === "practice-test";
  const ok = await confirmAction({
    title: isTest ? "Delete practice test?" : "Delete study artifact?",
    body: `Permanently delete "${art.title || art.slug}" from this topic? This cannot be undone.`,
    confirmLabel: "Delete",
    cancelLabel: "Cancel",
    danger: true,
  });
  if (!ok) return;
  const endpoint = isTest
    ? `/api/topics/${state.activeTopicId}/practice-tests/${encodeURIComponent(art.slug)}`
    : `/api/topics/${state.activeTopicId}/artifacts/${encodeURIComponent(art.slug)}`;
  try {
    const res = await api(endpoint, { method: "DELETE" });
    if (isTest) {
      clearSavedTestDraft(state.activeTopicId, art.slug);
    }
    state.artifacts = res.artifacts || state.artifacts.filter((a) => a.path !== art.path);
    if (state.activePreviewPath === art.path) {
      state.activePreviewPath = "";
      state.artifactContext = "";
      state.activeTestDraft = null;
      syncUrlHash({ replace: true });
    }
    renderArtifacts();
    showToast(`Deleted "${art.title || art.slug}"`, { tone: "ok" });
  } catch (err) {
    showToast(err.message || "Failed to delete item.", { tone: "danger" });
  }
}

function renderTestMasteryStrip(practiceTests) {
  const container = els.sidebarTestMastery;
  if (!container) return;
  container.replaceChildren();

  const graded = (practiceTests || [])
    .filter((a) => a.test_meta?.status === "graded" && a.test_meta?.percent !== null && a.test_meta?.percent !== undefined)
    .sort((a, b) => {
      const na = Number(a.test_meta?.test_number || 0);
      const nb = Number(b.test_meta?.test_number || 0);
      if (na !== nb) return na - nb;
      return Number(a.updated_at || 0) - Number(b.updated_at || 0);
    });

  if (graded.length === 0) {
    container.hidden = true;
    return;
  }

  const scores = graded.map((a) => Math.max(0, Math.min(100, Number(a.test_meta.percent || 0))));
  const avg = Math.round(scores.reduce((acc, v) => acc + v, 0) / scores.length);
  const latest = scores[scores.length - 1];
  const prev = scores.length >= 2 ? scores[scores.length - 2] : null;
  const delta = prev !== null ? latest - prev : null;

  const topRow = document.createElement("div");
  topRow.className = "mastery-top-row";
  const avgSpan = document.createElement("span");
  avgSpan.className = "mastery-avg num";
  avgSpan.textContent = scores.length === 1 ? `Score ${latest}%` : `Avg ${avg}% · ${scores.length} graded`;
  topRow.append(avgSpan);

  if (delta !== null) {
    const deltaSpan = document.createElement("span");
    deltaSpan.className = `mastery-delta num ${delta > 0 ? "up" : delta < 0 ? "down" : "flat"}`;
    deltaSpan.textContent = delta > 0 ? `+${delta}%` : `${delta}%`;
    deltaSpan.title = `Change vs previous test (${scores.map((s) => `${s}%`).join(" → ")})`;
    topRow.append(deltaSpan);
  }
  container.append(topRow);

  const svgNS = "http://www.w3.org/2000/svg";
  const W = 180;
  const H = 40;
  const padX = 10;
  const padY = 6;
  const plotW = W - padX * 2;
  const plotH = H - padY * 2;
  const svg = document.createElementNS(svgNS, "svg");
  svg.setAttribute("class", "mastery-sparkline");
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", `Practice test score trend: ${scores.map((s) => `${s}%`).join(", ")}`);

  const refY = padY + (1 - 0.8) * plotH;
  const refLine = document.createElementNS(svgNS, "line");
  refLine.setAttribute("x1", String(padX));
  refLine.setAttribute("x2", String(W - padX));
  refLine.setAttribute("y1", refY.toFixed(1));
  refLine.setAttribute("y2", refY.toFixed(1));
  refLine.setAttribute("stroke", "var(--border)");
  refLine.setAttribute("stroke-dasharray", "3 3");
  refLine.setAttribute("stroke-width", "1");
  svg.append(refLine);

  const pts = graded.map((art, i) => {
    const x = graded.length === 1
      ? W / 2
      : padX + (i / (graded.length - 1)) * plotW;
    const y = padY + (1 - scores[i] / 100) * plotH;
    return { x, y, score: scores[i], art };
  });

  if (pts.length >= 2) {
    const areaPoints = [
      `${pts[0].x.toFixed(1)},${(H - padY).toFixed(1)}`,
      ...pts.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`),
      `${pts[pts.length - 1].x.toFixed(1)},${(H - padY).toFixed(1)}`,
    ].join(" ");
    const area = document.createElementNS(svgNS, "polygon");
    area.setAttribute("points", areaPoints);
    area.setAttribute("fill", "var(--accent)");
    area.setAttribute("fill-opacity", "0.13");
    svg.append(area);

    const line = document.createElementNS(svgNS, "polyline");
    line.setAttribute("points", pts.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" "));
    line.setAttribute("fill", "none");
    line.setAttribute("stroke", "var(--accent)");
    line.setAttribute("stroke-width", "2");
    line.setAttribute("stroke-linecap", "round");
    line.setAttribute("stroke-linejoin", "round");
    svg.append(line);
  }

  for (const pt of pts) {
    const color = pt.score >= 80 ? "var(--ok)" : pt.score >= 60 ? "var(--warm)" : "var(--danger)";
    const circle = document.createElementNS(svgNS, "circle");
    circle.setAttribute("cx", pt.x.toFixed(1));
    circle.setAttribute("cy", pt.y.toFixed(1));
    circle.setAttribute("r", pts.length === 1 ? "4.5" : "3.6");
    circle.setAttribute("fill", color);
    circle.setAttribute("stroke", "var(--surface)");
    circle.setAttribute("stroke-width", "1.4");
    circle.setAttribute("class", "mastery-spark-dot");
    circle.setAttribute("tabindex", "0");
    circle.setAttribute("role", "button");
    circle.setAttribute("aria-label", `Open ${pt.art.title} (${pt.score}%)`);
    const titleEl = document.createElementNS(svgNS, "title");
    titleEl.textContent = `${pt.art.title}: ${pt.score}%`;
    circle.append(titleEl);
    const openThis = async () => {
      const opened = await openPreview(pt.art.path, pt.art.title, pt.art.updated_at);
      if (opened) {
        setDrawerOpen(false);
        setMobileView("artifact");
      }
    };
    circle.addEventListener("click", openThis);
    circle.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        openThis();
      }
    });
    svg.append(circle);
  }
  container.append(svg);

  const weakCounts = new Map();
  const weakLabels = new Map();
  for (const art of graded) {
    const tm = art.test_meta || {};
    const mTags = tm.missed_tags && typeof tm.missed_tags === "object" ? tm.missed_tags : {};
    const seenInTest = new Set();
    for (const [rawTag, rawCount] of Object.entries(mTags)) {
      const label = String(rawTag || "").trim();
      if (!label) continue;
      const key = label.toLowerCase();
      if (!weakLabels.has(key)) weakLabels.set(key, label);
      weakCounts.set(key, (weakCounts.get(key) || 0) + Math.max(1, Number(rawCount || 1)));
      seenInTest.add(key);
    }
    for (const rawFocus of Array.isArray(tm.focus_areas) ? tm.focus_areas : []) {
      const label = String(rawFocus || "").trim();
      if (!label) continue;
      const key = label.toLowerCase();
      if (seenInTest.has(key)) continue;
      if (!weakLabels.has(key)) weakLabels.set(key, label);
      weakCounts.set(key, (weakCounts.get(key) || 0) + 1);
    }
  }

  const topWeak = [...weakCounts.entries()]
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
    .slice(0, 5);

  if (topWeak.length > 0) {
    const weakWrap = document.createElement("div");
    weakWrap.className = "mastery-weak-wrap";
    const weakLbl = document.createElement("span");
    weakLbl.className = "mastery-weak-label";
    weakLbl.textContent = "Drill weak areas";
    const chips = document.createElement("div");
    chips.className = "mastery-weak-chips";
    for (const [key, count] of topWeak) {
      const label = weakLabels.get(key) || key;
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "weak-concept-chip";
      chip.title = `Generate a practice test focusing on "${label}"`;
      const txt = document.createElement("span");
      txt.className = "weak-chip-text";
      txt.textContent = label;
      chip.append(txt);
      if (count > 1) {
        const cnt = document.createElement("span");
        cnt.className = "weak-chip-count num";
        cnt.textContent = `×${count}`;
        chip.append(cnt);
      }
      chip.addEventListener("click", () => {
        setDrawerOpen(false);
        openPracticeTestDialog(`Target missed concept: ${label}`);
      });
      chips.append(chip);
    }
    weakWrap.append(weakLbl, chips);
    container.append(weakWrap);
  }

  container.hidden = false;
}

function compactPracticeTestLabel(art, { forTab = false } = {}) {
  const raw = String(art?.title || "").trim();
  const m = raw.match(/^Practice\s+Test\s+(\d+)\s*[:—-]\s*(.+)$/i);
  if (m) {
    return forTab ? `Test ${m[1]}: ${m[2].trim()}` : `#${m[1]} · ${m[2].trim()}`;
  }
  const numOnly = raw.match(/^Practice\s+Test\s+(\d+)$/i);
  if (numOnly) {
    return forTab ? `Test ${numOnly[1]}` : `Test #${numOnly[1]}`;
  }
  return raw;
}

function renderArtifacts() {
  els.artifactTabs.replaceChildren();
  els.sidebarActiveTopicGroup.hidden = !state.activeTopicId;
  if (els.artifactCreateChips) {
    els.artifactCreateChips.hidden = !state.activeTopicId;
  }
  els.sidebarTestList.replaceChildren();
  els.sidebarArtifactList.replaceChildren();
  els.mobileArtifactCount.textContent = String(state.artifacts.length);
  els.mobileArtifactCount.hidden = state.artifacts.length === 0;

  const practiceTests = state.artifacts.filter((a) => a.kind === "practice-test");
  const otherArtifacts = state.artifacts.filter((a) => a.kind !== "practice-test");
  renderTestMasteryStrip(practiceTests);

  if (practiceTests.length === 0) {
    const emptyLi = document.createElement("li");
    emptyLi.className = "sidebar-empty-hint";
    emptyLi.textContent = "None yet";
    els.sidebarTestList.append(emptyLi);
  }

  for (const art of practiceTests) {
    const li = document.createElement("li");
    li.className = "artifact-sidebar-row";
    const sideBtn = document.createElement("button");
    sideBtn.type = "button";
    sideBtn.className = "artifact-sidebar-item test-sidebar-item" + (state.activePreviewPath === art.path ? " active" : "");
    sideBtn.dataset.artifactPath = art.path;
    sideBtn.title = art.summary || art.title;

    const row = document.createElement("span");
    row.className = "test-sidebar-row";
    const titleSpan = document.createElement("span");
    titleSpan.className = "test-sidebar-title";
    titleSpan.textContent = compactPracticeTestLabel(art, { forTab: false });
    row.append(titleSpan);

    const tm = art.test_meta || {};
    const pill = document.createElement("span");
    pill.className = "test-status-pill";
    if (tm.status === "graded" && tm.percent !== null && tm.percent !== undefined) {
      pill.textContent = `${tm.percent}%`;
      pill.classList.add(tm.percent >= 80 ? "correct" : tm.percent >= 60 ? "partial" : "incorrect");
    } else if (tm.status === "grading") {
      pill.textContent = "Grading…";
      pill.classList.add("ready");
    } else if (tm.status === "grading_failed") {
      pill.textContent = "Retry";
      pill.classList.add("partial");
    } else {
      pill.textContent = "Ready";
      pill.classList.add("ready");
    }
    row.append(pill);
    sideBtn.append(row);

    sideBtn.addEventListener("click", async () => {
      const opened = await openPreview(art.path, art.title, art.updated_at);
      if (opened) {
        setDrawerOpen(false);
        setMobileView("artifact");
      }
    });

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "artifact-del-btn";
    delBtn.textContent = "✕";
    delBtn.title = "Delete practice test";
    delBtn.setAttribute("aria-label", `Delete ${art.title}`);
    delBtn.addEventListener("click", () => deleteArtifactOrTest(art));

    li.append(sideBtn, delBtn);
    els.sidebarTestList.append(li);
  }

  if (otherArtifacts.length === 0) {
    const emptyLi = document.createElement("li");
    emptyLi.className = "sidebar-empty-hint";
    emptyLi.textContent = "None yet";
    els.sidebarArtifactList.append(emptyLi);
  }

  if (state.activePreviewPath && state.activePreviewPath.startsWith("uploads/")) {
    const fname = state.activePreviewPath.slice("uploads/".length);
    const upTab = document.createElement("button");
    upTab.type = "button";
    upTab.className = "artifact-tab active artifact-upload-tab";
    upTab.dataset.artifactPath = state.activePreviewPath;
    upTab.textContent = `📎 ${fname}`;
    upTab.title = `Uploaded file: ${fname}`;
    upTab.addEventListener("click", () => { openPreview(state.activePreviewPath, fname); });
    els.artifactTabs.append(upTab);
  }

  for (const art of state.artifacts) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "artifact-tab" + (state.activePreviewPath === art.path ? " active" : "");
    btn.dataset.artifactPath = art.path;
    btn.textContent = art.kind === "practice-test"
      ? compactPracticeTestLabel(art, { forTab: true })
      : art.title;
    btn.title = art.summary ? `${art.title} — ${art.summary}` : art.title;
    btn.addEventListener("click", () => { openPreview(art.path, art.title, art.updated_at); });
    els.artifactTabs.append(btn);
  }

  if (els.artifactTabs.childNodes.length === 0) {
    const emptyLbl = document.createElement("span");
    emptyLbl.className = "artifact-tabs-empty-label";
    emptyLbl.textContent = "Study Tools";
    els.artifactTabs.append(emptyLbl);
  } else {
    const activeTab = els.artifactTabs.querySelector(".artifact-tab.active");
    if (activeTab) {
      try {
        activeTab.scrollIntoView({ block: "nearest", inline: "nearest", container: "nearest" });
      } catch {
        activeTab.scrollIntoView({ block: "nearest", inline: "nearest" });
      }
    }
  }

  for (const art of otherArtifacts) {
    const li = document.createElement("li");
    li.className = "artifact-sidebar-row";
    const sideBtn = document.createElement("button");
    sideBtn.type = "button";
    sideBtn.className = "artifact-sidebar-item" + (state.activePreviewPath === art.path ? " active" : "");
    sideBtn.dataset.artifactPath = art.path;
    sideBtn.textContent = art.title;
    sideBtn.title = art.summary || art.title;
    if (art.kind) {
      const kindSpan = document.createElement("span");
      kindSpan.className = "artifact-sidebar-kind";
      kindSpan.textContent = art.kind;
      sideBtn.append(kindSpan);
    }
    sideBtn.addEventListener("click", async () => {
      const opened = await openPreview(art.path, art.title, art.updated_at);
      if (opened) {
        setDrawerOpen(false);
        setMobileView("artifact");
      }
    });

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "artifact-del-btn";
    delBtn.textContent = "✕";
    delBtn.title = "Delete artifact";
    delBtn.setAttribute("aria-label", `Delete ${art.title}`);
    delBtn.addEventListener("click", () => deleteArtifactOrTest(art));

    li.append(sideBtn, delBtn);
    els.sidebarArtifactList.append(li);
  }

  if (state.artifacts.length > 0 && !state.activePreviewPath) {
    openPreview(state.artifacts[0].path, state.artifacts[0].title, state.artifacts[0].updated_at, { force: true });
  } else if (!state.activePreviewPath) {
    els.artifactFrame.hidden = true;
    els.artifactEmpty.hidden = false;
    if (els.artifactPrintBtn) els.artifactPrintBtn.hidden = true;
    els.artifactExpandBtn.hidden = true;
    els.artifactReloadBtn.hidden = true;
    syncUploadPreviewActions();
    setArtifactExpanded(false);
    setArtifactPaneCollapsed(true);
  }
}

function syncUploadPreviewActions() {
  const isUpload = Boolean(state.activePreviewPath && state.activePreviewPath.startsWith("uploads/"));
  if (els.artifactAttachBtn) {
    els.artifactAttachBtn.hidden = !isUpload;
    if (isUpload) {
      const fname = state.activePreviewPath.slice("uploads/".length);
      const attached = state.pendingAttachments.includes(fname);
      els.artifactAttachBtn.textContent = attached ? "Attached ✓" : "Attach to Chat";
      els.artifactAttachBtn.setAttribute("aria-pressed", attached ? "true" : "false");
    }
  }
  if (els.artifactDownloadBtn) {
    els.artifactDownloadBtn.hidden = !isUpload;
    if (isUpload) {
      const fname = state.activePreviewPath.slice("uploads/".length);
      const rec = state.uploads.find((u) => u.filename === fname);
      const dlHref = rec && state.activeTopicId
        ? `/api/topics/${encodeURIComponent(state.activeTopicId)}/uploads/${encodeURIComponent(rec.id)}/download`
        : previewUrl(state.activePreviewPath);
      els.artifactDownloadBtn.href = dlHref || "#";
      els.artifactDownloadBtn.setAttribute("download", rec?.original_name || fname);
    }
  }
}

function testDraftKey(topicId, slug) {
  return `study.testDraft.${topicId || "topic"}.${slug || "test"}`;
}

function loadSavedTestDraft(topicId, slug) {
  if (!topicId || !slug) return null;
  try {
    const raw = localStorage.getItem(testDraftKey(topicId, slug));
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" ? parsed : null;
  } catch {
    return null;
  }
}

function saveTestDraft(topicId, slug, answers) {
  if (!topicId || !slug) return;
  try {
    const hasAny = Object.values(answers || {}).some((a) => (a?.choice || "").trim() || (a?.text || "").trim());
    if (hasAny) {
      localStorage.setItem(testDraftKey(topicId, slug), JSON.stringify(answers));
    } else {
      localStorage.removeItem(testDraftKey(topicId, slug));
    }
  } catch { /* ignore */ }
}

function clearSavedTestDraft(topicId, slug) {
  if (!topicId || !slug) return;
  try {
    localStorage.removeItem(testDraftKey(topicId, slug));
  } catch { /* ignore */ }
}

async function confirmLeavePracticeTestIfNeeded(targetPath = "", { isReload = false } = {}) {
  const dirty = state.activeTestDraft;
  if (!dirty || !dirty.hasUnsavedDraft) return true;
  if (!isReload && targetPath && targetPath === state.activePreviewPath) return true;

  const photoCount = Number(dirty.pendingPhotoCount || 0);
  const body = photoCount > 0
    ? `Your typed answers are saved as a draft, but ${photoCount} attached photo(s) on this unsubmitted practice test will be lost if you leave now.`
    : "You have unsubmitted answers on this practice test (saved as a draft so you can return later). Switch away?";
  return confirmAction({
    title: photoCount > 0 ? "Leave test with attached photos?" : "Leave unsubmitted practice test?",
    body,
    confirmLabel: isReload ? "Reload anyway" : "Switch anyway",
    cancelLabel: "Stay on test",
    danger: photoCount > 0,
  });
}

async function openPreview(relPath, label = "", cacheBust = "", { force = false, skipHash = false } = {}) {
  if (!force) {
    const ok = await confirmLeavePracticeTestIfNeeded(relPath);
    if (!ok) return false;
  }
  state.activePreviewPath = relPath;
  state.artifactContext = relPath.startsWith("uploads/") ? `Viewing uploaded file: ${relPath}` : "";
  state.activeTestDraft = null;
  const isEmbedImage = relPath.startsWith("uploads/") && isImageFilename(relPath);
  const url = previewUrl(relPath, cacheBust, { embed: isEmbedImage });
  if (!url) return false;
  setArtifactPaneCollapsed(false);
  els.artifactEmpty.hidden = true;
  els.artifactFrame.hidden = false;
  els.artifactFrame.src = url;
  if (els.artifactPrintBtn) {
    const isHtmlArtifact = relPath.startsWith("artifacts/") && relPath.toLowerCase().endsWith(".html");
    els.artifactPrintBtn.hidden = !isHtmlArtifact;
  }
  syncUploadPreviewActions();
  els.artifactExpandBtn.hidden = false;
  els.artifactReloadBtn.hidden = false;
  // Sync upload tab presence whenever switching to or away from an upload preview
  const existingUploadTab = els.artifactTabs.querySelector(".artifact-upload-tab");
  if (relPath.startsWith("uploads/")) {
    const fname = relPath.slice("uploads/".length);
    if (!existingUploadTab || existingUploadTab.dataset.artifactPath !== relPath) {
      existingUploadTab?.remove();
      els.artifactTabs.querySelector(".artifact-tabs-empty-label")?.remove();
      const upTab = document.createElement("button");
      upTab.type = "button";
      upTab.className = "artifact-tab active artifact-upload-tab";
      upTab.dataset.artifactPath = relPath;
      upTab.textContent = `📎 ${fname}`;
      upTab.title = `Uploaded file: ${fname}`;
      upTab.addEventListener("click", () => { openPreview(relPath, fname); });
      els.artifactTabs.prepend(upTab);
    }
  } else if (existingUploadTab) {
    existingUploadTab.remove();
  }
  let activeTabEl = null;
  for (const tab of els.artifactTabs.querySelectorAll(".artifact-tab")) {
    const isMatch = tab.dataset.artifactPath === relPath;
    tab.classList.toggle("active", isMatch);
    if (isMatch) activeTabEl = tab;
  }
  if (activeTabEl) {
    try {
      activeTabEl.scrollIntoView({ block: "nearest", inline: "nearest", container: "nearest" });
    } catch {
      activeTabEl.scrollIntoView({ block: "nearest", inline: "nearest" });
    }
  }
  for (const item of els.sidebarArtifactList.querySelectorAll(".artifact-sidebar-item")) {
    item.classList.toggle("active", item.dataset.artifactPath === relPath);
  }
  for (const item of els.sidebarTestList.querySelectorAll(".artifact-sidebar-item")) {
    item.classList.toggle("active", item.dataset.artifactPath === relPath);
  }
  if (!skipHash) syncUrlHash({ replace: true });
  return true;
}

const DEFENSIVE_PROPOSAL_TAGS = ["study-proposal", "practice-test-json", "test-json", "results-json"];

function sanitizeDefensiveStream(rawText, { isFinal = false } = {}) {
  let cleaned = String(rawText || "");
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

  for (const tag of DEFENSIVE_PROPOSAL_TAGS) {
    const escaped = tag.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const completeRe = new RegExp("```" + escaped + "(?:[ \\t]*(?:\\r?\\n|\\{))[\\s\\S]*?```", "gi");
    cleaned = cleaned.replace(completeRe, (match) => {
      if (isFinal) {
        malformedBlocks.push(match);
      } else {
        pendingProposals += 1;
        const t = peekTitle(match);
        if (t) titles.push(t);
      }
      return "";
    });
  }

  let earliestOpenIdx = -1;
  for (const tag of DEFENSIVE_PROPOSAL_TAGS) {
    const escaped = tag.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const openRe = new RegExp("```" + escaped + "(?:[ \\t]*(?:\\r?\\n|\\{|$))", "i");
    const idx = cleaned.search(openRe);
    if (idx !== -1 && (earliestOpenIdx === -1 || idx < earliestOpenIdx)) {
      earliestOpenIdx = idx;
    }
  }

  if (earliestOpenIdx !== -1) {
    const tail = cleaned.slice(earliestOpenIdx);
    cleaned = cleaned.slice(0, earliestOpenIdx);
    if (isFinal) {
      malformedBlocks.push(tail);
    } else {
      const t = peekTitle(tail);
      if (t) titles.push(t);
      buildingProposal = true;
      pendingProposals += 1;
    }
  } else if (!isFinal) {
    const lower = cleaned.toLowerCase();
    let bestK = 0;
    let showBuilding = false;
    for (const tag of DEFENSIVE_PROPOSAL_TAGS) {
      const marker = "```" + tag;
      const maxLen = Math.min(marker.length, cleaned.length);
      for (let k = maxLen; k >= 1; k -= 1) {
        const suffix = lower.slice(-k);
        if (!marker.startsWith(suffix)) continue;
        if (k > bestK) {
          bestK = k;
          showBuilding = k >= Math.min(6, marker.length);
        }
        break;
      }
    }
    if (bestK > 0) {
      cleaned = cleaned.slice(0, cleaned.length - bestK);
      if (showBuilding) buildingProposal = true;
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

function renderProseSafe(container, rawText, { isFinal = false } = {}) {
  const res = sanitizeDefensiveStream(rawText, { isFinal });
  renderMarkdown(container, res.text);

  if (!isFinal && (res.buildingProposal || res.pendingProposals > 0)) {
    const card = document.createElement("div");
    card.className = "proposal-card proposal-pending";
    const head = document.createElement("div");
    head.className = "proposal-pending-head";
    const dot = document.createElement("span");
    dot.className = "pulse-dot";
    dot.setAttribute("aria-hidden", "true");
    const strong = document.createElement("strong");
    strong.textContent = res.titles[0] ? `Preparing ${res.titles[0]}…` : "Preparing study artifact…";
    head.append(dot, strong);
    const sub = document.createElement("p");
    sub.textContent = "Formatting structured study data…";
    card.append(head, sub);
    container.append(card);
  }

  if (isFinal && res.malformedBlocks.length > 0) {
    for (const rawBlock of res.malformedBlocks) {
      const det = document.createElement("details");
      det.className = "proposal-malformed";
      const sum = document.createElement("summary");
      sum.textContent = "Raw structured block (collapsed)";
      const pre = document.createElement("pre");
      pre.textContent = rawBlock;
      det.append(sum, pre);
      container.append(det);
    }
  }
}

function shortFilename(rawPath) {
  const clean = String(rawPath || "").replace(/\\/g, "/").split("/").pop() || "";
  if (clean.length <= 34) return clean;
  const dot = clean.lastIndexOf(".");
  const ext = dot > 0 && clean.length - dot <= 8 ? clean.slice(dot) : "";
  const stemLen = Math.max(12, 33 - ext.length);
  return `${clean.slice(0, stemLen)}…${ext}`;
}

function describeLiveActivity(turn) {
  const steps = turn.steps || [];
  const activeStep = [...steps].reverse().find((st) => st && st.state === "ACTIVE");
  if (activeStep) {
    const tool = String(activeStep.tool || "").toLowerCase();
    const detail = String(activeStep.detail || "");
    if (tool.includes("read") || tool.includes("view")) {
      const name = shortFilename(detail);
      return name ? `Reading ${name}…` : "Reading file…";
    }
    if (tool.includes("write") || tool.includes("edit") || tool.includes("replace")) {
      if (detail.includes("artifacts/")) {
        return tool.includes("edit") || tool.includes("replace")
          ? "Updating interactive study tool…"
          : "Building interactive study tool…";
      }
      const name = shortFilename(detail);
      return name ? `Writing ${name}…` : "Writing files…";
    }
    if (tool === "run_command") {
      if (/\bpython3?\b/i.test(detail)) return "Running Python…";
      return "Running command…";
    }
    if (tool.includes("search")) return "Searching the web…";
    if (tool.includes("url") || tool.includes("browser")) return "Checking source…";
    return `Running ${activeStep.tool}…`;
  }
  if (turn.response_md && turn.response_md.trim()) {
    return "Writing response…";
  }
  return "Thinking…";
}

function formatElapsed(ms) {
  const secs = Math.max(0, Math.floor(ms / 1000));
  if (secs < 60) return `${secs}s`;
  const mins = Math.floor(secs / 60);
  const rem = String(secs % 60).padStart(2, "0");
  return `${mins}m ${rem}s`;
}

function renderTurnElement(turn) {
  const wrap = document.createElement("article");
  wrap.className = "turn-block" + (turn.is_pinned ? " is-pinned" : "");
  wrap.dataset.turnId = turn.id;

  const userBubble = document.createElement("div");
  userBubble.className = "user-bubble";
  if (turn.attachments && turn.attachments.length) {
    const filesRow = document.createElement("div");
    filesRow.className = "bubble-files";
    for (const f of turn.attachments) {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "file-chip";
      chip.title = f;
      const iconSpan = document.createElement("span");
      iconSpan.setAttribute("aria-hidden", "true");
      iconSpan.textContent = "📎";
      const nameSpan = document.createElement("span");
      nameSpan.className = "file-chip-name";
      nameSpan.textContent = f;
      chip.append(iconSpan, nameSpan);
      chip.addEventListener("click", async () => {
        const opened = await openPreview(`uploads/${f}`, f);
        if (opened) setMobileView("artifact");
      });
      filesRow.append(chip);
    }
    userBubble.append(filesRow);
  }
  if (turn.badgeLabel || turn.fromArtifact) {
    const badge = document.createElement("span");
    badge.className = "bridge-badge";
    badge.textContent = turn.badgeLabel || "From Study Tool";
    userBubble.append(badge);
  }
  const promptText = document.createElement("div");
  promptText.textContent = turn.user_prompt;
  userBubble.append(promptText);
  wrap.append(userBubble);

  const card = document.createElement("div");
  card.className = "assistant-card";

  const details = document.createElement("details");
  details.className = "steps-details";
  const summary = document.createElement("summary");
  let userToggledSteps = false;
  summary.addEventListener("click", () => { userToggledSteps = true; });
  const stepsList = document.createElement("ol");
  stepsList.className = "steps-list";
  details.append(summary, stepsList);

  const renderSteps = (steps) => {
    const deduped = [];
    const byIndex = new Map();
    for (const st of steps || []) {
      if (st && st.index !== undefined && st.index !== null) {
        if (byIndex.has(st.index)) {
          deduped[byIndex.get(st.index)] = st;
        } else {
          byIndex.set(st.index, deduped.length);
          deduped.push(st);
        }
      } else if (st) {
        deduped.push(st);
      }
    }
    details.hidden = deduped.length === 0;
    if (turn.status === "RUNNING" && deduped.length > 0 && !userToggledSteps) {
      details.open = true;
    }
    summary.textContent = `Steps & tools (${deduped.length})`;
    stepsList.replaceChildren();
    for (const st of deduped) {
      const li = document.createElement("li");
      li.className = st.state === "ACTIVE"
        ? "step-active"
        : st.has_error
          ? "step-error"
          : "step-done";
      const base = st.detail ? `${st.tool}: ${st.detail}` : st.tool;
      const suffix = st.state === "ACTIVE"
        ? " …"
        : st.has_error
          ? " (error)"
          : st.duration
            ? ` · ${st.duration}s ✓`
            : " ✓";
      li.textContent = `${base}${suffix}`;
      stepsList.append(li);
    }
  };
  renderSteps(turn.steps || []);
  card.append(details);

  const prose = document.createElement("div");
  prose.className = "prose";
  if (turn.error) {
    const errP = document.createElement("p");
    errP.className = "error-banner";
    errP.textContent = turn.error;
    prose.append(errP);
  } else if (turn.response_md) {
    renderProseSafe(prose, turn.response_md, { isFinal: turn.status !== "RUNNING" });
  }
  card.append(prose);

  const liveStatus = document.createElement("div");
  liveStatus.className = "live-status";
  liveStatus.hidden = turn.status !== "RUNNING";
  const spinner = document.createElement("progress");
  spinner.className = "loading-spinner";
  spinner.setAttribute("aria-label", "Working");
  const liveLabel = document.createElement("span");
  liveLabel.className = "live-status-text";
  liveLabel.textContent = turn.status === "RUNNING" ? "Thinking / working in background…" : "Thinking…";
  const liveElapsed = document.createElement("span");
  liveElapsed.className = "live-elapsed";
  liveStatus.append(spinner, liveLabel, liveElapsed);
  card.append(liveStatus);

  const setLiveStatus = ({ active, label, elapsed }) => {
    liveStatus.hidden = !active;
    if (label !== undefined) liveLabel.textContent = label;
    if (elapsed !== undefined) liveElapsed.textContent = elapsed;
  };
  const collapseSteps = () => {
    details.open = false;
  };

  const footer = document.createElement("div");
  footer.className = "turn-footer";
  const metaWrap = document.createElement("div");
  metaWrap.className = "turn-meta";
  const actionsWrap = document.createElement("div");
  actionsWrap.className = "chat-actions";

  const copyBtn = document.createElement("button");
  copyBtn.type = "button";
  copyBtn.className = "chat-action-btn";
  copyBtn.textContent = "Copy";
  copyBtn.setAttribute("aria-label", "Copy response");
  let copyResetTimer = null;
  copyBtn.addEventListener("click", async () => {
    const clean = sanitizeDefensiveStream(turn.response_md || "", { isFinal: true }).text;
    const textToCopy = clean || turn.error || "";
    if (!textToCopy) return;
    const ok = await copyTextToClipboard(textToCopy);
    if (ok) {
      copyBtn.textContent = "Copied ✓";
      announceToast("Copied response to clipboard", false);
      clearTimeout(copyResetTimer);
      copyResetTimer = setTimeout(() => { copyBtn.textContent = "Copy"; }, 1600);
    } else {
      showToast("Could not copy to clipboard.", { tone: "warm" });
    }
  });

  const pinBtn = document.createElement("button");
  pinBtn.type = "button";
  pinBtn.className = "chat-action-btn chat-pin-btn";
  const syncPinBtn = (isPinned) => {
    const pinned = Boolean(isPinned);
    pinBtn.setAttribute("aria-pressed", pinned ? "true" : "false");
    pinBtn.textContent = pinned ? "★ Pinned" : "☆ Pin";
    pinBtn.setAttribute("aria-label", pinned ? "Unpin this explanation" : "Pin this explanation");
    wrap.classList.toggle("is-pinned", pinned);
  };
  syncPinBtn(turn.is_pinned);
  pinBtn.addEventListener("click", async () => {
    if (!state.activeTopicId || !turn.id || turn.id === "live") return;
    const nextPinned = !Boolean(turn.is_pinned);
    pinBtn.disabled = true;
    try {
      const res = await api(`/api/topics/${state.activeTopicId}/turns/${encodeURIComponent(turn.id)}`, {
        method: "PATCH",
        body: JSON.stringify({ is_pinned: nextPinned }),
      });
      const updatedPinned = Boolean(res?.turn?.is_pinned ?? nextPinned);
      turn.is_pinned = updatedPinned;
      const stored = state.turns.find((x) => x.id === turn.id);
      if (stored) stored.is_pinned = updatedPinned;
      syncPinBtn(updatedPinned);
      renderPinnedPopover();
      announceToast(updatedPinned ? "Pinned explanation" : "Removed pin", false);
    } catch (err) {
      showToast(err.message || "Could not update pin.", { tone: "danger" });
    } finally {
      pinBtn.disabled = false;
    }
  });

  const retryBtn = document.createElement("button");
  retryBtn.type = "button";
  retryBtn.className = "chat-action-btn chat-retry-btn";
  retryBtn.textContent = "Retry";
  retryBtn.setAttribute("aria-label", "Retry this prompt");
  retryBtn.addEventListener("click", async () => {
    if (state.streaming || state.bgRunning) return;
    const prompt = String(turn.user_prompt || "").trim();
    if (!prompt) return;
    const validFiles = new Set(state.uploads.map((u) => u.filename));
    const reattach = (turn.attachments || []).filter((name) => validFiles.has(name));
    await sendPrompt(prompt, { attachments: reattach });
  });

  const updateFooter = (t, { isLatest = false } = {}) => {
    metaWrap.replaceChildren();
    actionsWrap.replaceChildren();

    const modelLabel = formatModelLabel(t.model);
    if (modelLabel) {
      const modelPill = document.createElement("span");
      modelPill.className = "turn-model-pill";
      modelPill.textContent = modelLabel;
      metaWrap.append(modelPill);
    }

    const parts = [];
    if (t.duration_seconds) parts.push(`${Number(t.duration_seconds).toFixed(1)}s`);
    const totalTok = (t.input_tokens || 0) + (t.output_tokens || 0);
    if (totalTok) parts.push(`${totalTok.toLocaleString()} tokens`);
    if (parts.length) {
      const statsSpan = document.createElement("span");
      statsSpan.className = "num";
      statsSpan.textContent = parts.join(" · ");
      metaWrap.append(statsSpan);
    }

    const finalized = t.status !== "RUNNING";
    if (finalized) {
      if (t.id && t.id !== "live") {
        syncPinBtn(t.is_pinned);
        actionsWrap.append(pinBtn);
      }
      if ((t.response_md || "").trim() || (t.error || "").trim()) {
        actionsWrap.append(copyBtn);
      }
      const isFailed = t.status === "ERROR" || Boolean(t.error);
      if ((isFailed || isLatest) && (t.user_prompt || "").trim()) {
        retryBtn.disabled = state.streaming || state.bgRunning;
        actionsWrap.append(retryBtn);
      }
    }

    footer.replaceChildren();
    if (metaWrap.childNodes.length) footer.append(metaWrap);
    if (actionsWrap.childNodes.length) footer.append(actionsWrap);
    footer.hidden = footer.childNodes.length === 0;
  };
  updateFooter(turn, { isLatest: Boolean(turn._isLatest) });
  card.append(footer);

  wrap.append(card);
  return { wrap, promptText, prose, renderSteps, updateFooter, setLiveStatus, collapseSteps };
}

function syncRetryButtonsState() {
  const busy = state.streaming || state.bgRunning;
  for (const btn of els.turnList.querySelectorAll(".chat-retry-btn")) {
    btn.disabled = busy;
  }
}

let _turnHighlightTimer = null;

function scrollToAndHighlightTurn(turnId) {
  if (!turnId) return;
  const escaped = typeof CSS !== "undefined" && typeof CSS.escape === "function"
    ? CSS.escape(String(turnId))
    : String(turnId).replace(/"/g, '\\"');
  const el = els.turnList.querySelector(`article.turn-block[data-turn-id="${escaped}"]`);
  if (!el) return;
  const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  el.scrollIntoView({ behavior: reduced ? "auto" : "smooth", block: "center" });
  for (const prev of els.turnList.querySelectorAll(".turn-block.turn-highlight")) {
    prev.classList.remove("turn-highlight");
  }
  el.classList.add("turn-highlight");
  if (_turnHighlightTimer !== null) clearTimeout(_turnHighlightTimer);
  _turnHighlightTimer = setTimeout(() => {
    el.classList.remove("turn-highlight");
    _turnHighlightTimer = null;
  }, 2200);
}

function firstCleanLine(mdText, maxLen = 110) {
  const clean = sanitizeDefensiveStream(mdText || "", { isFinal: true }).text;
  const line = clean
    .split("\n")
    .map((l) => cleanPreviewText(l.replace(/^#+\s*/, "").replace(/[*_`>]+/g, "")))
    .find((l) => l.length > 0) || "";
  return line.length > maxLen ? `${line.slice(0, maxLen - 1)}…` : line;
}

function renderPinnedPopover() {
  const btn = els.pinnedTurnsBtn;
  const countEl = els.pinnedTurnsCount;
  const list = els.pinnedTurnsList;
  if (!btn || !countEl || !list) return;
  list.replaceChildren();
  const pinned = state.activeTopicId ? (state.turns || []).filter((t) => Boolean(t.is_pinned)) : [];
  countEl.textContent = String(pinned.length);
  btn.hidden = pinned.length === 0;
  if (pinned.length === 0) {
    closePopover(els.pinnedTurnsPopover);
    return;
  }
  for (const t of pinned) {
    const li = document.createElement("li");
    const itemBtn = document.createElement("button");
    itemBtn.type = "button";
    itemBtn.className = "pinned-turn-item";
    const title = document.createElement("span");
    title.className = "pinned-turn-title";
    title.textContent = String(t.user_prompt || "Pinned explanation").replace(/\s+/g, " ").trim().slice(0, 80);
    const snippet = document.createElement("span");
    snippet.className = "pinned-turn-snippet";
    snippet.textContent = firstCleanLine(t.response_md || t.error || "");
    itemBtn.append(title);
    if (snippet.textContent) itemBtn.append(snippet);
    itemBtn.addEventListener("click", () => {
      closePopover(els.pinnedTurnsPopover);
      setMobileView("chat");
      scrollToAndHighlightTurn(t.id);
    });
    li.append(itemBtn);
    list.append(li);
  }
}

els.exportPinnedBtn?.addEventListener("click", () => {
  if (!state.activeTopicId) return;
  closePopover(els.pinnedTurnsPopover);
  window.location.href = `/api/topics/${encodeURIComponent(state.activeTopicId)}/export?format=md&pinned_only=1`;
});

function renderTurns() {
  els.turnList.replaceChildren();
  els.starterCards.hidden = state.turns.length > 0;
  const lastIdx = state.turns.length - 1;
  state.turns.forEach((t, idx) => {
    const turnWithFlag = { ...t, _isLatest: idx === lastIdx };
    els.turnList.append(renderTurnElement(turnWithFlag).wrap);
  });
  syncRetryButtonsState();
  renderPinnedPopover();
  els.chatScroll.scrollTop = els.chatScroll.scrollHeight;
}

let bgPollTimer = null;
let bgElapsedTimer = null;
let bgPollTopicId = null;

function stopRunningTopicPoll() {
  if (bgPollTimer !== null) {
    clearTimeout(bgPollTimer);
    bgPollTimer = null;
  }
  if (bgElapsedTimer !== null) {
    clearInterval(bgElapsedTimer);
    bgElapsedTimer = null;
  }
  bgPollTopicId = null;
  state.bgRunning = false;
  if (els.bgRunningBanner) els.bgRunningBanner.hidden = true;
  syncComposerBusyControls();
  if (!state.streaming) {
    els.stopBtn.hidden = true;
  }
  syncRetryButtonsState();
}

function startRunningTopicPoll(topicId, turns = []) {
  stopRunningTopicPoll();
  if (!topicId || state.streaming) return;
  bgPollTopicId = topicId;
  state.bgRunning = true;
  syncComposerBusyControls();
  els.stopBtn.hidden = false;
  syncRetryButtonsState();

  const runningTurn = [...(turns || [])].reverse().find((t) => t && t.status === "RUNNING");
  let startedAtMs = Date.now();
  if (runningTurn?.created_at) {
    const iso = runningTurn.created_at;
    const parsed = Date.parse(iso.endsWith("Z") || iso.includes("+") ? iso : `${iso}Z`);
    if (!Number.isNaN(parsed)) startedAtMs = parsed;
  }

  const updateElapsed = () => {
    const elapsedText = formatElapsed(Date.now() - startedAtMs);
    if (els.bgRunningElapsed) els.bgRunningElapsed.textContent = elapsedText;
    const runningCardElapsed = els.turnList.querySelector(".turn-block:last-child .live-elapsed");
    if (runningCardElapsed) runningCardElapsed.textContent = elapsedText;
  };

  if (els.bgRunningBanner) {
    if (els.bgRunningText) els.bgRunningText.textContent = "Thinking / working in background…";
    els.bgRunningBanner.hidden = false;
  }
  updateElapsed();
  bgElapsedTimer = setInterval(updateElapsed, 1000);

  const pollOnce = async () => {
    if (bgPollTopicId !== topicId || state.activeTopicId !== topicId || state.streaming) {
      stopRunningTopicPoll();
      return;
    }
    try {
      const prevByPath = new Map(state.artifacts.map((a) => [a.path, a.updated_at]));
      const polled = await api(`/api/topics/${topicId}`);
      if (bgPollTopicId !== topicId || state.activeTopicId !== topicId || state.streaming) {
        return;
      }
      if (!polled.running) {
        stopRunningTopicPoll();
        state.activeTopic = polled.topic;
        state.turns = polled.turns;
        state.uploads = polled.uploads;
        state.artifacts = polled.artifacts;
        state.artifactToken = polled.artifact_token;
        state.artifactOrigin = polled.artifact_origin;
        renderTurns();
        renderUploads();
        if (state.artifacts.length > 0) {
          const newest = state.artifacts[0];
          const activeItem = state.artifacts.find((a) => a.path === state.activePreviewPath);
          if (!state.activePreviewPath || !prevByPath.has(newest.path)) {
            await openPreview(newest.path, newest.title, newest.updated_at, { force: true });
          } else if (activeItem && activeItem.updated_at !== prevByPath.get(state.activePreviewPath)) {
            await openPreview(state.activePreviewPath, activeItem.title, activeItem.updated_at, { force: true });
          }
        }
        renderArtifacts();
        updateComposerPlaceholder();
        refreshMemberQuota();
        try {
          const list = await api("/api/topics");
          state.topics = list.topics;
          renderTopicList();
        } catch { /* ignore */ }
        showToast("Background response finished", { tone: "ok" });
        return;
      }
    } catch {
      // Transient error: keep polling while topic stays active
    }
    if (bgPollTopicId === topicId && state.activeTopicId === topicId && !state.streaming) {
      bgPollTimer = setTimeout(pollOnce, 2500);
    }
  };

  bgPollTimer = setTimeout(pollOnce, 2500);
}

let selectTopicSeq = 0;

async function selectTopic(topicId, { force = false, initialPreview = "", pushHistory = false } = {}) {
  if (!force && topicId !== state.activeTopicId) {
    const ok = await confirmLeavePracticeTestIfNeeded("");
    if (!ok) return false;
  }
  const reqSeq = ++selectTopicSeq;
  await flushPendingToastCommit();
  if (reqSeq !== selectTopicSeq || !state.user) return false;
  stopRunningTopicPoll();
  hideSelectionPopover();
  closePopover(els.pinnedTurnsPopover);
  closePopover(els.newArtifactPopover);
  state.activeTopicId = topicId;
  state.activeTopic = null;
  state.activePreviewPath = "";
  state.artifactContext = "";
  state.activeTestDraft = null;
  state.pendingAttachments = [];
  clearStagedFiles();
  const data = await api(`/api/topics/${topicId}`);
  if (reqSeq !== selectTopicSeq || !state.user) return false;
  state.activeTopic = data.topic;
  state.turns = data.turns;
  state.uploads = data.uploads;
  state.artifacts = data.artifacts;
  state.artifactToken = data.artifact_token;
  state.artifactOrigin = data.artifact_origin;

  els.emptyState.hidden = true;
  els.topicBar.hidden = false;
  els.chatScroll.hidden = false;
  els.composer.hidden = false;
  els.activeTopicTitle.textContent = data.topic.title;
  document.title = `${data.topic.title} — Study Studio`;
  els.sidebarActiveTopicName.textContent = data.topic.title;
  els.sidebarActiveTopicName.title = data.topic.title;
  const descText = String(data.topic.description || "").trim();
  if (els.sidebarActiveTopicDesc) {
    els.sidebarActiveTopicDesc.textContent = descText;
    els.sidebarActiveTopicDesc.title = descText;
    els.sidebarActiveTopicDesc.hidden = !descText;
  }
  els.sidebarActiveTopicGroup.hidden = false;
  els.appShell.classList.add("has-active-topic");
  updateComposerPlaceholder();
  const topicModel = data.topic.model ?? state.defaultModel ?? "";
  if (Array.from(els.modelSelect.options).some((o) => o.value === topicModel)) {
    els.modelSelect.value = topicModel;
  } else if (els.modelSelect.options.length > 0) {
    els.modelSelect.selectedIndex = 0;
  }
  const topicLevel = data.topic.level || state.defaultLevel || "college";
  if (Array.from(els.levelSelect.options).some((o) => o.value === topicLevel)) {
    els.levelSelect.value = topicLevel;
  }
  els.effortSelect.value = data.topic.effort || "high";
  syncEffortVisibility();

  renderTopicList();
  renderUploads();
  renderPendingAttachments();
  renderTurns();

  if (initialPreview) {
    const matchedArt = state.artifacts.find((a) => a.path === initialPreview);
    const matchedUpload = state.uploads.find((u) => `uploads/${u.filename}` === initialPreview);
    if (matchedArt) {
      await openPreview(matchedArt.path, matchedArt.title, matchedArt.updated_at, { force: true, skipHash: true });
    } else if (matchedUpload) {
      await openPreview(initialPreview, matchedUpload.filename, "", { force: true, skipHash: true });
    }
    if (reqSeq !== selectTopicSeq || !state.user) return false;
  }

  renderArtifacts();
  syncUrlHash({ replace: !pushHistory });

  if (data.running && !state.streaming) {
    startRunningTopicPoll(topicId, data.turns);
  }
  return true;
}

function normalizeIncomingFiles(fileList) {
  const out = [];
  const rawList = Array.from(fileList || []);
  for (let i = 0; i < rawList.length; i += 1) {
    const file = rawList[i];
    if (!file) continue;
    const rawName = String(file.name || "").trim();
    const isGeneric = !rawName || /^image\.(?:png|jpe?g|webp)$/i.test(rawName);
    if (isGeneric) {
      const sub = (file.type || "image/png").split("/")[1] || "png";
      const ext = sub.replace(/[^a-z0-9]/gi, "").toLowerCase() || "png";
      const uniqueName = `pasted-image-${Date.now()}${i > 0 ? `-${i}` : ""}.${ext}`;
      try {
        out.push(new File([file], uniqueName, { type: file.type || "image/png" }));
        continue;
      } catch {
        // fallback to original File
      }
    }
    out.push(file);
  }
  return out;
}

let _creatingTopicPromise = null;

function syncComposerBusyControls() {
  const busy = Boolean(state.streaming || state.bgRunning || state.creatingTopic);
  els.sendBtn.disabled = busy;
  for (const chip of document.querySelectorAll("[data-attach-action]")) {
    chip.disabled = busy;
  }
}

async function ensureActiveTopicForComposer({ promptText = "", filenames = [] } = {}) {
  if (state.activeTopicId) return state.activeTopicId;
  if (_creatingTopicPromise) return _creatingTopicPromise;

  state.creatingTopic = true;
  syncComposerBusyControls();
  const stagedBackup = state.stagedFiles.map((s) => s.file);
  const allNames = [
    ...filenames,
    ...stagedBackup.map((f) => f.name || ""),
  ].filter(Boolean);
  const title = inferTopicTitle(promptText, allNames);
  const level = els.levelSelect.value || state.defaultLevel || "college";
  const model = els.modelSelect.value || "";
  const effort = els.effortSelect.value || "high";

  _creatingTopicPromise = syncTimezoneCookie();
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible") syncTimezoneCookie();
});

(async () => {
    const res = await api("/api/topics", {
      method: "POST",
      body: JSON.stringify({
        title,
        prompt: promptText,
        filenames: allNames,
        description: "",
        level,
        model,
        effort,
      }),
    });
    state.defaultLevel = res.topic.level || level;
    const list = await api("/api/topics");
    state.topics = list.topics;
    await selectTopic(res.topic.id, { force: true, pushHistory: true });
    if (stagedBackup.length > 0) {
      await uploadFileList(stagedBackup, { throwOnError: true });
    }
    showToast(`Created topic "${res.topic.title}"`, { tone: "ok", durationMs: 2600 });
    return res.topic.id;
  })();

  try {
    return await _creatingTopicPromise;
  } finally {
    _creatingTopicPromise = null;
    state.creatingTopic = false;
    syncComposerBusyControls();
  }
}

async function uploadFileList(fileList, { throwOnError = false } = {}) {
  const files = normalizeIncomingFiles(fileList);
  if (files.length === 0) return true;

  if (!state.activeTopicId) {
    for (const file of files) {
      const isImg = (file.type || "").startsWith("image/") || isImageFilename(file.name);
      state.stagedFiles.push({
        id: `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
        file,
        name: file.name || "photo.jpg",
        previewUrl: isImg ? URL.createObjectURL(file) : "",
      });
    }
    renderPendingAttachments();
    els.uploadStatus.textContent = `Staged ${files.length} file(s) — ask a question or pick a quick action.`;
    setTimeout(() => { els.uploadStatus.textContent = ""; }, 4000);
    els.promptInput.focus();
    return true;
  }

  const fd = new FormData();
  for (const file of files) {
    fd.append("files", file, file.name || "photo.jpg");
  }
  els.uploadStatus.textContent = `Uploading ${files.length} file(s)…`;
  try {
    const res = await api(`/api/topics/${state.activeTopicId}/uploads`, { method: "POST", body: fd });
    const uploaded = Array.isArray(res.uploads) ? res.uploads : [];
    if (throwOnError && uploaded.length === 0) {
      throw new Error("Failed to upload attached file(s).");
    }
    for (const u of uploaded) {
      state.uploads.unshift(u);
      if (!state.pendingAttachments.includes(u.filename)) {
        state.pendingAttachments.push(u.filename);
      }
    }
    renderUploads();
    renderPendingAttachments();
    els.uploadStatus.textContent = `Attached ${uploaded.length} file(s).`;
    setTimeout(() => { els.uploadStatus.textContent = ""; }, 3000);
    return true;
  } catch (err) {
    els.uploadStatus.textContent = err.message || "Failed to upload file(s).";
    if (throwOnError) throw err;
    return false;
  }
}

let _activeToastDismiss = null;
let _activeToastCommit = null;

function flushPendingToastCommit() {
  let pendingPromise = null;
  if (typeof _activeToastCommit === "function") {
    const commitFn = _activeToastCommit;
    _activeToastCommit = null;
    pendingPromise = Promise.resolve(commitFn());
  }
  if (typeof _activeToastDismiss === "function") {
    _activeToastDismiss({ skipCommit: true });
  }
  return pendingPromise || Promise.resolve();
}

window.addEventListener("pagehide", () => {
  flushPendingToastCommit();
});

function announceToast(message, hasAction = false) {
  const text = hasAction ? `${message}. Actions available.` : message;
  if (typeof document.ariaNotify === "function") {
    document.ariaNotify(text, { priority: "normal" });
    return;
  }
  const sr = els.toastSr;
  if (!sr) return;
  sr.textContent = "";
  window.setTimeout(() => { sr.textContent = text; }, 20);
}

function showToast(
  message,
  { undoLabel = "Undo", onUndo = null, onCommit = null, durationMs = 5000, tone = "info" } = {},
) {
  const region = els.toastRegion;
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

  flushPendingToastCommit();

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
  let undone = false;
  let committed = false;

  const commitIfNeeded = () => {
    if (undone || committed) return Promise.resolve();
    committed = true;
    if (_activeToastCommit === commitIfNeeded) _activeToastCommit = null;
    if (typeof onCommit === "function") return Promise.resolve(onCommit());
    return Promise.resolve();
  };

  const dismiss = ({ restoreFocus = false, skipCommit = false } = {}) => {
    if (closed) return;
    closed = true;
    window.clearTimeout(timer);
    const hadFocus = toast.contains(document.activeElement);
    try { toast.hidePopover?.(); } catch { /* ignore */ }
    toast.classList.remove(":popover-open");
    toast.remove();
    if (_activeToastDismiss === dismiss) _activeToastDismiss = null;
    if (!skipCommit) commitIfNeeded();
    if ((restoreFocus || hadFocus) && priorFocus?.isConnected) priorFocus.focus();
  };

  if (typeof onUndo === "function") {
    const undoBtn = document.createElement("button");
    undoBtn.type = "button";
    undoBtn.className = "toast-undo-btn";
    undoBtn.textContent = undoLabel;
    undoBtn.addEventListener("click", async () => {
      undone = true;
      if (_activeToastCommit === commitIfNeeded) _activeToastCommit = null;
      dismiss({ restoreFocus: true, skipCommit: true });
      await onUndo();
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
  _activeToastCommit = typeof onCommit === "function" ? commitIfNeeded : null;
  announceToast(message, typeof onUndo === "function");
  startTimer();
}

function setArtifactExpanded(expanded) {
  els.appShell.classList.toggle("artifact-expanded", expanded);
  els.artifactExpandBtn.textContent = expanded ? "Split view" : "Expand";
  els.artifactExpandBtn.setAttribute("aria-pressed", String(expanded));
}

async function streamTurnRequest({
  url,
  body,
  initialPrompt,
  attachments = [],
  fromArtifact = false,
  badgeLabel = "",
  doneToast = "",
}) {
  if (!state.activeTopicId) return false;
  if (state.streaming || state.bgRunning) {
    showToast("Wait for the current response to finish first.");
    return false;
  }
  stopRunningTopicPoll();

  state.streaming = true;
  syncComposerBusyControls();
  els.stopBtn.hidden = false;
  els.starterCards.hidden = true;
  syncRetryButtonsState();

  const liveTurn = {
    id: "live",
    fromArtifact: Boolean(fromArtifact),
    badgeLabel,
    user_prompt: initialPrompt,
    attachments,
    response_md: "",
    steps: [],
    status: "RUNNING",
    error: "",
  };
  const ui = renderTurnElement(liveTurn);
  els.turnList.append(ui.wrap);

  let autoScrollTurn = true;
  const disableAutoScroll = () => { autoScrollTurn = false; };
  els.chatScroll.addEventListener("wheel", disableAutoScroll, { passive: true });
  els.chatScroll.addEventListener("touchmove", disableAutoScroll, { passive: true });

  const keepTurnTopInView = () => {
    if (!autoScrollTurn) return;
    const scroller = els.chatScroll;
    const turnTop = scroller.scrollTop
      + (ui.wrap.getBoundingClientRect().top - scroller.getBoundingClientRect().top)
      - 12;
    const maxScroll = Math.max(0, scroller.scrollHeight - scroller.clientHeight);
    scroller.scrollTop = Math.max(0, Math.min(maxScroll, turnTop));
  };
  keepTurnTopInView();

  const turnStartedAt = Date.now();
  const refreshLiveStatus = () => {
    ui.setLiveStatus({
      active: true,
      label: describeLiveActivity(liveTurn),
      elapsed: formatElapsed(Date.now() - turnStartedAt),
    });
  };
  refreshLiveStatus();
  const elapsedTimer = setInterval(refreshLiveStatus, 1000);
  const stopLiveIndicators = () => {
    clearInterval(elapsedTimer);
    ui.setLiveStatus({ active: false });
    ui.collapseSteps();
  };

  let renderTimer = null;
  const cancelRenderTimer = () => {
    if (renderTimer !== null) {
      clearTimeout(renderTimer);
      renderTimer = null;
    }
  };

  try {
    const resp = await fetch(url, {
      method: "POST",
      headers: tzHeaders({
        "Content-Type": "application/json",
        "X-Requested-With": "StudyStudio",
      }),
      credentials: "same-origin",
      body: JSON.stringify(body),
    });

    if (!resp.ok) {
      let msg = `Error (${resp.status})`;
      try { msg = (await resp.json()).detail || msg; } catch { /* ignore */ }
      throw new Error(msg);
    }

    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let currentEvent = "message";
    const scheduleLiveMarkdown = () => {
      if (renderTimer !== null) return;
      renderTimer = setTimeout(() => {
        renderTimer = null;
        renderProseSafe(ui.prose, liveTurn.response_md, { isFinal: false });
        keepTurnTopInView();
      }, 65);
    };

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const chunks = buffer.split("\n\n");
      buffer = chunks.pop() || "";

      for (const chunk of chunks) {
        let evName = currentEvent;
        let dataLine = "";
        for (const line of chunk.split("\n")) {
          if (line.startsWith("event:")) evName = line.slice(6).trim();
          if (line.startsWith("data:")) dataLine += line.slice(5).trim();
        }
        if (!dataLine) continue;
        const payload = JSON.parse(dataLine);

        if (evName === "turn_started") {
          if (payload.display_prompt) {
            liveTurn.user_prompt = payload.display_prompt;
            ui.promptText.textContent = payload.display_prompt;
          }
        } else if (evName === "delta") {
          liveTurn.response_md += payload.text || "";
          refreshLiveStatus();
          scheduleLiveMarkdown();
        } else if (evName === "step") {
          const st = payload.step;
          const existingIdx = st && st.index !== undefined && st.index !== null
            ? liveTurn.steps.findIndex((x) => x.index === st.index)
            : -1;
          if (existingIdx >= 0) {
            liveTurn.steps[existingIdx] = st;
          } else if (st) {
            liveTurn.steps.push(st);
          }
          ui.renderSteps(liveTurn.steps);
          refreshLiveStatus();
          keepTurnTopInView();
        } else if (evName === "error") {
          liveTurn.error = payload.error || "Agent error";
          const errP = document.createElement("p");
          errP.className = "error-banner";
          errP.textContent = liveTurn.error;
          ui.prose.append(errP);
        } else if (evName === "done") {
          cancelRenderTimer();
          liveTurn.id = payload.turn_id;
          liveTurn.is_pinned = false;
          ui.wrap.dataset.turnId = payload.turn_id;
          liveTurn.status = payload.status;
          liveTurn.model = payload.model || liveTurn.model || els.modelSelect.value;
          stopLiveIndicators();
          liveTurn.response_md = payload.response || liveTurn.response_md;
          liveTurn.steps = payload.steps || liveTurn.steps;
          liveTurn.error = payload.error || "";
          liveTurn.duration_seconds = payload.duration_seconds || 0;
          liveTurn.input_tokens = payload.usage?.input_tokens || 0;
          liveTurn.output_tokens = payload.usage?.output_tokens || 0;

          ui.renderSteps(liveTurn.steps);
          if (liveTurn.error && !liveTurn.response_md) {
            ui.prose.replaceChildren();
            const errP = document.createElement("p");
            errP.className = "error-banner";
            errP.textContent = liveTurn.error;
            ui.prose.append(errP);
          } else {
            renderProseSafe(ui.prose, liveTurn.response_md, { isFinal: true });
          }
          ui.updateFooter(liveTurn, { isLatest: true });
          keepTurnTopInView();

          const prevByPath = new Map(state.artifacts.map((a) => [a.path, a.updated_at]));
          state.artifacts = payload.artifacts || [];
          state.artifactToken = payload.artifact_token || state.artifactToken;

          if (payload.open_artifact_path) {
            const targetArt = state.artifacts.find((a) => a.path === payload.open_artifact_path);
            await openPreview(
              payload.open_artifact_path,
              targetArt?.title || "",
              targetArt?.updated_at || Date.now(),
              { force: true },
            );
            if (doneToast) showToast(doneToast, { tone: "ok" });
          } else if (state.artifacts.length > 0) {
            const newest = state.artifacts[0];
            const activeItem = state.artifacts.find((a) => a.path === state.activePreviewPath);
            if (!state.activePreviewPath || !prevByPath.has(newest.path)) {
              await openPreview(newest.path, newest.title, newest.updated_at, { force: true });
            } else if (activeItem && activeItem.updated_at !== prevByPath.get(state.activePreviewPath)) {
              state.artifactContext = "";
              els.artifactFrame.src = previewUrl(state.activePreviewPath, activeItem.updated_at);
            }
          }
          renderArtifacts();
          state.turns.push(liveTurn);
          renderPinnedPopover();
          updateComposerPlaceholder();
          refreshMemberQuota();
        }
      }
    }
    return true;
  } catch (err) {
    liveTurn.status = "ERROR";
    liveTurn.error = err.message || "Request failed.";
    ui.prose.replaceChildren();
    const errP = document.createElement("p");
    errP.className = "error-banner";
    errP.textContent = liveTurn.error;
    ui.prose.append(errP);
    ui.updateFooter(liveTurn, { isLatest: true });
    return false;
  } finally {
    cancelRenderTimer();
    els.chatScroll.removeEventListener("wheel", disableAutoScroll);
    els.chatScroll.removeEventListener("touchmove", disableAutoScroll);
    stopLiveIndicators();
    state.streaming = false;
    syncComposerBusyControls();
    els.stopBtn.hidden = true;
    syncRetryButtonsState();
    try {
      const topicsRes = await api("/api/topics");
      state.topics = topicsRes.topics;
      renderTopicList();
    } catch { /* ignore */ }
  }
}

async function sendPrompt(promptText, opts = {}) {
  if (!state.activeTopicId) return;
  const prompt = promptText.trim();
  if (!prompt) return;
  if (state.streaming || state.bgRunning) {
    showToast("Wait for the current response to finish first.");
    return;
  }

  const attachments = Array.isArray(opts.attachments) ? [...opts.attachments] : [...state.pendingAttachments];
  if (!Array.isArray(opts.attachments)) {
    state.pendingAttachments = [];
    renderPendingAttachments();
  }

  await streamTurnRequest({
    url: `/api/topics/${state.activeTopicId}/turns`,
    body: {
      prompt,
      attachments,
      artifact_context: state.artifactContext || "",
      model: els.modelSelect.value,
      effort: els.effortSelect.value,
    },
    initialPrompt: prompt,
    attachments,
    fromArtifact: Boolean(opts.fromArtifact),
  });
}

function openPracticeTestDialog(prefillFocus = "") {
  if (!state.activeTopicId) return;
  if (state.streaming || state.bgRunning) {
    showToast("Wait for the current response to finish first.");
    return;
  }
  const title = state.activeTopic?.title || "this topic";
  els.practiceTestDialogTopic.textContent = `Uses the conversation and files in "${title}".`;
  els.testFocusInput.value = prefillFocus || "";
  els.practiceTestDialog.showModal();
}

async function generatePracticeTest({ questionCount, difficulty, questionMix, focus }) {
  if (!state.activeTopicId) return;
  setDrawerOpen(false);
  setArtifactExpanded(false);
  setMobileView("chat");
  await streamTurnRequest({
    url: `/api/topics/${state.activeTopicId}/tests/generate`,
    body: {
      question_count: questionCount,
      difficulty,
      question_mix: questionMix,
      focus,
      model: els.modelSelect.value,
      effort: els.effortSelect.value,
    },
    initialPrompt: `Generate Practice Test (${questionCount} questions · ${difficulty})`,
    badgeLabel: "Practice Test",
    doneToast: "Practice test ready in Study Tool pane",
  });
}

async function retakePracticeTest({ slug, mode = "missed" }) {
  if (!state.activeTopicId || !slug) return;
  try {
    const res = await api(`/api/topics/${state.activeTopicId}/tests/${encodeURIComponent(slug)}/retake`, {
      method: "POST",
      body: JSON.stringify({ mode }),
    });
    state.artifacts = Array.isArray(res.artifacts) ? res.artifacts : state.artifacts;
    state.artifactToken = res.artifact_token || state.artifactToken;
    await openPreview(res.path, res.title || res.slug, Date.now(), { force: true });
    renderArtifacts();
    setMobileView("artifact");
    const qCount = Number(res.question_count || 0);
    showToast(
      `Ready: instant retake (${qCount} question${qCount === 1 ? "" : "s"})`,
      { tone: "ok" },
    );
  } catch (err) {
    const msg = err?.message || "Could not create retake test.";
    showToast(msg, { tone: "danger" });
    els.artifactFrame.contentWindow?.postMessage(
      { type: "study-studio:retake-failed", reason: msg },
      "*",
    );
  }
}

async function submitPracticeTestFromIframe({ slug, answers = {}, photos = [], retry = false }) {
  if (!state.activeTopicId || !slug) return;
  if (state.streaming || state.bgRunning) {
    showToast("Wait for the current response to finish first.");
    els.artifactFrame.contentWindow?.postMessage(
      { type: "study-studio:submit-rejected", reason: "Wait for the current response to finish first." },
      "*",
    );
    return;
  }

  const priorDraftState = state.activeTestDraft;
  const normalizedAnswers = {};
  for (const [qid, val] of Object.entries(answers || {})) {
    normalizedAnswers[qid] = {
      choice: String(val?.choice || ""),
      text: String(val?.text || ""),
      photos: [],
    };
  }

  const uploadedFilenames = [];
  if (!retry && Array.isArray(photos) && photos.length > 0) {
    showToast(`Uploading ${photos.length} photo(s)…`);
    try {
      for (const item of photos) {
        const qid = String(item?.questionId || "");
        const blob = new Blob([item.buffer], { type: item.type || "image/jpeg" });
        const fd = new FormData();
        fd.append("files", blob, item.name || `${qid || "work"}.jpg`);
        const res = await api(`/api/topics/${state.activeTopicId}/uploads`, { method: "POST", body: fd });
        for (const u of res.uploads || []) {
          state.uploads.unshift(u);
          uploadedFilenames.push(u.filename);
          if (qid) {
            if (!normalizedAnswers[qid]) {
              normalizedAnswers[qid] = { choice: "", text: "", photos: [] };
            }
            normalizedAnswers[qid].photos.push(u.filename);
          }
        }
      }
      renderUploads();
    } catch (err) {
      const msg = err?.message || "Failed to upload photo.";
      showToast(msg);
      state.activeTestDraft = priorDraftState;
      els.artifactFrame.contentWindow?.postMessage(
        { type: "study-studio:submit-rejected", reason: msg },
        "*",
      );
      return;
    }
  }

  clearSavedTestDraft(state.activeTopicId, slug);
  state.activeTestDraft = null;
  setArtifactExpanded(false);
  setMobileView("chat");
  showToast(retry ? "Retrying grading → Chat" : "Submitted test for grading → Chat");
  await streamTurnRequest({
    url: `/api/topics/${state.activeTopicId}/tests/${encodeURIComponent(slug)}/submit`,
    body: {
      answers: normalizedAnswers,
      retry: Boolean(retry),
      model: els.modelSelect.value,
      effort: els.effortSelect.value,
    },
    initialPrompt: retry ? `Retry grading for ${slug}` : `Submitted ${slug} for grading`,
    attachments: uploadedFilenames,
    badgeLabel: "Practice Test",
    doneToast: "Practice test graded — results updated",
  });
}

function openTopicDialog(mode) {
  state.dialogMode = mode;
  els.topicDialogTitle.textContent = mode === "rename" ? "Edit Topic" : "New Topic";
  els.topicTitleInput.value = mode === "rename" && state.activeTopic ? state.activeTopic.title : "";
  els.topicDescInput.value = mode === "rename" && state.activeTopic ? state.activeTopic.description : "";
  const chosenLevel = mode === "rename" && state.activeTopic?.level
    ? state.activeTopic.level
    : (state.defaultLevel || "college");
  if (Array.from(els.topicLevelSelect.options).some((o) => o.value === chosenLevel)) {
    els.topicLevelSelect.value = chosenLevel;
  }
  els.topicDialog.showModal();
}

els.topicDialog.addEventListener("close", async () => {
  const action = els.topicDialog.returnValue;
  els.topicDialog.returnValue = "";
  if (action !== "save") return;
  const title = els.topicTitleInput.value.trim();
  const description = els.topicDescInput.value.trim();
  const level = els.topicLevelSelect.value || state.defaultLevel || "college";
  if (!title) return;

  try {
    if (state.dialogMode === "rename" && state.activeTopicId) {
      const res = await api(`/api/topics/${state.activeTopicId}`, {
        method: "PATCH",
        body: JSON.stringify({ title, description, level }),
      });
      state.activeTopic = res.topic;
      state.defaultLevel = res.topic.level || level;
      els.activeTopicTitle.textContent = res.topic.title;
      document.title = `${res.topic.title} — Study Studio`;
      els.sidebarActiveTopicName.textContent = res.topic.title;
      els.sidebarActiveTopicName.title = res.topic.title;
      const descText = String(res.topic.description || "").trim();
      if (els.sidebarActiveTopicDesc) {
        els.sidebarActiveTopicDesc.textContent = descText;
        els.sidebarActiveTopicDesc.title = descText;
        els.sidebarActiveTopicDesc.hidden = !descText;
      }
      if (Array.from(els.levelSelect.options).some((o) => o.value === res.topic.level)) {
        els.levelSelect.value = res.topic.level;
      }
      updateComposerPlaceholder();
      const list = await api("/api/topics");
      state.topics = list.topics;
      renderTopicList();
    } else {
      const ok = await confirmLeavePracticeTestIfNeeded("");
      if (!ok) return;
      const res = await api("/api/topics", {
        method: "POST",
        body: JSON.stringify({ title, description, level }),
      });
      state.defaultLevel = res.topic.level || level;
      const list = await api("/api/topics");
      state.topics = list.topics;
      await selectTopic(res.topic.id, { force: true });
    }
  } catch (err) {
    showToast(err.message || "Could not save topic.");
  }
});

els.newTopicBtn.addEventListener("click", () => openTopicDialog("create"));
els.newTestBtn.addEventListener("click", () => openPracticeTestDialog(""));
els.practiceTestDialog.addEventListener("close", async () => {
  const action = els.practiceTestDialog.returnValue;
  els.practiceTestDialog.returnValue = "";
  if (action !== "generate") return;
  await generatePracticeTest({
    questionCount: Number(els.testCountSelect.value) || 5,
    difficulty: els.testDifficultySelect.value || "match",
    questionMix: els.testMixSelect.value || "mixed",
    focus: els.testFocusInput.value.trim(),
  });
});
els.mobileNewTopicBtn.addEventListener("click", () => {
  setDrawerOpen(false);
  openTopicDialog("create");
});
els.emptyNewTopicBtn.addEventListener("click", () => openTopicDialog("create"));
els.renameTopicBtn.addEventListener("click", () => {
  setDrawerOpen(false);
  openTopicDialog("rename");
});

els.deleteTopicBtn.addEventListener("click", async () => {
  setDrawerOpen(false);
  await deleteTopicById(state.activeTopicId, state.activeTopic?.title);
});

function syncEffortVisibility() {
  const wrap = els.effortSelect.closest(".inline-control");
  if (!wrap) return;
  const val = els.modelSelect.value || "";
  const hasTier = !val || /-(low|medium|high|xhigh)$/.test(val);
  wrap.hidden = hasTier;
}

function renderModelOptions(models, defaultModel) {
  els.modelSelect.replaceChildren();
  const list = [
    { id: "", label: "Auto (by task)" },
    ...(Array.isArray(models) ? models : []),
  ];
  for (const m of list) {
    const opt = document.createElement("option");
    opt.value = m.id;
    opt.textContent = m.label;
    els.modelSelect.append(opt);
  }
  const target = defaultModel && list.some((m) => m.id === defaultModel) ? defaultModel : "";
  els.modelSelect.value = target;
  syncEffortVisibility();
}

function renderLevelOptions(levels, defaultLevel) {
  const list = Array.isArray(levels) && levels.length
    ? levels
    : [
      { id: "elementary", label: "Elementary" },
      { id: "middle", label: "Jr High / Middle School" },
      { id: "high_school", label: "High School" },
      { id: "college", label: "College" },
      { id: "graduate", label: "Grad / Research" },
    ];
  for (const sel of [els.levelSelect, els.topicLevelSelect]) {
    sel.replaceChildren();
    for (const lvl of list) {
      const opt = document.createElement("option");
      opt.value = lvl.id;
      opt.textContent = lvl.label;
      sel.append(opt);
    }
    if (defaultLevel && list.some((l) => l.id === defaultLevel)) {
      sel.value = defaultLevel;
    }
  }
}

els.modelSelect.addEventListener("change", async () => {
  syncEffortVisibility();
  if (!state.activeTopicId) return;
  try {
    await api(`/api/topics/${state.activeTopicId}`, {
      method: "PATCH",
      body: JSON.stringify({ model: els.modelSelect.value }),
    });
  } catch (err) {
    showToast(err.message || "Failed to update model.");
  }
});

els.levelSelect.addEventListener("change", async () => {
  const level = els.levelSelect.value;
  state.defaultLevel = level;
  if (!state.activeTopicId) return;
  try {
    const res = await api(`/api/topics/${state.activeTopicId}`, {
      method: "PATCH",
      body: JSON.stringify({ level }),
    });
    state.activeTopic = res.topic;
    const label = els.levelSelect.selectedOptions[0]?.textContent || level;
    showToast(`Level set to ${label}`);
  } catch (err) {
    showToast(err.message || "Failed to update level.");
  }
});

els.effortSelect.addEventListener("change", async () => {
  if (!state.activeTopicId) return;
  try {
    await api(`/api/topics/${state.activeTopicId}`, {
      method: "PATCH",
      body: JSON.stringify({ effort: els.effortSelect.value }),
    });
  } catch (err) {
    showToast(err.message || "Failed to update effort.");
  }
});

if (window.visualViewport) {
  const syncViewportHeight = () => {
    const vv = window.visualViewport;
    const kbOpen = vv.height < window.innerHeight - 80;
    document.documentElement.style.setProperty(
      "--app-height",
      kbOpen ? `${Math.round(vv.height)}px` : "100dvh",
    );
    if (kbOpen && document.activeElement === els.promptInput) {
      els.chatScroll.scrollTop = els.chatScroll.scrollHeight;
    }
  };
  window.visualViewport.addEventListener("resize", syncViewportHeight);
  window.visualViewport.addEventListener("scroll", syncViewportHeight);
}

els.promptInput.addEventListener("focus", () => {
  setTimeout(() => {
    els.chatScroll.scrollTop = els.chatScroll.scrollHeight;
  }, 150);
});

els.promptInput.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    if (event.isComposing || event.keyCode === 229) return;
    event.preventDefault();
    els.composer.requestSubmit();
  }
});

function syncComposerAutoGrowFallback() {
  if (typeof CSS === "undefined" || !CSS.supports("field-sizing", "content")) {
    els.promptInput.style.height = "auto";
    els.promptInput.style.height = `${Math.min(els.promptInput.scrollHeight, 220)}px`;
  }
}

if (typeof CSS === "undefined" || !CSS.supports("field-sizing", "content")) {
  els.promptInput.addEventListener("input", syncComposerAutoGrowFallback);
  els.composer.addEventListener("reset", () => window.requestAnimationFrame(syncComposerAutoGrowFallback));
}

els.composer.addEventListener("submit", async (event) => {
  event.preventDefault();
  const rawText = els.promptInput.value.trim();
  const hasAttachments = state.pendingAttachments.length > 0 || state.stagedFiles.length > 0;
  if (!rawText && !hasAttachments) return;
  if (state.streaming || state.bgRunning || state.creatingTopic) {
    if (!state.creatingTopic) showToast("Wait for the current response to finish first.");
    return;
  }

  const effectiveText = rawText || "Review the attached material and explain the key concepts.";
  els.promptInput.value = "";
  if (typeof CSS === "undefined" || !CSS.supports("field-sizing", "content")) {
    els.promptInput.style.height = "auto";
  }

  if (!state.activeTopicId) {
    try {
      await ensureActiveTopicForComposer({ promptText: rawText });
    } catch (err) {
      els.promptInput.value = rawText;
      syncComposerAutoGrowFallback();
      showToast(err.message || "Could not create topic or upload files.", { tone: "danger" });
      return;
    }
  }
  await sendPrompt(effectiveText);
});

const ATTACHMENT_QUICK_PROMPTS = {
  explain: "Explain the attached material step by step, clarify any tricky concepts, and highlight what I should focus on.",
  review: "Review my attached work carefully. Point out any mistakes, diagnose why they happened, and walk me through the clean solution.",
};

for (const actionChip of document.querySelectorAll("[data-attach-action]")) {
  actionChip.addEventListener("click", async () => {
    if (state.streaming || state.bgRunning || state.creatingTopic) {
      if (!state.creatingTopic) showToast("Wait for the current response to finish first.");
      return;
    }
    const action = actionChip.dataset.attachAction;
    const names = [
      ...state.stagedFiles.map((s) => s.name),
      ...state.pendingAttachments,
    ];
    try {
      if (!state.activeTopicId) {
        await ensureActiveTopicForComposer({
          promptText: "",
          filenames: names,
        });
      }
    } catch (err) {
      showToast(err.message || "Could not create topic or upload files.", { tone: "danger" });
      return;
    }

    if (action === "practice-test") {
      const attachedNames = [...state.pendingAttachments];
      const focus = attachedNames.length
        ? `Based on uploaded material: ${attachedNames.slice(0, 3).join(", ")}`
        : "";
      openPracticeTestDialog(focus);
      return;
    }
    const prompt = ATTACHMENT_QUICK_PROMPTS[action];
    if (prompt) {
      await sendPrompt(prompt);
    }
  });
}

els.stopBtn.addEventListener("click", async () => {
  if (!state.activeTopicId) return;
  try {
    await api(`/api/topics/${state.activeTopicId}/cancel`, { method: "POST" });
    if (state.bgRunning) {
      showToast("Stopping background turn…");
    }
  } catch (err) {
    showToast(err.message || "Failed to stop turn.");
  }
});

els.cameraBtn.addEventListener("click", () => els.cameraInput.click());
els.attachBtn.addEventListener("click", () => els.fileInput.click());
els.sidebarUploadBtn.addEventListener("click", () => els.fileInput.click());

els.cameraInput.addEventListener("change", async () => {
  await uploadFileList(els.cameraInput.files);
  els.cameraInput.value = "";
});

els.fileInput.addEventListener("change", async () => {
  await uploadFileList(els.fileInput.files);
  els.fileInput.value = "";
});

els.promptInput.addEventListener("paste", async (event) => {
  const items = Array.from(event.clipboardData?.items || []);
  const files = [];
  for (const item of items) {
    if (item.kind === "file") {
      const f = item.getAsFile();
      if (f) files.push(f);
    }
  }
  if (files.length === 0 && event.clipboardData?.files?.length) {
    files.push(...Array.from(event.clipboardData.files));
  }

  // Spreadsheets (Excel, Google Sheets, Numbers, Calc) put BOTH text/html <table>
  // and a bitmap image/* fallback on the clipboard. Prioritize Markdown table
  // conversion whenever an HTML table is present and clipboard files are absent
  // or solely image/* bitmap fallbacks; real screenshots and PDFs still upload.
  const hasOnlyImageFallbacks = files.every((f) => (f.type || "").startsWith("image/"));
  if (files.length === 0 || hasOnlyImageFallbacks) {
    const html = event.clipboardData?.getData("text/html") || "";
    const mdTable = htmlTableToMarkdown(html);
    if (mdTable) {
      event.preventDefault();
      const start = els.promptInput.selectionStart ?? els.promptInput.value.length;
      const end = els.promptInput.selectionEnd ?? els.promptInput.value.length;
      const before = els.promptInput.value.slice(0, start);
      const prefix = start > 0 && !before.endsWith("\n") ? "\n" : "";
      const insert = `${prefix}${mdTable}\n`;
      els.promptInput.value = before + insert + els.promptInput.value.slice(end);
      const pos = start + insert.length;
      els.promptInput.selectionStart = els.promptInput.selectionEnd = pos;
      syncComposerAutoGrowFallback();
      showToast("Formatted pasted table as Markdown", { tone: "ok", durationMs: 2600 });
      return;
    }
  }

  if (files.length > 0) {
    event.preventDefault();
    await uploadFileList(files);
    return;
  }

  setTimeout(syncComposerAutoGrowFallback, 0);
});

let composerDragDepth = 0;
const dropTarget = els.chatPane || els.composer;
if (dropTarget) {
  dropTarget.addEventListener("dragenter", (e) => {
    if (!e.dataTransfer?.types?.includes("Files")) return;
    e.preventDefault();
    composerDragDepth += 1;
    els.composer.classList.add("drag-over");
  });
  dropTarget.addEventListener("dragover", (e) => {
    if (!e.dataTransfer?.types?.includes("Files")) return;
    e.preventDefault();
    els.composer.classList.add("drag-over");
  });
  dropTarget.addEventListener("dragleave", (e) => {
    if (!e.dataTransfer?.types?.includes("Files")) return;
    composerDragDepth = Math.max(0, composerDragDepth - 1);
    if (composerDragDepth === 0) {
      els.composer.classList.remove("drag-over");
    }
  });
  dropTarget.addEventListener("drop", async (e) => {
    if (!e.dataTransfer?.files?.length) return;
    e.preventDefault();
    composerDragDepth = 0;
    els.composer.classList.remove("drag-over");
    await uploadFileList(e.dataTransfer.files);
  });
}

for (const card of document.querySelectorAll(".starter-card")) {
  card.addEventListener("click", () => {
    els.promptInput.value = card.dataset.prompt || "";
    els.promptInput.focus();
  });
}

els.artifactExpandBtn.addEventListener("click", () => {
  const next = !els.appShell.classList.contains("artifact-expanded");
  setArtifactExpanded(next);
});

els.openStudyToolsBtn?.addEventListener("click", () => {
  setArtifactPaneCollapsed(false);
});

els.artifactCollapseBtn?.addEventListener("click", () => {
  setArtifactExpanded(false);
  setArtifactPaneCollapsed(true);
});

els.exportTopicBtn?.addEventListener("click", () => {
  if (!state.activeTopicId) return;
  setDrawerOpen(false);
  window.location.href = `/api/topics/${encodeURIComponent(state.activeTopicId)}/export?format=md`;
});

els.printTopicBtn?.addEventListener("click", () => {
  if (!state.activeTopicId) return;
  setDrawerOpen(false);
  window.print();
});

els.artifactPrintBtn?.addEventListener("click", () => {
  if (!state.activePreviewPath) return;
  if (els.artifactFrame.contentWindow && state.activePreviewPath.startsWith("artifacts/")) {
    els.artifactFrame.contentWindow.postMessage({ type: "study-studio:print" }, "*");
  } else {
    showToast("Open a practice test or study tool to print it.");
  }
});

const ARTIFACT_CREATE_PROMPTS = {
  "formula-sheet": "Build a clean, compact, printable Formula & Cheat Sheet artifact for this topic organizing the essential equations, definitions, identities, edge cases, and common pitfalls with rendered LaTeX math.",
  flashcards: "Build an interactive spaced-repetition flashcards artifact for this topic covering the key definitions, formulas, and common pitfalls from our discussion and uploaded materials.",
  "study-guide": "Build a clean, printable interactive study guide artifact for this topic with structured summaries, worked examples, and quick self-check questions.",
  visualizer: "Build an interactive concept visualizer / formula explorer artifact for this topic with intuitive controls so I can experiment with how the concepts behave.",
};

for (const chipBtn of document.querySelectorAll("[data-create-tool]")) {
  chipBtn.addEventListener("click", async () => {
    if (!state.activeTopicId) return;
    closePopover(els.newArtifactPopover);
    setDrawerOpen(false);
    const tool = chipBtn.dataset.createTool;
    if (tool === "practice-test") {
      openPracticeTestDialog("");
      return;
    }
    const prompt = ARTIFACT_CREATE_PROMPTS[tool];
    if (!prompt) return;
    if (state.turns.length === 0 && state.uploads.length === 0) {
      els.promptInput.value = prompt;
      setMobileView("chat");
      els.promptInput.focus();
      showToast("Add topic details or press Enter to generate");
      return;
    }
    setMobileView("chat");
    await sendPrompt(prompt);
  });
}

els.artifactAttachBtn?.addEventListener("click", () => {
  if (!state.activePreviewPath || !state.activePreviewPath.startsWith("uploads/")) return;
  const fname = state.activePreviewPath.slice("uploads/".length);
  if (!fname) return;
  if (!state.pendingAttachments.includes(fname)) {
    state.pendingAttachments.push(fname);
    renderPendingAttachments();
    showToast(`Attached "${fname}" to chat`, { tone: "ok", durationMs: 2600 });
  } else {
    showToast(`"${fname}" is already attached`, { durationMs: 2000 });
  }
  setMobileView("chat");
  els.promptInput.focus();
});

els.artifactReloadBtn.addEventListener("click", async () => {
  if (!state.activePreviewPath) return;
  const ok = await confirmLeavePracticeTestIfNeeded(state.activePreviewPath, { isReload: true });
  if (!ok) return;
  state.artifactContext = state.activePreviewPath.startsWith("uploads/")
    ? `Viewing uploaded file: ${state.activePreviewPath}`
    : "";
  state.activeTestDraft = null;
  const isEmbedImage = state.activePreviewPath.startsWith("uploads/") && isImageFilename(state.activePreviewPath);
  els.artifactFrame.src = previewUrl(state.activePreviewPath, Date.now(), { embed: isEmbedImage });
});

/* St3: Highlight-to-Ask Floating Popover with LaTeX extraction */
function extractSelectionWithLatex(selection) {
  if (!selection || selection.isCollapsed || selection.rangeCount === 0) return "";
  const range = selection.getRangeAt(0);
  const startNode = range.startContainer;
  const endNode = range.endContainer;
  const startEl = startNode.nodeType === Node.ELEMENT_NODE ? startNode : startNode.parentElement;
  const endEl = endNode.nodeType === Node.ELEMENT_NODE ? endNode : endNode.parentElement;
  if (!startEl || !endEl) return "";

  // Case 1: entire selection lies inside a single rendered KaTeX math element
  const startMath = startEl.closest(".math-block, .math-inline, .katex-display, .katex");
  const endMath = endEl.closest(".math-block, .math-inline, .katex-display, .katex");
  if (startMath && startMath === endMath) {
    const ann = startMath.querySelector('annotation[encoding="application/x-tex"]');
    if (ann?.textContent) {
      const tex = ann.textContent.trim();
      const isDisplay = startMath.classList.contains("math-block")
        || startMath.classList.contains("katex-display")
        || Boolean(startMath.closest(".math-block, .katex-display"));
      return isDisplay ? `$$${tex}$$` : `$${tex}$`;
    }
  }

  // Case 2: general selection spanning prose and possibly multiple KaTeX nodes
  const frag = range.cloneContents();
  const wrapper = document.createElement("div");
  wrapper.append(frag);

  for (const chrome of wrapper.querySelectorAll(".code-block-header, .code-copy-btn")) {
    chrome.remove();
  }

  for (const mathEl of wrapper.querySelectorAll(".math-block, .math-inline, .katex-display, .katex")) {
    if (!wrapper.contains(mathEl)) continue;
    const ann = mathEl.querySelector('annotation[encoding="application/x-tex"]');
    if (!ann?.textContent) continue;
    const tex = ann.textContent.trim();
    const isDisplay = mathEl.classList.contains("math-block")
      || mathEl.classList.contains("katex-display")
      || Boolean(mathEl.closest(".math-block, .katex-display"));
    mathEl.replaceWith(document.createTextNode(isDisplay ? `$$${tex}$$` : `$${tex}$`));
  }

  // Clean up any partial math fragment that kept .katex-mathml or .katex-html
  for (const mathml of wrapper.querySelectorAll(".katex-mathml")) {
    if (!wrapper.contains(mathml)) continue;
    const ann = mathml.querySelector('annotation[encoding="application/x-tex"]');
    if (ann?.textContent) {
      mathml.replaceWith(document.createTextNode(`$${ann.textContent.trim()}$`));
    } else {
      mathml.remove();
    }
  }
  for (const htmlFallback of wrapper.querySelectorAll(".katex-html")) {
    if (wrapper.contains(htmlFallback)) htmlFallback.remove();
  }

  const text = (wrapper.textContent || "")
    .replace(/\r\n/g, "\n")
    .replace(/[ \t]+/g, " ")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
  return text.slice(0, 1200);
}

function selectionInsideAssistantProse(selection) {
  if (!selection || selection.isCollapsed || selection.rangeCount === 0) return false;
  const range = selection.getRangeAt(0);
  const nodeToEl = (n) => (n?.nodeType === Node.ELEMENT_NODE ? n : n?.parentElement);
  const startEl = nodeToEl(range.startContainer);
  const endEl = nodeToEl(range.endContainer);
  if (!startEl || !endEl) return false;
  const startProse = startEl.closest("#turn-list .assistant-card .prose");
  const endProse = endEl.closest("#turn-list .assistant-card .prose");
  if (!startProse || !endProse || startProse !== endProse) return false;
  if (startEl.closest(".code-block-header, button") && endEl.closest(".code-block-header, button")) {
    return false;
  }
  return true;
}

let selectionCheckTimer = null;

function hideSelectionPopover() {
  if (selectionCheckTimer !== null) {
    clearTimeout(selectionCheckTimer);
    selectionCheckTimer = null;
  }
  state.selectionSnippet = "";
  if (els.selectionAskPopover) {
    els.selectionAskPopover.hidden = true;
  }
}

function positionSelectionPopover(range) {
  const pop = els.selectionAskPopover;
  if (!pop || !range) return;
  let rect = range.getBoundingClientRect();
  if ((!rect || (rect.width === 0 && rect.height === 0)) && range.getClientRects().length > 0) {
    rect = range.getClientRects()[0];
  }
  if (!rect || (rect.width === 0 && rect.height === 0)) {
    hideSelectionPopover();
    return;
  }

  const busy = Boolean(state.streaming || state.bgRunning);
  for (const b of pop.querySelectorAll("[data-sel-action]")) {
    b.disabled = busy && b.dataset.selAction !== "quote";
  }

  pop.hidden = false;
  const popW = pop.offsetWidth || 280;
  const popH = pop.offsetHeight || 40;
  const anchorCenterX = rect.left + rect.width / 2;
  const left = Math.max(8, Math.min(window.innerWidth - popW - 8, anchorCenterX - popW / 2));
  let top = rect.top - popH - 10;
  if (top < 8) {
    top = Math.min(window.innerHeight - popH - 8, rect.bottom + 10);
  }
  pop.style.left = `${Math.round(left)}px`;
  pop.style.top = `${Math.round(Math.max(8, top))}px`;
}

function syncSelectionPopover() {
  if (els.appShell.hidden || !state.activeTopicId || document.querySelector("dialog[open]")) {
    hideSelectionPopover();
    return;
  }
  const sel = window.getSelection();
  if (!selectionInsideAssistantProse(sel)) {
    hideSelectionPopover();
    return;
  }
  const snippet = extractSelectionWithLatex(sel);
  if (!snippet || snippet.length < 2) {
    hideSelectionPopover();
    return;
  }
  state.selectionSnippet = snippet;
  positionSelectionPopover(sel.getRangeAt(0));
}

function scheduleSelectionCheck(delay = 60) {
  if (selectionCheckTimer !== null) clearTimeout(selectionCheckTimer);
  selectionCheckTimer = setTimeout(() => {
    selectionCheckTimer = null;
    syncSelectionPopover();
  }, delay);
}

if (els.selectionAskPopover) {
  els.selectionAskPopover.addEventListener("pointerdown", (e) => {
    e.preventDefault();
  });
  els.selectionAskPopover.addEventListener("mousedown", (e) => {
    e.preventDefault();
  });

  // Roving tabindex fallback for toolbar when native focusgroup is unsupported
  if (!("focusGroup" in HTMLElement.prototype)) {
    const items = Array.from(els.selectionAskPopover.querySelectorAll("button"));
    items.forEach((b, i) => { b.tabIndex = i === 0 ? 0 : -1; });
    els.selectionAskPopover.addEventListener("focusin", ({ target }) => {
      if (items.includes(target)) {
        items.forEach((b) => { b.tabIndex = b === target ? 0 : -1; });
      }
    });
    els.selectionAskPopover.addEventListener("keydown", (e) => {
      const idx = items.indexOf(document.activeElement);
      if (idx < 0) return;
      const rtl = getComputedStyle(els.selectionAskPopover).direction === "rtl";
      let nextIdx = -1;
      if (e.key === "ArrowRight") nextIdx = (idx + (rtl ? -1 : 1) + items.length) % items.length;
      else if (e.key === "ArrowLeft") nextIdx = (idx + (rtl ? 1 : -1) + items.length) % items.length;
      else if (e.key === "Home") nextIdx = 0;
      else if (e.key === "End") nextIdx = items.length - 1;
      if (nextIdx >= 0) {
        e.preventDefault();
        items[nextIdx].focus();
      }
    });
  }

  for (const btn of els.selectionAskPopover.querySelectorAll("[data-sel-action]")) {
    btn.addEventListener("click", async () => {
      const snippet = (state.selectionSnippet || "").trim();
      const action = btn.dataset.selAction;
      hideSelectionPopover();
      try { window.getSelection()?.removeAllRanges(); } catch { /* ignore */ }
      if (!snippet) return;

      const quoted = snippet.split("\n").map((line) => `> ${line}`).join("\n");
      if (action === "quote") {
        const cur = els.promptInput.value;
        const sep = cur && !cur.endsWith("\n") ? "\n\n" : "";
        els.promptInput.value = `${cur}${sep}${quoted}\n\n`;
        syncComposerAutoGrowFallback();
        els.promptInput.focus();
        const end = els.promptInput.value.length;
        els.promptInput.selectionStart = els.promptInput.selectionEnd = end;
        return;
      }

      if (state.streaming || state.bgRunning) {
        showToast("Wait for the current response to finish first.");
        return;
      }
      const prompts = {
        simpler: `Explain this part more simply with an intuitive analogy:\n\n${quoted}`,
        example: `Give me a concrete worked example illustrating this:\n\n${quoted}`,
        quiz: `Ask me one short check-for-understanding question about this (wait for my answer before explaining):\n\n${quoted}`,
      };
      const prompt = prompts[action];
      if (prompt) {
        await sendPrompt(prompt);
      }
    });
  }

  els.turnList.addEventListener("mouseup", () => scheduleSelectionCheck(20));
  els.turnList.addEventListener("touchend", () => scheduleSelectionCheck(120), { passive: true });
  els.turnList.addEventListener("keyup", () => scheduleSelectionCheck(40));
  document.addEventListener("selectionchange", () => scheduleSelectionCheck(120));
  els.chatScroll.addEventListener("scroll", hideSelectionPopover, { passive: true });
  window.addEventListener("resize", hideSelectionPopover, { passive: true });
  window.addEventListener("blur", hideSelectionPopover);
  document.addEventListener("pointerdown", (e) => {
    if (!els.selectionAskPopover.hidden && !els.selectionAskPopover.contains(e.target)) {
      hideSelectionPopover();
    }
  });
  document.addEventListener("keydown", (e) => {
    if (els.appShell.hidden || document.querySelector("dialog[open]")) return;
    if (e.key === "Escape" && !els.selectionAskPopover.hidden) {
      hideSelectionPopover();
    }
  });
}

els.turnList.addEventListener("click", async (event) => {
  const copyCodeBtn = event.target.closest(".code-copy-btn");
  if (copyCodeBtn) {
    const codeEl = copyCodeBtn.closest(".code-block-wrap")?.querySelector("pre code");
    if (!codeEl) return;
    const ok = await copyTextToClipboard(codeEl.textContent || "");
    if (ok) {
      copyCodeBtn.textContent = "Copied ✓";
      announceToast("Copied code to clipboard", false);
      setTimeout(() => { copyCodeBtn.textContent = "Copy"; }, 1600);
    }
    return;
  }
  const btn = event.target.closest(".inline-workspace-link");
  if (!btn) return;
  const relPath = btn.dataset.workspacePath;
  if (!relPath) return;
  const art = state.artifacts.find((a) => a.path === relPath);
  const opened = await openPreview(relPath, btn.textContent || relPath, art?.updated_at || Date.now());
  if (opened) setMobileView("artifact");
});

window.addEventListener("hashchange", async () => {
  if (!state.user) return;
  const hash = readHashState();
  if (hash.topic && hash.topic !== state.activeTopicId && state.topics.some((t) => t.id === hash.topic)) {
    await selectTopic(hash.topic, { initialPreview: hash.preview || "", pushHistory: false });
    return;
  }
  if (hash.topic === state.activeTopicId) {
    if (hash.preview && hash.preview !== state.activePreviewPath) {
      const art = state.artifacts.find((a) => a.path === hash.preview);
      const up = state.uploads.find((u) => `uploads/${u.filename}` === hash.preview);
      if (art) {
        await openPreview(art.path, art.title, art.updated_at, { skipHash: true });
      } else if (up) {
        await openPreview(hash.preview, up.filename, "", { skipHash: true });
      }
    } else if (!hash.preview && state.activePreviewPath) {
      const ok = await confirmLeavePracticeTestIfNeeded("");
      if (!ok) {
        syncUrlHash({ replace: true });
        return;
      }
      state.activePreviewPath = "";
      state.artifactContext = "";
      state.activeTestDraft = null;
      els.artifactFrame.hidden = true;
      els.artifactEmpty.hidden = false;
      if (els.artifactPrintBtn) els.artifactPrintBtn.hidden = true;
      els.artifactExpandBtn.hidden = true;
      els.artifactReloadBtn.hidden = true;
      syncUploadPreviewActions();
      setArtifactExpanded(false);
      setArtifactPaneCollapsed(true);
    }
  }
});

window.addEventListener("beforeunload", (event) => {
  if (state.activeTestDraft?.pendingPhotoCount > 0) {
    event.preventDefault();
    event.returnValue = "";
  }
});

window.addEventListener("message", (event) => {
  if (event.source !== els.artifactFrame.contentWindow) return;
  if (!event.data || typeof event.data !== "object") return;
  if (event.data.type === "study-studio:context") {
    state.artifactContext = String(event.data.summary || "").trim().slice(0, 600);
    return;
  }
  if (event.data.type === "study-studio:draft-request") {
    const slug = String(event.data.slug || "");
    const saved = loadSavedTestDraft(state.activeTopicId, slug);
    if (saved) {
      els.artifactFrame.contentWindow?.postMessage(
        { type: "study-studio:draft-restore", slug, answers: saved },
        "*",
      );
    }
    return;
  }
  if (event.data.type === "study-studio:draft-state") {
    const slug = String(event.data.slug || "");
    const status = String(event.data.status || "");
    const hasUnsavedDraft = Boolean(event.data.hasUnsavedDraft);
    const pendingPhotoCount = Math.max(0, Number(event.data.pendingPhotoCount || 0));
    const answeredCount = Math.max(0, Number(event.data.answeredCount || 0));
    if (status === "ready") {
      saveTestDraft(state.activeTopicId, slug, event.data.answers || {});
      state.activeTestDraft = hasUnsavedDraft
        ? { topicId: state.activeTopicId, slug, hasUnsavedDraft: true, pendingPhotoCount, answeredCount }
        : null;
    } else {
      clearSavedTestDraft(state.activeTopicId, slug);
      state.activeTestDraft = null;
    }
    return;
  }
  if (event.data.type === "study-studio:new-test") {
    setArtifactExpanded(false);
    openPracticeTestDialog(String(event.data.focus || "").trim().slice(0, 300));
    return;
  }
  if (event.data.type === "study-studio:retake-test") {
    retakePracticeTest({
      slug: String(event.data.slug || ""),
      mode: String(event.data.mode || "missed"),
    });
    return;
  }
  if (event.data.type === "study-studio:submit-test") {
    submitPracticeTestFromIframe({
      slug: String(event.data.slug || ""),
      answers: event.data.answers || {},
      photos: Array.isArray(event.data.photos) ? event.data.photos : [],
      retry: false,
    });
    return;
  }
  if (event.data.type === "study-studio:retry-grade") {
    submitPracticeTestFromIframe({
      slug: String(event.data.slug || ""),
      retry: true,
    });
    return;
  }
  if (event.data.type !== "study-studio:prompt") return;
  const prompt = String(event.data.prompt || "").trim();
  if (!prompt || prompt.length > 4000) return;
  setArtifactExpanded(false);
  setMobileView("chat");
  showToast("Follow-up sent from study tool → Chat");
  sendPrompt(prompt, { fromArtifact: true });
});

for (const btn of document.querySelectorAll("[data-mobile-panel]")) {
  btn.addEventListener("click", () => setMobileView(btn.dataset.mobilePanel));
}

async function handleLogout() {
  closeSuiteSwitcherPopover();
  setDrawerOpen(false);
  await flushPendingToastCommit();
  stopRunningTopicPoll();
  clearStagedFiles();
  state.activeTestDraft = null;
  state.topicSearchQuery = "";
  state.searchResults = null;
  if (els.topicSearchInput) els.topicSearchInput.value = "";
  try {
    await api("/api/auth/logout", { method: "POST" });
  } catch { /* ignore */ }
  state.user = null;
  window.Sentry?.setUser(null);
  showAuthView();
}

async function openUsageDialog(selectedMonth = "") {
  setDrawerOpen(false);
  els.usageTableWrap.textContent = "Loading monthly usage…";
  if (!els.usageDialog.open) els.usageDialog.showModal();
  try {
    const query = selectedMonth ? `?month=${encodeURIComponent(selectedMonth)}` : "";
    const data = await api(`/api/usage/summary${query}`);
    const activeMonth = data.month || selectedMonth || "";
    const months = Array.isArray(data.available_months) && data.available_months.length
      ? data.available_months
      : (activeMonth ? [activeMonth] : []);
    if (els.usageMonthSelect) {
      els.usageMonthSelect.replaceChildren();
      for (const m of months) {
        const opt = document.createElement("option");
        opt.value = m;
        opt.textContent = m;
        els.usageMonthSelect.append(opt);
      }
      if (activeMonth) els.usageMonthSelect.value = activeMonth;
    }
    if (els.usageExportCsvBtn) {
      els.usageExportCsvBtn.href = activeMonth
        ? `/api/usage/export?month=${encodeURIComponent(activeMonth)}`
        : "/api/usage/export";
    }
    const scroller = document.createElement("div");
    scroller.className = "usage-table-scroller";
    scroller.tabIndex = 0;
    scroller.setAttribute("role", "region");
    scroller.setAttribute("aria-labelledby", "usage-dialog-title");

    const table = document.createElement("table");
    const columns = [
      { label: "User", num: false },
      { label: "Role", num: false },
      { label: "Turns", num: true },
      { label: "Input", num: true },
      { label: "Output", num: true },
      { label: "Cached", num: true },
      { label: "Est. Cost", num: true },
    ];
    const thead = document.createElement("thead");
    const headRow = document.createElement("tr");
    for (const col of columns) {
      const th = document.createElement("th");
      th.scope = "col";
      if (col.num) th.className = "num";
      th.textContent = col.label;
      headRow.append(th);
    }
    thead.append(headRow);
    table.append(thead);

    const tbody = document.createElement("tbody");
    const adminUsesAntigravity = (boot.adminAuthMode || "antigravity") !== "api_key";
    for (const u of data.users) {
      const tr = document.createElement("tr");
      const markAdmin = adminUsesAntigravity && u.role === "admin";
      const costStr = `$${Number(u.estimated_cost_usd || 0).toFixed(2)}${markAdmin ? "*" : ""}`;
      const roleText = u.role ? u.role[0].toUpperCase() + u.role.slice(1) : "";
      const vals = [
        u.email,
        roleText,
        String(u.turns || 0),
        (u.input_tokens || 0).toLocaleString(),
        (u.output_tokens || 0).toLocaleString(),
        (u.cache_read_tokens || 0).toLocaleString(),
        costStr,
      ];
      vals.forEach((val, idx) => {
        const td = document.createElement("td");
        td.dataset.label = columns[idx].label;
        if (columns[idx].num) td.className = "num";
        if (idx === 1) {
          const pill = document.createElement("span");
          pill.className = `usage-role-badge${u.role === "admin" ? " admin" : ""}`;
          pill.textContent = val;
          td.append(pill);
        } else {
          td.textContent = val;
        }
        tr.append(td);
      });
      tbody.append(tr);
    }
    table.append(tbody);
    scroller.append(table);
    const note = document.createElement("p");
    note.className = "usage-footnote";
    note.textContent = adminUsesAntigravity
      ? "* Estimated at paid Gemini API rates (admin turns use your Antigravity subscription)."
      : "Estimated at paid Gemini API rates (all roles use GEMINI_API_KEY).";
    const lim = data.limits || {};
    const appUse = data.app_api_usage || {};
    const limBits = [];
    if (appUse.estimated_cost_usd !== undefined) {
      limBits.push(`Member API spend: $${Number(appUse.estimated_cost_usd).toFixed(2)}`);
    }
    if (lim.app_monthly_usd_limit > 0) limBits.push(`App cap: $${Number(lim.app_monthly_usd_limit).toFixed(2)}/mo`);
    if (lim.member_monthly_usd_limit > 0) limBits.push(`Per-member cap: $${Number(lim.member_monthly_usd_limit).toFixed(2)}/mo`);
    if (lim.member_monthly_token_limit > 0) limBits.push(`Per-member tokens: ${Number(lim.member_monthly_token_limit).toLocaleString()}/mo`);
    if (lim.app_monthly_token_limit > 0) limBits.push(`App tokens: ${Number(lim.app_monthly_token_limit).toLocaleString()}/mo`);
    const limLine = document.createElement("p");
    limLine.className = "usage-footnote";
    limLine.style.margin = "0";
    const prefixText = limBits.length ? `${limBits.join(" · ")} (` : "No monthly API caps set (";
    limLine.append(document.createTextNode(prefixText));
    if (state.wakeOrigin) {
      const adminLink = document.createElement("a");
      adminLink.href = `${state.wakeOrigin}/admin`;
      adminLink.target = "_blank";
      adminLink.rel = "noopener noreferrer";
      adminLink.textContent = "Manage limits in Wake Hub Admin ↗";
      limLine.append(adminLink);
    } else {
      limLine.append(document.createTextNode("Manage limits in Wake Hub Admin"));
    }
    limLine.append(document.createTextNode(")."));
    els.usageTableWrap.replaceChildren(limLine, scroller, note);
  } catch (err) {
    const errP = document.createElement("p");
    errP.className = "error-banner";
    errP.textContent = err.message || "Failed to load usage.";
    els.usageTableWrap.replaceChildren(errP);
    if (window.Sentry?.captureException) window.Sentry.captureException(err);
  }
}

els.logoutBtn.addEventListener("click", handleLogout);
els.mobileLogoutBtn.addEventListener("click", handleLogout);
$("suite-logout-btn")?.addEventListener("click", handleLogout);
els.adminUsageBtn.addEventListener("click", () => openUsageDialog(""));
els.mobileUsageBtn.addEventListener("click", () => openUsageDialog(""));
els.usageMonthSelect?.addEventListener("change", () => {
  openUsageDialog(els.usageMonthSelect.value);
});

els.usageDialog.addEventListener("close", () => { els.usageDialog.returnValue = ""; });

async function bootAuthenticated() {
  const me = await api("/api/me");
  state.user = me.user;
  state.usage = me.usage || null;
  state.limits = me.limits || null;
  state.monthlyLimit = me.monthly_limit || 0;
  state.availableModels = Array.isArray(me.available_models) ? me.available_models : [];
  window.Sentry?.setUser({ id: me.user.id, username: me.user.role });
  state.defaultModel = me.default_model || "";
  state.defaultLevel = me.default_level || "college";
  const suite = me.suite || {
    suite_apps: me.suite_apps || [],
    wake_origin: me.wake_origin || boot.wakeOrigin || "",
    is_admin: Boolean(me.is_admin || me.user?.role === "admin"),
  };
  state.wakeOrigin = String(suite.wake_origin || boot.wakeOrigin || "").trim().replace(/\/+$/, "");
  renderSuiteSwitcher(suite);
  renderModelOptions(me.available_models, state.defaultModel);
  renderLevelOptions(me.available_levels, state.defaultLevel);
  renderMemberQuota();
  els.authView.hidden = true;
  els.appShell.hidden = false;
  const badgeText = `${me.user.name} (${me.user.role})`;
  els.userBadge.textContent = badgeText;
  els.mobileUserBadge.textContent = badgeText;
  updateSuiteAccountUser(me.user.email || me.user.name);
  const isAdmin = me.user.role === "admin";
  els.adminUsageBtn.hidden = !isAdmin;
  els.mobileUsageBtn.hidden = !isAdmin;

  const list = await api("/api/topics");
  state.topics = list.topics;
  renderTopicList();
  if (state.topics.length > 0) {
    const hash = readHashState();
    const initialTopic = hash.topic && state.topics.some((t) => t.id === hash.topic)
      ? hash.topic
      : state.topics[0].id;
    const initialPreview = initialTopic === hash.topic ? (hash.preview || "") : "";
    await selectTopic(initialTopic, { force: true, initialPreview, pushHistory: false });
  } else {
    els.activeTopicTitle.textContent = "";
    els.appShell.classList.remove("has-active-topic");
    updateComposerPlaceholder();
    els.emptyState.hidden = false;
    els.topicBar.hidden = false;
    els.chatScroll.hidden = true;
    els.composer.hidden = false;
    renderPendingAttachments();
    renderPinnedPopover();
    setArtifactPaneCollapsed(true);
    syncUrlHash({ replace: true });
  }
}

for (const node of document.querySelectorAll("form:not([data-auth-form]), input:not([type='hidden']):not([type='file']):not([type='checkbox']):not([type='radio']), textarea")) {
  disableAutofill(node);
}

syncTimezoneCookie();
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible") syncTimezoneCookie();
});

(async () => {
  try {
    await bootAuthenticated();
  } catch {
    showAuthView();
  }
})();
