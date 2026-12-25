import { renderMarkdown } from "/static/markdown.js?v=4";
import {
  checkServerAwake,
  clearPendingReviews,
  enqueuePendingReview,
  listPendingReviews,
  removePendingReview,
} from "/static/offline_queue.js?v=4";

const $ = (id) => document.getElementById(id);
const darkSchemeMedia = window.matchMedia("(prefers-color-scheme: dark)");
const mobileMedia = window.matchMedia("(max-width: 960px)");

const INTELLIGIBILITY_META = {
  clear_natural: { label: "Clear & Natural", cls: "pill-ok" },
  understood_with_accent: { label: "Understood (Accent)", cls: "pill-accent" },
  needs_effort: { label: "Needs Effort", cls: "pill-warn" },
  likely_misheard: { label: "Likely Misheard", cls: "pill-danger" },
};

const state = {
  config: { google_oauth_client_id: "", dev_bypass_enabled: false },
  user: null,
  profile: null,
  profiles: [],
  presets: [],
  suite: null,
  capabilities: {},
  activeTab: "review",
  advisorOpen: false,
  advisorWidthPx: 480,
  gsiInitialized: false,
  // Review state
  reviewDeckFilter: "",
  reviewQueue: null,
  reviewIndex: 0,
  cardRevealed: false,
  cardShownAt: Date.now(),
  cardSpeakResult: null,
  cardEvalSeq: 0,
  // Watch state
  videos: [],
  suggestedQueries: [],
  videoStatusFilter: "all",
  activeVideo: null,
  ytApiPromise: null,
  ytPlayer: null,
  loopTimer: null,
  activeLoopPhraseId: "",
  shadowEvalSeq: 0,
  // Speak state
  drills: [],
  attempts: [],
  troubleSpots: [],
  activeDrill: null,
  freeSpeakMode: false,
  lastSpeakResult: null,
  speakEvalSeq: 0,
  // Decks state
  allCards: [],
  // Tutor state
  threads: [],
  activeThreadId: "",
  messages: [],
  tutorStreaming: false,
  tutorThreadsInFlight: null,
  // Audio playback & recording
  activeAudio: null,
  recorder: null,
  recorderKey: "",
  recorderCancel: null,
  // Undo toast
  toastTimer: null,
  pendingDeletes: [],
};

// ── Autofill-Safe Dynamic Element Helper ──
function applyNoAutofill(el) {
  el.setAttribute("autocomplete", "off");
  el.setAttribute("data-1p-ignore", "true");
  el.setAttribute("data-lpignore", "true");
  el.setAttribute("data-bwignore", "true");
  el.setAttribute("data-form-type", "other");
  return el;
}

function announce(text) {
  const el = $("live-announcer");
  if (!el) return;
  el.textContent = "";
  window.setTimeout(() => {
    el.textContent = text;
  }, 40);
}

// ── Timezone & Plain-Date Helpers ──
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

function localPlainDateIso() {
  if (typeof globalThis.Temporal !== "undefined" && globalThis.Temporal.Now?.plainDateISO) {
    try {
      return globalThis.Temporal.Now.plainDateISO().toString();
    } catch {
      // fall through
    }
  }
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
}

// ── API Helper ──
async function apiFetch(url, options = {}) {
  const headers = new Headers(options.headers || {});
  const tz = detectClientTimezone();
  if (tz && !headers.has("X-Timezone")) {
    headers.set("X-Timezone", tz);
  }
  if (options.body && !(options.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const resp = await fetch(url, { credentials: "same-origin", ...options, headers });
  if (resp.status === 401 && !url.startsWith("/api/auth/")) {
    showAuthGate();
    $("dev-login-wrap").hidden = !state.config.dev_bypass_enabled;
    initGoogleSignIn();
    throw new Error("Session expired. Please sign in again.");
  }
  return resp;
}

async function apiJson(url, options = {}) {
  const resp = await apiFetch(url, options);
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new Error(data.detail || data.error || `Request failed (${resp.status})`);
  }
  return data;
}

// ── Dialog & Popover Progressive Fallbacks ──
function installOverlayFallbacks() {
  if (!("closedBy" in HTMLDialogElement.prototype)) {
    const isOutside = (e, dialog) => {
      const r = dialog.getBoundingClientRect();
      return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    };
    for (const dialog of document.querySelectorAll('dialog[closedby="any"]')) {
      let downOutside = false;
      dialog.addEventListener("pointerdown", (e) => {
        downOutside = isOutside(e, dialog);
      });
      dialog.addEventListener("pointerup", (e) => {
        if (downOutside && isOutside(e, dialog)) dialog.close();
      });
    }
  }

  for (const dialog of document.querySelectorAll("dialog")) {
    dialog.addEventListener("close", () => {
      dialog.returnValue = "";
    });
  }

  const supportsPopover = Object.hasOwn(HTMLElement.prototype, "popover");
  const supportsAnchor = CSS.supports("position-area: block-end");

  function syncPopoverPos(btn, pop) {
    if (!btn || !pop || supportsAnchor) return;
    const rect = btn.getBoundingClientRect();
    const left = Math.max(8, Math.min(rect.left, window.innerWidth - 290));
    pop.style.setProperty("--suite-pop-top", `${Math.round(rect.bottom + 6)}px`);
    pop.style.setProperty("--suite-pop-left", `${Math.round(left)}px`);
  }

  const pairs = [
    [$("suite-switcher-btn"), $("suite-switcher-popover")],
    [$("shortcuts-btn"), $("shortcuts-popover")],
  ];
  for (const [btn, pop] of pairs) {
    if (!btn || !pop) continue;
    pop.addEventListener("toggle", () => syncPopoverPos(btn, pop));
    window.addEventListener("resize", () => syncPopoverPos(btn, pop), { passive: true });
    if (!supportsPopover) {
      btn.addEventListener("click", () => {
        pop.classList.toggle(":popover-open");
        syncPopoverPos(btn, pop);
      });
    }
  }

  document.querySelectorAll("[data-close-dialog]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const dlg = $(btn.dataset.closeDialog);
      if (dlg?.open) dlg.close();
    });
  });
}

function showConfirmDialog(title, message, okLabel = "Confirm") {
  return new Promise((resolve) => {
    const dlg = $("confirm-dialog");
    $("confirm-dialog-title").textContent = title;
    $("confirm-dialog-message").textContent = message;
    $("confirm-dialog-ok").textContent = okLabel;
    const onClose = () => {
      const val = dlg.returnValue;
      dlg.returnValue = "";
      resolve(val === "confirm");
    };
    dlg.addEventListener("close", onClose, { once: true });
    dlg.showModal();
  });
}

// ── 5-Second Undo Toast ──
function hideToast() {
  const toast = $("undo-toast");
  if (!toast) return;
  if (state.toastTimer) {
    window.clearTimeout(state.toastTimer);
    state.toastTimer = null;
  }
  if (typeof toast.hidePopover === "function") {
    try {
      toast.hidePopover();
    } catch {
      // ignore
    }
  } else {
    toast.classList.remove(":popover-open");
  }
}

function flushPendingDeletes() {
  const batch = state.pendingDeletes.splice(0, state.pendingDeletes.length);
  for (const item of batch) {
    window.clearTimeout(item.timer);
    item.commit();
  }
}

function showToast(message, { undoFn = null, durationMs = 5000 } = {}) {
  const toast = $("undo-toast");
  const textEl = $("undo-toast-text");
  const undoBtn = $("undo-toast-btn");
  textEl.textContent = message;
  undoBtn.hidden = !undoFn;
  undoBtn.onclick = () => {
    if (undoFn) undoFn();
    hideToast();
  };
  if (typeof toast.showPopover === "function") {
    try {
      toast.showPopover();
    } catch {
      // ignore if already open
    }
  } else {
    toast.classList.add(":popover-open");
  }
  if (state.toastTimer) window.clearTimeout(state.toastTimer);
  const schedule = () => {
    state.toastTimer = window.setTimeout(() => {
      if (document.querySelector("dialog:modal") || toast.matches(":hover, :focus-within")) {
        schedule();
        return;
      }
      hideToast();
    }, durationMs);
  };
  schedule();
  announce(message);
}

// ── Auth Gate & Dark-Mode Google Sign-In ──
function showAuthGate() {
  flushPendingDeletes();
  state.user = null;
  state.suite = null;
  $("app-shell").hidden = true;
  $("auth-view").hidden = false;
  $("auth-error").hidden = true;
}

function renderGoogleSignInButton() {
  const slot = $("google-signin-slot");
  if (!slot || !window.google?.accounts?.id || $("auth-view").hidden) return;
  slot.textContent = "";
  window.google.accounts.id.renderButton(slot, {
    theme: darkSchemeMedia.matches ? "filled_black" : "outline",
    size: "large",
    width: 280,
  });
}

function initGoogleSignIn() {
  const clientId = state.config.google_oauth_client_id;
  if (!clientId) return;
  if (!window.google?.accounts?.id) {
    if (!$("auth-view").hidden) window.setTimeout(initGoogleSignIn, 150);
    return;
  }
  if (!state.gsiInitialized) {
    window.google.accounts.id.initialize({
      client_id: clientId,
      callback: async ({ credential }) => {
        $("auth-error").hidden = true;
        try {
          await apiJson("/api/auth/google", {
            method: "POST",
            body: JSON.stringify({ credential }),
          });
          await bootAuthenticated();
        } catch (err) {
          $("auth-error").textContent = err.message;
          $("auth-error").hidden = false;
        }
      },
    });
    state.gsiInitialized = true;
  }
  renderGoogleSignInButton();
}

darkSchemeMedia.addEventListener("change", () => {
  renderGoogleSignInButton();
  renderSuiteSwitcher();
});

// ── Suite Switcher ──
function renderSuiteSwitcher() {
  const list = $("suite-app-list");
  const section = $("suite-apps-section");
  const footer = $("suite-popover-footer");
  const acct = $("suite-account-user");
  if (acct && state.user) {
    acct.textContent = state.user.email;
    acct.hidden = false;
  }
  const suite = state.suite;
  if (!suite || !Array.isArray(suite.suite_apps) || !suite.suite_apps.length) {
    section.hidden = true;
    footer.hidden = true;
    return;
  }
  section.hidden = false;
  list.replaceChildren();
  const isDark = darkSchemeMedia.matches;
  for (const app of suite.suite_apps) {
    const li = document.createElement("li");
    const a = document.createElement("a");
    a.className = "suite-app-link";
    a.href = app.url;
    if (app.current) a.setAttribute("aria-current", "page");
    const left = document.createElement("span");
    left.className = "suite-app-left";
    const dot = document.createElement("span");
    dot.className = "suite-dot";
    dot.style.background = isDark ? app.color_dark : app.color_light;
    const name = document.createElement("span");
    name.textContent = app.name;
    left.append(dot, name);
    a.append(left);
    if (app.current) {
      const tag = document.createElement("span");
      tag.className = "muted";
      tag.style.fontSize = "0.74rem";
      tag.textContent = "Here";
      a.append(tag);
    }
    li.append(a);
    list.append(li);
  }
  footer.replaceChildren();
  if (suite.wake_origin) {
    footer.hidden = false;
    const hub = document.createElement("a");
    hub.className = "suite-app-link";
    hub.href = suite.wake_origin;
    hub.textContent = "Wake Hub ↗";
    footer.append(hub);
    if (suite.is_admin) {
      const adm = document.createElement("a");
      adm.className = "suite-app-link";
      adm.href = `${suite.wake_origin}/admin`;
      adm.textContent = "Manage Allowlists ↗";
      footer.append(adm);
    }
  } else {
    footer.hidden = true;
  }
}

