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
  const darkMedia = window.matchMedia("(prefers-color-scheme: dark)");

  const state = {
    publicConfig: { hub_title: "Wake Hub", google_oauth_client_id: "" },
    session: null,
    status: { vm_status: "UNKNOWN", apps: {} },
    pollTimer: null,
    wakingTarget: null,
    gsiInitialized: false,
  };

  const els = {
    announcer: document.getElementById("live-announcer"),
    signinView: document.getElementById("signin-view"),
    signinTitle: document.getElementById("signin-title"),
    gsiSlot: document.getElementById("gsi-slot"),
    signinError: document.getElementById("signin-error"),
    wakingView: document.getElementById("waking-view"),
    wakingTitle: document.getElementById("waking-title"),
    wakingMessage: document.getElementById("waking-message"),
    wakingProgress: document.getElementById("waking-progress"),
    wakingError: document.getElementById("waking-error"),
    wakingDirectLink: document.getElementById("waking-direct-link"),
    wakingBackBtn: document.getElementById("waking-back-btn"),
    chooserView: document.getElementById("chooser-view"),
    hubTitle: document.getElementById("hub-title"),
    userEmail: document.getElementById("user-email"),
    feedbackLink: document.getElementById("feedback-link"),
    feedbackCount: document.getElementById("feedback-count"),
    adminLink: document.getElementById("admin-link"),
    signoutBtn: document.getElementById("signout-btn"),
    chooserBanner: document.getElementById("chooser-banner"),
    vmBadge: document.getElementById("vm-badge"),
    vmBadgeText: document.getElementById("vm-badge-text"),
    vmHint: document.getElementById("vm-hint"),
    wakeVmBtn: document.getElementById("wake-vm-btn"),
    refreshStatusBtn: document.getElementById("refresh-status-btn"),
    appList: document.getElementById("app-list"),
    emptyApps: document.getElementById("empty-apps"),
    emptyAdminLink: document.getElementById("empty-admin-link"),
  };

  function announce(msg) {
    els.announcer.textContent = "";
    setTimeout(() => {
      els.announcer.textContent = msg;
    }, 50);
  }

  function showView(name) {
    els.signinView.hidden = name !== "signin";
    els.wakingView.hidden = name !== "waking";
    els.chooserView.hidden = name !== "chooser";
  }

  function stopPolling() {
    if (state.pollTimer) {
      clearTimeout(state.pollTimer);
      state.pollTimer = null;
    }
  }

  function getRequestedNextKey() {
    const params = new URLSearchParams(window.location.search);
    return (params.get("next") || "").trim().toLowerCase();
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
            await routeAuthenticatedUser();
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

  async function fetchStatus() {
    const resp = await apiFetch("/api/status", { cache: "no-store" });
    if (resp.status === 401) {
      stopPolling();
      state.session = null;
      showView("signin");
      renderGoogleSignIn();
      return null;
    }
    if (!resp.ok) {
      throw new Error("Unable to check VM status.");
    }
    state.status = await resp.json();
    return state.status;
  }

  async function requestWake() {
    const resp = await apiFetch("/api/wake", { method: "POST" });
    if (!resp.ok) {
      const data = await resp.json().catch(() => ({}));
      throw new Error(data.detail || "Failed to wake VM.");
    }
    return resp.json();
  }

  function updateVmBadge() {
    const vmStatus = state.status.vm_status || "UNKNOWN";
    els.vmBadge.className = "badge";
    if (vmStatus === "RUNNING") {
      els.vmBadge.classList.add("badge--ok");
      els.vmBadgeText.textContent = "VM Running";
      els.vmHint.textContent = "";
      els.wakeVmBtn.hidden = true;
    } else if (vmStatus === "STAGING" || vmStatus === "PROVISIONING") {
      els.vmBadge.classList.add("badge--warn");
      els.vmBadgeText.textContent = `VM Starting (${vmStatus})`;
      els.vmHint.textContent = "Waiting for apps to come online…";
      els.wakeVmBtn.hidden = true;
    } else if (vmStatus === "STOPPING") {
      els.vmBadge.classList.add("badge--warn");
      els.vmBadgeText.textContent = "VM Stopping";
      els.vmHint.textContent = "Wait a moment before waking.";
      els.wakeVmBtn.hidden = true;
    } else if (vmStatus === "UNCONFIGURED") {
      els.vmBadge.classList.add("badge--warn");
      els.vmBadgeText.textContent = "VM Unconfigured";
      els.vmHint.textContent = "";
      els.wakeVmBtn.hidden = true;
    } else {
      els.vmBadgeText.textContent = "VM Asleep";
      els.vmHint.textContent = "Select an app to wake and open it.";
      els.wakeVmBtn.hidden = false;
    }
  }

  function updateFeedbackBadge() {
    const isSuper = Boolean(state.session?.is_super_admin);
    els.feedbackLink.hidden = !isSuper;
    if (!isSuper) {
      els.feedbackCount.hidden = true;
      return;
    }
    const counts = state.session?.feedback_counts || {};
    const newCount = Number(counts.new || 0);
    if (newCount > 0) {
      els.feedbackCount.textContent = String(newCount);
      els.feedbackCount.hidden = false;
      els.feedbackLink.setAttribute("aria-label", `Feedback (${newCount} new)`);
    } else {
      els.feedbackCount.textContent = "";
      els.feedbackCount.hidden = true;
      els.feedbackLink.removeAttribute("aria-label");
    }
  }

  function renderAppList() {
    const apps = state.session?.apps || [];
    els.appList.textContent = "";
    els.appList.hidden = apps.length === 0;
    els.emptyApps.hidden = apps.length > 0;
    els.emptyAdminLink.hidden = !state.session?.is_super_admin;

    const vmStatus = state.status.vm_status;
    for (const app of apps) {
      const li = document.createElement("li");
      li.className = "app-row";
      li.dataset.appKey = app.key;

      const main = document.createElement("div");
      main.className = "app-row-main";

      const headline = document.createElement("div");
      headline.className = "app-row-headline";

      const titleWrap = document.createElement("span");
      titleWrap.className = "app-row-title";
      if (APP_ACCENT_KEYS.has(app.key)) {
        const swatch = document.createElement("span");
        swatch.className = "app-accent-dot";
        swatch.setAttribute("aria-hidden", "true");
        titleWrap.append(swatch);
      }
      const nameEl = document.createElement("span");
      nameEl.className = "app-row-name";
      nameEl.textContent = app.name;
      titleWrap.append(nameEl);

      const hostSpan = document.createElement("span");
      hostSpan.className = "app-row-host";
      hostSpan.textContent = app.url.replace(/^https?:\/\//, "");

      headline.append(titleWrap, hostSpan);
      main.append(headline);

      if (app.description) {
        const desc = document.createElement("p");
        desc.className = "app-row-desc";
        desc.textContent = app.description;
        main.append(desc);
      }

      const actions = document.createElement("div");
      actions.className = "app-row-actions";

      const health = state.status.apps?.[app.key]?.healthy === true;
      const badge = document.createElement("span");
      badge.className = "badge";
      const dot = document.createElement("span");
      dot.className = "dot";
      dot.setAttribute("aria-hidden", "true");
      const label = document.createElement("span");
      if (health) {
        badge.classList.add("badge--ok");
        label.textContent = "Online";
      } else if (vmStatus === "RUNNING" || vmStatus === "STAGING" || vmStatus === "PROVISIONING") {
        badge.classList.add("badge--warn");
        label.textContent = "Starting";
      } else {
        label.textContent = "Asleep";
      }
      badge.append(dot, label);

      const actionBtn = document.createElement("button");
      actionBtn.type = "button";
      actionBtn.className = health ? "btn btn--primary btn--sm" : "btn btn--sm";
      actionBtn.textContent = health ? "Open" : "Wake & Open";
      actionBtn.setAttribute("aria-label", `${actionBtn.textContent} ${app.name}`);
      actionBtn.addEventListener("click", () => {
        if (state.status.apps?.[app.key]?.healthy) {
          window.location.assign(app.url);
        } else {
          startWakeAndRedirect(app, { allowBackToChooser: true });
        }
      });

      actions.append(badge, actionBtn);
      li.append(main, actions);
      els.appList.append(li);
    }
  }

  async function refreshChooserStatus({ scheduleNext = false } = {}) {
    try {
      const status = await fetchStatus();
      if (!status) return;
      updateVmBadge();
      renderAppList();
      const transitional =
        status.vm_status === "STAGING" ||
        status.vm_status === "PROVISIONING" ||
        status.vm_status === "STOPPING" ||
        (status.vm_status === "RUNNING" &&
          (state.session?.apps || []).some((a) => !status.apps?.[a.key]?.healthy));
      if (scheduleNext && transitional) {
        stopPolling();
        state.pollTimer = setTimeout(() => refreshChooserStatus({ scheduleNext: true }), 3000);
      }
    } catch (err) {
      els.chooserBanner.className = "banner banner--error";
      els.chooserBanner.textContent = err.message;
      els.chooserBanner.hidden = false;
    }
  }

  async function startWakeAndRedirect(app, { allowBackToChooser }) {
    stopPolling();
    state.wakingTarget = app;
    showView("waking");
    document.title = `Opening ${app.name} | ${state.publicConfig.hub_title}`;
    els.wakingTitle.textContent = `Opening ${app.name}`;
    els.wakingMessage.textContent = "Checking server status…";
    els.wakingError.hidden = true;
    els.wakingProgress.hidden = false;
    els.wakingDirectLink.href = app.url;
    els.wakingDirectLink.textContent = `Open ${app.name}`;
    els.wakingDirectLink.hidden = true;
    els.wakingBackBtn.hidden = !allowBackToChooser;

    let wakeRequested = false;
    for (let attempt = 0; attempt < 45; attempt++) {
      if (state.wakingTarget?.key !== app.key) return;
      try {
        const status = await fetchStatus();
        if (!status) return;
        if (status.apps?.[app.key]?.healthy) {
          els.wakingMessage.textContent = "Ready! Redirecting…";
          announce(`${app.name} is ready. Redirecting.`);
          window.location.replace(app.url);
          return;
        }
        if (status.vm_status === "RUNNING") {
          els.wakingMessage.textContent = `VM is running — waiting for ${app.name}…`;
        } else if (status.vm_status === "STAGING" || status.vm_status === "PROVISIONING") {
          els.wakingMessage.textContent = `Starting VM (${status.vm_status})… (~25 seconds)`;
        } else if (status.vm_status === "STOPPING") {
          els.wakingMessage.textContent = "VM is finishing shutdown — retrying shortly…";
        } else if (!wakeRequested) {
          wakeRequested = true;
          els.wakingMessage.textContent = "Waking server… (~25 seconds)";
          await requestWake();
        } else {
          els.wakingMessage.textContent = `Waiting for VM (${status.vm_status})…`;
        }
      } catch (err) {
        els.wakingError.textContent = err.message;
        els.wakingError.hidden = false;
        els.wakingProgress.hidden = true;
        els.wakingDirectLink.hidden = false;
        return;
      }
      await new Promise((resolve) => {
        state.pollTimer = setTimeout(resolve, 2500);
      });
    }

    els.wakingProgress.hidden = true;
    els.wakingMessage.textContent = `${app.name} is still starting up — try opening it directly in a moment.`;
    els.wakingDirectLink.hidden = false;
  }

  async function showChooser() {
    stopPolling();
    state.wakingTarget = null;
    document.title = state.publicConfig.hub_title;
    els.hubTitle.textContent = state.publicConfig.hub_title;
    els.userEmail.textContent = state.session.user.email;
    els.adminLink.hidden = !state.session.is_super_admin;
    updateFeedbackBadge();
    els.chooserBanner.hidden = true;
    showView("chooser");
    renderAppList();
    await refreshChooserStatus({ scheduleNext: true });
  }

  async function routeAuthenticatedUser() {
    const { apps, is_super_admin: isSuperAdmin } = state.session;
    const nextKey = getRequestedNextKey();
    const canShowChooser = isSuperAdmin || apps.length !== 1;

    if (nextKey) {
      const requested = apps.find((a) => a.key === nextKey);
      if (requested) {
        await startWakeAndRedirect(requested, { allowBackToChooser: canShowChooser });
        return;
      }
    }

    if (apps.length === 1 && !isSuperAdmin) {
      await startWakeAndRedirect(apps[0], { allowBackToChooser: false });
      return;
    }

    await showChooser();
  }

  els.wakingBackBtn.addEventListener("click", () => {
    const cleanUrl = new URL(window.location.href);
    cleanUrl.searchParams.delete("next");
    window.history.replaceState({}, "", cleanUrl.pathname);
    showChooser();
  });

  els.refreshStatusBtn.addEventListener("click", async () => {
    els.chooserBanner.hidden = true;
    await refreshChooserStatus({ scheduleNext: true });
  });

  els.wakeVmBtn.addEventListener("click", async () => {
    els.wakeVmBtn.disabled = true;
    els.chooserBanner.hidden = true;
    try {
      await requestWake();
      announce("Starting VM.");
      await refreshChooserStatus({ scheduleNext: true });
    } catch (err) {
      els.chooserBanner.className = "banner banner--error";
      els.chooserBanner.textContent = err.message;
      els.chooserBanner.hidden = false;
    } finally {
      els.wakeVmBtn.disabled = false;
    }
  });

  els.signoutBtn.addEventListener("click", async () => {
    stopPolling();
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
        document.title = state.publicConfig.hub_title;
        els.signinTitle.textContent = state.publicConfig.hub_title;
        els.hubTitle.textContent = state.publicConfig.hub_title;
      }
    } catch {
      // Keep default title
    }

    try {
      const meResp = await apiFetch("/api/me", { cache: "no-store" });
      if (meResp.ok) {
        state.session = await meResp.json();
        await routeAuthenticatedUser();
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
