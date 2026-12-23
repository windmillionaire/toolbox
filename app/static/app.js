import { formatDateRange, formatPlainDate } from "/static/dates.js";
import { renderMarkdown } from "/static/markdown.js";
import { invalidateMapSize } from "/static/map_view.js";
import { renderStageBoard } from "/static/boards.js";
import { renderScheduleStage } from "/static/schedule.js";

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
  pendingAttachments: [],
  eventSource: null,
  liveTurnId: "",
  streamingTurns: new Map(), // turn_id -> { el, textEl, stepsEl, buffer, steps }
  completedTurnIds: new Set(),
};

// DOM references
const authView = document.getElementById("auth-view");
const appShell = document.getElementById("app-shell");
const authError = document.getElementById("auth-error");
const googleSlot = document.getElementById("google-signin-slot");

const activeTripTitleEl = document.getElementById("active-trip-title");
const stageBar = document.getElementById("stage-bar");
const mobileStageBar = document.getElementById("mobile-stage-bar");
const offlinePlanLink = document.getElementById("offline-plan-link");
const mobileOfflinePlanLink = document.getElementById("mobile-offline-plan-link");
const adminUsageBtn = document.getElementById("admin-usage-btn");
const mobileUsageBtn = document.getElementById("mobile-usage-btn");
const userBadge = document.getElementById("user-badge");
const mobileUserBadge = document.getElementById("mobile-user-badge");

const sidebar = document.getElementById("sidebar");
const drawerScrim = document.getElementById("drawer-scrim");
const newTripBtn = document.getElementById("new-trip-btn");
const emptyNewTripBtn = document.getElementById("empty-new-trip-btn");
const tripListEl = document.getElementById("trip-list");
const sidebarActiveGroup = document.getElementById("sidebar-active-trip-group");
const sidebarTripName = document.getElementById("sidebar-active-trip-name");
const sidebarTripMeta = document.getElementById("sidebar-trip-meta");
const sidebarParticipants = document.getElementById("sidebar-participants");
const editTripBtn = document.getElementById("edit-trip-btn");
const deleteTripBtn = document.getElementById("delete-trip-btn");
const sidebarArtifactList = document.getElementById("sidebar-artifact-list");
const uploadListEl = document.getElementById("upload-list");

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
const boardExpandBtn = document.getElementById("board-expand-btn");
const boardEmpty = document.getElementById("board-empty");
const pendingUpdatesHost = document.getElementById("pending-updates-host");
const boardContent = document.getElementById("board-content");
const workspaceEl = document.querySelector(".workspace");
const toastEl = document.getElementById("app-toast");

let toastTimer = null;
function showToast(msg) {
  toastEl.textContent = msg;
  toastEl.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    toastEl.hidden = true;
  }, 3200);
}

// Safari fallback for <dialog closedby="any">
function installDialogLightDismissFallback() {
  if ("closedBy" in HTMLDialogElement.prototype) return;
  for (const dialog of document.querySelectorAll('dialog[closedby="any"]')) {
    dialog.addEventListener("click", (event) => {
      if (event.target !== dialog) return;
      const rect = dialog.getBoundingClientRect();
      const inside =
        rect.top <= event.clientY &&
        event.clientY <= rect.top + rect.height &&
        rect.left <= event.clientX &&
        event.clientX <= rect.left + rect.width;
      if (!inside) dialog.close("cancel");
    });
  }
}

