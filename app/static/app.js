import { renderMarkdown } from "/static/markdown.js";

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
  artifactToken: "",
  artifactOrigin: boot.artifactOrigin || "",
  activePreviewPath: "",
  artifactContext: "",
  pendingAttachments: [],
  streaming: false,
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
  drawerToggle: $("drawer-toggle"),
  drawerClose: $("drawer-close"),
  drawerScrim: $("drawer-scrim"),
  activeTopicTitle: $("active-topic-title"),
  userBadge: $("user-badge"),
  mobileUserBadge: $("mobile-user-badge"),
  adminUsageBtn: $("admin-usage-btn"),
  mobileUsageBtn: $("mobile-usage-btn"),
  logoutBtn: $("logout-btn"),
  mobileLogoutBtn: $("mobile-logout-btn"),
  newTopicBtn: $("new-topic-btn"),
  mobileNewTopicBtn: $("mobile-new-topic-btn"),
  emptyNewTopicBtn: $("empty-new-topic-btn"),
  topicList: $("topic-list"),
  sidebarActiveTopicGroup: $("sidebar-active-topic-group"),
  sidebarActiveTopicName: $("sidebar-active-topic-name"),
  sidebarTestsSection: $("sidebar-tests-section"),
  sidebarTestList: $("sidebar-test-list"),
  newTestBtn: $("new-test-btn"),
  sidebarArtifactsSection: $("sidebar-artifacts-section"),
  sidebarArtifactList: $("sidebar-artifact-list"),
  sidebarFilesSection: $("sidebar-files-section"),
  sidebarUploadBtn: $("sidebar-upload-btn"),
  uploadList: $("upload-list"),
  topicBar: $("topic-bar"),
  modelSelect: $("model-select"),
  levelSelect: $("level-select"),
  effortSelect: $("effort-select"),
  renameTopicBtn: $("rename-topic-btn"),
  deleteTopicBtn: $("delete-topic-btn"),
  emptyState: $("empty-state"),
  chatScroll: $("chat-scroll"),
  starterCards: $("starter-cards"),
  turnList: $("turn-list"),
  composer: $("composer"),
  pendingAttachments: $("pending-attachments"),
  promptInput: $("prompt-input"),
  cameraBtn: $("camera-btn"),
  attachBtn: $("attach-btn"),
  cameraInput: $("camera-input"),
  fileInput: $("file-input"),
  uploadStatus: $("upload-status"),
  sendBtn: $("send-btn"),
  stopBtn: $("stop-btn"),
  artifactTabs: $("artifact-tabs"),
  artifactExpandBtn: $("artifact-expand-btn"),
  artifactReloadBtn: $("artifact-reload-btn"),
  studioToast: $("studio-toast"),
  artifactEmpty: $("artifact-empty"),
  artifactFrame: $("artifact-frame"),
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
  usageTableWrap: $("usage-table-wrap"),
};

if (!("closedBy" in HTMLDialogElement.prototype)) {
  const outside = (e, dialog) => {
    const r = dialog.getBoundingClientRect();
    return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
  };
  for (const dialog of document.querySelectorAll('dialog[closedby="any"]')) {
    let pressedOutside = false;
    dialog.addEventListener("pointerdown", (e) => { pressedOutside = outside(e, dialog); });
    dialog.addEventListener("pointerup", (e) => { if (pressedOutside && outside(e, dialog)) dialog.close(); });
  }
}