// ── Profile & Countdown Helpers ──
function computeDaysUntil(isoDate) {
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

function syncProfileChrome() {
  const p = state.profile;
  if (!p) return;
  const chip = $("profile-chip");
  chip.textContent = `${(p.target_lang || "es").toUpperCase()} · ${p.cefr_level || "A2"}`;

  const days = computeDaysUntil(p.goal_date);
  const cdChip = $("countdown-chip");
  if (days !== null && days >= 0) {
    cdChip.replaceChildren();
    const goalSpan = document.createElement("span");
    goalSpan.className = "brand-sub";
    goalSpan.textContent = `${p.goal_title || "Trip"} · `;
    cdChip.append(goalSpan, document.createTextNode(`${days}d`));
    cdChip.hidden = false;
    $("kpi-goal-label").textContent = p.goal_title || "Goal";
    $("kpi-goal-value").textContent = `${days}d`;
  } else {
    cdChip.hidden = true;
    $("kpi-goal-label").textContent = "Level";
    $("kpi-goal-value").textContent = p.cefr_level || "A2";
  }

  const mode = state.user?.accent_mode === "fast" ? "fast" : "neon";
  const label = mode === "fast" ? "Fast Helium" : "Neon 2-Pass";
  $("accent-mode-btn").textContent = label;
  $("speak-mode-badge").textContent = label;
  $("suite-accent-mode-label").textContent = `Coach: ${label}`;

  $("profile-detail-name").textContent = p.name;
  const parts = [`Speak: ${p.spoken_dialect}`, `Listen: ${p.listening_dialect}`, `Level: ${p.cefr_level}`];
  if (p.secondary_lang) parts.push(`Survival: ${p.secondary_lang.toUpperCase()}`);
  $("profile-detail-dialects").textContent = parts.join(" · ");
  $("profile-detail-notes").textContent = p.notes || "No background notes yet.";

  const sel = $("profile-switcher");
  sel.replaceChildren();
  for (const prof of state.profiles) {
    const opt = document.createElement("option");
    opt.value = prof.id;
    opt.textContent = prof.name;
    opt.selected = prof.id === p.id;
    sel.append(opt);
  }

  $("open-usage-btn").hidden = state.user?.role !== "admin";
}

// ── Audio Playback (Cached Native TTS) ──
function stopActiveAudio() {
  if (state.activeAudio) {
    state.activeAudio.pause();
    state.activeAudio.src = "";
    state.activeAudio = null;
  }
}

async function playCardAudio(cardId, speed = "normal", btn = null) {
  stopActiveAudio();
  const orig = btn ? btn.textContent : "";
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Loading…";
  }
  try {
    const audio = new Audio(`/api/tts/card/${encodeURIComponent(cardId)}?speed=${encodeURIComponent(speed)}`);
    state.activeAudio = audio;
    await audio.play();
    audio.addEventListener("ended", () => {
      if (state.activeAudio === audio) state.activeAudio = null;
    });
  } catch (err) {
    showToast(`Could not play native audio: ${err.message || "check GEMINI_API_KEY"}`);
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = orig;
    }
  }
}

async function playPhraseAudio(text, voiceDialect, speed = "normal", btn = null) {
  stopActiveAudio();
  const orig = btn ? btn.textContent : "";
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Loading…";
  }
  try {
    const resp = await apiFetch("/api/tts/phrase", {
      method: "POST",
      body: JSON.stringify({ text, voice_dialect: voiceDialect, speed }),
    });
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      throw new Error(err.detail || `TTS error (${resp.status})`);
    }
    const blob = await resp.blob();
    const url = URL.createObjectURL(blob);
    const audio = new Audio(url);
    state.activeAudio = audio;
    audio.addEventListener("ended", () => {
      URL.revokeObjectURL(url);
      if (state.activeAudio === audio) state.activeAudio = null;
    });
    await audio.play();
  } catch (err) {
    showToast(err.message || "Could not synthesize audio.");
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = orig;
    }
  }
}

// ── Cross-Platform Mobile Audio Recorder (iOS Safari audio/mp4 + Chrome audio/webm) ──
function pickRecorderMime() {
  if (typeof MediaRecorder === "undefined") return "";
  const candidates = [
    "audio/mp4",
    "audio/webm;codecs=opus",
    "audio/webm",
    "audio/ogg;codecs=opus",
  ];
  for (const m of candidates) {
    if (MediaRecorder.isTypeSupported?.(m)) return m;
  }
  return "";
}

function cancelRecording() {
  if (typeof state.recorderCancel === "function") {
    const fn = state.recorderCancel;
    state.recorderCancel = null;
    fn();
  }
}

async function toggleRecording({ key = "default", onStart, onTick, onStop, onCancel, onError }) {
  if (state.recorder) {
    if (state.recorderKey === key) {
      state.recorder.stop();
      return;
    }
    // Switching recording targets: discard the old take cleanly instead of submitting a stale phrase
    cancelRecording();
  }
  if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
    onError("Microphone recording requires HTTPS and a modern mobile/desktop browser.");
    return;
  }
  stopActiveAudio();
  stopVideoLoop();

  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  } catch (err) {
    onError(`Microphone access denied or unavailable (${err.name || err.message}).`);
    return;
  }

  const mimeType = pickRecorderMime();
  const chunks = [];
  const startedAt = Date.now();
  let discarded = false;
  let mr;
  try {
    mr = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream);
  } catch (err) {
    stream.getTracks().forEach((t) => t.stop());
    onError(`Could not start recorder: ${err.message}`);
    return;
  }

  const tickTimer = window.setInterval(() => {
    const sec = Math.floor((Date.now() - startedAt) / 1000);
    onTick?.(sec);
    if (sec >= 55) mr.stop();
  }, 250);

  mr.ondataavailable = (ev) => {
    if (ev.data && ev.data.size > 0) chunks.push(ev.data);
  };

  mr.onstop = () => {
    window.clearInterval(tickTimer);
    // CRITICAL for iOS Safari: release all tracks immediately so TTS playback isn't ducked
    stream.getTracks().forEach((t) => t.stop());
    if (state.recorder === mr) {
      state.recorder = null;
      state.recorderKey = "";
      state.recorderCancel = null;
    }
    if (discarded) {
      onCancel?.();
      return;
    }
    const durationSec = Math.max(0.4, (Date.now() - startedAt) / 1000);
    const actualMime = mr.mimeType || mimeType || "audio/webm";
    const blob = new Blob(chunks, { type: actualMime });
    onStop({ blob, mimeType: actualMime, durationSec });
  };

  state.recorder = mr;
  state.recorderKey = key;
  state.recorderCancel = () => {
    discarded = true;
    window.clearInterval(tickTimer);
    try {
      if (mr.state !== "inactive") mr.stop();
    } catch {
      stream.getTracks().forEach((t) => t.stop());
      onCancel?.();
    }
  };
  mr.start();
  onStart?.();
}

async function evaluateAudioBlob({ blob, mimeType, durationSec, promptText = "", targetText = "", cardId = "", videoId = "", drillId = "" }) {
  const fd = new FormData();
  const ext = mimeType.includes("mp4") ? "m4a" : "webm";
  fd.append("audio", blob, `speech.${ext}`);
  fd.append("prompt_text", promptText);
  fd.append("target_text", targetText);
  fd.append("card_id", cardId);
  fd.append("video_id", videoId);
  fd.append("drill_id", drillId);
  fd.append("duration_sec", String(durationSec.toFixed(2)));
  fd.append("mode", state.user?.accent_mode || "neon");
  return apiJson("/api/speak/evaluate", { method: "POST", body: fd });
}

function renderFeedbackCard(container, result, { targetText = "", voiceDialect = "" } = {}) {
  container.replaceChildren();
  container.hidden = false;
  const attempt = result.attempt || result;
  const meta = INTELLIGIBILITY_META[attempt.intelligibility] || INTELLIGIBILITY_META.understood_with_accent;

  const card = document.createElement("div");
  card.className = "feedback-card";

  const head = document.createElement("div");
  head.className = "row-between";
  const badge = document.createElement("span");
  badge.className = `pill ${meta.cls}`;
  badge.textContent = meta.label;
  const modelMeta = document.createElement("span");
  modelMeta.className = "muted";
  modelMeta.style.fontSize = "0.75rem";
  modelMeta.textContent = `${attempt.eval_mode === "fast" ? "Fast Helium" : "Neon 2-Pass"} · ${attempt.model_used || ""}`;
  head.append(badge, modelMeta);
  card.append(head);

  if (attempt.headline) {
    const hl = document.createElement("strong");
    hl.textContent = attempt.headline;
    card.append(hl);
  }

  if (attempt.blind_heard) {
    const box = document.createElement("div");
    box.className = "blind-heard-box";
    const lbl = document.createElement("div");
    lbl.className = "muted";
    lbl.style.fontSize = "0.74rem";
    lbl.textContent = "Blind native-ear hearing (before seeing your script):";
    const txt = document.createElement("div");
    txt.textContent = `“${attempt.blind_heard}”`;
    box.append(lbl, txt);
    card.append(box);
  }

  const fixes = Array.isArray(attempt.fixes) ? attempt.fixes : [];
  if (fixes.length) {
    const list = document.createElement("div");
    list.className = "fixes-list";
    for (const f of fixes) {
      const item = document.createElement("div");
      item.className = "fix-item";
      const s = document.createElement("strong");
      s.textContent = f.sound || "Pronunciation tip";
      const d = document.createElement("div");
      d.textContent = [f.what_happened, f.how_to_fix].filter(Boolean).join(" → ");
      item.append(s, d);
      list.append(item);
    }
    card.append(list);
  }

  if (attempt.natural_alt) {
    const nat = document.createElement("div");
    nat.className = "natural-alt-box";
    const lbl = document.createElement("strong");
    lbl.textContent = "Local phrasing: ";
    nat.append(lbl, document.createTextNode(attempt.natural_alt));
    card.append(nat);
  }

  const audioRow = document.createElement("div");
  audioRow.className = "feedback-audio-row";
  if (result.audio_url || attempt.audio_filename) {
    const audioEl = document.createElement("audio");
    audioEl.controls = true;
    audioEl.preload = "none";
    audioEl.src = result.audio_url || `/api/speak/recording/${encodeURIComponent(attempt.audio_filename)}`;
    audioRow.append(audioEl);
  }
  const refPhrase = targetText || attempt.target_text || attempt.natural_alt;
  if (refPhrase) {
    const dialect = voiceDialect || state.profile?.spoken_dialect || "es-MX";
    const playBtn = document.createElement("button");
    playBtn.type = "button";
    playBtn.className = "btn btn-sm";
    playBtn.textContent = "▶ Native Model";
    playBtn.addEventListener("click", () => playPhraseAudio(refPhrase, dialect, "normal", playBtn));
    const slowBtn = document.createElement("button");
    slowBtn.type = "button";
    slowBtn.className = "btn btn-sm";
    slowBtn.textContent = "🐢 Slow";
    slowBtn.addEventListener("click", () => playPhraseAudio(refPhrase, dialect, "slow", slowBtn));
    audioRow.append(playBtn, slowBtn);
  }
  if (audioRow.childElementCount) card.append(audioRow);

  container.append(card);
}

// ── TAB 1: REVIEW (FSRS Daily Queue) ──
async function loadReviewQueue() {
  cancelRecording();
  state.cardEvalSeq += 1;
  const qs = state.reviewDeckFilter ? `?deck=${encodeURIComponent(state.reviewDeckFilter)}` : "";
  try {
    const data = await apiJson(`/api/review/queue${qs}`);
    state.reviewQueue = data;
    state.reviewIndex = 0;
    state.cardRevealed = false;
    state.cardSpeakResult = null;
    state.cardShownAt = Date.now();
    renderReviewTab();
  } catch (err) {
    showToast(err.message);
  }
}

