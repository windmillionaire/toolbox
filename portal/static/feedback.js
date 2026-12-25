(() => {
  "use strict";

  const APP_ACCENT_KEYS = new Set([
    "focus",
    "giving",
    "health",
    "language",
    "portfolio",
    "spending",
    "study",
    "tax",
    "travel",
  ]);

  const CATEGORY_LABELS = {
    missing_tool: "Missing Tool",
    ux_friction: "UX Friction",
    bug_or_parser: "Bug / Parser",
    feature_idea: "Feature Idea",
    prompt_or_context: "Prompt / Context",
  };

  const STATUS_LABELS = {
    new: "New",
    triaged: "Triaged",
    planned: "Planned",
    done: "Done",
    wontfix: "Won't Fix",
  };

  const SEVERITY_LABELS = {
    high: "High",
    medium: "Medium",
    low: "Low",
  };

  const OPEN_STATUSES = new Set(["new", "triaged", "planned"]);
  const darkMedia = window.matchMedia("(prefers-color-scheme: dark)");

  const state = {
    publicConfig: { hub_title: "Wake Hub", google_oauth_client_id: "" },
    session: null,
    items: [],
    counts: {},
    appNames: {},
    filters: {
      status: "open",
      app: "",
      category: "",
      trigger: "",
      groupBy: "none",
      query: "",
    },
    openIds: new Set(),
    pendingDeleteId: null,
    gsiInitialized: false,
  };

  const els = {
    announcer: document.getElementById("live-announcer"),
    signinView: document.getElementById("signin-view"),
    signinTitle: document.getElementById("signin-title"),
    gsiSlot: document.getElementById("gsi-slot"),
    signinError: document.getElementById("signin-error"),
    forbiddenView: document.getElementById("forbidden-view"),
    feedbackView: document.getElementById("feedback-view"),
    feedbackHeading: document.getElementById("feedback-heading"),
    userEmail: document.getElementById("feedback-user-email"),
    signoutBtn: document.getElementById("signout-btn"),
    banner: document.getElementById("feedback-banner"),
    error: document.getElementById("feedback-error"),
    statusPills: document.getElementById("status-pills"),
    cntOpen: document.getElementById("cnt-open"),
    cntNew: document.getElementById("cnt-new"),
    cntPlanned: document.getElementById("cnt-planned"),
    cntDone: document.getElementById("cnt-done"),
    cntAll: document.getElementById("cnt-all"),
    copyVisibleBtn: document.getElementById("copy-visible-btn"),
    toggleAllBtn: document.getElementById("toggle-all-btn"),
    refreshBtn: document.getElementById("refresh-btn"),
    filterForm: document.getElementById("filter-form"),
    filterApp: document.getElementById("filter-app"),
    filterCategory: document.getElementById("filter-category"),
    filterTrigger: document.getElementById("filter-trigger"),
    groupBy: document.getElementById("group-by"),
    filterQuery: document.getElementById("filter-query"),
    listContainer: document.getElementById("feedback-list-container"),
    empty: document.getElementById("feedback-empty"),
    emptyMsg: document.getElementById("feedback-empty-msg"),
    deleteDialog: document.getElementById("delete-feedback-dialog"),
    deleteMessage: document.getElementById("delete-feedback-message"),
  };

  // Fallback light-dismiss for browsers without <dialog closedby>
  if (!("closedBy" in HTMLDialogElement.prototype)) {
    const isOutside = (e, dialog) => {
      const r = dialog.getBoundingClientRect();
      return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    };
    for (const dialog of document.querySelectorAll('dialog[closedby="any"]')) {
      let pressedOutside = false;
      dialog.addEventListener("pointerdown", (e) => {
        pressedOutside = isOutside(e, dialog);
      });
      dialog.addEventListener("pointerup", (e) => {
        if (pressedOutside && isOutside(e, dialog)) dialog.close();
      });
    }
  }

  function suppressPasswordManagers(input) {
    input.autocomplete = "off";
    input.setAttribute("autocomplete", "off");
    input.setAttribute("data-1p-ignore", "true");
    input.setAttribute("data-lpignore", "true");
    input.setAttribute("data-bwignore", "true");
    input.setAttribute("data-form-type", "other");
  }

  function announce(msg) {
    els.announcer.textContent = "";
    setTimeout(() => {
      els.announcer.textContent = msg;
    }, 50);
  }

  function showView(name) {
    els.signinView.hidden = name !== "signin";
    els.forbiddenView.hidden = name !== "forbidden";
    els.feedbackView.hidden = name !== "feedback";
  }

  function showBanner(msg, kind = "ok") {
    els.error.hidden = true;
    els.banner.className = `banner banner--${kind}`;
    els.banner.textContent = msg;
    els.banner.hidden = false;
    announce(msg);
  }

  function showError(msg) {
    els.banner.hidden = true;
    els.error.textContent = msg;
    els.error.hidden = false;
  }

  function clearMessages() {
    els.banner.hidden = true;
    els.error.hidden = true;
  }

  async function apiFetch(url, options = {}) {
    const headers = new Headers(options.headers || {});
    headers.set("X-Requested-With", "WakeHub");
    if (options.body && !headers.has("Content-Type")) {
      headers.set("Content-Type", "application/json");
    }
    return fetch(url, { credentials: "same-origin", ...options, headers });
  }

  // Accessible Copy helper (Async Clipboard + legacy fallback + VoiceOver repeat dedupe)
  const copyTimers = new WeakMap();
  let lastCopyMessage = "";

  function legacyCopy(text) {
    const previousFocus = document.activeElement;
    const field = Object.assign(document.createElement("textarea"), { value: text });
    field.setAttribute("readonly", "");
    field.style.cssText = "position:fixed;inset-block-start:0;opacity:0";
    document.body.append(field);
    field.select();
    try {
      return document.execCommand("copy");
    } finally {
      field.remove();
      previousFocus?.focus?.({ preventScroll: true });
    }
  }

  function reportCopy(button, ok) {
    const tip = button.nextElementSibling;
    clearTimeout(copyTimers.get(button));
    button.removeAttribute("data-copied");
    button.removeAttribute("data-failed");
    let message = ok ? "Copied" : "Copy failed";
    if (message === lastCopyMessage) message += "\u00A0";
    lastCopyMessage = message;
    if (tip) tip.textContent = "";
    void button.offsetWidth;
    button.setAttribute(ok ? "data-copied" : "data-failed", "");
    requestAnimationFrame(() => {
      if (tip) tip.textContent = message;
    });
    copyTimers.set(
      button,
      setTimeout(() => {
        button.removeAttribute("data-copied");
        button.removeAttribute("data-failed");
        if (tip) tip.textContent = "";
      }, 2000)
    );
  }

  async function copyText(button, text) {
    if (!text) return;
    try {
      await navigator.clipboard.writeText(text);
      reportCopy(button, true);
    } catch {
      try {
        if (!legacyCopy(text)) throw new Error("Copy failed");
        reportCopy(button, true);
      } catch {
        reportCopy(button, false);
      }
    }
  }

  function appDisplayName(appKey) {
    return state.appNames[appKey] || appKey.charAt(0).toUpperCase() + appKey.slice(1);
  }

  function formatShortDate(iso) {
    if (!iso) return "";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso.slice(0, 10);
    return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
  }

  function formatItemAsPrompt(item) {
    const lines = [
      `### [${appDisplayName(item.app_key)}] ${item.title}`,
      `- **App:** \`${item.app_key}\` | **Category:** ${CATEGORY_LABELS[item.category] || item.category} | **Severity:** ${item.severity} | **Trigger:** ${item.trigger === "user_request" ? "User request" : "Agent observation"}${item.occurrences > 1 ? ` | **Occurrences:** ${item.occurrences}` : ""}`,
      `- **Detail:** ${item.detail}`,
    ];
    if (item.user_context) {
      lines.push(`- **What the user was doing:** ${item.user_context}`);
    }
    if (item.suggested_fix) {
      lines.push(`- **Suggested fix / tool:** ${item.suggested_fix}`);
    }
    if (item.admin_notes) {
      lines.push(`- **Notes:** ${item.admin_notes}`);
    }
    if (item.meta?.release || item.meta?.active_tab) {
      const bits = [item.meta.release, item.meta.active_tab ? `tab=${item.meta.active_tab}` : ""].filter(Boolean);
      if (bits.length) lines.push(`- **Context:** ${bits.join(" · ")}`);
    }
    return lines.join("\n");
  }

  function getFilteredItems() {
    const { status, app, category, trigger, query } = state.filters;
    const q = query.trim().toLowerCase();
    return state.items.filter((item) => {
      if (status === "open" && !OPEN_STATUSES.has(item.status)) return false;
      if (status !== "all" && status !== "open" && item.status !== status) return false;
      if (app && item.app_key !== app) return false;
      if (category && item.category !== category) return false;
      if (trigger && item.trigger !== trigger) return false;
      if (q) {
        const hay = [
          item.title,
          item.detail,
          item.user_context,
          item.suggested_fix,
          item.admin_notes,
          item.app_key,
          appDisplayName(item.app_key),
        ]
          .join(" ")
          .toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }

  function syncToggleAllState() {
    const items = [...els.listContainer.querySelectorAll("details.disclosure-row")];
    els.toggleAllBtn.hidden = items.length === 0;
    if (items.length === 0) return;
    const allOpen = items.every((d) => d.open);
    els.toggleAllBtn.setAttribute("aria-expanded", String(allOpen));
  }

  function runToggleAll() {
    const items = [...els.listContainer.querySelectorAll("details.disclosure-row")];
    if (items.length === 0) return;
    const expand = els.toggleAllBtn.getAttribute("aria-expanded") !== "true";
    for (const details of items) {
      details.open = expand;
      const id = details.dataset.itemId;
      if (id) {
        if (expand) state.openIds.add(id);
        else state.openIds.delete(id);
      }
    }
    syncToggleAllState();
  }

  if ("CommandEvent" in window) {
    document.addEventListener(
      "command",
      (event) => {
        if (event.command === "--toggle-all" && event.target === els.listContainer) {
          runToggleAll();
        }
      },
      { capture: true }
    );
  } else {
    els.toggleAllBtn.addEventListener("click", runToggleAll);
  }

  function updateCountsUI() {
    const c = state.counts || {};
    const byStatus = c.by_status || {};
    els.cntOpen.textContent = String(c.open || 0);
    els.cntNew.textContent = String(c.new || 0);
    els.cntPlanned.textContent = String(byStatus.planned || 0);
    els.cntDone.textContent = String(byStatus.done || 0);
    els.cntAll.textContent = String(c.total || 0);

    for (const btn of els.statusPills.querySelectorAll("button[data-status]")) {
      btn.setAttribute("aria-pressed", String(btn.dataset.status === state.filters.status));
    }
  }

  function populateAppFilter() {
    const prev = state.filters.app;
    const keys = new Set([...Object.keys(state.appNames), ...state.items.map((i) => i.app_key)]);
    const sorted = [...keys].sort((a, b) => appDisplayName(a).localeCompare(appDisplayName(b)));
    els.filterApp.textContent = "";
    const allOpt = document.createElement("option");
    allOpt.value = "";
    allOpt.textContent = "All apps";
    els.filterApp.append(allOpt);

    const openByApp = state.counts?.open_by_app || {};
    for (const key of sorted) {
      const opt = document.createElement("option");
      opt.value = key;
      const openN = openByApp[key] || 0;
      opt.textContent = openN > 0 ? `${appDisplayName(key)} (${openN})` : appDisplayName(key);
      els.filterApp.append(opt);
    }
    els.filterApp.value = keys.has(prev) ? prev : "";
    state.filters.app = els.filterApp.value;
  }

  function makeBadge(text, modifier = "") {
    const el = document.createElement("span");
    el.className = modifier ? `badge ${modifier}` : "badge";
    const inner = document.createElement("span");
    inner.textContent = text;
    el.append(inner);
    return el;
  }

  function statusBadgeModifier(status) {
    if (status === "new") return "badge--accent";
    if (status === "planned") return "badge--warn";
    if (status === "done") return "badge--ok";
    return "";
  }

  function severityBadgeModifier(sev) {
    if (sev === "high") return "badge--danger";
    if (sev === "medium") return "badge--warn";
    return "";
  }

  async function patchItem(itemId, patch) {
    clearMessages();
    const resp = await apiFetch(`/api/admin/feedback/${encodeURIComponent(itemId)}`, {
      method: "PATCH",
      body: JSON.stringify(patch),
    });
    if (!resp.ok) {
      const data = await resp.json().catch(() => ({}));
      showError(data.detail || "Failed to update feedback item.");
      return null;
    }
    const data = await resp.json();
    const idx = state.items.findIndex((x) => x.id === itemId);
    if (idx !== -1 && data.item) {
      state.items[idx] = data.item;
    }
    if (data.counts) {
      state.counts = data.counts;
    }
    updateCountsUI();
    populateAppFilter();
    renderList();
    return data.item;
  }

  function buildFeedbackRow(item, { hideAppTag = false } = {}) {
    const details = document.createElement("details");
    details.className = "disclosure-row";
    details.dataset.itemId = item.id;
    details.dataset.appKey = item.app_key;
    if (state.openIds.has(item.id)) {
      details.open = true;
    }
    details.addEventListener("toggle", () => {
      if (details.open) state.openIds.add(item.id);
      else state.openIds.delete(item.id);
      syncToggleAllState();
    });

    const summary = document.createElement("summary");
    summary.className = "disclosure-summary";

    const lead = document.createElement("span");
    lead.className = "disclosure-lead";

    if (!hideAppTag) {
      const appTag = document.createElement("span");
      appTag.className = "fb-app-tag";
      if (APP_ACCENT_KEYS.has(item.app_key)) {
        const swatch = document.createElement("span");
        swatch.className = "app-accent-dot";
        swatch.setAttribute("aria-hidden", "true");
        appTag.append(swatch);
      }
      const appLabel = document.createElement("span");
      appLabel.textContent = appDisplayName(item.app_key);
      appTag.append(appLabel);
      lead.append(appTag);
    }

    const titleSpan = document.createElement("span");
    titleSpan.className = "disclosure-title";
    titleSpan.textContent = item.title;
    lead.append(titleSpan);

    if (item.occurrences > 1) {
      const occ = document.createElement("span");
      occ.className = "count-pill count-pill--muted";
      occ.textContent = `×${item.occurrences}`;
      occ.title = `Reported ${item.occurrences} times`;
      lead.append(occ);
    }

    const trail = document.createElement("span");
    trail.className = "disclosure-trail";

    if (item.trigger === "user_request") {
      trail.append(makeBadge("User Request", "badge--accent"));
    }
    trail.append(makeBadge(CATEGORY_LABELS[item.category] || item.category));
    trail.append(makeBadge(SEVERITY_LABELS[item.severity] || item.severity, severityBadgeModifier(item.severity)));
    trail.append(makeBadge(STATUS_LABELS[item.status] || item.status, statusBadgeModifier(item.status)));

    const dateSpan = document.createElement("span");
    dateSpan.className = "disclosure-meta num";
    dateSpan.textContent = formatShortDate(item.last_seen_at || item.created_at);
    trail.append(dateSpan);

    summary.append(lead, trail);
    details.append(summary);

    // Body
    const body = document.createElement("div");
    body.className = "disclosure-body";

    const detailSec = document.createElement("div");
    detailSec.className = "fb-section";
    const detailLbl = document.createElement("div");
    detailLbl.className = "fb-section-label";
    detailLbl.textContent = "Detail";
    const detailText = document.createElement("p");
    detailText.className = "fb-prose";
    detailText.textContent = item.detail;
    detailSec.append(detailLbl, detailText);
    body.append(detailSec);

    if (item.user_context) {
      const ctxSec = document.createElement("div");
      ctxSec.className = "fb-section";
      const ctxLbl = document.createElement("div");
      ctxLbl.className = "fb-section-label";
      ctxLbl.textContent =
        item.trigger === "user_request" ? "What the user asked for / was doing" : "User context";
      const ctxBox = document.createElement("div");
      ctxBox.className = "fb-callout fb-callout--user";
      ctxBox.textContent = item.user_context;
      ctxSec.append(ctxLbl, ctxBox);
      body.append(ctxSec);
    }

    if (item.suggested_fix) {
      const sugSec = document.createElement("div");
      sugSec.className = "fb-section";
      const sugLbl = document.createElement("div");
      sugLbl.className = "fb-section-label";
      sugLbl.textContent = "Suggested fix or tool";
      const sugBox = document.createElement("div");
      sugBox.className = "fb-callout";
      sugBox.textContent = item.suggested_fix;
      sugSec.append(sugLbl, sugBox);
      body.append(sugSec);
    }

    const metaBits = [
      `App: ${item.app_key}`,
      item.trigger === "user_request" ? "Source: User Request (logged by agent)" : "Source: Agent Observation",
      item.meta?.model ? `Model: ${item.meta.model}` : "",
      item.meta?.release ? `Release: ${item.meta.release}` : "",
      item.meta?.user_role ? `Role: ${item.meta.user_role}` : "",
      item.meta?.active_tab ? `Tab: ${item.meta.active_tab}` : "",
      `First seen: ${item.created_at.replace("T", " ").replace("Z", " UTC")}`,
      item.occurrences > 1
        ? `Last seen: ${item.last_seen_at.replace("T", " ").replace("Z", " UTC")} (${item.occurrences}×)`
        : "",
    ].filter(Boolean);
    const metaLine = document.createElement("div");
    metaLine.className = "fb-meta-line";
    metaLine.textContent = metaBits.join(" · ");
    body.append(metaLine);

    // Triage selects
    const triageGrid = document.createElement("div");
    triageGrid.className = "fb-triage-grid";

    const makeSelectField = (labelText, fieldId, choices, value, onChange) => {
      const f = document.createElement("div");
      f.className = "field";
      const lbl = document.createElement("label");
      lbl.htmlFor = fieldId;
      lbl.textContent = labelText;
      const sel = document.createElement("select");
      sel.id = fieldId;
      for (const [val, txt] of Object.entries(choices)) {
        const opt = document.createElement("option");
        opt.value = val;
        opt.textContent = txt;
        sel.append(opt);
      }
      sel.value = value;
      sel.addEventListener("change", () => onChange(sel.value));
      f.append(lbl, sel);
      return f;
    };

    triageGrid.append(
      makeSelectField("Status", `fb-status-${item.id}`, STATUS_LABELS, item.status, (v) => {
        patchItem(item.id, { status: v });
      }),
      makeSelectField("Severity", `fb-sev-${item.id}`, SEVERITY_LABELS, item.severity, (v) => {
        patchItem(item.id, { severity: v });
      }),
      makeSelectField("Category", `fb-cat-${item.id}`, CATEGORY_LABELS, item.category, (v) => {
        patchItem(item.id, { category: v });
      })
    );
    body.append(triageGrid);

    // Admin notes
    const notesField = document.createElement("div");
    notesField.className = "field";
    const notesId = `fb-notes-${item.id}`;
    const notesLbl = document.createElement("label");
    notesLbl.htmlFor = notesId;
    notesLbl.textContent = "Notes";
    const notesArea = document.createElement("textarea");
    notesArea.id = notesId;
    notesArea.rows = 2;
    notesArea.maxLength = 2000;
    notesArea.placeholder = "Add triage notes, link to a commit, or jot ideas…";
    notesArea.value = item.admin_notes || "";
    suppressPasswordManagers(notesArea);
    notesField.append(notesLbl, notesArea);
    body.append(notesField);

    // Actions bar
    const actionsBar = document.createElement("div");
    actionsBar.className = "fb-actions-bar";

    const leftActions = document.createElement("div");
    leftActions.className = "fb-actions-group";

    const saveNotesBtn = document.createElement("button");
    saveNotesBtn.type = "button";
    saveNotesBtn.className = "btn btn--sm";
    saveNotesBtn.textContent = "Save Notes";
    saveNotesBtn.addEventListener("click", async () => {
      saveNotesBtn.disabled = true;
      try {
        const saved = await patchItem(item.id, { admin_notes: notesArea.value });
        if (saved) showBanner("Notes saved.", "ok");
      } finally {
        saveNotesBtn.disabled = false;
      }
    });

    const copyWrap = document.createElement("span");
    copyWrap.className = "copy-wrap";
    const copyBtn = document.createElement("button");
    copyBtn.type = "button";
    copyBtn.className = "btn btn--sm";
    copyBtn.textContent = "Copy as Prompt";
    copyBtn.addEventListener("click", () => {
      copyText(copyBtn, formatItemAsPrompt({ ...item, admin_notes: notesArea.value }));
    });
    const copyTip = document.createElement("span");
    copyTip.className = "copy-tip";
    copyTip.setAttribute("role", "status");
    copyWrap.append(copyBtn, copyTip);

    leftActions.append(saveNotesBtn, copyWrap);

    const rightActions = document.createElement("div");
    rightActions.className = "fb-actions-group";

    const quickStatusBtn = document.createElement("button");
    quickStatusBtn.type = "button";
    quickStatusBtn.className = item.status === "done" ? "btn btn--sm" : "btn btn--primary btn--sm";
    quickStatusBtn.textContent = item.status === "done" ? "Reopen" : "Mark Done";
    quickStatusBtn.addEventListener("click", () => {
      patchItem(item.id, { status: item.status === "done" ? "new" : "done" });
    });

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn btn--danger btn--sm";
    delBtn.textContent = "Delete";
    delBtn.setAttribute("aria-label", `Delete feedback "${item.title}"`);
    delBtn.addEventListener("click", () => {
      state.pendingDeleteId = item.id;
      els.deleteMessage.textContent = `Permanently delete "${item.title}" (${appDisplayName(item.app_key)})?`;
      els.deleteDialog.showModal();
    });

    rightActions.append(quickStatusBtn, delBtn);
    actionsBar.append(leftActions, rightActions);
    body.append(actionsBar);

    details.append(body);
    return details;
  }

  function renderList() {
    const visible = getFilteredItems();
    els.listContainer.textContent = "";
    els.copyVisibleBtn.hidden = visible.length === 0;
    els.empty.hidden = visible.length > 0;
    if (visible.length === 0) {
      els.emptyMsg.textContent =
        state.items.length === 0
          ? "No agent feedback has been logged yet. When an app advisor spots a missing tool, snag, or user wish, it will appear here."
          : "No feedback items match the current filter.";
      syncToggleAllState();
      return;
    }

    const mode = state.filters.groupBy;
    if (mode === "none") {
      const section = document.createElement("section");
      section.className = "disclosure-list";
      section.setAttribute("aria-label", "Feedback items");
      for (const item of visible) {
        section.append(buildFeedbackRow(item));
      }
      els.listContainer.append(section);
    } else {
      const groups = new Map();
      for (const item of visible) {
        const gKey = mode === "app" ? item.app_key : item.category;
        if (!groups.has(gKey)) groups.set(gKey, []);
        groups.get(gKey).push(item);
      }

      const sortedKeys = [...groups.keys()].sort((a, b) => {
        const la = mode === "app" ? appDisplayName(a) : CATEGORY_LABELS[a] || a;
        const lb = mode === "app" ? appDisplayName(b) : CATEGORY_LABELS[b] || b;
        return la.localeCompare(lb);
      });

      for (const gKey of sortedKeys) {
        const gItems = groups.get(gKey);
        const wrapper = document.createElement("section");
        wrapper.className = "fb-group";
        if (mode === "app") wrapper.dataset.appKey = gKey;

        const heading = document.createElement("h2");
        heading.className = "fb-group-header";
        if (mode === "app" && APP_ACCENT_KEYS.has(gKey)) {
          const swatch = document.createElement("span");
          swatch.className = "app-accent-dot";
          swatch.setAttribute("aria-hidden", "true");
          heading.append(swatch);
        }
        const labelSpan = document.createElement("span");
        labelSpan.textContent =
          mode === "app" ? appDisplayName(gKey) : CATEGORY_LABELS[gKey] || gKey;
        const countSpan = document.createElement("span");
        countSpan.className = "count-pill count-pill--muted";
        countSpan.textContent = String(gItems.length);
        heading.append(labelSpan, countSpan);

        const list = document.createElement("div");
        list.className = "disclosure-list";
        for (const item of gItems) {
          list.append(buildFeedbackRow(item, { hideAppTag: mode === "app" }));
        }

        wrapper.append(heading, list);
        els.listContainer.append(wrapper);
      }
    }

    syncToggleAllState();
  }

  async function loadFeedback() {
    clearMessages();
    const resp = await apiFetch("/api/admin/feedback", { cache: "no-store" });
    if (resp.status === 401) {
      showView("signin");
      renderGoogleSignIn();
      return;
    }
    if (resp.status === 403) {
      showView("forbidden");
      return;
    }
    if (!resp.ok) {
      const data = await resp.json().catch(() => ({}));
      showError(data.detail || "Unable to load feedback.");
      return;
    }
    const data = await resp.json();
    state.items = data.items || [];
    state.counts = data.counts || {};
    state.appNames = data.app_names || {};
    updateCountsUI();
    populateAppFilter();
    renderList();
  }

  function renderGoogleSignInButton() {
    if (!window.google?.accounts?.id || els.signinView.hidden) return;
    els.gsiSlot.textContent = "";
    window.google.accounts.id.renderButton(els.gsiSlot, {
      theme: darkMedia.matches ? "filled_black" : "outline",
      size: "large",
      width: 280,
    });
  }

  function renderGoogleSignIn() {
    const clientId = state.publicConfig.google_oauth_client_id;
    if (!clientId) {
      els.signinError.textContent = "Google Sign-In is not configured on this server.";
      els.signinError.hidden = false;
      return;
    }
    if (!window.google?.accounts?.id) {
      if (!els.signinView.hidden) setTimeout(renderGoogleSignIn, 150);
      return;
    }
    if (!state.gsiInitialized) {
      window.google.accounts.id.initialize({
        client_id: clientId,
        callback: async ({ credential }) => {
          els.signinError.hidden = true;
          try {
            const resp = await apiFetch("/api/auth/google", {
              method: "POST",
              body: JSON.stringify({ credential }),
            });
            if (!resp.ok) {
              const data = await resp.json().catch(() => ({}));
              els.signinError.textContent = data.detail || "Sign-in failed.";
              els.signinError.hidden = false;
              return;
            }
            state.session = await resp.json();
            await enterFeedbackIfAllowed();
          } catch {
            els.signinError.textContent = "Network error while signing in.";
            els.signinError.hidden = false;
          }
        },
      });
      state.gsiInitialized = true;
    }
    renderGoogleSignInButton();
  }

  darkMedia.addEventListener("change", () => {
    if (!els.signinView.hidden && state.gsiInitialized) {
      renderGoogleSignInButton();
    }
  });

  async function enterFeedbackIfAllowed() {
    if (!state.session?.is_super_admin) {
      showView("forbidden");
      return;
    }
    els.userEmail.textContent = `${state.session.user.email} (Super Admin)`;
    showView("feedback");
    await loadFeedback();
  }

  els.statusPills.addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-status]");
    if (!btn) return;
    state.filters.status = btn.dataset.status || "open";
    updateCountsUI();
    renderList();
  });

  els.filterApp.addEventListener("change", () => {
    state.filters.app = els.filterApp.value;
    renderList();
  });
  els.filterCategory.addEventListener("change", () => {
    state.filters.category = els.filterCategory.value;
    renderList();
  });
  els.filterTrigger.addEventListener("change", () => {
    state.filters.trigger = els.filterTrigger.value;
    renderList();
  });
  els.groupBy.addEventListener("change", () => {
    state.filters.groupBy = els.groupBy.value;
    renderList();
  });
  els.filterQuery.addEventListener("input", () => {
    state.filters.query = els.filterQuery.value;
    renderList();
  });
  els.filterForm.addEventListener("submit", (e) => e.preventDefault());

  els.copyVisibleBtn.addEventListener("click", () => {
    const visible = getFilteredItems();
    if (visible.length === 0) return;
    const text = [
      `## Personal Toolbox Feedback (${visible.length} item${visible.length === 1 ? "" : "s"})`,
      "",
      ...visible.map(formatItemAsPrompt),
    ].join("\n\n");
    copyText(els.copyVisibleBtn, text);
  });

  els.refreshBtn.addEventListener("click", loadFeedback);

  els.deleteDialog.addEventListener("close", async () => {
    const choice = els.deleteDialog.returnValue;
    els.deleteDialog.returnValue = "";
    const targetId = state.pendingDeleteId;
    state.pendingDeleteId = null;
    if (choice !== "delete" || !targetId) return;

    clearMessages();
    try {
      const resp = await apiFetch(`/api/admin/feedback/${encodeURIComponent(targetId)}`, {
        method: "DELETE",
      });
      if (!resp.ok) {
        const data = await resp.json().catch(() => ({}));
        showError(data.detail || "Failed to delete feedback item.");
        return;
      }
      const data = await resp.json();
      state.items = state.items.filter((x) => x.id !== targetId);
      state.openIds.delete(targetId);
      if (data.counts) state.counts = data.counts;
      updateCountsUI();
      populateAppFilter();
      renderList();
      showBanner("Feedback item deleted.", "ok");
    } catch {
      showError("Network error while deleting feedback item.");
    }
  });

  els.signoutBtn.addEventListener("click", async () => {
    await apiFetch("/api/auth/logout", { method: "POST" }).catch(() => {});
    state.session = null;
    showView("signin");
    renderGoogleSignIn();
  });

  async function init() {
    try {
      const cfgResp = await fetch("/api/public-config", { cache: "no-store" });
      if (cfgResp.ok) {
        state.publicConfig = await cfgResp.json();
        document.title = `Feedback | ${state.publicConfig.hub_title}`;
        els.signinTitle.textContent = `${state.publicConfig.hub_title} Feedback`;
        els.feedbackHeading.textContent = `${state.publicConfig.hub_title} Feedback`;
      }
    } catch {
      // Keep default title
    }

    try {
      const meResp = await apiFetch("/api/me", { cache: "no-store" });
      if (meResp.ok) {
        state.session = await meResp.json();
        await enterFeedbackIfAllowed();
        return;
      }
    } catch {
      // Fall through to sign-in
    }

    showView("signin");
    renderGoogleSignIn();
  }

  init();
})();
