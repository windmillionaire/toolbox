(() => {
  "use strict";

  const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
  const APP_KEY_RE = /^[a-z0-9][a-z0-9-]{0,31}$/;
  const RESERVED_KEYS = new Set(["admin", "api", "internal", "static", "healthz", "auth", "feedback"]);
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
  const darkMedia = window.matchMedia("(prefers-color-scheme: dark)");

  const state = {
    publicConfig: { hub_title: "Wake Hub", google_oauth_client_id: "" },
    session: null,
    config: { generation: "0", updated_at: "", updated_by: "", super_admins: [], apps: {} },
    status: { vm_status: "UNKNOWN", apps: {} },
    openKeys: new Set(),
    dirty: false,
    pendingDeleteKey: null,
    gsiInitialized: false,
  };

  const els = {
    announcer: document.getElementById("live-announcer"),
    signinView: document.getElementById("signin-view"),
    signinTitle: document.getElementById("signin-title"),
    gsiSlot: document.getElementById("gsi-slot"),
    signinError: document.getElementById("signin-error"),
    forbiddenView: document.getElementById("forbidden-view"),
    adminView: document.getElementById("admin-view"),
    adminHeading: document.getElementById("admin-heading"),
    adminUserEmail: document.getElementById("admin-user-email"),
    feedbackCount: document.getElementById("admin-feedback-count"),
    signoutBtn: document.getElementById("signout-btn"),
    adminBanner: document.getElementById("admin-banner"),
    adminError: document.getElementById("admin-error"),
    vmBadge: document.getElementById("vm-badge"),
    vmBadgeText: document.getElementById("vm-badge-text"),
    toggleAllBtn: document.getElementById("toggle-all-btn"),
    wakeVmBtn: document.getElementById("wake-vm-btn"),
    refreshStatusBtn: document.getElementById("refresh-status-btn"),
    addAppBtn: document.getElementById("add-app-btn"),
    appsList: document.getElementById("admin-apps-list"),
    adminEmpty: document.getElementById("admin-empty"),
    unsavedBadge: document.getElementById("unsaved-badge"),
    metaInfo: document.getElementById("meta-info"),
    reloadBtn: document.getElementById("reload-config-btn"),
    saveBtn: document.getElementById("save-config-btn"),
    addAppDialog: document.getElementById("add-app-dialog"),
    addAppForm: document.getElementById("add-app-form"),
    addAppFormError: document.getElementById("add-app-form-error"),
    addAppCancel: document.getElementById("add-app-cancel"),
    deleteAppDialog: document.getElementById("delete-app-dialog"),
    deleteAppMessage: document.getElementById("delete-app-message"),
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

  function syncToggleAllState() {
    const items = [...els.appsList.querySelectorAll(":scope > details.disclosure-row")];
    els.toggleAllBtn.hidden = items.length === 0;
    if (items.length === 0) return;
    const allOpen = items.every((d) => d.open);
    els.toggleAllBtn.setAttribute("aria-expanded", String(allOpen));
  }

  function runToggleAll() {
    const items = [...els.appsList.querySelectorAll(":scope > details.disclosure-row")];
    if (items.length === 0) return;
    const expand = els.toggleAllBtn.getAttribute("aria-expanded") !== "true";
    for (const details of items) {
      details.open = expand;
      const key = details.dataset.appKey;
      if (key) {
        if (expand) state.openKeys.add(key);
        else state.openKeys.delete(key);
      }
    }
    syncToggleAllState();
  }

  // Invoker Commands for Expand/Collapse All, with click fallback when unsupported
  if ("CommandEvent" in window) {
    document.addEventListener(
      "command",
      (event) => {
        if (event.command === "--toggle-all" && event.target === els.appsList) {
          runToggleAll();
        }
      },
      { capture: true }
    );
  } else {
    els.toggleAllBtn.addEventListener("click", runToggleAll);
  }

  // Keep aria-invalid and aria-describedby synchronized with :user-invalid
  const flaggedFields = new WeakSet();
  const supportsUserInvalid = CSS.supports("selector(:user-invalid)");

  function linkFieldError(el, shown) {
    const errorId = el.dataset.error;
    if (!errorId) return;
    const ids = (el.getAttribute("aria-describedby") || "")
      .split(/\s+/)
      .filter((id) => id && id !== errorId);
    if (shown) ids.push(errorId);
    if (ids.length) el.setAttribute("aria-describedby", ids.join(" "));
    else el.removeAttribute("aria-describedby");
  }

  function syncFieldAria(el, forceCheck = false) {
    if (!el || !el.matches?.("input, select, textarea")) return;
    let invalid = false;
    if (supportsUserInvalid && !forceCheck) {
      invalid = el.matches(":user-invalid");
    } else if (forceCheck) {
      invalid = !el.validity.valid;
      el.classList.toggle("user-invalid-fallback", invalid);
    } else {
      invalid = el.classList.contains("user-invalid-fallback") && !el.validity.valid;
    }
    if (invalid) {
      el.setAttribute("aria-invalid", "true");
      linkFieldError(el, true);
      flaggedFields.add(el);
    } else if (flaggedFields.has(el) || el.getAttribute("aria-invalid") !== "true") {
      el.setAttribute("aria-invalid", "false");
      el.classList.remove("user-invalid-fallback");
      linkFieldError(el, false);
      flaggedFields.delete(el);
    }
  }

  document.addEventListener(
    "blur",
    (e) => {
      if (e.target.matches?.("input, textarea")) {
        if (!supportsUserInvalid && e.target.value !== "") {
          syncFieldAria(e.target, true);
        } else {
          syncFieldAria(e.target, false);
        }
      }
    },
    true
  );

  document.addEventListener("input", (e) => {
    if (e.target.matches?.("input, textarea")) {
      e.target.setCustomValidity("");
      if (e.target.hasAttribute("aria-invalid")) {
        syncFieldAria(e.target, !supportsUserInvalid);
      }
    }
  });

  function announce(msg) {
    els.announcer.textContent = "";
    setTimeout(() => {
      els.announcer.textContent = msg;
    }, 50);
  }

  function showView(name) {
    els.signinView.hidden = name !== "signin";
    els.forbiddenView.hidden = name !== "forbidden";
    els.adminView.hidden = name !== "admin";
  }

  function showBanner(msg, kind = "ok") {
    els.adminError.hidden = true;
    els.adminBanner.className = `banner banner--${kind}`;
    els.adminBanner.textContent = msg;
    els.adminBanner.hidden = false;
    announce(msg);
  }

  function showError(msg) {
    els.adminBanner.hidden = true;
    els.adminError.textContent = msg;
    els.adminError.hidden = false;
  }

  function clearMessages() {
    els.adminBanner.hidden = true;
    els.adminError.hidden = true;
  }

  function setDirty(dirty) {
    state.dirty = dirty;
    els.unsavedBadge.hidden = !dirty;
  }

  async function apiFetch(url, options = {}) {
    const headers = new Headers(options.headers || {});
    headers.set("X-Requested-With", "WakeHub");
    if (options.body && !headers.has("Content-Type")) {
      headers.set("Content-Type", "application/json");
    }
    return fetch(url, { credentials: "same-origin", ...options, headers });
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
      if (!els.signinView.hidden) {
        setTimeout(renderGoogleSignIn, 150);
      }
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
            await enterAdminIfAllowed();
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

  function updateVmBadge() {
    const vmStatus = state.status.vm_status || "UNKNOWN";
    els.vmBadge.className = "badge";
    if (vmStatus === "RUNNING") {
      els.vmBadge.classList.add("badge--ok");
      els.vmBadgeText.textContent = "VM Running";
      els.wakeVmBtn.hidden = true;
    } else if (vmStatus === "STAGING" || vmStatus === "PROVISIONING") {
      els.vmBadge.classList.add("badge--warn");
      els.vmBadgeText.textContent = `VM Starting (${vmStatus})`;
      els.wakeVmBtn.hidden = true;
    } else if (vmStatus === "UNCONFIGURED") {
      els.vmBadge.classList.add("badge--warn");
      els.vmBadgeText.textContent = "VM Unconfigured";
      els.wakeVmBtn.hidden = true;
    } else {
      els.vmBadgeText.textContent = "VM Asleep";
      els.wakeVmBtn.hidden = false;
    }
  }

  async function refreshStatus() {
    try {
      const resp = await apiFetch("/api/status", { cache: "no-store" });
      if (resp.ok) {
        state.status = await resp.json();
        updateVmBadge();
        renderApps();
      }
    } catch {
      // Non-fatal in admin view
    }
  }

  function parseEmailsInput(raw) {
    const items = raw
      .split(/[\s,;]+/)
      .map((s) => s.trim().toLowerCase())
      .filter(Boolean);
    const invalid = items.filter((e) => !EMAIL_RE.test(e));
    return { valid: [...new Set(items)], invalid };
  }

  function suppressPasswordManagers(input) {
    input.autocomplete = "off";
    input.setAttribute("autocomplete", "off");
    input.setAttribute("data-1p-ignore", "true");
    input.setAttribute("data-lpignore", "true");
    input.setAttribute("data-bwignore", "true");
    input.setAttribute("data-form-type", "other");
  }

  function summarizeAppMeta(app) {
    const admins = (app.admins || []).length;
    const members = (app.members || []).length;
    const parts = [
      `${admins} ${admins === 1 ? "admin" : "admins"}`,
      `${members} ${members === 1 ? "member" : "members"}`,
    ];
    const lim = app.limits || {};
    const hasCaps =
      Number(lim.member_monthly_usd_limit) > 0 ||
      Number(lim.app_monthly_usd_limit) > 0 ||
      Number(lim.member_monthly_token_limit) > 0 ||
      Number(lim.app_monthly_token_limit) > 0;
    const hasCustomModels = Object.values(app.model_defaults || {}).some((v) =>
      String(v || "").trim()
    );
    if (hasCaps) parts.push("API caps");
    if (hasCustomModels) parts.push("Custom models");
    return parts.join(" · ");
  }

  function buildAllowlistBox(appKey, app, roleKey, titleText) {
    const box = document.createElement("div");
    box.className = "allowlist-box";

    const heading = document.createElement("h2");
    heading.className = "allowlist-box-title";
    heading.textContent = titleText;
    box.append(heading);

    const list = document.createElement("ul");
    list.className = "chip-list";
    list.setAttribute("role", "list");

    const emails = app[roleKey] || [];
    if (emails.length === 0) {
      const empty = document.createElement("li");
      empty.className = "hint";
      empty.textContent = `No ${roleKey} yet.`;
      list.append(empty);
    } else {
      for (const email of emails) {
        const li = document.createElement("li");
        li.className = "chip";

        const text = document.createElement("span");
        text.className = "chip-email";
        text.textContent = email;

        const rm = document.createElement("button");
        rm.type = "button";
        rm.className = "chip-remove";
        rm.textContent = "×";
        rm.setAttribute("aria-label", `Remove ${email} from ${app.name} ${roleKey}`);
        rm.addEventListener("click", () => {
          app[roleKey] = app[roleKey].filter((e) => e !== email);
          state.openKeys.add(appKey);
          setDirty(true);
          renderApps();
          announce(`Removed ${email} from ${app.name} ${roleKey}. Remember to save changes.`);
        });

        li.append(text, rm);
        list.append(li);
      }
    }
    box.append(list);

    const form = document.createElement("form");
    form.className = "add-email-form";
    form.autocomplete = "off";
    form.setAttribute("autocomplete", "off");
    form.noValidate = true;

    const inputId = `add-${appKey}-${roleKey}`;
    const errId = `${inputId}-err`;
    const field = document.createElement("div");
    field.className = "field";

    const label = document.createElement("label");
    label.htmlFor = inputId;
    label.className = "visually-hidden";
    label.textContent = `Add ${roleKey} email to ${app.name}`;

    const input = document.createElement("input");
    input.id = inputId;
    input.type = "text";
    input.placeholder = "user@gmail.com";
    input.autocorrect = "off";
    input.autocapitalize = "none";
    input.spellcheck = false;
    suppressPasswordManagers(input);
    input.dataset.error = errId;
    input.setAttribute("aria-invalid", "false");

    const errDiv = document.createElement("div");
    errDiv.id = errId;
    errDiv.className = "error-msg";
    errDiv.innerHTML =
      '<span role="img" aria-label="Error">❌</span> Enter valid email address(es) like user@gmail.com.';

    field.append(label, input, errDiv);

    const addBtn = document.createElement("button");
    addBtn.type = "submit";
    addBtn.className = "btn btn--sm";
    addBtn.textContent = "Add";

    form.addEventListener("submit", (e) => {
      e.preventDefault();
      const { valid, invalid } = parseEmailsInput(input.value);
      if (valid.length === 0 || invalid.length > 0) {
        input.setCustomValidity("Enter valid email address(es).");
        syncFieldAria(input, true);
        input.focus();
        return;
      }
      const otherRole = roleKey === "admins" ? "members" : "admins";
      const merged = new Set(app[roleKey]);
      for (const email of valid) {
        merged.add(email);
        app[otherRole] = (app[otherRole] || []).filter((x) => x !== email);
      }
      app[roleKey] = [...merged].sort();
      state.openKeys.add(appKey);
      setDirty(true);
      renderApps();
      announce(`Added ${valid.join(", ")} to ${app.name} ${roleKey}.`);
    });

    form.append(field, addBtn);
    box.append(form);
    return box;
  }

  const ADMIN_MODEL_CHOICES = [
    ["", "App built-in Auto default"],
    ["gemini-4-neon-low", "Gemini Neon (Low)"],
    ["gemini-4-neon-medium", "Gemini Neon (Medium)"],
    ["gemini-4-neon-high", "Gemini Neon (High)"],
    ["gemini-4-neon-xhigh", "Gemini Neon (Extra High)"],
    ["gemini-helium-low", "Gemini Helium (Low)"],
    ["gemini-helium-medium", "Gemini Helium (Medium)"],
    ["gemini-helium-high", "Gemini Helium (High)"],
    ["gemini-helium-xhigh", "Gemini Helium (Extra High)"],
  ];

  const MEMBER_MODEL_CHOICES = [
    ["", "App built-in Auto default"],
    ["gemini-helium-low", "Gemini Helium (Low) — fastest & lowest API cost"],
    ["gemini-helium-medium", "Gemini Helium (Medium) — fast & low API cost"],
    ["gemini-helium-high", "Gemini Helium (High) — balanced value"],
    ["gemini-helium-xhigh", "Gemini Helium (Extra High)"],
    ["gemini-4-neon-low", "Gemini Neon (Low)"],
    ["gemini-4-neon-medium", "Gemini Neon (Medium)"],
    ["gemini-4-neon-high", "Gemini Neon (High)"],
    ["gemini-4-neon-xhigh", "Gemini Neon (Extra High)"],
  ];

  function buildPolicyRow(titleText, noteText, fields) {
    const row = document.createElement("div");
    row.className = "policy-row";
    const heading = document.createElement("div");
    heading.className = "policy-row-label";
    heading.textContent = titleText;
    if (noteText) {
      const note = document.createElement("span");
      note.className = "policy-row-note";
      note.textContent = noteText;
      heading.append(note);
    }
    const grid = document.createElement("div");
    grid.className = "policy-grid-2";
    for (const f of fields) grid.append(f);
    row.append(heading, grid);
    return row;
  }

  function buildPolicySection(appKey, app, onMetaChange) {
    if (!app.limits || typeof app.limits !== "object") {
      app.limits = {
        member_monthly_token_limit: 0,
        member_monthly_usd_limit: 0,
        app_monthly_token_limit: 0,
        app_monthly_usd_limit: 0,
      };
    }
    if (!app.model_defaults || typeof app.model_defaults !== "object") {
      app.model_defaults = {
        admin_chat: "",
        admin_heavy: "",
        member_chat: "",
        member_heavy: "",
      };
    }

    const activeLimitBits = [];
    if (Number(app.limits.member_monthly_usd_limit) > 0) {
      activeLimitBits.push(`$${app.limits.member_monthly_usd_limit}/member`);
    }
    if (Number(app.limits.app_monthly_usd_limit) > 0) {
      activeLimitBits.push(`$${app.limits.app_monthly_usd_limit}/app`);
    }
    if (Number(app.limits.member_monthly_token_limit) > 0) {
      activeLimitBits.push(
        `${Number(app.limits.member_monthly_token_limit).toLocaleString()} tok/member`
      );
    }
    if (Number(app.limits.app_monthly_token_limit) > 0) {
      activeLimitBits.push(
        `${Number(app.limits.app_monthly_token_limit).toLocaleString()} tok/app`
      );
    }
    const hasCustomModels = Object.values(app.model_defaults).some((v) => String(v || "").trim());

    const details = document.createElement("details");
    details.className = "policy-details";

    const summary = document.createElement("summary");
    summary.className = "policy-summary";
    const summaryTitle = document.createElement("span");
    summaryTitle.textContent = "API Spend Limits & Auto Model Defaults";
    const summaryHint = document.createElement("span");
    summaryHint.className = "hint";
    summaryHint.textContent = activeLimitBits.length
      ? activeLimitBits.join(" · ")
      : hasCustomModels
        ? "Custom model defaults"
        : "Unlimited · Built-in Auto defaults";
    summary.append(summaryTitle, summaryHint);
    details.append(summary);

    const makeLimitField = (spec) => {
      const f = document.createElement("div");
      f.className = "field";
      const id = `app-${appKey}-lim-${spec.key}`;
      const lbl = document.createElement("label");
      lbl.htmlFor = id;
      lbl.textContent = spec.label;
      const inp = document.createElement("input");
      inp.id = id;
      inp.type = "number";
      inp.min = "0";
      inp.step = spec.step;
      inp.placeholder = spec.placeholder;
      suppressPasswordManagers(inp);
      const cur = app.limits[spec.key];
      inp.value = cur && Number(cur) > 0 ? String(cur) : "";
      inp.addEventListener("input", () => {
        const raw = inp.value.trim();
        app.limits[spec.key] =
          raw === ""
            ? 0
            : spec.isInt
              ? Math.max(0, parseInt(raw, 10) || 0)
              : Math.max(0, parseFloat(raw) || 0);
        setDirty(true);
        onMetaChange();
      });
      f.append(lbl, inp);
      return f;
    };

    const limSection = document.createElement("div");
    limSection.className = "policy-section";
    const limHeading = document.createElement("div");
    limHeading.className = "policy-subheading";
    limHeading.textContent =
      "Monthly Member API Caps (0 = unlimited; admin subscription turns are exempt)";
    limSection.append(
      limHeading,
      buildPolicyRow("Per-member limits", "Applies individually to each allowlisted member", [
        makeLimitField({
          key: "member_monthly_usd_limit",
          label: "USD / month",
          step: "0.5",
          placeholder: "0 (e.g. 5.00)",
        }),
        makeLimitField({
          key: "member_monthly_token_limit",
          label: "Tokens / month",
          step: "100000",
          placeholder: "0 (e.g. 2000000)",
          isInt: true,
        }),
      ]),
      buildPolicyRow("App-wide limits", "Combined across all members in this app", [
        makeLimitField({
          key: "app_monthly_usd_limit",
          label: "USD / month",
          step: "1",
          placeholder: "0 (e.g. 20.00)",
        }),
        makeLimitField({
          key: "app_monthly_token_limit",
          label: "Tokens / month",
          step: "100000",
          placeholder: "0 (e.g. 10000000)",
          isInt: true,
        }),
      ])
    );
    details.append(limSection);

    const makeModelField = (spec) => {
      const f = document.createElement("div");
      f.className = "field";
      const id = `app-${appKey}-mod-${spec.key}`;
      const lbl = document.createElement("label");
      lbl.htmlFor = id;
      lbl.textContent = spec.label;
      const sel = document.createElement("select");
      sel.id = id;
      for (const [val, text] of spec.choices) {
        const opt = document.createElement("option");
        opt.value = val;
        opt.textContent = text;
        sel.append(opt);
      }
      const cur = String(app.model_defaults[spec.key] || "");
      if (cur && !spec.choices.some(([v]) => v === cur)) {
        const customOpt = document.createElement("option");
        customOpt.value = cur;
        customOpt.textContent = cur;
        sel.append(customOpt);
      }
      sel.value = cur;
      sel.addEventListener("change", () => {
        app.model_defaults[spec.key] = sel.value;
        setDirty(true);
        onMetaChange();
      });
      f.append(lbl, sel);
      return f;
    };

    const modSection = document.createElement("div");
    modSection.className = "policy-section";
    const modHeading = document.createElement("div");
    modHeading.className = "policy-subheading";
    modHeading.textContent = "Auto Model Defaults (used when Model selector is set to Auto)";
    modSection.append(
      modHeading,
      buildPolicyRow("Member", "Gemini API key", [
        makeModelField({
          key: "member_chat",
          label: "Chat / Refinements",
          choices: MEMBER_MODEL_CHOICES,
        }),
        makeModelField({
          key: "member_heavy",
          label: "Heavy (Boards / Tests / Grading)",
          choices: MEMBER_MODEL_CHOICES,
        }),
      ]),
      buildPolicyRow("Admin", "Antigravity subscription", [
        makeModelField({
          key: "admin_chat",
          label: "Chat / Refinements",
          choices: ADMIN_MODEL_CHOICES,
        }),
        makeModelField({
          key: "admin_heavy",
          label: "Heavy (Boards / Tests / Grading)",
          choices: ADMIN_MODEL_CHOICES,
        }),
      ])
    );
    details.append(modSection);

    return details;
  }

  function renderApps() {
    const entries = Object.entries(state.config.apps || {});
    els.appsList.textContent = "";
    els.appsList.hidden = entries.length === 0;
    els.adminEmpty.hidden = entries.length > 0;

    if (state.config.updated_at) {
      els.metaInfo.textContent = `Last saved ${state.config.updated_at} by ${state.config.updated_by || "unknown"}`;
    } else {
      els.metaInfo.textContent = "Not saved yet";
    }

    for (const [key, app] of entries) {
      const details = document.createElement("details");
      details.className = "disclosure-row admin-app-disclosure";
      details.dataset.appKey = key;
      if (state.openKeys.has(key)) {
        details.open = true;
      }

      details.addEventListener("toggle", () => {
        if (details.open) state.openKeys.add(key);
        else state.openKeys.delete(key);
        syncToggleAllState();
      });

      const summary = document.createElement("summary");
      summary.className = "disclosure-summary";

      const lead = document.createElement("span");
      lead.className = "disclosure-lead";
      if (APP_ACCENT_KEYS.has(key)) {
        const swatch = document.createElement("span");
        swatch.className = "app-accent-dot";
        swatch.setAttribute("aria-hidden", "true");
        lead.append(swatch);
      }

      const nameSpan = document.createElement("span");
      nameSpan.className = "disclosure-title";
      nameSpan.textContent = app.name;

      const slugSpan = document.createElement("span");
      slugSpan.className = "slug-pill";
      slugSpan.textContent = key;

      const metaSpan = document.createElement("span");
      metaSpan.className = "disclosure-meta";
      metaSpan.textContent = summarizeAppMeta(app);

      lead.append(nameSpan, slugSpan, metaSpan);

      const trail = document.createElement("span");
      trail.className = "disclosure-trail";

      const health = state.status.apps?.[key]?.healthy === true;
      const badge = document.createElement("span");
      badge.className = health ? "badge badge--ok" : "badge";
      const dot = document.createElement("span");
      dot.className = "dot";
      dot.setAttribute("aria-hidden", "true");
      const badgeText = document.createElement("span");
      badgeText.textContent = health
        ? "Online"
        : state.status.vm_status === "RUNNING"
          ? "Starting"
          : "Asleep";
      badge.append(dot, badgeText);
      trail.append(badge);

      summary.append(lead, trail);
      details.append(summary);

      const body = document.createElement("div");
      body.className = "disclosure-body";

      const fieldsGrid = document.createElement("div");
      fieldsGrid.className = "field-grid";

      const specs = [
        { prop: "name", label: "Display name", type: "text", max: 80, required: true },
        { prop: "description", label: "Description", type: "text", max: 240, required: false },
        { prop: "url", label: "App URL", type: "url", max: 200, required: true, identifier: true },
        {
          prop: "health_url",
          label: "Health URL",
          type: "url",
          max: 200,
          required: true,
          identifier: true,
        },
      ];

      for (const spec of specs) {
        const field = document.createElement("div");
        field.className = "field";
        const id = `app-${key}-${spec.prop}`;
        const label = document.createElement("label");
        label.htmlFor = id;
        label.textContent = spec.label;

        const input = document.createElement("input");
        input.id = id;
        input.type = spec.type;
        input.value = app[spec.prop] || "";
        input.maxLength = spec.max;
        input.required = spec.required;
        input.setAttribute("aria-invalid", "false");
        suppressPasswordManagers(input);
        if (spec.identifier) {
          input.autocorrect = "off";
          input.autocapitalize = "none";
          input.spellcheck = false;
        }
        input.addEventListener("input", () => {
          app[spec.prop] = input.value;
          if (spec.prop === "name") {
            nameSpan.textContent = input.value.trim() || key;
          }
          setDirty(true);
        });

        field.append(label, input);
        fieldsGrid.append(field);
      }

      body.append(fieldsGrid);

      const allowGrid = document.createElement("div");
      allowGrid.className = "allowlist-grid";
      allowGrid.append(
        buildAllowlistBox(key, app, "admins", "Admins"),
        buildAllowlistBox(key, app, "members", "Members")
      );
      body.append(allowGrid);

      body.append(
        buildPolicySection(key, app, () => {
          metaSpan.textContent = summarizeAppMeta(app);
        })
      );

      const footer = document.createElement("div");
      footer.className = "disclosure-footer";
      const removeBtn = document.createElement("button");
      removeBtn.type = "button";
      removeBtn.className = "btn btn--danger btn--sm";
      removeBtn.textContent = "Remove App";
      removeBtn.setAttribute("aria-label", `Remove ${app.name}`);
      removeBtn.addEventListener("click", () => {
        state.pendingDeleteKey = key;
        els.deleteAppMessage.textContent = `Remove "${app.name}" (${key}) and its allowlist from Wake Hub? You can still undo by reloading before saving.`;
        els.deleteAppDialog.showModal();
      });
      footer.append(removeBtn);
      body.append(footer);

      details.append(body);
      els.appsList.append(details);
    }

    syncToggleAllState();
  }

  async function loadConfig() {
    clearMessages();
    const resp = await apiFetch("/api/admin/config", { cache: "no-store" });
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
      showError(data.detail || "Unable to load configuration.");
      return;
    }
    state.config = await resp.json();
    setDirty(false);
    renderApps();
  }

  async function saveConfig() {
    clearMessages();
    els.saveBtn.disabled = true;
    try {
      const resp = await apiFetch("/api/admin/config", {
        method: "PUT",
        body: JSON.stringify({
          generation: state.config.generation,
          apps: state.config.apps,
        }),
      });
      if (resp.status === 409) {
        const data = await resp.json().catch(() => ({}));
        showError(
          data.detail || "Config was changed elsewhere. Click Reload to fetch the latest version."
        );
        return;
      }
      if (!resp.ok) {
        const data = await resp.json().catch(() => ({}));
        showError(data.detail || "Failed to save configuration.");
        return;
      }
      state.config = await resp.json();
      setDirty(false);
      renderApps();
      showBanner("Saved! Connected VMs will pick up allowlist changes within ~30 seconds.", "ok");
    } catch {
      showError("Network error while saving configuration.");
    } finally {
      els.saveBtn.disabled = false;
    }
  }

  async function enterAdminIfAllowed() {
    if (!state.session?.is_super_admin) {
      showView("forbidden");
      return;
    }
    els.adminUserEmail.textContent = `${state.session.user.email} (Super Admin)`;
    const newFb = Number(state.session?.feedback_counts?.new || 0);
    if (newFb > 0) {
      els.feedbackCount.textContent = String(newFb);
      els.feedbackCount.hidden = false;
    } else {
      els.feedbackCount.hidden = true;
    }
    showView("admin");
    await Promise.all([loadConfig(), refreshStatus()]);
  }

  els.addAppBtn.addEventListener("click", () => {
    els.addAppForm.reset();
    els.addAppFormError.hidden = true;
    els.addAppForm.querySelectorAll("input").forEach((i) => {
      i.setCustomValidity("");
      syncFieldAria(i, false);
    });
    els.addAppDialog.showModal();
  });

  els.addAppCancel.addEventListener("click", () => {
    els.addAppDialog.close();
  });

  els.addAppForm.addEventListener("submit", (e) => {
    e.preventDefault();
    els.addAppFormError.hidden = true;
    const fd = new FormData(els.addAppForm);
    const key = String(fd.get("key") || "").trim().toLowerCase();
    const name = String(fd.get("name") || "").trim();
    const description = String(fd.get("description") || "").trim();
    const url = String(fd.get("url") || "").trim().replace(/\/+$/, "");
    const rawHealth = String(fd.get("health_url") || "").trim().replace(/\/+$/, "");

    const urlInput = els.addAppForm.elements.namedItem("url");
    const healthInput = els.addAppForm.elements.namedItem("health_url");
    if (urlInput && /\s/.test(url)) {
      urlInput.setCustomValidity("App URL must not contain spaces.");
    }
    if (healthInput && rawHealth && /\s/.test(rawHealth)) {
      healthInput.setCustomValidity("Health URL must not contain spaces.");
    }

    const inputs = [...els.addAppForm.querySelectorAll("input")];
    let firstInvalid = null;
    for (const input of inputs) {
      if (!input.checkValidity()) {
        syncFieldAria(input, true);
        if (!firstInvalid) firstInvalid = input;
      }
    }
    if (firstInvalid) {
      firstInvalid.focus();
      return;
    }

    if (!APP_KEY_RE.test(key) || RESERVED_KEYS.has(key)) {
      els.addAppFormError.textContent = `App key "${key}" is reserved or invalid.`;
      els.addAppFormError.hidden = false;
      return;
    }
    if (state.config.apps[key]) {
      els.addAppFormError.textContent = `An app with key "${key}" already exists.`;
      els.addAppFormError.hidden = false;
      return;
    }

    state.config.apps[key] = {
      name,
      description,
      url,
      health_url: rawHealth || `${url}/healthz`,
      admins: [state.session.user.email],
      members: [],
      limits: {
        member_monthly_token_limit: 0,
        member_monthly_usd_limit: 0,
        app_monthly_token_limit: 0,
        app_monthly_usd_limit: 0,
      },
      model_defaults: {
        admin_chat: "",
        admin_heavy: "",
        member_chat: "",
        member_heavy: "",
      },
    };
    state.openKeys.add(key);
    setDirty(true);
    els.addAppDialog.close("added");
    renderApps();
    const addedEl = els.appsList.querySelector(`details[data-app-key="${CSS.escape(key)}"]`);
    addedEl?.scrollIntoView({ behavior: "smooth", block: "nearest" });
    announce(`Added ${name}. Remember to click Save Changes.`);
  });

  els.addAppDialog.addEventListener("close", () => {
    els.addAppDialog.returnValue = "";
  });

  els.deleteAppDialog.addEventListener("close", () => {
    const choice = els.deleteAppDialog.returnValue;
    els.deleteAppDialog.returnValue = "";
    if (choice === "delete" && state.pendingDeleteKey) {
      const removed = state.config.apps[state.pendingDeleteKey];
      delete state.config.apps[state.pendingDeleteKey];
      state.openKeys.delete(state.pendingDeleteKey);
      setDirty(true);
      renderApps();
      if (removed) announce(`Removed ${removed.name}. Remember to click Save Changes.`);
    }
    state.pendingDeleteKey = null;
  });

  els.saveBtn.addEventListener("click", saveConfig);
  els.reloadBtn.addEventListener("click", loadConfig);
  els.refreshStatusBtn.addEventListener("click", refreshStatus);

  els.wakeVmBtn.addEventListener("click", async () => {
    els.wakeVmBtn.disabled = true;
    clearMessages();
    try {
      const resp = await apiFetch("/api/wake", { method: "POST" });
      if (!resp.ok) {
        const data = await resp.json().catch(() => ({}));
        showError(data.detail || "Failed to wake VM.");
        return;
      }
      showBanner("VM wake requested.", "ok");
      await refreshStatus();
    } catch {
      showError("Network error while waking VM.");
    } finally {
      els.wakeVmBtn.disabled = false;
    }
  });

  els.signoutBtn.addEventListener("click", async () => {
    await apiFetch("/api/auth/logout", { method: "POST" }).catch(() => {});
    state.session = null;
    setDirty(false);
    showView("signin");
    renderGoogleSignIn();
  });

  window.addEventListener("beforeunload", (e) => {
    if (state.dirty) {
      e.preventDefault();
    }
  });

  async function init() {
    try {
      const cfgResp = await fetch("/api/public-config", { cache: "no-store" });
      if (cfgResp.ok) {
        state.publicConfig = await cfgResp.json();
        document.title = `Allowlists | ${state.publicConfig.hub_title}`;
        els.signinTitle.textContent = `${state.publicConfig.hub_title} Admin`;
        els.adminHeading.textContent = `${state.publicConfig.hub_title} Allowlists`;
      }
    } catch {
      // Keep default title
    }

    try {
      const meResp = await apiFetch("/api/me", { cache: "no-store" });
      if (meResp.ok) {
        state.session = await meResp.json();
        await enterAdminIfAllowed();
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