function renderReviewTab() {
  const q = state.reviewQueue;
  if (!q) return;

  $("kpi-due").textContent = String(q.due_total || 0);
  $("kpi-reviewed").textContent = String(q.reviewed_today || 0);
  $("kpi-streak").textContent = `${q.streak_days || 0}d`;

  const dueBadge = $("tab-due-badge");
  const rem = Math.max(0, (q.cards?.length || 0) - state.reviewIndex);
  dueBadge.textContent = String(rem);
  dueBadge.hidden = rem === 0;

  // Deck filter chips
  const chips = $("review-deck-chips");
  chips.replaceChildren();
  const makeChip = (label, val, count) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = `chip${state.reviewDeckFilter === val ? " active" : ""}`;
    b.textContent = count !== undefined ? `${label} (${count})` : label;
    b.addEventListener("click", () => {
      state.reviewDeckFilter = val;
      loadReviewQueue();
    });
    chips.append(b);
  };
  makeChip("All Decks", "", q.due_total);
  for (const d of q.decks || []) {
    makeChip(d.deck, d.deck, (d.due_review || 0) + (d.new_count || 0));
  }

  const host = $("review-card-host");
  const empty = $("review-empty");
  const cards = q.cards || [];
  if (state.reviewIndex >= cards.length) {
    host.replaceChildren();
    empty.hidden = false;
    return;
  }
  empty.hidden = true;
  const card = cards[state.reviewIndex];
  host.replaceChildren();

  const wrap = document.createElement("article");
  wrap.className = `flashcard-card${card.card_type === "sign" ? " is-sign" : ""}`;

  // Top metadata row
  const top = document.createElement("div");
  top.className = "row-between";
  const leftBadges = document.createElement("div");
  leftBadges.className = "row-inline wrap";
  const typeBadge = document.createElement("span");
  typeBadge.className = `pill ${card.card_type === "speak" ? "pill-accent" : "badge"}`;
  typeBadge.textContent = card.card_type.charAt(0).toUpperCase() + card.card_type.slice(1);
  const deckBadge = document.createElement("span");
  deckBadge.className = "badge";
  deckBadge.textContent = card.deck;
  const voiceBadge = document.createElement("span");
  voiceBadge.className = "muted";
  voiceBadge.style.fontSize = "0.76rem";
  voiceBadge.textContent = `${card.voice_dialect || ""} · Card ${state.reviewIndex + 1} of ${cards.length}`;
  leftBadges.append(typeBadge, deckBadge, voiceBadge);
  top.append(leftBadges);
  wrap.append(top);

  // Front prompt
  const front = document.createElement("div");
  front.className = "flashcard-front";
  if (card.card_type === "sign") {
    const signBox = document.createElement("span");
    signBox.className = "sign-banner";
    signBox.textContent = card.front;
    front.append(signBox);
  } else {
    front.textContent = card.front;
  }
  wrap.append(front);

  // Audio + Inline Accent Check controls
  const audioBar = document.createElement("div");
  audioBar.className = "flashcard-audio-bar";

  const playNormal = document.createElement("button");
  playNormal.type = "button";
  playNormal.className = "btn btn-sm";
  playNormal.textContent = "▶ Listen";
  playNormal.addEventListener("click", () => playCardAudio(card.id, "normal", playNormal));

  const playSlow = document.createElement("button");
  playSlow.type = "button";
  playSlow.className = "btn btn-sm";
  playSlow.textContent = "🐢 Slow";
  playSlow.addEventListener("click", () => playCardAudio(card.id, "slow", playSlow));

  const speakBtn = document.createElement("button");
  speakBtn.type = "button";
  speakBtn.className = "btn btn-sm record-btn";
  const dot = document.createElement("span");
  dot.className = "rec-dot";
  const spLabel = document.createElement("span");
  spLabel.textContent = "🎙 Check My Accent";
  speakBtn.append(dot, spLabel);

  const inlineFb = document.createElement("div");
  inlineFb.hidden = true;

  speakBtn.addEventListener("click", () => {
    const targetCardId = card.id;
    toggleRecording({
      key: `review:${targetCardId}`,
      onStart: () => {
        // Clear any stale feedback from an earlier take so the user never misreads an old card
        state.cardEvalSeq += 1;
        state.cardSpeakResult = null;
        inlineFb.hidden = true;
        inlineFb.replaceChildren();
        speakBtn.classList.add("recording");
        spLabel.textContent = "Stop & Grade (0s)";
      },
      onTick: (sec) => {
        spLabel.textContent = `Stop & Grade (${sec}s)`;
      },
      onCancel: () => {
        speakBtn.classList.remove("recording");
        speakBtn.disabled = false;
        spLabel.textContent = "🎙 Check My Accent";
      },
      onError: (msg) => {
        speakBtn.classList.remove("recording");
        spLabel.textContent = "🎙 Check My Accent";
        showToast(msg);
      },
      onStop: async ({ blob, mimeType, durationSec }) => {
        const mySeq = ++state.cardEvalSeq;
        speakBtn.classList.remove("recording");
        speakBtn.disabled = true;
        const evalStart = Date.now();
        const modeLabel = state.user?.accent_mode === "fast" ? "Fast Helium" : "Neon";
        spLabel.textContent = `Grading (${modeLabel})…`;
        const gradeTimer = window.setInterval(() => {
          const s = Math.max(1, Math.floor((Date.now() - evalStart) / 1000));
          spLabel.textContent = `Grading (${s}s)…`;
        }, 500);
        try {
          const targetPhrase = card.card_type === "listen" || card.card_type === "sign" ? card.example || card.front : card.back;
          const res = await evaluateAudioBlob({
            blob,
            mimeType,
            durationSec,
            promptText: card.front,
            targetText: targetPhrase,
            cardId: targetCardId,
          });
          // Drop stale result if the user already moved to a different card or started another take
          const activeCard = state.reviewQueue?.cards?.[state.reviewIndex];
          if (mySeq !== state.cardEvalSeq || activeCard?.id !== targetCardId) {
            return;
          }
          state.cardSpeakResult = res;
          state.cardRevealed = true;
          renderReviewTab();
        } catch (err) {
          if (mySeq === state.cardEvalSeq) showToast(err.message);
        } finally {
          window.clearInterval(gradeTimer);
          speakBtn.disabled = false;
          spLabel.textContent = "🎙 Check My Accent";
        }
      },
    });
  });

  const modeChip = document.createElement("button");
  modeChip.type = "button";
  modeChip.className = "pill pill-accent mode-pill-btn";
  modeChip.title = "Tap to toggle between Neon 2-Pass and Fast Helium (~1s)";
  modeChip.textContent = state.user?.accent_mode === "fast" ? "Fast" : "Neon 2-Pass";
  modeChip.addEventListener("click", () => $("accent-mode-btn").click());

  audioBar.append(playNormal, playSlow, speakBtn, modeChip);
  wrap.append(audioBar);

  if (state.cardSpeakResult && state.cardSpeakResult.attempt?.card_id === card.id) {
    renderFeedbackCard(inlineFb, state.cardSpeakResult, {
      targetText: card.back,
      voiceDialect: card.voice_dialect,
    });
  }
  wrap.append(inlineFb);

  if (!state.cardRevealed) {
    const revBtn = document.createElement("button");
    revBtn.type = "button";
    revBtn.id = "reveal-card-btn";
    revBtn.className = "btn btn-primary full-width";
    revBtn.textContent = "Show Answer (Space)";
    revBtn.addEventListener("click", () => {
      state.cardRevealed = true;
      renderReviewTab();
    });
    wrap.append(revBtn);
  } else {
    const ans = document.createElement("div");
    ans.className = "flashcard-answer";

    const back = document.createElement("div");
    back.className = "flashcard-back-text";
    back.textContent = card.back;
    ans.append(back);

    if (card.example) {
      const ex = document.createElement("div");
      ex.className = "flashcard-example";
      ex.textContent = card.example;
      ans.append(ex);
    }
    if (card.notes) {
      const nt = document.createElement("div");
      nt.className = "flashcard-notes";
      nt.textContent = card.notes;
      ans.append(nt);
    }

    const previews = card.interval_previews || { 1: "10m", 2: "12h", 3: "1d", 4: "4d" };
    const suggested = state.cardSpeakResult?.suggested_fsrs_grade || 0;
    const grid = document.createElement("div");
    grid.className = "fsrs-grade-grid";
    const labels = [
      [1, "Again"],
      [2, "Hard"],
      [3, "Good"],
      [4, "Easy"],
    ];
    for (const [g, text] of labels) {
      const gb = document.createElement("button");
      gb.type = "button";
      gb.className = `grade-btn${suggested === g ? " suggested" : ""}`;
      gb.dataset.grade = String(g);
      const st = document.createElement("strong");
      st.textContent = text;
      const iv = document.createElement("span");
      iv.textContent = previews[String(g)] || "";
      gb.append(st, iv);
      gb.addEventListener("click", () => submitReviewGrade(card, g));
      grid.append(gb);
    }
    ans.append(grid);
    wrap.append(ans);
  }

  host.append(wrap);
}

async function submitReviewGrade(card, grade) {
  cancelRecording();
  state.cardEvalSeq += 1;
  const elapsedMs = Math.max(0, Date.now() - state.cardShownAt);
  const clientReviewId = `rev_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
  const payload = {
    card_id: card.id,
    grade,
    elapsed_ms: elapsedMs,
    speaking_attempt_id:
      state.cardSpeakResult?.attempt?.card_id === card.id ? state.cardSpeakResult?.attempt?.id || "" : "",
    client_review_id: clientReviewId,
    reviewed_at: new Date().toISOString(),
  };

  // Advance optimistically for snappy mobile review rhythm
  state.reviewIndex += 1;
  state.cardRevealed = false;
  state.cardSpeakResult = null;
  state.cardShownAt = Date.now();
  if (state.reviewQueue) {
    state.reviewQueue.reviewed_today = (state.reviewQueue.reviewed_today || 0) + 1;
  }
  renderReviewTab();

  try {
    await apiJson("/api/review/grade", { method: "POST", body: JSON.stringify(payload) });
  } catch {
    await enqueuePendingReview(payload);
    await refreshOfflineBadge();
    showToast("Saved review offline — will sync automatically.");
  }
}

async function refreshOfflineBadge() {
  const pending = await listPendingReviews();
  const pill = $("offline-pill");
  if (pending.length) {
    pill.textContent = `Offline Queue (${pending.length})`;
    pill.hidden = false;
  } else {
    pill.hidden = true;
  }
}

async function syncPendingReviews() {
  const pending = await listPendingReviews();
  if (!pending.length) return;
  const awake = await checkServerAwake();
  if (!awake) return;
  try {
    await apiJson("/api/review/sync", {
      method: "POST",
      body: JSON.stringify({ reviews: pending }),
    });
    for (const item of pending) {
      await removePendingReview(item.client_review_id);
    }
    await refreshOfflineBadge();
    showToast(`Synced ${pending.length} offline review(s).`);
  } catch {
    // Keep queued
  }
}

// ── TAB 2: WATCH (Curated YouTube Immersion & A-B Loop Shadowing) ──
function formatDuration(sec) {
  const s = Math.max(0, Number(sec || 0));
  if (!s) return "";
  const m = Math.floor(s / 60);
  const r = s % 60;
  return `${m}:${String(r).padStart(2, "0")}`;
}

function loadYouTubeIframeApi() {
  if (window.YT?.Player) return Promise.resolve(window.YT);
  if (state.ytApiPromise) return state.ytApiPromise;
  state.ytApiPromise = new Promise((resolve) => {
    const prev = window.onYouTubeIframeAPIReady;
    window.onYouTubeIframeAPIReady = () => {
      prev?.();
      resolve(window.YT);
    };
    const tag = document.createElement("script");
    tag.src = "https://www.youtube.com/iframe_api";
    tag.async = true;
    document.head.append(tag);
  });
  return state.ytApiPromise;
}

function stopVideoLoop() {
  if (state.loopTimer) {
    window.clearInterval(state.loopTimer);
    state.loopTimer = null;
  }
  state.activeLoopPhraseId = "";
  const bar = $("loop-status-bar");
  if (bar) bar.hidden = true;
  document.querySelectorAll(".phrase-item.looping").forEach((el) => el.classList.remove("looping"));
}

function startVideoLoop(phrase) {
  stopVideoLoop();
  if (!state.ytPlayer?.seekTo) {
    showToast("Video player is still loading — tap again in a second.");
    return;
  }
  state.activeLoopPhraseId = phrase.id || phrase.phrase;
  const start = Math.max(0, Number(phrase.start_sec || 0));
  const end = Math.max(start + 2, Number(phrase.end_sec || start + 5));
  state.ytPlayer.seekTo(start, true);
  state.ytPlayer.playVideo();
  $("loop-status-text").textContent = `Looping ${phrase.timestamp || formatDuration(start)}–${formatDuration(end)}: “${phrase.phrase}”`;
  $("loop-status-bar").hidden = false;
  document.querySelectorAll(".phrase-item").forEach((el) => {
    el.classList.toggle("looping", el.dataset.phraseId === state.activeLoopPhraseId);
  });
  state.loopTimer = window.setInterval(() => {
    if (!state.ytPlayer?.getCurrentTime) return;
    const t = state.ytPlayer.getCurrentTime();
    if (t >= end || t < start - 1) {
      state.ytPlayer.seekTo(start, true);
    }
  }, 250);
}

async function mountVideoPlayer(youtubeId) {
  stopVideoLoop();
  const mount = $("yt-player-mount");
  mount.replaceChildren();
  const inner = document.createElement("div");
  inner.id = "yt-player-inner";
  mount.append(inner);
  try {
    const YT = await loadYouTubeIframeApi();
    state.ytPlayer = new YT.Player("yt-player-inner", {
      host: "https://www.youtube-nocookie.com",
      videoId: youtubeId,
      playerVars: { rel: 0, modestbranding: 1, playsinline: 1 },
    });
  } catch {
    const iframe = document.createElement("iframe");
    iframe.src = `https://www.youtube-nocookie.com/embed/${encodeURIComponent(youtubeId)}?rel=0&playsinline=1`;
    iframe.allow = "accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture";
    iframe.allowFullscreen = true;
    mount.replaceChildren(iframe);
  }
}