async function api(path, options = {}) {
  const headers = { "X-Requested-With": "StudyStudio", ...(options.headers || {}) };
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

function previewUrl(relPath, cacheBust = "") {
  if (!state.artifactToken || !relPath) return "";
  const base = `${state.artifactOrigin}/p/${encodeURIComponent(state.artifactToken)}/${relPath}`;
  return cacheBust ? `${base}?v=${encodeURIComponent(String(cacheBust))}` : base;
}

function setMobileView(panel) {
  els.workspace.dataset.mobileView = panel;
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

function updateComposerPlaceholder() {
  if (!state.activeTopic) {
    els.promptInput.placeholder = "Ask a question, paste an image, or request a study helper…";
    return;
  }
  const raw = (state.activeTopic.title || "this topic").trim();
  const shortTitle = raw.length > 28 ? `${raw.slice(0, 27)}…` : raw;
  els.promptInput.placeholder = state.turns.length > 0
    ? `Reply in "${shortTitle}"…`
    : `Ask in "${shortTitle}" — question, photo, or study tool…`;
}

function setDrawerOpen(open) {
  const wasOpen = els.sidebar.classList.contains("open");
  els.sidebar.classList.toggle("open", open);
  els.drawerScrim.hidden = !open;
  els.drawerToggle.setAttribute("aria-expanded", String(open));
  if (!open && wasOpen) {
    els.drawerToggle.focus();
  }
}

function showAuthView(errorMsg = "") {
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
    els.googleSlot.replaceChildren();
    window.google.accounts.id.renderButton(els.googleSlot, {
      theme: "outline",
      size: "large",
      width: 280,
    });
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
  if (!confirm(`Delete topic "${title || "this topic"}" and its files?`)) return;
  await api(`/api/topics/${topicId}`, { method: "DELETE" });
  const deletedActive = topicId === state.activeTopicId;
  if (deletedActive) {
    state.activeTopicId = null;
    state.activeTopic = null;
  }
  const list = await api("/api/topics");
  state.topics = list.topics;
  renderTopicList();
  if (deletedActive) {
    if (state.topics.length > 0) {
      await selectTopic(state.topics[0].id);
    } else {
      els.emptyState.hidden = false;
      els.topicBar.hidden = true;
      els.chatScroll.hidden = true;
      els.composer.hidden = true;
      els.sidebarActiveTopicGroup.hidden = true;
      els.sidebarActiveTopicName.textContent = "";
      state.artifacts = [];
      state.uploads = [];
      state.activePreviewPath = "";
      state.artifactContext = "";
      els.activeTopicTitle.textContent = "";
      document.title = "Study Studio";
      els.appShell.classList.remove("has-active-topic");
      updateComposerPlaceholder();
      renderArtifacts();
      renderUploads();
    }
  }
}

function renderTopicList() {
  els.topicList.replaceChildren();
  const total = state.topics.length;
  let visible = state.showAllTopics ? state.topics : state.topics.slice(0, VISIBLE_TOPICS_LIMIT);
  if (!state.showAllTopics && state.activeTopicId && !visible.some((t) => t.id === state.activeTopicId)) {
    const active = state.topics.find((t) => t.id === state.activeTopicId);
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

    btn.addEventListener("click", () => {
      setDrawerOpen(false);
      setMobileView("chat");
      selectTopic(t.id);
    });

    li.append(btn);
    els.topicList.append(li);
  }

  const hiddenCount = total - visible.length;
  if (hiddenCount > 0 || (state.showAllTopics && total > VISIBLE_TOPICS_LIMIT)) {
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

function renderUploads() {
  els.sidebarActiveTopicGroup.hidden = !state.activeTopicId;
  els.uploadList.replaceChildren();
  els.mobileFilesCount.textContent = String(state.uploads.length);
  els.mobileFilesCount.hidden = state.uploads.length === 0;

  for (const u of state.uploads) {
    const li = document.createElement("li");
    li.className = "upload-row";
    const nameBtn = document.createElement("button");
    nameBtn.type = "button";
    nameBtn.className = "upload-name";
    nameBtn.textContent = u.filename;
    nameBtn.title = `${u.original_name} (${Math.round(u.size_bytes / 1024)} KB)`;
    nameBtn.addEventListener("click", () => {
      openPreview(`uploads/${u.filename}`, u.filename);
      setDrawerOpen(false);
      setMobileView("artifact");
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
    delBtn.addEventListener("click", async () => {
      await api(`/api/topics/${state.activeTopicId}/uploads/${u.id}`, { method: "DELETE" });
      state.uploads = state.uploads.filter((x) => x.id !== u.id);
      state.pendingAttachments = state.pendingAttachments.filter((n) => n !== u.filename);
      renderUploads();
      renderPendingAttachments();
    });

    li.append(nameBtn, attachBtn, delBtn);
    els.uploadList.append(li);
  }
}

function renderPendingAttachments() {
  els.pendingAttachments.replaceChildren();
  els.pendingAttachments.hidden = state.pendingAttachments.length === 0;
  for (const name of state.pendingAttachments) {
    const chip = document.createElement("span");
    chip.className = "file-chip";
    chip.textContent = name;
    const rm = document.createElement("button");
    rm.type = "button";
    rm.className = "upload-del";
    rm.textContent = "✕";
    rm.setAttribute("aria-label", `Remove ${name}`);
    rm.addEventListener("click", () => {
      state.pendingAttachments = state.pendingAttachments.filter((n) => n !== name);
      renderPendingAttachments();
    });
    chip.append(rm);
    els.pendingAttachments.append(chip);
  }
}

function renderArtifacts() {
  els.artifactTabs.replaceChildren();
  els.sidebarActiveTopicGroup.hidden = !state.activeTopicId;
  els.sidebarTestList.replaceChildren();
  els.sidebarArtifactList.replaceChildren();
  els.mobileArtifactCount.textContent = String(state.artifacts.length);
  els.mobileArtifactCount.hidden = state.artifacts.length === 0;

  const practiceTests = state.artifacts.filter((a) => a.kind === "practice-test");
  const otherArtifacts = state.artifacts.filter((a) => a.kind !== "practice-test");

  if (practiceTests.length === 0) {
    const emptyLi = document.createElement("li");
    emptyLi.className = "sidebar-empty-hint";
    emptyLi.textContent = "None yet";
    els.sidebarTestList.append(emptyLi);
  }

  for (const art of practiceTests) {
    const li = document.createElement("li");
    const sideBtn = document.createElement("button");
    sideBtn.type = "button";
    sideBtn.className = "artifact-sidebar-item test-sidebar-item" + (state.activePreviewPath === art.path ? " active" : "");
    sideBtn.dataset.artifactPath = art.path;
    sideBtn.title = art.summary || art.title;

    const row = document.createElement("span");
    row.className = "test-sidebar-row";
    const titleSpan = document.createElement("span");
    titleSpan.className = "test-sidebar-title";
    titleSpan.textContent = art.title;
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

    sideBtn.addEventListener("click", () => {
      openPreview(art.path, art.title, art.updated_at);
      setDrawerOpen(false);
      setMobileView("artifact");
    });
    li.append(sideBtn);
    els.sidebarTestList.append(li);
  }

  if (otherArtifacts.length === 0) {
    const emptyLi = document.createElement("li");
    emptyLi.className = "sidebar-empty-hint";
    emptyLi.textContent = "None yet";
    els.sidebarArtifactList.append(emptyLi);
  }

  for (const art of state.artifacts) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "artifact-tab" + (state.activePreviewPath === art.path ? " active" : "");
    btn.dataset.artifactPath = art.path;
    btn.textContent = art.title;
    btn.title = art.summary || art.title;
    btn.addEventListener("click", () => openPreview(art.path, art.title, art.updated_at));
    els.artifactTabs.append(btn);
  }

  for (const art of otherArtifacts) {
    const li = document.createElement("li");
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
    sideBtn.addEventListener("click", () => {
      openPreview(art.path, art.title, art.updated_at);
      setDrawerOpen(false);
      setMobileView("artifact");
    });
    li.append(sideBtn);
    els.sidebarArtifactList.append(li);
  }

  if (state.artifacts.length > 0 && !state.activePreviewPath) {
    openPreview(state.artifacts[0].path, state.artifacts[0].title, state.artifacts[0].updated_at);
  } else if (!state.activePreviewPath) {
    els.artifactFrame.hidden = true;
    els.artifactEmpty.hidden = false;
    els.artifactExpandBtn.hidden = true;
    els.artifactReloadBtn.hidden = true;
    setArtifactExpanded(false);
  }
}

function openPreview(relPath, label = "", cacheBust = "") {
  state.activePreviewPath = relPath;
  state.artifactContext = "";
  const url = previewUrl(relPath, cacheBust);
  if (!url) return;
  els.artifactEmpty.hidden = true;
  els.artifactFrame.hidden = false;
  els.artifactFrame.src = url;
  els.artifactExpandBtn.hidden = false;
  els.artifactReloadBtn.hidden = false;
  for (const tab of els.artifactTabs.querySelectorAll(".artifact-tab")) {
    tab.classList.toggle("active", tab.dataset.artifactPath === relPath);
  }
  for (const item of els.sidebarArtifactList.querySelectorAll(".artifact-sidebar-item")) {
    item.classList.toggle("active", item.dataset.artifactPath === relPath);
  }
  for (const item of els.sidebarTestList.querySelectorAll(".artifact-sidebar-item")) {
    item.classList.toggle("active", item.dataset.artifactPath === relPath);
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
  wrap.className = "turn-block";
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
      chip.textContent = `📎 ${f}`;
      chip.addEventListener("click", () => {
        openPreview(`uploads/${f}`, f);
        setMobileView("artifact");
      });
      filesRow.append(chip);
    }
    userBubble.append(filesRow);
  }
  if (turn.badgeLabel || turn.fromArtifact) {
    const badge = document.createElement("span");
    badge.className = "bridge-badge";
    badge.textContent = turn.badgeLabel || "From study tool";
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
    renderMarkdown(prose, turn.response_md);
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
  liveLabel.textContent = "Thinking…";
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
  const updateFooter = (t) => {
    const parts = [];
    if (t.duration_seconds) parts.push(`${Number(t.duration_seconds).toFixed(1)}s`);
    const totalTok = (t.input_tokens || 0) + (t.output_tokens || 0);
    if (totalTok) parts.push(`${totalTok.toLocaleString()} tokens`);
    footer.textContent = parts.join(" · ");
    footer.hidden = parts.length === 0;
  };
  updateFooter(turn);
  card.append(footer);

  wrap.append(card);
  return { wrap, promptText, prose, renderSteps, updateFooter, setLiveStatus, collapseSteps };
}

function renderTurns() {
  els.turnList.replaceChildren();
  els.starterCards.hidden = state.turns.length > 0;
  for (const t of state.turns) {
    els.turnList.append(renderTurnElement(t).wrap);
  }
  els.chatScroll.scrollTop = els.chatScroll.scrollHeight;
}

async function selectTopic(topicId) {
  state.activeTopicId = topicId;
  state.activePreviewPath = "";
  state.artifactContext = "";
  state.pendingAttachments = [];
  const data = await api(`/api/topics/${topicId}`);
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
  renderArtifacts();
}

async function uploadFileList(fileList) {
  if (!state.activeTopicId || !fileList || fileList.length === 0) return;
  const fd = new FormData();
  for (const file of fileList) {
    fd.append("files", file, file.name || "photo.jpg");
  }
  els.uploadStatus.textContent = `Uploading ${fileList.length} file(s)…`;
  try {
    const res = await api(`/api/topics/${state.activeTopicId}/uploads`, { method: "POST", body: fd });
    for (const u of res.uploads) {
      state.uploads.unshift(u);
      if (!state.pendingAttachments.includes(u.filename)) {
        state.pendingAttachments.push(u.filename);
      }
    }
    renderUploads();
    renderPendingAttachments();
    els.uploadStatus.textContent = `Attached ${res.uploads.length} file(s).`;
    setTimeout(() => { els.uploadStatus.textContent = ""; }, 3000);
  } catch (err) {
    els.uploadStatus.textContent = err.message;
  }
}

let toastTimer = null;
function showToast(msg) {
  if (!els.studioToast) return;
  els.studioToast.textContent = msg;
  els.studioToast.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { els.studioToast.hidden = true; }, 3200);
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
  if (state.streaming) {
    showToast("Wait for the current response to finish first.");
    return false;
  }

  state.streaming = true;
  els.sendBtn.disabled = true;
  els.stopBtn.hidden = false;
  els.starterCards.hidden = true;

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
      headers: {
        "Content-Type": "application/json",
        "X-Requested-With": "StudyStudio",
      },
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
        renderMarkdown(ui.prose, liveTurn.response_md);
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
          liveTurn.status = payload.status;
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
            renderMarkdown(ui.prose, liveTurn.response_md);
          }
          ui.updateFooter(liveTurn);
          keepTurnTopInView();

          const prevByPath = new Map(state.artifacts.map((a) => [a.path, a.updated_at]));
          state.artifacts = payload.artifacts || [];
          state.artifactToken = payload.artifact_token || state.artifactToken;

          if (payload.open_artifact_path) {
            const targetArt = state.artifacts.find((a) => a.path === payload.open_artifact_path);
            openPreview(
              payload.open_artifact_path,
              targetArt?.title || "",
              targetArt?.updated_at || Date.now(),
            );
            if (doneToast) showToast(doneToast);
          } else if (state.artifacts.length > 0) {
            const newest = state.artifacts[0];
            const activeItem = state.artifacts.find((a) => a.path === state.activePreviewPath);
            if (!state.activePreviewPath || !prevByPath.has(newest.path)) {
              openPreview(newest.path, newest.title, newest.updated_at);
            } else if (activeItem && activeItem.updated_at !== prevByPath.get(state.activePreviewPath)) {
              state.artifactContext = "";
              els.artifactFrame.src = previewUrl(state.activePreviewPath, activeItem.updated_at);
            }
          }
          renderArtifacts();
          state.turns.push(liveTurn);
          updateComposerPlaceholder();
        }
      }
    }
    return true;
  } catch (err) {
    ui.prose.replaceChildren();
    const errP = document.createElement("p");
    errP.className = "error-banner";
    errP.textContent = err.message;
    ui.prose.append(errP);
    return false;
  } finally {
    cancelRenderTimer();
    els.chatScroll.removeEventListener("wheel", disableAutoScroll);
    els.chatScroll.removeEventListener("touchmove", disableAutoScroll);
    stopLiveIndicators();
    state.streaming = false;
    els.sendBtn.disabled = false;
    els.stopBtn.hidden = true;
    const topicsRes = await api("/api/topics");
    state.topics = topicsRes.topics;
    renderTopicList();
  }
}

