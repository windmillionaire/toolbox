(() => {
  "use strict";

  const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
  const APP_KEY_RE = /^[a-z0-9][a-z0-9-]{0,31}$/;
  const RESERVED_KEYS = new Set(["admin", "api", "internal", "static", "healthz", "auth"]);

  const state = {
    publicConfig: { hub_title: "Wake Hub", google_oauth_client_id: "" },
    session: null,
    config: { generation: "0", updated_at: "", updated_by: "", super_admins: [], apps: {} },
    status: { vm_status: "UNKNOWN", apps: {} },
    dirty: false,
    pendingDeleteKey: null,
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
    signoutBtn: document.getElementById("signout-btn"),
    adminBanner: document.getElementById("admin-banner"),
    adminError: document.getElementById("admin-error"),
    vmBadge: document.getElementById("vm-badge"),
    vmBadgeText: document.getElementById("vm-badge-text"),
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

  function renderGoogleSignIn() {
    const clientId = state.publicConfig.google_oauth_client_id;
    if (!clientId) {
      els.signinError.textContent = "Google Sign-In is not configured on this server.";
      els.signinError.hidden = false;
      return;
    }
    if (!window.google?.accounts?.id) {
      setTimeout(renderGoogleSignIn, 150);
      return;
    }
    els.gsiSlot.textContent = "";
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
    window.google.accounts.id.renderButton(els.gsiSlot, {
      theme: "outline",
      size: "large",
      width: 280,
    });
  }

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

  function buildAllowlistBox(appKey, app, roleKey, titleText) {
    const box = document.createElement("div");
    box.className = "allowlist-box";

    const heading = document.createElement("h3");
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
    input.autocomplete = "off";
    input.autocorrect = "off";
    input.autocapitalize = "none";
    input.spellcheck = false;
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
      setDirty(true);
      renderApps();
      announce(`Added ${valid.join(", ")} to ${app.name} ${roleKey}.`);
    });

    form.append(field, addBtn);
    box.append(form);
    return box;
  }

  function renderApps() {
    const entries = Object.entries(state.config.apps || {});
    els.appsList.textContent = "";
    els.adminEmpty.hidden = entries.length > 0;

    if (state.config.updated_at) {
      els.metaInfo.textContent = `Last saved ${state.config.updated_at} by ${state.config.updated_by || "unknown"}`;
    } else {
      els.metaInfo.textContent = "Not saved yet";
    }

    for (const [key, app] of entries) {
      const card = document.createElement("section");
      card.className = "admin-app-card";

      const header = document.createElement("div");
      header.className = "admin-app-header";

      const h2 = document.createElement("h2");
      const nameSpan = document.createElement("span");
      nameSpan.textContent = app.name;
      const slugSpan = document.createElement("span");
      slugSpan.className = "slug-pill";
      slugSpan.textContent = key;
      h2.append(nameSpan, slugSpan);

      const rightControls = document.createElement("div");
      rightControls.className = "status-bar-actions";

      const health = state.status.apps?.[key]?.healthy === true;
      const badge = document.createElement("span");
      badge.className = health ? "badge badge--ok" : "badge";
      const dot = document.createElement("span");
      dot.className = "dot";
      dot.setAttribute("aria-hidden", "true");
      const badgeText = document.createElement("span");
      badgeText.textContent = health ? "Online" : state.status.vm_status === "RUNNING" ? "Starting" : "Asleep";
      badge.append(dot, badgeText);

      const removeBtn = document.createElement("button");
      removeBtn.type = "button";
      removeBtn.className = "btn btn--danger btn--sm";
      removeBtn.textContent = "Remove";
      removeBtn.setAttribute("aria-label", `Remove ${app.name}`);
      removeBtn.addEventListener("click", () => {
        state.pendingDeleteKey = key;
        els.deleteAppMessage.textContent = `Remove "${app.name}" (${key}) and its allowlist from Wake Hub? You can still undo by reloading before saving.`;
        els.deleteAppDialog.showModal();
      });

      rightControls.append(badge, removeBtn);
      header.append(h2, rightControls);
      card.append(header);

      const fieldsGrid = document.createElement("div");
      fieldsGrid.className = "field-grid";

      const specs = [
        { prop: "name", label: "Display name", type: "text", max: 80, required: true },
        { prop: "description", label: "Description", type: "text", max: 240, required: false },
        { prop: "url", label: "App URL", type: "url", max: 200, required: true, identifier: true },
        { prop: "health_url", label: "Health URL", type: "url", max: 200, required: true, identifier: true },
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

      card.append(fieldsGrid);

      const allowGrid = document.createElement("div");
      allowGrid.className = "allowlist-grid";
      allowGrid.append(
        buildAllowlistBox(key, app, "admins", "Admins"),
        buildAllowlistBox(key, app, "members", "Members")
      );
      card.append(allowGrid);

      els.appsList.append(card);
    }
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
        showError(data.detail || "Config was changed elsewhere. Click Reload to fetch the latest version.");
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
    };
    setDirty(true);
    els.addAppDialog.close("added");
    renderApps();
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
        document.title = `Admin | ${state.publicConfig.hub_title}`;
        els.signinTitle.textContent = `${state.publicConfig.hub_title} Admin`;
        els.adminHeading.textContent = `${state.publicConfig.hub_title} Admin`;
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