async function loadVideos() {
  try {
    const data = await apiJson(`/api/videos?status=${encodeURIComponent(state.videoStatusFilter)}`);
    state.videos = data.videos || [];
    state.suggestedQueries = data.suggested_queries || [];
    const pill = $("yt-status-pill");
    if (data.youtube_search_configured) {
      pill.textContent = "YouTube Search Active";
      pill.title = "YOUTUBE_API_KEY configured — curated search & paste-URL ready";
      pill.className = "pill pill-ok";
    } else {
      pill.textContent = "Paste-URL Mode";
      pill.title = "Add optional YOUTUBE_API_KEY in .env to enable curated topic search";
      pill.className = "badge";
    }
    renderWatchTab();
  } catch (err) {
    showToast(err.message);
  }
}

function renderWatchTab() {
  const chips = $("video-curate-chips");
  chips.replaceChildren();
  for (const q of state.suggestedQueries) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "chip";
    btn.textContent = `Curate: ${q.topic}`;
    btn.addEventListener("click", () => runCurateVideos(q.query, q.topic, btn));
    chips.append(btn);
  }

  $("video-count-meta").textContent = `${state.videos.length} video(s)`;
  const grid = $("video-grid");
  grid.replaceChildren();

  if (!state.videos.length) {
    const empty = document.createElement("div");
    empty.className = "card empty-state";
    empty.style.gridColumn = "1 / -1";
    const h = document.createElement("h3");
    h.textContent = "No videos in your immersion queue yet";
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "Tap a Barcelona curation chip above (with YOUTUBE_API_KEY) or paste any public YouTube URL to build your first study sheet.";
    empty.append(h, p);
    grid.append(empty);
    return;
  }

  for (const v of state.videos) {
    const card = document.createElement("article");
    card.className = "video-card";

    const thumbBtn = document.createElement("button");
    thumbBtn.type = "button";
    thumbBtn.className = "video-thumb-btn";
    thumbBtn.setAttribute("aria-label", `Open ${v.title}`);
    const img = document.createElement("img");
    img.src = v.thumbnail_url || `https://i.ytimg.com/vi/${v.youtube_id}/hqdefault.jpg`;
    img.alt = "";
    img.loading = "lazy";
    thumbBtn.append(img);
    if (v.duration_sec) {
      const dur = document.createElement("span");
      dur.className = "video-dur-tag";
      dur.textContent = formatDuration(v.duration_sec);
      thumbBtn.append(dur);
    }
    thumbBtn.addEventListener("click", () => openVideoTheater(v));

    const body = document.createElement("div");
    body.className = "video-card-body";
    const title = document.createElement("div");
    title.className = "video-card-title";
    title.textContent = v.title;

    const meta = document.createElement("div");
    meta.className = "muted";
    meta.style.fontSize = "0.78rem";
    meta.textContent = [v.channel, v.topic_tag].filter(Boolean).join(" · ");

    const badges = document.createElement("div");
    badges.className = "row-inline wrap";
    if (v.dialect_tag) {
      const b = document.createElement("span");
      b.className = "badge";
      b.textContent = v.dialect_tag;
      badges.append(b);
    }
    if (v.cefr_estimate) {
      const b = document.createElement("span");
      b.className = "pill pill-accent";
      b.textContent = v.cefr_estimate;
      badges.append(b);
    }
    if (v.breakdown?.key_phrases?.length) {
      const b = document.createElement("span");
      b.className = "pill pill-ok";
      b.textContent = `${v.breakdown.key_phrases.length} Phrases`;
      badges.append(b);
    }

    const actions = document.createElement("div");
    actions.className = "row-between";
    const openBtn = document.createElement("button");
    openBtn.type = "button";
    openBtn.className = "btn btn-sm btn-primary";
    openBtn.textContent = v.breakdown?.key_phrases?.length ? "Study & Shadow" : "Open";
    openBtn.addEventListener("click", () => openVideoTheater(v));

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn btn-sm btn-ghost text-danger";
    delBtn.textContent = "Remove";
    delBtn.addEventListener("click", () => scheduleDeleteVideo(v));
    actions.append(openBtn, delBtn);

    body.append(title, meta, badges, actions);
    card.append(thumbBtn, body);
    grid.append(card);
  }
}

function openVideoTheater(video) {
  cancelRecording();
  state.shadowEvalSeq += 1;
  state.activeVideo = video;
  $("video-theater").hidden = false;
  $("shadow-feedback-host").hidden = true;
  $("shadow-feedback-host").replaceChildren();
  renderTheaterHeaderAndSheet();
  mountVideoPlayer(video.youtube_id);
  $("video-theater").scrollIntoView({ behavior: "smooth", block: "nearest" });
}

function renderTheaterHeaderAndSheet() {
  const v = state.activeVideo;
  if (!v) return;
  $("theater-title").textContent = v.title;
  $("theater-meta").textContent = [v.channel, v.duration_sec ? formatDuration(v.duration_sec) : "", v.topic_tag]
    .filter(Boolean)
    .join(" · ");
  const bd = v.breakdown || {};
  $("theater-dialect-badge").textContent = bd.dialect_tag || v.dialect_tag || "";
  $("theater-dialect-badge").hidden = !(bd.dialect_tag || v.dialect_tag);
  $("theater-cefr-badge").textContent = bd.cefr_estimate || v.cefr_estimate || "";
  $("theater-cefr-badge").hidden = !(bd.cefr_estimate || v.cefr_estimate);
  $("theater-pace-badge").textContent = bd.speech_pace ? `Pace: ${bd.speech_pace}` : "";
  $("theater-pace-badge").hidden = !bd.speech_pace;
  $("theater-watched-btn").textContent = v.status === "watched" ? "Watched ✓" : "Mark Watched";

  const sheet = $("theater-study-sheet");
  sheet.replaceChildren();

  if (!bd.key_phrases?.length) {
    const box = document.createElement("div");
    box.className = "list-item-card";
    const p = document.createElement("p");
    p.className = "muted small-copy";
    p.textContent =
      "Tap 'Break Down with Gemini' to listen natively to this video and extract timestamped key phrases, Spain/Mexico dialect notes, and shadowing loops.";
    box.append(p);
    sheet.append(box);
    return;
  }

  if (bd.summary) {
    const sum = document.createElement("p");
    sum.className = "small-copy";
    sum.style.marginTop = "0";
    sum.textContent = bd.summary;
    sheet.append(sum);
  }

  if (bd.dialect_notes?.length) {
    const ul = document.createElement("ul");
    ul.className = "small-copy muted";
    ul.style.paddingLeft = "1.1rem";
    for (const note of bd.dialect_notes) {
      const li = document.createElement("li");
      li.textContent = note;
      ul.append(li);
    }
    sheet.append(ul);
  }

  const list = document.createElement("div");
  list.className = "phrase-list";
  for (const kp of bd.key_phrases) {
    const row = document.createElement("div");
    row.className = "phrase-item";
    row.dataset.phraseId = kp.id || kp.phrase;

    const top = document.createElement("div");
    top.className = "row-between";
    const ph = document.createElement("strong");
    ph.textContent = kp.phrase;
    const ts = document.createElement("span");
    ts.className = "badge num";
    ts.textContent = kp.timestamp || formatDuration(kp.start_sec);
    top.append(ph, ts);

    const mean = document.createElement("div");
    mean.className = "small-copy";
    mean.textContent = kp.meaning;

    row.append(top, mean);
    if (kp.note) {
      const nt = document.createElement("div");
      nt.className = "muted";
      nt.style.fontSize = "0.78rem";
      nt.textContent = kp.note;
      row.append(nt);
    }

    const btns = document.createElement("div");
    btns.className = "row-inline wrap";

    const loopBtn = document.createElement("button");
    loopBtn.type = "button";
    loopBtn.className = "btn btn-sm";
    loopBtn.textContent = "↻ Loop Clip";
    loopBtn.addEventListener("click", () => startVideoLoop(kp));

    const shadowBtn = document.createElement("button");
    shadowBtn.type = "button";
    shadowBtn.className = "btn btn-sm record-btn";
    const sDot = document.createElement("span");
    sDot.className = "rec-dot";
    const sLbl = document.createElement("span");
    sLbl.textContent = "🎙 Shadow";
    shadowBtn.append(sDot, sLbl);
    shadowBtn.addEventListener("click", () => {
      const targetVideoId = v.id;
      const phraseKey = `shadow:${targetVideoId}:${kp.id || kp.phrase}`;
      toggleRecording({
        key: phraseKey,
        onStart: () => {
          state.shadowEvalSeq += 1;
          $("shadow-feedback-host").hidden = true;
          $("shadow-feedback-host").replaceChildren();
          shadowBtn.classList.add("recording");
          sLbl.textContent = "Stop (0s)";
        },
        onTick: (sec) => {
          sLbl.textContent = `Stop (${sec}s)`;
        },
        onCancel: () => {
          shadowBtn.classList.remove("recording");
          shadowBtn.disabled = false;
          sLbl.textContent = "🎙 Shadow";
        },
        onError: (msg) => {
          shadowBtn.classList.remove("recording");
          sLbl.textContent = "🎙 Shadow";
          showToast(msg);
        },
        onStop: async ({ blob, mimeType, durationSec }) => {
          const mySeq = ++state.shadowEvalSeq;
          shadowBtn.classList.remove("recording");
          shadowBtn.disabled = true;
          sLbl.textContent = "Grading…";
          try {
            const res = await evaluateAudioBlob({
              blob,
              mimeType,
              durationSec,
              promptText: `Shadow phrase from YouTube video (${v.title}): ${kp.meaning}`,
              targetText: kp.phrase,
              videoId: targetVideoId,
            });
            if (mySeq !== state.shadowEvalSeq || state.activeVideo?.id !== targetVideoId) return;
            renderFeedbackCard($("shadow-feedback-host"), res, {
              targetText: kp.phrase,
              voiceDialect: state.profile?.spoken_dialect || "es-MX",
            });
          } catch (err) {
            if (mySeq === state.shadowEvalSeq) showToast(err.message);
          } finally {
            shadowBtn.disabled = false;
            sLbl.textContent = "🎙 Shadow";
          }
        },
      });
    });

    const mineBtn = document.createElement("button");
    mineBtn.type = "button";
    mineBtn.className = "btn btn-sm btn-primary";
    mineBtn.textContent = "+ Mine Card";
    mineBtn.addEventListener("click", async () => {
      mineBtn.disabled = true;
      try {
        await apiJson(`/api/videos/${encodeURIComponent(v.id)}/mine`, {
          method: "POST",
          body: JSON.stringify({
            phrase: kp.phrase,
            meaning: kp.meaning,
            note: kp.note || "",
            card_type: kp.card_type || "speak",
            deck: "YouTube Immersion",
            start_sec: kp.start_sec || 0,
            end_sec: kp.end_sec || 0,
          }),
        });
        mineBtn.textContent = "Mined ✓";
        showToast("Added phrase to YouTube Immersion deck.");
        loadReviewQueue();
      } catch (err) {
        mineBtn.disabled = false;
        showToast(err.message);
      }
    });

    btns.append(loopBtn, shadowBtn, mineBtn);
    row.append(btns);
    list.append(row);
  }
  sheet.append(list);

  if (bd.comprehension_checks?.length) {
    const det = document.createElement("details");
    det.style.marginTop = "0.75rem";
    const sum = document.createElement("summary");
    sum.style.cursor = "pointer";
    sum.style.fontWeight = "600";
    sum.textContent = `Quick Comprehension Check (${bd.comprehension_checks.length})`;
    det.append(sum);
    for (const chk of bd.comprehension_checks) {
      const box = document.createElement("div");
      box.className = "list-item-card";
      box.style.marginTop = "0.4rem";
      const q = document.createElement("strong");
      q.textContent = chk.question;
      const a = document.createElement("div");
      a.className = "muted small-copy";
      a.textContent = chk.answer;
      box.append(q, a);
      det.append(box);
    }
    sheet.append(det);
  }
}

async function runCurateVideos(query, topicTag, btn = null) {
  const orig = btn ? btn.textContent : "";
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Curating…";
  }
  try {
    const res = await apiJson("/api/videos/curate", {
      method: "POST",
      body: JSON.stringify({ query, topic_tag: topicTag, max_results: 8 }),
    });
    showToast(`Added ${res.added_count} curated video(s) to Watch.`);
    await loadVideos();
  } catch (err) {
    showToast(err.message);
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = orig;
    }
  }
}