async function sendPrompt(promptText, opts = {}) {
  if (!state.activeTopicId) return;
  const prompt = promptText.trim();
  if (!prompt) return;
  if (state.streaming) {
    showToast("Wait for the current response to finish first.");
    return;
  }

  const attachments = [...state.pendingAttachments];
  state.pendingAttachments = [];
  renderPendingAttachments();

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
  if (state.streaming) {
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

async function submitPracticeTestFromIframe({ slug, answers = {}, photos = [], retry = false }) {
  if (!state.activeTopicId || !slug) return;
  if (state.streaming) {
    showToast("Wait for the current response to finish first.");
    els.artifactFrame.contentWindow?.postMessage(
      { type: "study-studio:submit-rejected", reason: "Wait for the current response to finish first." },
      "*",
    );
    return;
  }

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
      els.artifactFrame.contentWindow?.postMessage(
        { type: "study-studio:submit-rejected", reason: msg },
        "*",
      );
      return;
    }
  }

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
    if (Array.from(els.levelSelect.options).some((o) => o.value === res.topic.level)) {
      els.levelSelect.value = res.topic.level;
    }
    updateComposerPlaceholder();
    const list = await api("/api/topics");
    state.topics = list.topics;
    renderTopicList();
  } else {
    const res = await api("/api/topics", {
      method: "POST",
      body: JSON.stringify({ title, description, level }),
    });
    state.defaultLevel = res.topic.level || level;
    const list = await api("/api/topics");
    state.topics = list.topics;
    await selectTopic(res.topic.id);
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
  closeDrawer();
  openTopicDialog("rename");
});