async function apiFetch(url, options = {}) {
  const headers = new Headers(options.headers || {});
  headers.set("X-Requested-With", "TravelPlanner");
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

function showAuthView(message = "") {
  closeEventSource();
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
  try {
    await apiJson("/api/auth/logout", { method: "POST" });
  } catch {
    // ignore
  }
  // Clear cached private trip plans from Service Worker & localStorage on sign-out
  try {
    localStorage.removeItem("travel_offline_saved_trips_v1");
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
  modelSelect.replaceChildren(new Option("Auto (by task)", ""));
  for (const m of state.me?.available_models || []) {
    modelSelect.append(new Option(m.label, m.id));
  }
}

function modelLabelFor(modelId) {
  if (!modelId) return "";
  const hit = (state.me?.available_models || []).find((m) => m.id === modelId);
  return hit ? hit.label : modelId;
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
  adminUsageBtn.hidden = !isAdmin;
  mobileUsageBtn.hidden = !isAdmin;
  newTripBtn.hidden = !isAdmin;
  emptyNewTripBtn.hidden = !isAdmin;
  editTripBtn.hidden = !isAdmin;
  deleteTripBtn.hidden = !isAdmin;
  if (!isAdmin) {
    emptyStateCopy.textContent = "Trips your admin invites you to will appear in the sidebar. Select one to explore, chat, comment, and approve options together.";
  }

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

  const targetId = selectId || state.activeTripId || state.trips[0]?.id || "";
  if (targetId && state.trips.some((t) => t.id === targetId)) {
    await selectTrip(targetId);
  } else {
    state.activeTripId = "";
    state.tripDetail = null;
    closeEventSource();
    renderActiveTrip();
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
    const legsTxt = (t.legs_preview || []).map((l) => l.name).filter(Boolean).join(" → ");
    const sub = document.createElement("span");
    sub.className = "trip-item-sub";
    sub.textContent = legsTxt || `Stage: ${t.current_stage}`;
    btn.append(title, sub);
    btn.addEventListener("click", () => {
      closeDrawer();
      selectTrip(t.id);
    });
    li.append(btn);
    tripListEl.append(li);
  }
}

async function selectTrip(tripId) {
  state.activeTripId = tripId;
  state.pendingAttachments = [];
  state.streamingTurns.clear();
  state.completedTurnIds.clear();
  renderTripList();
  try {
    state.tripDetail = await apiJson(`/api/trips/${encodeURIComponent(tripId)}`);
  } catch (err) {
    showToast(err.message);
    return;
  }
  state.activeStage = state.tripDetail.trip.current_stage || "destinations";
  state.activeArtifactId = "";
  state.viewMode = "list";
  state.scheduleSubTab = "timeline";

  connectEventSource(tripId);
  renderActiveTrip();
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
  if (bundle.legs) state.tripDetail.legs = bundle.legs;
  if (bundle.decisions) state.tripDetail.decisions = bundle.decisions;
  if (bundle.schedule_items) state.tripDetail.schedule_items = bundle.schedule_items;
  if (bundle.days) state.tripDetail.days = bundle.days;
  if (bundle.ideas_pool) state.tripDetail.ideas_pool = bundle.ideas_pool;
  if (bundle.cost_rollup) state.tripDetail.cost_rollup = bundle.cost_rollup;
  renderStageBar();
  renderBoardPane();
}

function setBoardExpanded(expanded) {
  appShell.classList.toggle("board-expanded", expanded);
  boardExpandBtn.textContent = expanded ? "Split view" : "Expand";
  boardExpandBtn.setAttribute("aria-pressed", String(expanded));
  invalidateMapSize();
}

function renderActiveTrip() {
  const detail = state.tripDetail;
  if (!detail) {
    setBoardExpanded(false);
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
    mobileOfflinePlanLink.href = "/plan";
    return;
  }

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
  mobileOfflinePlanLink.href = planUrl;

  modelSelect.value = detail.trip.model || "";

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
      pill.className = "tag-chip";
      pill.textContent = "Waiting for admin approval";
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

function renderTripHeaderAndSidebar() {
  const trip = state.tripDetail?.trip;
  if (!trip) return;
  activeTripTitleEl.textContent = trip.title;
  sidebarTripName.textContent = trip.title;
  sidebarTripMeta.textContent = [trip.home_origin ? `From ${trip.home_origin}` : "", trip.budget_notes].filter(Boolean).join(" · ");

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
    });
    li.append(btn);
    sidebarArtifactList.append(li);
  }
}