function scheduleDeleteVideo(video) {
  state.videos = state.videos.filter((x) => x.id !== video.id);
  if (state.activeVideo?.id === video.id) {
    state.activeVideo = null;
    stopVideoLoop();
    $("video-theater").hidden = true;
  }
  renderWatchTab();
  const entry = {
    commit: () => {
      fetch(`/api/videos/${encodeURIComponent(video.id)}`, {
        method: "DELETE",
        credentials: "same-origin",
        keepalive: true,
      }).catch(() => {});
    },
    timer: null,
  };
  entry.timer = window.setTimeout(() => {
    const idx = state.pendingDeletes.indexOf(entry);
    if (idx !== -1) state.pendingDeletes.splice(idx, 1);
    entry.commit();
  }, 5200);
  state.pendingDeletes.push(entry);
  showToast(`Removed “${video.title}”`, {
    undoFn: () => {
      window.clearTimeout(entry.timer);
      const idx = state.pendingDeletes.indexOf(entry);
      if (idx !== -1) state.pendingDeletes.splice(idx, 1);
      state.videos.unshift(video);
      renderWatchTab();
    },
  });
}

// ── TAB 3: SPEAK (Accent & Pronunciation Lab) ──
async function loadSpeakData() {
  try {
    const data = await apiJson("/api/speak/drills");
    state.drills = data.drills || [];
    state.attempts = data.attempts || [];
    state.troubleSpots = data.trouble_spots || [];
    if (!state.activeDrill && state.drills.length && !state.freeSpeakMode) {
      state.activeDrill = state.drills[0];
    }
    renderSpeakTab();
  } catch (err) {
    showToast(err.message);
  }
}

function renderSpeakTab() {
  const promptBox = $("speak-prompt-box");
  promptBox.replaceChildren();

  const freeWrap = $("speak-free-inputs");
  const modelNormal = $("speak-model-normal-btn");
  const modelSlow = $("speak-model-slow-btn");

  if (state.freeSpeakMode || !state.activeDrill) {
    $("speak-stage-title").textContent = "Free Speak Check";
    freeWrap.hidden = false;
    const p = document.createElement("p");
    p.className = "small-copy";
    p.style.margin = "0";
    p.textContent = "Say anything naturally in your target language (e.g., describe your day or practice a Barcelona cafe order). Neon will tell you what a local heard and how to sharpen clarity.";
    promptBox.append(p);
    modelNormal.hidden = true;
    modelSlow.hidden = true;
  } else {
    const d = state.activeDrill;
    $("speak-stage-title").textContent = d.title;
    freeWrap.hidden = true;
    const p = document.createElement("div");
    p.textContent = d.prompt;
    promptBox.append(p);
    if (d.target_phrase) {
      const ref = document.createElement("div");
      ref.className = "muted small-copy";
      ref.textContent = `Reference: “${d.target_phrase}”`;
      promptBox.append(ref);
      modelNormal.hidden = false;
      modelSlow.hidden = false;
    } else {
      modelNormal.hidden = true;
      modelSlow.hidden = true;
    }
  }

  // Drills list
  const dList = $("drills-list");
  dList.replaceChildren();
  for (const d of state.drills) {
    const item = document.createElement("div");
    item.className = `list-item-card interactive${!state.freeSpeakMode && state.activeDrill?.id === d.id ? " active" : ""}`;
    const top = document.createElement("div");
    top.className = "row-between";
    const t = document.createElement("strong");
    t.textContent = d.title;
    const b = document.createElement("span");
    b.className = "badge";
    b.textContent = d.difficulty || "A2";
    top.append(t, b);
    const sub = document.createElement("div");
    sub.className = "muted small-copy";
    sub.textContent = d.prompt.slice(0, 120) + (d.prompt.length > 120 ? "…" : "");
    item.append(top, sub);
    if (d.last_intelligibility) {
      const m = INTELLIGIBILITY_META[d.last_intelligibility];
      if (m) {
        const pill = document.createElement("span");
        pill.className = `pill ${m.cls}`;
        pill.style.alignSelf = "flex-start";
        pill.textContent = `Last: ${m.label} (${d.completed_count}×)`;
        item.append(pill);
      }
    }
    item.addEventListener("click", () => {
      cancelRecording();
      state.speakEvalSeq += 1;
      state.freeSpeakMode = false;
      state.activeDrill = d;
      $("speak-result-host").hidden = true;
      renderSpeakTab();
    });
    dList.append(item);
  }

  // Trouble spots
  const tList = $("trouble-spots-list");
  tList.replaceChildren();
  if (!state.troubleSpots.length) {
    const p = document.createElement("p");
    p.className = "muted small-copy";
    p.textContent = "No recurring trouble spots logged yet — record a few speaking checks and Neon will track your exact sound patterns here.";
    tList.append(p);
  } else {
    for (const ts of state.troubleSpots) {
      const item = document.createElement("div");
      item.className = "list-item-card";
      if (ts.resolved) item.style.opacity = "0.6";
      const top = document.createElement("div");
      top.className = "row-between";
      const lbl = document.createElement("strong");
      lbl.textContent = ts.label;
      const right = document.createElement("div");
      right.className = "row-inline";
      const cnt = document.createElement("span");
      cnt.className = "pill pill-warn";
      cnt.textContent = `${ts.hit_count}×`;
      const tog = document.createElement("button");
      tog.type = "button";
      tog.className = "btn btn-sm btn-ghost";
      tog.textContent = ts.resolved ? "Reopen" : "Resolved";
      tog.addEventListener("click", async () => {
        await apiJson(`/api/trouble-spots/${encodeURIComponent(ts.id)}`, {
          method: "PATCH",
          body: JSON.stringify({ resolved: !ts.resolved }),
        });
        await loadSpeakData();
      });
      right.append(cnt, tog);
      top.append(lbl, right);
      item.append(top);
      if (ts.last_tip) {
        const tip = document.createElement("div");
        tip.className = "muted small-copy";
        tip.textContent = ts.last_tip;
        item.append(tip);
      }
      tList.append(item);
    }
  }

  // Recent attempts
  const aList = $("recent-attempts-list");
  aList.replaceChildren();
  if (!state.attempts.length) {
    const p = document.createElement("p");
    p.className = "muted small-copy";
    p.textContent = "Your recent voice evaluations will appear here.";
    aList.append(p);
  } else {
    for (const att of state.attempts.slice(0, 6)) {
      const item = document.createElement("div");
      item.className = "list-item-card";
      const meta = INTELLIGIBILITY_META[att.intelligibility] || INTELLIGIBILITY_META.understood_with_accent;
      const top = document.createElement("div");
      top.className = "row-between";
      const pill = document.createElement("span");
      pill.className = `pill ${meta.cls}`;
      pill.textContent = meta.label;
      const dt = document.createElement("span");
      dt.className = "muted";
      dt.style.fontSize = "0.74rem";
      dt.textContent = String(att.created_at || "").slice(0, 10);
      top.append(pill, dt);
      const heard = document.createElement("div");
      heard.className = "small-copy";
      heard.textContent = att.blind_heard ? `Heard: “${att.blind_heard}”` : att.headline;
      item.append(top, heard);
      aList.append(item);
    }
  }
}

// ── TAB 4: DECKS & PROFILE ──
async function loadAllCards() {
  const params = new URLSearchParams();
  const s = $("cards-search-input").value.trim();
  const d = $("cards-deck-filter").value;
  const t = $("cards-type-filter").value;
  if (s) params.set("search", s);
  if (d) params.set("deck", d);
  if (t) params.set("card_type", t);
  try {
    const data = await apiJson(`/api/cards?${params.toString()}`);
    state.allCards = data.cards || [];
    renderCardsTable();
  } catch (err) {
    showToast(err.message);
  }
}

function renderCardsTable() {
  $("cards-total-count").textContent = String(state.allCards.length);

  // Sync deck dropdown choices cleanly
  const deckSel = $("cards-deck-filter");
  const curDeck = deckSel.value;
  const knownDecks = new Set((state.reviewQueue?.decks || []).map((x) => x.deck));
  for (const c of state.allCards) knownDecks.add(c.deck);
  deckSel.replaceChildren();
  const allOpt = document.createElement("option");
  allOpt.value = "";
  allOpt.textContent = "All decks";
  deckSel.append(allOpt);
  for (const name of [...knownDecks].sort()) {
    const opt = document.createElement("option");
    opt.value = name;
    opt.textContent = name;
    opt.selected = name === curDeck;
    deckSel.append(opt);
  }

  const tbody = $("cards-table-body");
  tbody.replaceChildren();
  if (!state.allCards.length) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 6;
    td.className = "muted";
    td.textContent = "No flashcards match the current filter.";
    tr.append(td);
    tbody.append(tr);
    return;
  }

  for (const c of state.allCards) {
    const tr = document.createElement("tr");
    if (c.suspended) tr.style.opacity = "0.55";

    const th = document.createElement("th");
    th.scope = "row";
    th.textContent = c.front;

    const tdBack = document.createElement("td");
    tdBack.dataset.label = "Target";
    tdBack.textContent = c.back;

    const tdDeck = document.createElement("td");
    tdDeck.dataset.label = "Deck";
    const dbadge = document.createElement("span");
    dbadge.className = "badge";
    dbadge.textContent = c.deck;
    tdDeck.append(dbadge);

    const tdType = document.createElement("td");
    tdType.dataset.label = "Type";
    tdType.textContent = c.card_type;

    const tdFsrs = document.createElement("td");
    tdFsrs.dataset.label = "FSRS";
    tdFsrs.className = "num muted";
    tdFsrs.textContent = c.suspended ? "Suspended" : `${c.state} · ${c.reps} reps`;

    const tdAct = document.createElement("td");
    tdAct.dataset.label = "Actions";
    const actions = document.createElement("div");
    actions.className = "row-actions";

    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "btn btn-sm";
    editBtn.textContent = "Edit";
    editBtn.addEventListener("click", () => openCardDialog(c));

    const suspBtn = document.createElement("button");
    suspBtn.type = "button";
    suspBtn.className = "btn btn-sm";
    suspBtn.textContent = c.suspended ? "Resume" : "Pause";
    suspBtn.addEventListener("click", async () => {
      await apiJson(`/api/cards/${encodeURIComponent(c.id)}`, {
        method: "PATCH",
        body: JSON.stringify({ suspended: !c.suspended }),
      });
      await Promise.all([loadAllCards(), loadReviewQueue()]);
    });

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn-icon text-danger";
    delBtn.setAttribute("aria-label", "Delete flashcard");
    delBtn.textContent = "×";
    delBtn.addEventListener("click", () => scheduleDeleteCard(c));

    actions.append(editBtn, suspBtn, delBtn);
    tdAct.append(actions);
    tr.append(th, tdBack, tdDeck, tdType, tdFsrs, tdAct);
    tbody.append(tr);
  }
}

function scheduleDeleteCard(card) {
  state.allCards = state.allCards.filter((x) => x.id !== card.id);
  renderCardsTable();
  const entry = {
    commit: () => {
      fetch(`/api/cards/${encodeURIComponent(card.id)}`, {
        method: "DELETE",
        credentials: "same-origin",
        keepalive: true,
      })
        .then(() => loadReviewQueue())
        .catch(() => {});
    },
    timer: null,
  };
  entry.timer = window.setTimeout(() => {
    const idx = state.pendingDeletes.indexOf(entry);
    if (idx !== -1) state.pendingDeletes.splice(idx, 1);
    entry.commit();
  }, 5200);
  state.pendingDeletes.push(entry);
  showToast(`Deleted card “${card.front.slice(0, 36)}”`, {
    undoFn: () => {
      window.clearTimeout(entry.timer);
      const idx = state.pendingDeletes.indexOf(entry);
      if (idx !== -1) state.pendingDeletes.splice(idx, 1);
      state.allCards.unshift(card);
      renderCardsTable();
    },
  });
}

function openCardDialog(card = null) {
  $("card-dialog-title").textContent = card ? "Edit Flashcard" : "Add Flashcard";
  $("card-edit-id").value = card ? card.id : "";
  $("card-deck-input").value = card ? card.deck : "Ordering & Tapas";
  $("card-type-input").value = card ? card.card_type : "speak";
  $("card-front-input").value = card ? card.front : "";
  $("card-back-input").value = card ? card.back : "";
  $("card-example-input").value = card ? card.example : "";
  $("card-voice-input").value = card ? card.voice_dialect : (state.profile?.spoken_dialect || "es-MX");
  $("card-notes-input").value = card ? card.notes : "";
  $("card-dialog").showModal();
}