els.deleteTopicBtn.addEventListener("click", async () => {
  closeDrawer();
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
  await api(`/api/topics/${state.activeTopicId}`, {
    method: "PATCH",
    body: JSON.stringify({ model: els.modelSelect.value }),
  });
});

els.levelSelect.addEventListener("change", async () => {
  const level = els.levelSelect.value;
  state.defaultLevel = level;
  if (!state.activeTopicId) return;
  const res = await api(`/api/topics/${state.activeTopicId}`, {
    method: "PATCH",
    body: JSON.stringify({ level }),
  });
  state.activeTopic = res.topic;
  const label = els.levelSelect.selectedOptions[0]?.textContent || level;
  showToast(`Level set to ${label}`);
});

els.effortSelect.addEventListener("change", async () => {
  if (!state.activeTopicId) return;
  await api(`/api/topics/${state.activeTopicId}`, {
    method: "PATCH",
    body: JSON.stringify({ effort: els.effortSelect.value }),
  });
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
    event.preventDefault();
    if (event.isComposing || event.keyCode === 229) return;
    els.composer.requestSubmit();
  }
});

els.composer.addEventListener("submit", async (event) => {
  event.preventDefault();
  const text = els.promptInput.value;
  if (!text.trim()) return;
  els.promptInput.value = "";
  await sendPrompt(text);
});