function renderUploads() {
  uploadListEl.replaceChildren();
  const uploads = state.tripDetail?.uploads || [];
  if (!uploads.length) {
    const li = document.createElement("li");
    li.className = "muted-small";
    li.textContent = "No files uploaded";
    uploadListEl.append(li);
    return;
  }
  for (const u of uploads) {
    const li = document.createElement("li");
    li.className = "upload-row";
    const a = document.createElement("a");
    a.className = "upload-name";
    a.href = `/api/trips/${encodeURIComponent(state.activeTripId)}/uploads/${encodeURIComponent(u.filename)}`;
    a.target = "_blank";
    a.textContent = u.original_name || u.filename;
    a.title = `${u.original_name} (${Math.round(u.size_bytes / 1024)} KB)`;

    const offlineBtn = document.createElement("button");
    offlineBtn.type = "button";
    offlineBtn.className = "text-btn";
    offlineBtn.textContent = u.offline_include ? "Offline ✓" : "Offline";
    offlineBtn.title = "Include this file in offline /plan cache";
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
    delBtn.addEventListener("click", async () => {
      try {
        await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/uploads/${encodeURIComponent(u.id)}`, {
          method: "DELETE",
        });
      } catch (err) {
        showToast(err.message);
      }
    });

    li.append(a, offlineBtn, delBtn);
    uploadListEl.append(li);
  }
}

function renderTurns() {
  turnListEl.replaceChildren();
  state.streamingTurns.clear();
  const turns = state.tripDetail?.turns || [];
  starterCards.hidden = turns.length > 0;
  mobileChatCount.textContent = String(turns.length);
  mobileChatCount.hidden = turns.length === 0;

  for (const t of turns) {
    const elNode = createTurnElement(t);
    turnListEl.append(elNode);
    if (t.status === "RUNNING") {
      state.streamingTurns.set(t.id, {
        el: elNode,
        mdEl: elNode.querySelector(".md-body"),
        stepsDetails: elNode.querySelector(".steps-details"),
        stepsSummary: elNode.querySelector(".steps-details summary"),
        stepsList: elNode.querySelector(".step-list"),
        buffer: t.response_md || "",
        steps: [...(t.steps || [])],
      });
    }
  }
  chatScroll.scrollTop = chatScroll.scrollHeight;
}

function createTurnElement(turn) {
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
  wrap.append(userBubble);

  const asst = document.createElement("div");
  asst.className = "msg-assistant";

  const stepsWrap = document.createElement("details");
  stepsWrap.className = "steps-details";
  stepsWrap.hidden = !(turn.steps && turn.steps.length);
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
  if (turn.response_md) {
    renderMarkdown(mdWrap, turn.response_md);
  } else if (turn.error) {
    mdWrap.textContent = `Error: ${turn.error}`;
  } else if (turn.status === "RUNNING") {
    mdWrap.textContent = "Researching…";
  }

  asst.append(stepsWrap, mdWrap);
  if (turn.model && turn.status !== "RUNNING") {
    const foot = document.createElement("div");
    foot.className = "muted-small";
    foot.style.marginTop = "0.45rem";
    const dur = turn.duration_seconds ? ` · ${turn.duration_seconds}s` : "";
    foot.textContent = `${modelLabelFor(turn.model)}${dur}`;
    asst.append(foot);
  }
  wrap.append(asst);
  return wrap;
}

function updateRunningState(activeTurn) {
  const running = Boolean(activeTurn);
  sendBtn.disabled = running;
  stopBtn.hidden = !running;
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
  const elNode = createTurnElement(turnStub);
  turnListEl.append(elNode);
  chatScroll.scrollTop = chatScroll.scrollHeight;

  state.streamingTurns.set(payload.turn_id, {
    el: elNode,
    mdEl: elNode.querySelector(".md-body"),
    stepsDetails: elNode.querySelector(".steps-details"),
    stepsSummary: elNode.querySelector(".steps-details summary"),
    stepsList: elNode.querySelector(".step-list"),
    buffer: "",
    steps: [],
  });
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
  rec.buffer += payload.text || "";
  renderMarkdown(rec.mdEl, rec.buffer);
  chatScroll.scrollTop = chatScroll.scrollHeight;
}

function handleTurnStep(payload) {
  const rec = state.streamingTurns.get(payload.turn_id);
  if (!rec || !payload.step) return;
  const s = payload.step;
  const idx = rec.steps.findIndex((x) => x.index === s.index);
  if (idx >= 0) rec.steps[idx] = s;
  else rec.steps.push(s);
  rec.stepsDetails.hidden = false;
  rec.stepsSummary.textContent = `Research steps (${rec.steps.length})`;
  rec.stepsList.replaceChildren();
  for (const st of rec.steps) {
    const li = document.createElement("li");
    li.className = "step-row";
    li.textContent = `${st.tool}${st.detail ? `: ${st.detail}` : ""}`;
    rec.stepsList.append(li);
  }
}

function handleTurnDone(payload) {
  if (state.completedTurnIds.has(payload.turn_id)) return;
  state.completedTurnIds.add(payload.turn_id);

  const rec = state.streamingTurns.get(payload.turn_id);
  if (rec) {
    if (payload.response) renderMarkdown(rec.mdEl, payload.response);
    else if (payload.error) rec.mdEl.textContent = `Error: ${payload.error}`;
    state.streamingTurns.delete(payload.turn_id);
  }
  if (state.liveTurnId === payload.turn_id) state.liveTurnId = "";

  if (state.tripDetail) {
    const t = state.tripDetail.turns.find((x) => x.id === payload.turn_id);
    if (t) {
      t.status = payload.status;
      t.response_md = payload.response || "";
      t.error = payload.error || "";
      t.steps = payload.steps || [];
      if (payload.model) t.model = payload.model;
      if (payload.duration_seconds) t.duration_seconds = payload.duration_seconds;
      renderTurns();
    } else {
      renderTurns();
    }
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
      }
    }
  }
  updateRunningState(null);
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
      state.streamingTurns.delete(state.liveTurnId);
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
  for (const fname of state.pendingAttachments) {
    const chip = document.createElement("span");
    chip.className = "mini-chip";
    chip.textContent = `📎 ${fname} `;
    const rm = document.createElement("button");
    rm.type = "button";
    rm.className = "text-btn";
    rm.textContent = "✕";
    rm.addEventListener("click", () => {
      state.pendingAttachments = state.pendingAttachments.filter((f) => f !== fname);
      renderPendingAttachments();
    });
    chip.append(rm);
    pendingAttachEl.append(chip);
  }
}

async function handleFileUpload(fileList) {
  if (!state.activeTripId || !fileList?.length) return;
  const form = new FormData();
  for (const f of fileList) form.append("files", f);
  uploadStatus.textContent = "Uploading…";
  try {
    const res = await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/uploads`, {
      method: "POST",
      body: form,
    });
    for (const u of res.uploads || []) {
      if (!state.pendingAttachments.includes(u.filename)) state.pendingAttachments.push(u.filename);
    }
    renderPendingAttachments();
    uploadStatus.textContent = `Uploaded ${(res.uploads || []).length} file(s)`;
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
  },
  toggleViewMode(mode) {
    state.viewMode = mode;
    renderBoardPane();
  },
  setScheduleSubTab(tab, artId = "") {
    state.scheduleSubTab = tab;
    if (artId) state.activeArtifactId = artId;
    renderBoardPane();
  },
  openGenerateArtifact({ stage = state.activeStage, templateType = "", artifact = null } = {}) {
    openArtifactDialog({ stage, templateType, artifact });
  },
  openManualOptionDialog(artifact) {
    openManualOptionDialog(artifact);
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
    if (!confirm("Delete this board and its comments?")) return;
    try {
      await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/artifacts/${encodeURIComponent(artifactId)}`, {
        method: "DELETE",
      });
      state.tripDetail.artifacts = state.tripDetail.artifacts.filter((a) => a.id !== artifactId);
      if (state.activeArtifactId === artifactId) state.activeArtifactId = "";
      renderSidebarArtifacts();
      renderBoardPane();
    } catch (err) {
      showToast(err.message);
    }
  },
  async deleteDecision(decisionId) {
    if (!confirm("Unlock and remove this saved decision?")) return;
    try {
      const bundle = await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/decisions/${encodeURIComponent(decisionId)}`, {
        method: "DELETE",
      });
      applyScheduleBundle(bundle);
    } catch (err) {
      showToast(err.message);
    }
  },
  async toggleChecklistItem(artifact, groupId, itemId, checked) {
    const nextData = structuredClone(artifact.data);
    for (const grp of nextData.groups || []) {
      if (grp.id === groupId) {
        for (const it of grp.items || []) {
          if (it.id === itemId) it.checked = checked;
        }
      }
    }
    try {
      const res = await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/artifacts/${encodeURIComponent(artifact.id)}`, {
        method: "PATCH",
        body: JSON.stringify({ data: nextData }),
      });
      const idx = state.tripDetail.artifacts.findIndex((a) => a.id === artifact.id);
      if (idx >= 0) state.tripDetail.artifacts[idx] = res.artifact;
      renderBoardPane();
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
      showToast(`Added ${bundle.added_count} item(s) to schedule.`);
    } catch (err) {
      showToast(err.message);
    }
  },
  async shiftTripStartDate(startDate) {
    try {
      const bundle = await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/legs/shift-dates`, {
        method: "POST",
        body: JSON.stringify({ start_date: startDate }),
      });
      applyScheduleBundle(bundle);
      showToast("Updated trip leg dates.");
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
  async deleteScheduleItem(itemId) {
    try {
      const bundle = await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/schedule/items/${encodeURIComponent(itemId)}`, {
        method: "DELETE",
      });
      applyScheduleBundle(bundle);
    } catch (err) {
      showToast(err.message);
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
    days: detail.days || [],
    ideasPool: detail.ideas_pool || [],
    costRollup: detail.cost_rollup || {},
    activeArtifactId: state.activeArtifactId,
    viewMode: state.viewMode,
    scheduleSubTab: state.scheduleSubTab,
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
      const wakeHint = BOOT.wakeOrigin ? `${BOOT.wakeOrigin}/admin` : "your Wake Hub admin";
      p.textContent = `No non-admin members in the app allowlist yet (manage members at ${wakeHint}).`;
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
  if (tripDialog.returnValue !== "save") return;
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
}
artTemplateSelect.addEventListener("change", updateArtTemplateMeta);

artifactDialog.addEventListener("close", async () => {
  if (artifactDialog.returnValue !== "generate" || !state.activeTripId) return;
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

// Manual Add Option Dialog
const optionDialog = document.getElementById("option-dialog");
let optionTargetArtifact = null;

function openManualOptionDialog(artifact) {
  optionTargetArtifact = artifact;
  document.getElementById("option-dialog-title").textContent = `Add Option to "${artifact.title}"`;
  document.getElementById("opt-name-input").value = "";
  document.getElementById("opt-sub-input").value = "";
  document.getElementById("opt-price-input").value = "";
  document.getElementById("opt-url-input").value = "";
  document.getElementById("opt-notes-input").value = "";
  optionDialog.showModal();
}

optionDialog.addEventListener("close", async () => {
  if (optionDialog.returnValue !== "save" || !optionTargetArtifact) return;
  const art = optionTargetArtifact;
  const name = document.getElementById("opt-name-input").value.trim();
  if (!name) return;
  const sub = document.getElementById("opt-sub-input").value.trim();
  const priceRaw = document.getElementById("opt-price-input").value;
  const price = priceRaw ? Number(priceRaw) : null;
  const url = document.getElementById("opt-url-input").value.trim();
  const notes = document.getElementById("opt-notes-input").value.trim();

  const nextData = structuredClone(art.data || {});
  const id = `manual-${Date.now().toString(36)}`;
  const tpl = art.template_type;

  if (tpl === "prep_checklist") {
    nextData.groups = nextData.groups || [{ id: "grp-custom", name: "Added Items", items: [] }];
    nextData.groups[0].items.push({ id, text: name, due_timing: sub, checked: false, notes, link: url });
  } else {
    nextData.options = nextData.options || [];
    if (tpl === "destination_comparison") {
      nextData.options.push({ id, name, country: sub, tagline: notes, estimated_budget_pp: price ? `$${price}` : "", links: url ? [{ label: "Link", url }] : [] });
    } else if (tpl === "route_options") {
      nextData.options.push({ id, title: name, pacing: sub, summary: notes, legs: [] });
    } else if (tpl === "flight_transit_matrix") {
      nextData.options.push({ id, route_label: name, carrier: sub, estimated_price: price, booking_url: url, notes });
    } else if (tpl === "stay_comparison") {
      nextData.options.push({ id, name, neighborhood: sub, nightly_rate: price, booking_url: url, notes });
    } else {
      nextData.options.push({ id, name, neighborhood: sub, estimated_cost: price, booking_url: url, why_go: notes });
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
    showToast("Option added.");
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

function openDecisionDialog({ stage = state.activeStage, artifact = null, option = null, decision = null } = {}) {
  decisionCtx = { stage: decision?.stage || stage, artifact, option, decision };
  document.getElementById("decision-dialog-title").textContent = decision ? "Edit Saved Decision" : "Save Trip Decision";

  const legSel = document.getElementById("dec-leg-select");
  legSel.replaceChildren(new Option("Trip-wide", ""));
  for (const l of state.tripDetail?.legs || []) {
    legSel.append(new Option(l.name, l.id));
  }

  const title = decision?.title || option?.name || option?.title || option?.route_label || "";
  const summary = decision?.summary || option?.tagline || option?.summary || option?.neighborhood || option?.carrier || "";
  document.getElementById("dec-title-input").value = title;
  document.getElementById("dec-summary-input").value = summary;
  legSel.value = decision?.leg_id || artifact?.leg_id || "";
  document.getElementById("dec-status-select").value = decision?.booking_status || "decided";
  document.getElementById("dec-conf-input").value = decision?.confirmation_code || "";
  document.getElementById("dec-cost-input").value =
    decision?.estimated_cost ?? option?.total_estimate ?? option?.estimated_price ?? option?.nightly_rate ?? "";
  document.getElementById("dec-url-input").value = decision?.booking_url || option?.booking_url || "";
  fillAttachmentSelect(document.getElementById("dec-attach-select"), decision?.attachment_filename || "");

  const canApplyLegs = !decision && decisionCtx.stage === "destinations" && artifact && ["destination_comparison", "route_options"].includes(artifact.template_type);
  document.getElementById("dec-apply-legs-box").hidden = !canApplyLegs;
  document.getElementById("dec-apply-legs-check").checked = canApplyLegs;
  document.getElementById("dec-start-date-input").value = "";

  decisionDialog.showModal();
}

decisionDialog.addEventListener("close", async () => {
  if (decisionDialog.returnValue !== "save" || !state.activeTripId) return;
  const costVal = document.getElementById("dec-cost-input").value;
  const base = {
    title: document.getElementById("dec-title-input").value.trim(),
    summary: document.getElementById("dec-summary-input").value.trim(),
    leg_id: document.getElementById("dec-leg-select").value,
    booking_status: document.getElementById("dec-status-select").value,
    confirmation_code: document.getElementById("dec-conf-input").value.trim(),
    estimated_cost: costVal !== "" ? Number(costVal) : null,
    booking_url: document.getElementById("dec-url-input").value.trim(),
    attachment_filename: document.getElementById("dec-attach-select").value,
  };
  try {
    let bundle;
    if (decisionCtx.decision) {
      bundle = await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/decisions/${encodeURIComponent(decisionCtx.decision.id)}`, {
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
          apply_legs: !document.getElementById("dec-apply-legs-box").hidden && document.getElementById("dec-apply-legs-check").checked,
          trip_start_date: document.getElementById("dec-start-date-input").value,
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
let editingLeg = null;

function openLegDialog(leg) {
  editingLeg = leg;
  document.getElementById("leg-dialog-title").textContent = leg ? `Edit Stop: ${leg.name}` : "Add Trip Stop / Leg";
  document.getElementById("leg-name-input").value = leg?.name || "";
  document.getElementById("leg-country-input").value = leg?.country || "";
  document.getElementById("leg-start-input").value = leg?.start_date || "";
  document.getElementById("leg-end-input").value = leg?.end_date || "";
  document.getElementById("leg-nights-input").value = leg?.nights ?? 3;
  document.getElementById("leg-notes-input").value = leg?.notes || "";
  legDialog.showModal();
}

legDialog.addEventListener("close", async () => {
  if (legDialog.returnValue !== "save" || !state.activeTripId) return;
  const payload = {
    name: document.getElementById("leg-name-input").value.trim(),
    country: document.getElementById("leg-country-input").value.trim(),
    start_date: document.getElementById("leg-start-input").value,
    end_date: document.getElementById("leg-end-input").value,
    nights: Number(document.getElementById("leg-nights-input").value || 0),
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

function openScheduleDialog(itemOrDefaults = null) {
  const isExisting = Boolean(itemOrDefaults?.id);
  editingScheduleItem = isExisting ? itemOrDefaults : null;
  scheduleSeedMeta = itemOrDefaults || {};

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
    const match = (state.tripDetail?.days || []).find((d) => d.day_date === scheduleSeedMeta.day_date);
    if (match) selectedDay = `date:${match.day_date}:${match.leg_id || ""}`;
  } else if (scheduleSeedMeta.day_index !== null && scheduleSeedMeta.day_index !== undefined) {
    const match = (state.tripDetail?.days || []).find((d) => d.day_index === scheduleSeedMeta.day_index);
    if (match) selectedDay = match.day_date ? `date:${match.day_date}:${match.leg_id || ""}` : `idx:${match.day_index}:${match.leg_id || ""}`;
  }
  daySel.value = selectedDay;

  document.getElementById("sched-title-input").value = scheduleSeedMeta.title || "";
  document.getElementById("sched-slot-select").value = scheduleSeedMeta.time_slot || "anytime";
  document.getElementById("sched-start-input").value = scheduleSeedMeta.start_time || "";
  document.getElementById("sched-category-select").value = scheduleSeedMeta.category || "sight";
  document.getElementById("sched-status-select").value = scheduleSeedMeta.booking_status || "idea";
  document.getElementById("sched-loc-input").value = scheduleSeedMeta.location_name || "";
  document.getElementById("sched-addr-input").value = scheduleSeedMeta.address || "";
  document.getElementById("sched-conf-input").value = scheduleSeedMeta.confirmation_code || "";
  document.getElementById("sched-cost-input").value = scheduleSeedMeta.estimated_cost ?? "";
  document.getElementById("sched-url-input").value = scheduleSeedMeta.booking_url || "";
  document.getElementById("sched-notes-input").value = scheduleSeedMeta.notes || "";
  fillAttachmentSelect(document.getElementById("sched-attach-select"), scheduleSeedMeta.attachment_filename || "");

  scheduleDialog.showModal();
}

scheduleDialog.addEventListener("close", async () => {
  if (scheduleDialog.returnValue !== "save" || !state.activeTripId) return;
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
    category: document.getElementById("sched-category-select").value,
    booking_status: document.getElementById("sched-status-select").value,
    location_name: document.getElementById("sched-loc-input").value.trim(),
    address: document.getElementById("sched-addr-input").value.trim(),
    confirmation_code: document.getElementById("sched-conf-input").value.trim(),
    estimated_cost: costRaw !== "" ? Number(costRaw) : null,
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
    showToast("Schedule updated.");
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
    note.textContent = summaryParts.length
      ? `${summaryParts.join(" · ")} (Manage limits at Wake Hub Admin)`
      : "No monthly API caps set (manage limits at Wake Hub Admin).";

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

// Mobile Drawer & Tabs
function openDrawer() {
  sidebar.classList.add("open");
  drawerScrim.hidden = false;
  document.getElementById("drawer-toggle").setAttribute("aria-expanded", "true");
}
function closeDrawer() {
  sidebar.classList.remove("open");
  drawerScrim.hidden = true;
  document.getElementById("drawer-toggle").setAttribute("aria-expanded", "false");
}
function setMobilePanel(panel) {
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
adminUsageBtn.addEventListener("click", openUsageDialog);
mobileUsageBtn.addEventListener("click", () => { closeDrawer(); openUsageDialog(); });

newTripBtn.addEventListener("click", () => { closeDrawer(); openTripDialog(null); });
emptyNewTripBtn.addEventListener("click", () => openTripDialog(null));
editTripBtn.addEventListener("click", () => { closeDrawer(); openTripDialog(state.tripDetail?.trip); });
deleteTripBtn.addEventListener("click", async () => {
  if (!state.activeTripId || !confirm("Delete this trip and all its boards, chats, and files?")) return;
  try {
    await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}`, { method: "DELETE" });
    state.activeTripId = "";
    await loadTrips();
    showToast("Trip deleted.");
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

// IME-safe Enter-to-submit on chat composer
promptInput.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    if (event.isComposing || event.keyCode === 229) return;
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

document.getElementById("drawer-toggle").addEventListener("click", openDrawer);
document.getElementById("drawer-close").addEventListener("click", closeDrawer);
drawerScrim.addEventListener("click", closeDrawer);
for (const btn of document.querySelectorAll(".mobile-tabs .tab-btn")) {
  btn.addEventListener("click", () => setMobilePanel(btn.dataset.mobilePanel));
}

boardExpandBtn.addEventListener("click", () => {
  setBoardExpanded(!appShell.classList.contains("board-expanded"));
});

window.addEventListener("keydown", (event) => {
  if (event.key !== "Escape" || document.querySelector("dialog[open]")) return;
  if (sidebar.classList.contains("open")) {
    closeDrawer();
  } else if (appShell.classList.contains("board-expanded")) {
    setBoardExpanded(false);
  }
});

installDialogLightDismissFallback();
bootstrapApp();