function openProfileDialog(mode = "edit") {
  $("profile-mode-input").value = mode;
  const presetWrap = $("profile-preset-wrap");
  if (mode === "new") {
    $("profile-dialog-title").textContent = "New Language Profile";
    presetWrap.hidden = false;
    const sel = $("profile-preset-select");
    sel.replaceChildren();
    for (const pr of state.presets) {
      const opt = document.createElement("option");
      opt.value = pr.key;
      opt.textContent = pr.title;
      sel.append(opt);
    }
    const cust = document.createElement("option");
    cust.value = "custom";
    cust.textContent = "Blank Custom Profile";
    sel.append(cust);
    fillProfileFieldsFromPreset(sel.value);
  } else {
    $("profile-dialog-title").textContent = "Edit Language Profile";
    presetWrap.hidden = true;
    const p = state.profile || {};
    $("profile-name-input").value = p.name || "";
    $("profile-spoken-input").value = p.spoken_dialect || "es-MX";
    $("profile-listening-input").value = p.listening_dialect || "es-ES";
    $("profile-secondary-input").value = p.secondary_lang || "";
    $("profile-cefr-input").value = p.cefr_level || "A2";
    $("profile-goal-title-input").value = p.goal_title || "";
    $("profile-goal-date-input").value = p.goal_date || "";
    $("profile-daily-limit-input").value = String(p.daily_new_limit || 12);
    $("profile-notes-input").value = p.notes || "";
  }
  $("profile-dialog").showModal();
}

function fillProfileFieldsFromPreset(presetKey) {
  const found = state.presets.find((p) => p.key === presetKey);
  const p = found?.profile || {
    name: "New Language",
    spoken_dialect: "es-MX",
    listening_dialect: "es-ES",
    secondary_lang: "",
    cefr_level: "A2",
    goal_title: "",
    goal_date: "",
    daily_new_limit: 12,
    notes: "",
  };
  $("profile-name-input").value = p.name || "";
  $("profile-spoken-input").value = p.spoken_dialect || "";
  $("profile-listening-input").value = p.listening_dialect || "";
  $("profile-secondary-input").value = p.secondary_lang || "";
  $("profile-cefr-input").value = p.cefr_level || "A2";
  $("profile-goal-title-input").value = p.goal_title || "";
  $("profile-goal-date-input").value = p.goal_date || "";
  $("profile-daily-limit-input").value = String(p.daily_new_limit || 12);
  $("profile-notes-input").value = p.notes || "";
}

// ── 3-Minute Placement Check Modal ──
async function openPlacementDialog() {
  $("placement-result-host").hidden = true;
  $("placement-result-host").replaceChildren();
  const host = $("placement-items-host");
  host.replaceChildren();
  const data = await apiJson("/api/placement/items");
  for (const item of data.items || []) {
    const box = document.createElement("div");
    box.className = "list-item-card";
    const lbl = document.createElement("label");
    lbl.htmlFor = `place_${item.id}`;
    lbl.style.fontWeight = "600";
    lbl.textContent = `[${item.level}] ${item.prompt}`;
    const ta = applyNoAutofill(document.createElement("textarea"));
    ta.id = `place_${item.id}`;
    ta.rows = 2;
    ta.dataset.itemId = item.id;
    ta.dataset.prompt = item.prompt;
    ta.placeholder = "Type how you'd answer naturally (or leave blank if unsure)...";
    box.append(lbl, ta);
    host.append(box);
  }
  $("placement-dialog").showModal();
}

// ── AI Tutor Drawer (Zero-Leak Proposal Streaming) ──
function sanitizeStreamingProposals(rawText, { isFinal = false } = {}) {
  const marker = "```language-proposal";
  const completeRe = /```language-proposal[ \t]*(?:\r?\n|\{)[\s\S]*?```/gi;
  const openRe = /```language-proposal[ \t]*(?:\r?\n|\{|$)/i;
  let cleaned = String(rawText || "").replace(completeRe, "");
  let building = false;
  const openM = cleaned.match(openRe);
  if (openM && openM.index !== undefined) {
    cleaned = cleaned.slice(0, openM.index);
    building = true;
  } else if (!isFinal) {
    const lower = cleaned.toLowerCase();
    const maxLen = Math.min(marker.length, cleaned.length);
    for (let k = maxLen; k > 0; k -= 1) {
      if (marker.startsWith(lower.slice(-k))) {
        cleaned = cleaned.slice(0, cleaned.length - k);
        if (k >= 6) building = true;
        break;
      }
    }
  }
  return { text: cleaned.trim(), building };
}

function setAdvisorOpen(open) {
  state.advisorOpen = Boolean(open);
  localStorage.setItem("language.advisorOpen", state.advisorOpen ? "1" : "0");
  $("workspace-layout").classList.toggle("advisor-collapsed", !state.advisorOpen);
  const showScrim = state.advisorOpen && mobileMedia.matches;
  $("advisor-scrim").hidden = !showScrim;
  for (const id of ["toggle-advisor-btn", "mobile-tutor-btn", "suite-advisor-btn"]) {
    const el = $(id);
    if (el) el.setAttribute("aria-expanded", state.advisorOpen ? "true" : "false");
  }
  if (state.advisorOpen) {
    loadTutorThreads();
  }
}

async function loadTutorThreads() {
  if (state.tutorThreadsInFlight) return state.tutorThreadsInFlight;
  state.tutorThreadsInFlight = (async () => {
    try {
      const data = await apiJson("/api/tutor/threads");
      state.threads = data.threads || [];
      if (!state.activeThreadId || !state.threads.some((t) => t.id === state.activeThreadId)) {
        state.activeThreadId = state.threads[0]?.id || "";
      }
      renderThreadSelect();
      if (state.activeThreadId) await loadTutorMessages(state.activeThreadId);
    } catch (err) {
      showToast(err.message);
    } finally {
      state.tutorThreadsInFlight = null;
    }
  })();
  return state.tutorThreadsInFlight;
}

function renderThreadSelect() {
  const sel = $("chat-thread-select");
  sel.replaceChildren();
  for (const t of state.threads) {
    const opt = document.createElement("option");
    opt.value = t.id;
    opt.textContent = t.title;
    opt.selected = t.id === state.activeThreadId;
    sel.append(opt);
  }
  $("chat-delete-thread-btn").hidden = state.threads.length <= 1;
}

async function loadTutorMessages(threadId) {
  const data = await apiJson(`/api/tutor/threads/${encodeURIComponent(threadId)}/messages`);
  state.messages = data.messages || [];
  renderTutorMessages();
}

function renderTutorMessages() {
  const box = $("advisor-messages");
  box.replaceChildren();
  if (!state.messages.length) {
    const intro = document.createElement("div");
    intro.className = "msg-bubble assistant";
    intro.textContent =
      "¡Hola! Ask me to generate custom Barcelona flashcards, build a speaking drill from your Accent Trouble Log, or run a live Spanish tapas bar roleplay.";
    box.append(intro);
    return;
  }
  for (const m of state.messages) {
    const el = document.createElement("div");
    el.className = `msg-bubble ${m.role}`;
    const prose = document.createElement("div");
    prose.className = "msg-prose";
    renderMarkdown(prose, m.content || "");
    el.append(prose);

    const proposals = Array.isArray(m.proposals) ? m.proposals : [];
    const pendingProps = proposals.filter((p) => p.status === "pending");
    if (pendingProps.length > 1) {
      const bulk = document.createElement("div");
      bulk.className = "row-inline";
      bulk.style.marginTop = "0.5rem";
      const applyAll = document.createElement("button");
      applyAll.type = "button";
      applyAll.className = "btn btn-sm btn-primary";
      applyAll.textContent = `Apply All (${pendingProps.length})`;
      applyAll.addEventListener("click", async () => {
        for (const p of pendingProps) {
          await applyTutorProposal(m.id, p.id);
        }
      });
      bulk.append(applyAll);
      el.append(bulk);
    }

    for (const p of proposals) {
      const pc = document.createElement("div");
      pc.className = `proposal-card ${p.status || "pending"}`;
      const pt = document.createElement("strong");
      pt.textContent = p.title || p.kind;
      const ps = document.createElement("div");
      ps.className = "small-copy muted";
      ps.textContent = p.applied_summary || p.summary || "";
      pc.append(pt, ps);

      if (p.status === "pending") {
        const row = document.createElement("div");
        row.className = "row-inline";
        const ap = document.createElement("button");
        ap.type = "button";
        ap.className = "btn btn-sm btn-primary";
        ap.textContent = "Apply";
        ap.addEventListener("click", () => applyTutorProposal(m.id, p.id));
        const dm = document.createElement("button");
        dm.type = "button";
        dm.className = "btn btn-sm btn-ghost";
        dm.textContent = "Dismiss";
        dm.addEventListener("click", () => dismissTutorProposal(m.id, p.id));
        row.append(ap, dm);
        pc.append(row);
      } else {
        const st = document.createElement("span");
        st.className = `pill ${p.status === "applied" ? "pill-ok" : "badge"}`;
        st.style.alignSelf = "flex-start";
        st.textContent = p.status === "applied" ? "Applied" : "Dismissed";
        pc.append(st);
      }
      el.append(pc);
    }

    if (m.role === "assistant" && m.model) {
      const meta = document.createElement("div");
      meta.className = "msg-meta";
      const info = document.createElement("span");
      info.textContent = `${m.model}${m.duration_seconds ? ` · ${m.duration_seconds}s` : ""}`;
      meta.append(info);
      el.append(meta);
    }
    box.append(el);
  }
  box.scrollTop = box.scrollHeight;
}

async function applyTutorProposal(messageId, proposalId) {
  try {
    const res = await apiJson("/api/tutor/proposals/apply", {
      method: "POST",
      body: JSON.stringify({ message_id: messageId, proposal_id: proposalId }),
    });
    showToast(res.summary || "Applied Tutor proposal.");
    await Promise.all([
      loadTutorMessages(state.activeThreadId),
      loadReviewQueue(),
      loadSpeakData(),
      loadVideos(),
      loadAllCards(),
    ]);
  } catch (err) {
    showToast(err.message);
  }
}

async function dismissTutorProposal(messageId, proposalId) {
  await apiJson("/api/tutor/proposals/dismiss", {
    method: "POST",
    body: JSON.stringify({ message_id: messageId, proposal_id: proposalId }),
  });
  await loadTutorMessages(state.activeThreadId);
}

async function sendTutorMessage(text) {
  const clean = text.trim();
  if (!clean || state.tutorStreaming) return;
  if (!state.activeThreadId) await loadTutorThreads();
  if (!state.activeThreadId) return;

  state.tutorStreaming = true;
  $("chat-send-btn").disabled = true;
  $("chat-cancel-btn").hidden = false;
  const startedAt = Date.now();
  const statusEl = $("advisor-status");
  const timer = window.setInterval(() => {
    const sec = Math.floor((Date.now() - startedAt) / 1000);
    statusEl.textContent = `Tutor working… ${sec}s`;
  }, 500);

  const box = $("advisor-messages");
  const uEl = document.createElement("div");
  uEl.className = "msg-bubble user";
  uEl.textContent = clean;
  box.append(uEl);

  const aEl = document.createElement("div");
  aEl.className = "msg-bubble assistant";
  const actEl = document.createElement("div");
  actEl.className = "chat-live-activity";
  actEl.textContent = "Reading your language profile…";
  const proseEl = document.createElement("div");
  proseEl.className = "msg-prose";
  const pendingEl = document.createElement("div");
  pendingEl.className = "proposal-card proposal-pending";
  pendingEl.hidden = true;
  aEl.append(actEl, proseEl, pendingEl);
  box.append(aEl);

  let autoScroll = true;
  const yieldScroll = () => {
    autoScroll = false;
  };
  box.addEventListener("wheel", yieldScroll, { passive: true, once: true });
  box.addEventListener("touchmove", yieldScroll, { passive: true, once: true });
  box.scrollTop = box.scrollHeight;

  let lastRenderAt = 0;
  let latestText = "";

  const flushRender = (force = false) => {
    const now = Date.now();
    if (!force && now - lastRenderAt < 65) return;
    lastRenderAt = now;
    const { text: safeText, building } = sanitizeStreamingProposals(latestText, { isFinal: force });
    renderMarkdown(proseEl, safeText);
    if (building && !force) {
      pendingEl.textContent = "Preparing actionable proposal card…";
      pendingEl.hidden = false;
    } else {
      pendingEl.hidden = true;
    }
    if (autoScroll) box.scrollTop = box.scrollHeight;
  };

  try {
    const resp = await apiFetch(`/api/tutor/threads/${encodeURIComponent(state.activeThreadId)}/stream`, {
      method: "POST",
      body: JSON.stringify({ message: clean }),
    });
    if (!resp.ok || !resp.body) {
      const err = await resp.json().catch(() => ({}));
      throw new Error(err.detail || `Tutor error (${resp.status})`);
    }
    const reader = resp.body.getReader();
    const dec = new TextDecoder();
    let buf = "";
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      const lines = buf.split("\n");
      buf = lines.pop() || "";
      for (const line of lines) {
        if (!line.startsWith("data:")) continue;
        let ev;
        try {
          ev = JSON.parse(line.slice(5).trim());
        } catch {
          continue;
        }
        if (ev.type === "delta") {
          latestText = ev.content || "";
          actEl.hidden = Boolean(latestText);
          flushRender(false);
        } else if (ev.type === "proposal_building") {
          if (ev.building) {
            pendingEl.textContent = ev.titles?.length
              ? `Preparing proposal: ${ev.titles.join(", ")}…`
              : "Preparing actionable proposal card…";
            pendingEl.hidden = false;
          } else {
            pendingEl.hidden = true;
          }
        } else if (ev.type === "step") {
          actEl.hidden = false;
          actEl.textContent = `Running ${ev.step?.tool || "tool"}…`;
        } else if (ev.type === "error") {
          throw new Error(ev.error || "Tutor turn failed.");
        } else if (ev.type === "done") {
          await loadTutorMessages(state.activeThreadId);
          return;
        }
      }
    }
    flushRender(true);
  } catch (err) {
    actEl.hidden = true;
    pendingEl.hidden = true;
    proseEl.textContent = `Error: ${err.message}`;
    showToast(err.message);
  } finally {
    window.clearInterval(timer);
    state.tutorStreaming = false;
    $("chat-send-btn").disabled = false;
    $("chat-cancel-btn").hidden = true;
    statusEl.textContent = "Ready";
  }
}

function openAdvisorWithPrompt(prompt) {
  setAdvisorOpen(true);
  $("advisor-input").value = prompt;
  $("advisor-input").focus();
}

// ── Tabs & URL Hash Sync ──
function switchTab(tabKey, { updateHash = true } = {}) {
  cancelRecording();
  const valid = new Set(["review", "watch", "speak", "decks"]);
  const next = valid.has(tabKey) ? tabKey : "review";
  state.activeTab = next;

  for (const key of valid) {
    const btn = $(`tab-${key}`);
    const panel = $(`panel-${key}`);
    const selected = key === next;
    btn.setAttribute("aria-selected", selected ? "true" : "false");
    panel.hidden = !selected;
    if (selected) btn.scrollIntoView({ block: "nearest", inline: "center" });
  }
  if (updateHash) {
    const params = new URLSearchParams(window.location.hash.replace(/^#/, ""));
    params.set("tab", next);
    history.replaceState(null, "", `#${params.toString()}`);
  }
  if (next === "watch") loadVideos();
  if (next === "speak") loadSpeakData();
  if (next === "decks") loadAllCards();
}