els.stopBtn.addEventListener("click", async () => {
  if (!state.activeTopicId) return;
  await api(`/api/topics/${state.activeTopicId}/cancel`, { method: "POST" });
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
  const files = Array.from(event.clipboardData?.files || []);
  if (files.length > 0) {
    event.preventDefault();
    await uploadFileList(files);
  }
});

els.composer.addEventListener("dragover", (e) => {
  e.preventDefault();
  els.composer.classList.add("drag-over");
});
els.composer.addEventListener("dragleave", () => els.composer.classList.remove("drag-over"));
els.composer.addEventListener("drop", async (e) => {
  e.preventDefault();
  els.composer.classList.remove("drag-over");
  if (e.dataTransfer?.files?.length) {
    await uploadFileList(e.dataTransfer.files);
  }
});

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

window.addEventListener("keydown", (event) => {
  if (event.key !== "Escape" || document.querySelector("dialog[open]")) return;
  if (els.sidebar.classList.contains("open")) {
    setDrawerOpen(false);
  } else if (els.appShell.classList.contains("artifact-expanded")) {
    setArtifactExpanded(false);
  }
});

els.artifactReloadBtn.addEventListener("click", () => {
  if (state.activePreviewPath) {
    state.artifactContext = "";
    els.artifactFrame.src = previewUrl(state.activePreviewPath, Date.now());
  }
});