function applyHashState({ resetDefaults = false } = {}) {
  const params = new URLSearchParams(window.location.hash.replace(/^#/, ""));
  const tab = params.get("tab") || (resetDefaults ? "review" : state.activeTab);
  switchTab(tab, { updateHash: false });
}

// ── Resizer Drag & Keyboard ──
function initAdvisorResizer() {
  const resizer = $("advisor-resizer");
  const root = document.documentElement;
  const saved = Number(localStorage.getItem("language.advisorWidthPx") || 0);
  if (saved >= 340 && saved <= 900) {
    state.advisorWidthPx = saved;
    root.style.setProperty("--advisor-width", `${saved}px`);
  }

  const clampWidth = (px) => {
    const w = window.innerWidth;
    const maxW = Math.max(460, Math.min(Math.floor(0.72 * w), w - 360));
    return Math.max(340, Math.min(maxW, Math.round(px)));
  };

  const setWidth = (px) => {
    const clamped = clampWidth(px);
    state.advisorWidthPx = clamped;
    root.style.setProperty("--advisor-width", `${clamped}px`);
    resizer.setAttribute("aria-valuenow", String(clamped));
    localStorage.setItem("language.advisorWidthPx", String(clamped));
  };

  let dragging = false;
  resizer.addEventListener("pointerdown", (e) => {
    dragging = true;
    resizer.classList.add("dragging");
    resizer.setPointerCapture(e.pointerId);
  });
  resizer.addEventListener("pointermove", (e) => {
    if (!dragging) return;
    setWidth(e.clientX);
  });
  const stopDrag = () => {
    if (!dragging) return;
    dragging = false;
    resizer.classList.remove("dragging");
  };
  resizer.addEventListener("pointerup", stopDrag);
  resizer.addEventListener("pointercancel", stopDrag);
  resizer.addEventListener("dblclick", () => setWidth(480));
  resizer.addEventListener("keydown", (e) => {
    if (e.key === "ArrowLeft") {
      e.preventDefault();
      setWidth(state.advisorWidthPx - 24);
    } else if (e.key === "ArrowRight") {
      e.preventDefault();
      setWidth(state.advisorWidthPx + 24);
    } else if (e.key === "Home") {
      e.preventDefault();
      setWidth(340);
    } else if (e.key === "End") {
      e.preventDefault();
      setWidth(640);
    }
  });
}

// ── Event Binding ──
function wireEvents() {
  $("dev-login-btn").addEventListener("click", async () => {
    try {
      await apiJson("/api/auth/dev", { method: "POST" });
      await bootAuthenticated();
    } catch (err) {
      $("auth-error").textContent = err.message;
      $("auth-error").hidden = false;
    }
  });

  const doLogout = async () => {
    cancelRecording();
    flushPendingDeletes();
    stopActiveAudio();
    stopVideoLoop();
    await clearPendingReviews();
    if (navigator.serviceWorker?.controller) {
      navigator.serviceWorker.controller.postMessage({ type: "CLEAR_USER_CACHES" });
    }
    await apiFetch("/api/auth/logout", { method: "POST" }).catch(() => {});
    showAuthGate();
    $("dev-login-wrap").hidden = !state.config.dev_bypass_enabled;
    initGoogleSignIn();
  };
  $("logout-btn").addEventListener("click", doLogout);
  $("suite-logout-btn").addEventListener("click", doLogout);

  $("toggle-advisor-btn").addEventListener("click", () => setAdvisorOpen(!state.advisorOpen));
  $("mobile-tutor-btn").addEventListener("click", () => setAdvisorOpen(!state.advisorOpen));
  $("suite-advisor-btn").addEventListener("click", () => {
    $("suite-switcher-popover")?.hidePopover?.();
    setAdvisorOpen(!state.advisorOpen);
  });
  $("chat-close-btn").addEventListener("click", () => setAdvisorOpen(false));
  $("advisor-scrim").addEventListener("click", () => setAdvisorOpen(false));

  const toggleAccentMode = async () => {
    const next = state.user?.accent_mode === "fast" ? "neon" : "fast";
    const res = await apiJson("/api/preferences", {
      method: "PATCH",
      body: JSON.stringify({ accent_mode: next }),
    });
    if (state.user) state.user.accent_mode = res.accent_mode;
    syncProfileChrome();
    if (state.activeTab === "review" && !state.recorder) {
      renderReviewTab();
    }
    showToast(
      res.accent_mode === "fast"
        ? "Switched to Fast Helium (~1s flashcard checks)."
        : "Switched to Two-Pass Gemini Neon (deep accent coaching).",
    );
  };
  $("accent-mode-btn").addEventListener("click", toggleAccentMode);
  $("speak-mode-badge").addEventListener("click", toggleAccentMode);
  $("suite-accent-mode-btn").addEventListener("click", () => {
    $("suite-switcher-popover")?.hidePopover?.();
    toggleAccentMode();
  });

  // Tabs
  document.querySelectorAll("#main-tablist .tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });
  document.querySelectorAll("[data-jump-tab]").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.jumpTab));
  });
  $("review-practice-more-btn").addEventListener("click", () => {
    state.reviewDeckFilter = "";
    loadReviewQueue();
  });

  // Watch events
  $("video-paste-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const input = $("video-url-input");
    const btn = $("video-paste-btn");
    const url = input.value.trim();
    if (!url) return;
    btn.disabled = true;
    try {
      const res = await apiJson("/api/videos/add", {
        method: "POST",
        body: JSON.stringify({ url }),
      });
      input.value = "";
      await loadVideos();
      openVideoTheater(res.video);
      showToast("Added YouTube video! Tap 'Break Down with Gemini' for key phrases.");
    } catch (err) {
      showToast(err.message);
    } finally {
      btn.disabled = false;
    }
  });

  $("video-search-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const q = $("video-search-input").value.trim();
    if (!q) return;
    runCurateVideos(q, "Custom Search", $("video-curate-btn"));
  });

  document.querySelectorAll("#video-status-filters .chip").forEach((ch) => {
    ch.addEventListener("click", () => {
      state.videoStatusFilter = ch.dataset.videoStatus;
      document.querySelectorAll("#video-status-filters .chip").forEach((x) => {
        x.classList.toggle("active", x === ch);
      });
      loadVideos();
    });
  });

  $("theater-close-btn").addEventListener("click", () => {
    cancelRecording();
    state.shadowEvalSeq += 1;
    stopVideoLoop();
    state.activeVideo = null;
    $("video-theater").hidden = true;
  });
  $("loop-stop-btn").addEventListener("click", stopVideoLoop);

  $("theater-analyze-btn").addEventListener("click", async () => {
    if (!state.activeVideo) return;
    const btn = $("theater-analyze-btn");
    btn.disabled = true;
    btn.textContent = "Analyzing with Gemini…";
    try {
      const res = await apiJson(`/api/videos/${encodeURIComponent(state.activeVideo.id)}/analyze`, {
        method: "POST",
      });
      state.activeVideo = res.video;
      renderTheaterHeaderAndSheet();
      await loadVideos();
      showToast("Study breakdown ready — tap any phrase to loop & shadow!");
    } catch (err) {
      showToast(err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "Break Down with Gemini";
    }
  });

  $("theater-watched-btn").addEventListener("click", async () => {
    if (!state.activeVideo) return;
    const next = state.activeVideo.status === "watched" ? "queued" : "watched";
    const res = await apiJson(`/api/videos/${encodeURIComponent(state.activeVideo.id)}`, {
      method: "PATCH",
      body: JSON.stringify({ status: next }),
    });
    state.activeVideo = res.video;
    renderTheaterHeaderAndSheet();
    await loadVideos();
  });

  // Speak Lab events
  $("speak-free-btn").addEventListener("click", () => {
    cancelRecording();
    state.speakEvalSeq += 1;
    state.freeSpeakMode = !state.freeSpeakMode;
    $("speak-free-btn").textContent = state.freeSpeakMode ? "Back to Drills" : "Free Speak";
    $("speak-result-host").hidden = true;
    renderSpeakTab();
  });

  $("speak-model-normal-btn").addEventListener("click", () => {
    if (!state.activeDrill?.target_phrase) return;
    playPhraseAudio(
      state.activeDrill.target_phrase,
      state.profile?.spoken_dialect || "es-MX",
      "normal",
      $("speak-model-normal-btn"),
    );
  });

  $("speak-model-slow-btn").addEventListener("click", () => {
    if (!state.activeDrill?.target_phrase) return;
    playPhraseAudio(
      state.activeDrill.target_phrase,
      state.profile?.spoken_dialect || "es-MX",
      "slow",
      $("speak-model-slow-btn"),
    );
  });

  $("speak-record-btn").addEventListener("click", () => {
    const btn = $("speak-record-btn");
    const lbl = $("speak-record-label");
    const timer = $("speak-timer");
    const isFree = state.freeSpeakMode || !state.activeDrill;
    const targetDrillId = isFree ? "" : state.activeDrill.id;
    toggleRecording({
      key: `speak:${targetDrillId || "free"}`,
      onStart: () => {
        state.speakEvalSeq += 1;
        $("speak-result-host").hidden = true;
        $("speak-result-host").replaceChildren();
        btn.classList.add("recording");
        lbl.textContent = "Stop & Evaluate";
        timer.textContent = "0:00";
      },
      onTick: (sec) => {
        timer.textContent = formatDuration(sec);
      },
      onCancel: () => {
        btn.classList.remove("recording");
        btn.disabled = false;
        lbl.textContent = "Tap to Record";
      },
      onError: (msg) => {
        btn.classList.remove("recording");
        lbl.textContent = "Tap to Record";
        showToast(msg);
      },
      onStop: async ({ blob, mimeType, durationSec }) => {
        const mySeq = ++state.speakEvalSeq;
        btn.classList.remove("recording");
        btn.disabled = true;
        const evalStart = Date.now();
        lbl.textContent = state.user?.accent_mode === "fast" ? "Evaluating (Fast)…" : "Evaluating with Neon…";
        const evalTimer = window.setInterval(() => {
          const s = Math.max(1, Math.floor((Date.now() - evalStart) / 1000));
          lbl.textContent = `Evaluating (${s}s)…`;
        }, 500);
        try {
          const promptText = isFree ? "Free speaking practice" : state.activeDrill.prompt;
          const targetText = isFree ? $("free-target-input").value.trim() : state.activeDrill.target_phrase || "";
          const res = await evaluateAudioBlob({
            blob,
            mimeType,
            durationSec,
            promptText,
            targetText,
            drillId: targetDrillId,
          });
          if (mySeq !== state.speakEvalSeq) return;
          renderFeedbackCard($("speak-result-host"), res, {
            targetText,
            voiceDialect: state.profile?.spoken_dialect || "es-MX",
          });
          await loadSpeakData();
        } catch (err) {
          if (mySeq === state.speakEvalSeq) showToast(err.message);
        } finally {
          window.clearInterval(evalTimer);
          btn.disabled = false;
          lbl.textContent = "Tap to Record";
        }
      },
    });
  });

  $("add-drill-btn").addEventListener("click", () => $("drill-dialog").showModal());
  $("drill-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    await apiJson("/api/speak/drills", {
      method: "POST",
      body: JSON.stringify({
        title: $("drill-title-input").value.trim(),
        category: $("drill-category-input").value,
        difficulty: $("drill-diff-input").value.trim(),
        prompt: $("drill-prompt-input").value.trim(),
        target_phrase: $("drill-target-input").value.trim(),
      }),
    });
    $("drill-form").reset();
    $("drill-dialog").close();
    await loadSpeakData();
    showToast("Created new speaking drill.");
  });

  $("drill-troubles-tutor-btn").addEventListener("click", () => {
    openAdvisorWithPrompt(
      "Review my Accent Trouble Log and recent speaking evaluations, then propose a targeted minimal-pair speaking drill and 5 flashcards for my top recurring sound issues.",
    );
  });

  // Decks & Profile events
  $("add-card-btn").addEventListener("click", () => openCardDialog(null));
  $("card-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const editId = $("card-edit-id").value;
    const payload = {
      deck: $("card-deck-input").value.trim(),
      card_type: $("card-type-input").value,
      front: $("card-front-input").value.trim(),
      back: $("card-back-input").value.trim(),
      example: $("card-example-input").value.trim(),
      voice_dialect: $("card-voice-input").value,
      notes: $("card-notes-input").value.trim(),
    };
    if (editId) {
      await apiJson(`/api/cards/${encodeURIComponent(editId)}`, {
        method: "PATCH",
        body: JSON.stringify(payload),
      });
    } else {
      await apiJson("/api/cards", { method: "POST", body: JSON.stringify(payload) });
    }
    $("card-dialog").close();
    await Promise.all([loadAllCards(), loadReviewQueue()]);
    showToast(editId ? "Updated flashcard." : "Added flashcard.");
  });

  let searchDebounce = null;
  $("cards-search-input").addEventListener("input", () => {
    window.clearTimeout(searchDebounce);
    searchDebounce = window.setTimeout(loadAllCards, 180);
  });
  $("cards-deck-filter").addEventListener("change", loadAllCards);
  $("cards-type-filter").addEventListener("change", loadAllCards);

  $("profile-switcher").addEventListener("change", async (e) => {
    flushPendingDeletes();
    await apiJson(`/api/profiles/${encodeURIComponent(e.target.value)}/activate`, { method: "POST" });
    await bootAuthenticated();
  });
  $("edit-profile-btn").addEventListener("click", () => openProfileDialog("edit"));
  $("new-profile-btn").addEventListener("click", () => openProfileDialog("new"));
  $("profile-preset-select").addEventListener("change", (e) => fillProfileFieldsFromPreset(e.target.value));

  $("profile-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const mode = $("profile-mode-input").value;
    const payload = {
      name: $("profile-name-input").value.trim(),
      spoken_dialect: $("profile-spoken-input").value.trim(),
      listening_dialect: $("profile-listening-input").value.trim(),
      secondary_lang: $("profile-secondary-input").value.trim(),
      cefr_level: $("profile-cefr-input").value,
      goal_title: $("profile-goal-title-input").value.trim(),
      goal_date: $("profile-goal-date-input").value.trim(),
      daily_new_limit: Number($("profile-daily-limit-input").value || 12),
      notes: $("profile-notes-input").value.trim(),
    };
    if (mode === "new") {
      payload.preset_key = $("profile-preset-select").value;
      await apiJson("/api/profiles", { method: "POST", body: JSON.stringify(payload) });
    } else {
      await apiJson(`/api/profiles/${encodeURIComponent(state.profile.id)}`, {
        method: "PATCH",
        body: JSON.stringify(payload),
      });
    }
    $("profile-dialog").close();
    await bootAuthenticated();
    showToast(mode === "new" ? "Created language profile & starter deck!" : "Saved profile.");
  });

  $("open-placement-btn").addEventListener("click", openPlacementDialog);
  $("placement-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = $("placement-submit-btn");
    const responses = [];
    $("placement-items-host")
      .querySelectorAll("textarea")
      .forEach((ta) => {
        responses.push({ id: ta.dataset.itemId, prompt: ta.dataset.prompt, answer: ta.value.trim() });
      });
    btn.disabled = true;
    btn.textContent = "Evaluating with Neon…";
    try {
      const res = await apiJson("/api/placement/evaluate", {
        method: "POST",
        body: JSON.stringify({ responses }),
      });
      state.profile = res.profile;
      syncProfileChrome();
      const host = $("placement-result-host");
      host.replaceChildren();
      host.hidden = false;
      const box = document.createElement("div");
      box.className = "feedback-card";
      const pill = document.createElement("span");
      pill.className = "pill pill-ok";
      pill.style.alignSelf = "flex-start";
      pill.textContent = `Calibrated Level: ${res.placement.cefr_level}`;
      const sum = document.createElement("p");
      sum.className = "small-copy";
      sum.textContent = res.placement.summary;
      box.append(pill, sum);
      host.append(box);
      showToast(`Profile calibrated to ${res.placement.cefr_level}.`);
    } catch (err) {
      showToast(err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "Calibrate My Level";
    }
  });

  $("open-usage-btn").addEventListener("click", async () => {
    const body = $("usage-dialog-body");
    body.textContent = "Loading…";
    $("usage-dialog").showModal();
    try {
      const data = await apiJson("/api/admin/usage");
      body.replaceChildren();
      const summary = document.createElement("div");
      summary.className = "list-item-card";
      summary.textContent = `Month ${data.month}: ${data.total_tokens.toLocaleString()} tokens · Est. $${Number(data.estimated_usd || 0).toFixed(4)} (${data.calls} calls)`;
      body.append(summary);
      for (const row of data.breakdown || []) {
        const r = document.createElement("div");
        r.className = "list-item-card";
        r.textContent = `${row.workflow} (${row.model}) — ${row.calls} calls · ${Number(row.total_tokens || 0).toLocaleString()} tok · $${Number(row.estimated_usd || 0).toFixed(4)}`;
        body.append(r);
      }
    } catch (err) {
      body.textContent = err.message;
    }
  });

  // Tutor events
  $("chat-reset-btn").addEventListener("click", async () => {
    const res = await apiJson("/api/tutor/threads", {
      method: "POST",
      body: JSON.stringify({ title: `${state.profile?.name || "Language"} Tutor` }),
    });
    state.activeThreadId = res.thread.id;
    await loadTutorThreads();
  });
  $("chat-thread-select").addEventListener("change", (e) => {
    state.activeThreadId = e.target.value;
    loadTutorMessages(state.activeThreadId);
  });
  $("chat-delete-thread-btn").addEventListener("click", async () => {
    if (!state.activeThreadId) return;
    const ok = await showConfirmDialog("Delete Tutor Thread?", "This permanently removes this conversation.", "Delete");
    if (!ok) return;
    await apiJson(`/api/tutor/threads/${encodeURIComponent(state.activeThreadId)}`, { method: "DELETE" });
    state.activeThreadId = "";
    await loadTutorThreads();
  });
  $("chat-cancel-btn").addEventListener("click", () => {
    apiJson("/api/tutor/cancel", { method: "POST" }).catch(() => {});
  });
  document.querySelectorAll("[data-quick-prompt]").forEach((btn) => {
    btn.addEventListener("click", () => sendTutorMessage(btn.dataset.quickPrompt));
  });
  $("advisor-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      if (e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      $("advisor-form").requestSubmit();
    }
  });
  $("advisor-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const ta = $("advisor-input");
    const msg = ta.value.trim();
    if (!msg) return;
    ta.value = "";
    sendTutorMessage(msg);
  });
  $("undo-toast-close").addEventListener("click", hideToast);

  // Global keyboard shortcuts
  document.addEventListener("keydown", (e) => {
    if ($("app-shell")?.hidden) return;
    if (document.querySelector("dialog:modal")) return;

    if ((e.metaKey || e.ctrlKey) && e.key === ".") {
      e.preventDefault();
      setAdvisorOpen(!state.advisorOpen);
      return;
    }
    if (e.key === "Escape" && state.advisorOpen && mobileMedia.matches) {
      setAdvisorOpen(false);
      return;
    }
    const tag = (e.target?.tagName || "").toLowerCase();
    if (tag === "input" || tag === "textarea" || tag === "select" || e.target?.isContentEditable) return;

    if (e.key === "a" || e.key === "A") {
      e.preventDefault();
      setAdvisorOpen(!state.advisorOpen);
      return;
    }
    if (state.activeTab === "review" && e.key === " " && !state.cardRevealed && $("reveal-card-btn")) {
      e.preventDefault();
      state.cardRevealed = true;
      renderReviewTab();
      return;
    }
    if (state.activeTab === "review" && state.cardRevealed && ["1", "2", "3", "4"].includes(e.key)) {
      const card = state.reviewQueue?.cards?.[state.reviewIndex];
      if (card) {
        e.preventDefault();
        submitReviewGrade(card, Number(e.key));
        return;
      }
    }
    const tabMap = { 1: "review", 2: "watch", 3: "speak", 4: "decks" };
    if (tabMap[e.key]) {
      e.preventDefault();
      switchTab(tabMap[e.key]);
    }
  });

  window.addEventListener("hashchange", () => applyHashState({ resetDefaults: true }));
  window.addEventListener("online", syncPendingReviews);
}

// ── Boot Sequence ──
async function bootAuthenticated() {
  const me = await apiJson("/api/auth/me");
  if (me.config) state.config = me.config;
  if (!me.authenticated || !me.user) {
    showAuthGate();
    $("dev-login-wrap").hidden = !state.config.dev_bypass_enabled;
    initGoogleSignIn();
    return false;
  }
  state.user = me.user;
  state.profile = me.profile;
  state.profiles = me.profiles || [];
  state.presets = me.presets || [];
  state.suite = me.suite || null;
  state.capabilities = me.capabilities || {};

  $("auth-view").hidden = true;
  $("app-shell").hidden = false;
  $("user-pill").textContent = me.user.email;

  syncProfileChrome();
  renderSuiteSwitcher();

  const savedOpen = localStorage.getItem("language.advisorOpen");
  const defaultOpen = !mobileMedia.matches && savedOpen !== "0";
  setAdvisorOpen(savedOpen === "1" ? !mobileMedia.matches || false : defaultOpen);

  applyHashState({ resetDefaults: false });
  await Promise.all([loadReviewQueue(), refreshOfflineBadge()]);
  syncPendingReviews();
  return true;
}

async function init() {
  syncTimezoneCookie();
  let lastSeenLocalDate = localPlainDateIso();
  let lastSeenTz = detectClientTimezone();
  const handleRollover = () => {
    if (document.visibilityState && document.visibilityState !== "visible") return;
    const nowTz = syncTimezoneCookie();
    const nowDate = localPlainDateIso();
    if (nowTz !== lastSeenTz || nowDate !== lastSeenLocalDate) {
      lastSeenTz = nowTz;
      lastSeenLocalDate = nowDate;
      if (state.user) {
        syncProfileChrome();
        loadReviewQueue().catch(() => {});
      }
    }
  };
  document.addEventListener("visibilitychange", handleRollover);
  window.addEventListener("pageshow", handleRollover);

  installOverlayFallbacks();
  initAdvisorResizer();
  wireEvents();

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }

  try {
    await bootAuthenticated();
  } catch {
    try {
      state.config = await apiJson("/api/config");
    } catch {
      // ignore
    }
    showAuthGate();
    $("dev-login-wrap").hidden = !state.config.dev_bypass_enabled;
    initGoogleSignIn();
  }
}

init();