els.turnList.addEventListener("click", (event) => {
  const btn = event.target.closest(".inline-workspace-link");
  if (!btn) return;
  const relPath = btn.dataset.workspacePath;
  if (!relPath) return;
  const art = state.artifacts.find((a) => a.path === relPath);
  openPreview(relPath, btn.textContent || relPath, art?.updated_at || Date.now());
  setMobileView("artifact");
});

window.addEventListener("message", (event) => {
  if (event.source !== els.artifactFrame.contentWindow) return;
  if (!event.data || typeof event.data !== "object") return;
  if (event.data.type === "study-studio:context") {
    state.artifactContext = String(event.data.summary || "").trim().slice(0, 600);
    return;
  }
  if (event.data.type === "study-studio:new-test") {
    setArtifactExpanded(false);
    openPracticeTestDialog(String(event.data.focus || "").trim().slice(0, 300));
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

els.drawerToggle.addEventListener("click", () => setDrawerOpen(true));
els.drawerClose.addEventListener("click", () => setDrawerOpen(false));
els.drawerScrim.addEventListener("click", () => setDrawerOpen(false));

for (const btn of document.querySelectorAll("[data-mobile-panel]")) {
  btn.addEventListener("click", () => setMobileView(btn.dataset.mobilePanel));
}

async function handleLogout() {
  setDrawerOpen(false);
  await api("/api/auth/logout", { method: "POST" });
  state.user = null;
  window.Sentry?.setUser(null);
  showAuthView();
}

async function openUsageDialog() {
  setDrawerOpen(false);
  els.usageTableWrap.textContent = "Loading monthly usage…";
  if (!els.usageDialog.open) els.usageDialog.showModal();
  try {
    const data = await api("/api/usage/summary");
    const table = document.createElement("table");
    table.innerHTML = "<thead><tr><th>User</th><th>Role</th><th>Turns</th><th>Input</th><th>Output</th><th>Cached</th><th>Est. Cost</th></tr></thead>";
    const tbody = document.createElement("tbody");
    const adminUsesAntigravity = (boot.adminAuthMode || "antigravity") !== "api_key";
    for (const u of data.users) {
      const tr = document.createElement("tr");
      const markAdmin = adminUsesAntigravity && u.role === "admin";
      const costStr = `$${Number(u.estimated_cost_usd || 0).toFixed(2)}${markAdmin ? "*" : ""}`;
      const vals = [
        u.email,
        u.role,
        String(u.turns || 0),
        (u.input_tokens || 0).toLocaleString(),
        (u.output_tokens || 0).toLocaleString(),
        (u.cache_read_tokens || 0).toLocaleString(),
        costStr,
      ];
      for (const val of vals) {
        const td = document.createElement("td");
        td.textContent = val;
        tr.append(td);
      }
      tbody.append(tr);
    }
    table.append(tbody);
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
    limLine.style.margin = "0 0 0.65rem";
    limLine.textContent = limBits.length
      ? `${limBits.join(" · ")} (Manage limits in Wake Hub Admin)`
      : "No monthly API caps set (manage limits in Wake Hub Admin).";
    els.usageTableWrap.replaceChildren(limLine, table, note);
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
els.adminUsageBtn.addEventListener("click", openUsageDialog);
els.mobileUsageBtn.addEventListener("click", openUsageDialog);

els.usageDialog.addEventListener("close", () => { els.usageDialog.returnValue = ""; });

async function bootAuthenticated() {
  const me = await api("/api/me");
  state.user = me.user;
  window.Sentry?.setUser({ id: me.user.id, username: me.user.role });
  state.defaultModel = me.default_model || "";
  state.defaultLevel = me.default_level || "college";
  renderModelOptions(me.available_models, state.defaultModel);
  renderLevelOptions(me.available_levels, state.defaultLevel);
  els.authView.hidden = true;
  els.appShell.hidden = false;
  const badgeText = `${me.user.name} (${me.user.role})`;
  els.userBadge.textContent = badgeText;
  els.mobileUserBadge.textContent = badgeText;
  const isAdmin = me.user.role === "admin";
  els.adminUsageBtn.hidden = !isAdmin;
  els.mobileUsageBtn.hidden = !isAdmin;

  const list = await api("/api/topics");
  state.topics = list.topics;
  renderTopicList();
  if (state.topics.length > 0) {
    await selectTopic(state.topics[0].id);
  } else {
    els.activeTopicTitle.textContent = "";
    els.appShell.classList.remove("has-active-topic");
    updateComposerPlaceholder();
    els.emptyState.hidden = false;
    els.topicBar.hidden = true;
    els.chatScroll.hidden = true;
    els.composer.hidden = true;
  }
}

(async () => {
  try {
    await bootAuthenticated();
  } catch {
    showAuthView();
  }
})();
