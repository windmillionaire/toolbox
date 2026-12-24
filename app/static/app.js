import { renderBarChart, renderLineChart } from "./charts.js";
import { renderMarkdown } from "./markdown.js";
import {
  checkServerAwake,
  compressImageToDataUrl,
  enqueuePendingLog,
  listPendingLogs,
  removePendingLog,
} from "./offline_queue.js";

const state = {
  user: null,
  config: {},
  days: 30,
  activeTab: "today",
  timelineFilter: "all",
  dashboard: null,
  entries: [],
  vitals: [],
  meds: [],
  labs: [],
  doctorSummary: null,
  reviews: [],
  threads: [],
  activeThreadId: "",
  activeMessages: [],
  activeProposals: [],
  advisorOpen: false,
  advisorStreaming: false,
  attachedFile: null,
  attachedDataUrl: "",
};

const $ = (id) => document.getElementById(id);

function localIsoDate() {
  const d = new Date();
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

function localIsoDatetime() {
  const d = new Date();
  return `${localIsoDate()}T${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

async function apiJson(url, opts = {}) {
  const resp = await fetch(url, {
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
    ...opts,
  });
  if (resp.status === 401) {
    showAuthGate();
    throw new Error("Please sign in.");
  }
  if (!resp.ok) {
    const body = await resp.json().catch(() => ({}));
    throw new Error(body.detail || body.error || `Request failed (${resp.status})`);
  }
  return await resp.json();
}

function setText(id, txt) {
  const el = $(id);
  if (el) el.textContent = txt;
}

// ── Native <dialog> light-dismiss Safari fallback (Modern Web Guidance) ──────

function initDialogFallbacks() {
  if (!("closedBy" in HTMLDialogElement.prototype)) {
    const outside = (e, dialog) => {
      const r = dialog.getBoundingClientRect();
      return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    };
    for (const dialog of document.querySelectorAll('dialog[closedby="any"]')) {
      let pressedOutside = false;
      dialog.addEventListener("pointerdown", (e) => {
        pressedOutside = outside(e, dialog);
      });
      dialog.addEventListener("pointerup", (e) => {
        if (pressedOutside && outside(e, dialog)) dialog.close();
      });
    }
  }
  for (const dialog of document.querySelectorAll("dialog")) {
    dialog.addEventListener("close", () => {
      dialog.returnValue = "";
    });
  }
  for (const btn of document.querySelectorAll("[data-close-dialog]")) {
    btn.addEventListener("click", () => {
      const target = $(btn.dataset.closeDialog);
      if (target && target.open) target.close();
    });
  }
}

// ── Service Worker & Offline Queue ───────────────────────────────────────────

async function registerServiceWorker() {
  if ("serviceWorker" in navigator) {
    try {
      await navigator.serviceWorker.register("/sw.js", { scope: "/" });
    } catch {
      // Ignore SW registration failures on non-HTTPS dev
    }
  }
}

async function refreshOfflineQueueBanner() {
  const pending = await listPendingLogs();
  const banner = $("offline-queue-banner");
  const pill = $("offline-pill");
  if (!pending.length) {
    banner.hidden = true;
    pill.hidden = true;
    return;
  }
  pill.hidden = false;
  pill.textContent = `${pending.length} queued`;
  banner.hidden = false;
  setText("offline-queue-title", `${pending.length} offline log${pending.length > 1 ? "s" : ""} waiting to sync`);
  setText("offline-queue-detail", "Saved safely on this device — will sync automatically when the server is awake.");
  const wakeLink = $("wake-server-link");
  if (state.config.wake_origin) {
    wakeLink.href = `${state.config.wake_origin}/?next=health`;
    wakeLink.hidden = false;
  } else {
    wakeLink.hidden = true;
  }
}

async function flushOfflineQueue(silent = false) {
  const pending = await listPendingLogs();
  if (!pending.length) return;
  const awake = await checkServerAwake(2500);
  if (!awake) {
    if (!silent) setText("omni-status", "Server is still asleep — queued items are safe locally.");
    return;
  }
  const btn = $("sync-queue-btn");
  if (btn) btn.disabled = true;
  try {
    const res = await apiJson("/api/omni-log/batch-sync", {
      method: "POST",
      body: JSON.stringify({ items: pending }),
    });
    let synced = 0;
    for (const r of res.results || []) {
      if (r.ok) {
        await removePendingLog(r.client_id);
        synced += 1;
      }
    }
    await refreshOfflineQueueBanner();
    if (synced > 0) {
      setText("omni-status", `Synced ${synced} queued log${synced > 1 ? "s" : ""}!`);
      await loadAllData();
    }
  } catch (err) {
    if (!silent) setText("omni-status", `Sync failed: ${err.message}`);
  } finally {
    if (btn) btn.disabled = false;
  }
}

// ── Auth ─────────────────────────────────────────────────────────────────────

function showAuthGate(errMsg = "") {
  $("auth-view").hidden = false;
  $("app-shell").hidden = true;
  const errEl = $("auth-error");
  if (errMsg) {
    errEl.textContent = errMsg;
    errEl.hidden = false;
  } else {
    errEl.hidden = true;
  }
}

const darkSchemeMedia = window.matchMedia("(prefers-color-scheme: dark)");
let googleButtonInitialized = false;

function paintGoogleButton() {
  const slot = $("google-signin-slot");
  if (!slot || !window.google?.accounts?.id || $("auth-view").hidden) return;
  slot.replaceChildren();
  window.google.accounts.id.renderButton(slot, {
    theme: darkSchemeMedia.matches ? "filled_black" : "outline",
    size: "large",
    width: 300,
  });
}

darkSchemeMedia.addEventListener("change", () => {
  if (!$("auth-view").hidden) paintGoogleButton();
});

function initGoogleSignIn() {
  const cid = state.config.google_oauth_client_id;
  if (!cid) return;
  const tryInit = () => {
    if (!window.google?.accounts?.id) return false;
    if (!googleButtonInitialized) {
      window.google.accounts.id.initialize({
        client_id: cid,
        callback: async (resp) => {
          try {
            const authRes = await apiJson("/api/auth/google", {
              method: "POST",
              body: JSON.stringify({ credential: resp.credential }),
            });
            state.user = authRes.user || null;
            await bootstrapAuthenticated();
          } catch (err) {
            showAuthGate(err.message);
          }
        },
      });
      googleButtonInitialized = true;
    }
    paintGoogleButton();
    return true;
  };
  if (!tryInit()) {
    let attempts = 0;
    const timer = setInterval(() => {
      attempts += 1;
      if (tryInit() || attempts > 30) clearInterval(timer);
    }, 150);
  }
}

async function checkAuthAndBoot() {
  try {
    const resp = await fetch("/api/auth/me", { credentials: "same-origin" });
    if (!resp.ok) throw new Error("offline");
    const data = await resp.json();
    state.config = data.config || {};
    if (data.authenticated && data.user) {
      state.user = data.user;
      await bootstrapAuthenticated();
      return;
    }
    $("dev-login-wrap").hidden = !state.config.dev_bypass_enabled;
    showAuthGate();
    setTimeout(initGoogleSignIn, 250);
  } catch {
    // Host server might be asleep while PWA opened from home screen — show app shell in offline capture mode!
    $("auth-view").hidden = true;
    $("app-shell").hidden = false;
    setText("user-pill", "Offline Capture");
    setText("omni-status", "Server unreachable/asleep — entries & screenshots will queue locally on this device.");
    await refreshOfflineQueueBanner();
  }
}

async function bootstrapAuthenticated() {
  $("auth-view").hidden = true;
  $("app-shell").hidden = false;
  if (!state.user) {
    try {
      const me = await apiJson("/api/auth/me");
      if (me.authenticated && me.user) state.user = me.user;
    } catch {
      // ignore
    }
  }
  if (state.user) {
    const label = state.user.email || state.user.name || "Signed in";
    setText("user-pill", `${label} (${state.user.role || "member"})`);
  }
  await refreshOfflineQueueBanner();
  await flushOfflineQueue(true);
  await loadAllData();
  await loadThreads();
}

// ── Data Loading ─────────────────────────────────────────────────────────────

async function loadAllData() {
  try {
    const [dash, entRes, vitRes, medRes, labRes, revRes] = await Promise.all([
      apiJson(`/api/dashboard?days=${state.days}`),
      apiJson("/api/entries?limit=150"),
      apiJson("/api/vitals?limit=150"),
      apiJson("/api/meds"),
      apiJson("/api/labs"),
      apiJson("/api/weekly-reviews"),
    ]);
    state.dashboard = dash;
    state.entries = entRes.entries || [];
    state.vitals = vitRes.vitals || [];
    state.meds = medRes.meds || [];
    state.labs = labRes.labs || [];
    state.reviews = revRes.reviews || [];
    renderAll();
  } catch (err) {
    setText("omni-status", err.message);
  }
}

async function loadDoctorSummary() {
  try {
    const doc = await apiJson("/api/doctor-summary?days=90");
    state.doctorSummary = doc;
    renderMarkdown($("doctor-summary-body"), doc.markdown || "");
  } catch (err) {
    setText("doctor-summary-body", `Could not load summary: ${err.message}`);
  }
}

// ── Rendering ────────────────────────────────────────────────────────────────

function renderAll() {
  const dash = state.dashboard;
  if (!dash) return;

  // Urgent BP banner
  const bpBanner = $("urgent-bp-banner");
  if (dash.urgent_bp) {
    setText("urgent-bp-text", dash.urgent_bp.message);
    bpBanner.hidden = false;
  } else {
    bpBanner.hidden = true;
  }

  // Sample banner & onboarding
  const prof = dash.profile || {};
  $("sample-banner").hidden = !prof.sample_seeded;
  const isEmpty = !state.entries.length && !state.vitals.length && !state.meds.length;
  $("empty-onboarding-card").hidden = !isEmpty;

  // Badges
  const revCount = dash.kpis?.needs_review_count || 0;
  const revBadge = $("badge-review");
  revBadge.textContent = String(revCount);
  revBadge.hidden = revCount === 0;

  const regCount = dash.kpis?.regression_count || 0;
  const regBadge = $("badge-regression");
  regBadge.textContent = String(regCount);
  regBadge.hidden = regCount === 0;

  renderRegressionWatch(dash.regression_alerts || []);
  renderKpis(dash.kpis || {}, prof);
  renderDailyPlaybook(dash.interventions || []);
  renderMedStacks(dash.med_stacks || []);
  renderCheckinPills(dash.today_checkin || {});
  renderTimeline();
  renderPlaybookTab(dash.interventions || []);
  renderTrendsTab(dash);
  renderMedsLabsProfile(prof);
}

function renderRegressionWatch(alerts) {
  const card = $("regression-watch-card");
  const list = $("regression-watch-list");
  list.replaceChildren();
  if (!alerts.length) {
    card.hidden = true;
    return;
  }
  card.hidden = false;
  for (const al of alerts) {
    const row = document.createElement("div");
    row.className = "row-between";
    const left = document.createElement("div");
    const strong = document.createElement("strong");
    strong.textContent = al.title;
    const msg = document.createElement("div");
    msg.className = "muted";
    msg.style.fontSize = "0.84rem";
    msg.textContent = al.message;
    left.append(strong, msg);

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn btn-ok btn-sm";
    btn.textContent = "Mark Done Today";
    btn.addEventListener("click", () => toggleInterventionToday(al.intervention_id, "done"));
    row.append(left, btn);
    list.append(row);
  }
}

function renderKpis(kpis, prof) {
  const grid = $("today-kpis");
  grid.replaceChildren();
  const units = prof.units === "metric" ? "kg" : "lb";
  const fmtWeight = (w) => {
    if (w === null || w === undefined) return "—";
    return units === "kg" ? `${(w / 2.20462).toFixed(1)} kg` : `${w.toFixed(1)} lb`;
  };
  const items = [
    {
      label: "Weight (7d MA)",
      val: fmtWeight(kpis.weight_ma7_lb ?? kpis.latest_weight_lb),
      sub:
        kpis.weight_delta_7d_lb !== null && kpis.weight_delta_7d_lb !== undefined
          ? `${kpis.weight_delta_7d_lb > 0 ? "+" : ""}${kpis.weight_delta_7d_lb} lb vs prior wk`
          : "Log weight to track trend",
    },
    {
      label: "7d Avg BP",
      val: kpis.bp_sys_7d ? `${kpis.bp_sys_7d}/${kpis.bp_dia_7d}` : "—",
      sub: `Target < ${prof.target_bp_sys || 120}/${prof.target_bp_dia || 80} mmHg`,
    },
    {
      label: "7d Avg Sleep",
      val: kpis.sleep_7d_hrs ? `${kpis.sleep_7d_hrs} hrs` : "—",
      sub:
        kpis.sleep_delta_7d_hrs !== null && kpis.sleep_delta_7d_hrs !== undefined
          ? `${kpis.sleep_delta_7d_hrs > 0 ? "+" : ""}${kpis.sleep_delta_7d_hrs}h vs prior wk`
          : `Goal ${prof.target_sleep_hours || 7.5} hrs`,
    },
    {
      label: "7d Activity",
      val: `${kpis.active_7d_min || 0} min`,
      sub: `Today: ${kpis.today_active_min || 0} min`,
    },
    {
      label: "Today Ballpark",
      val: kpis.today_kcal_est ? `~${kpis.today_kcal_est} kcal` : "—",
      sub: `~${Math.round(kpis.today_protein_g || 0)}g pro · ~${kpis.today_sodium_mg || 0}mg Na · ${kpis.today_caffeine_mg || 0}mg caf`,
    },
    {
      label: "Active Habits",
      val: `${kpis.playbook_count || 0} active`,
      sub: `${kpis.testing_count || 0} testing · ${kpis.regression_count || 0} slipping`,
    },
  ];
  for (const it of items) {
    const card = document.createElement("div");
    card.className = "kpi-card";
    const lbl = document.createElement("div");
    lbl.className = "kpi-label";
    lbl.textContent = it.label;
    const val = document.createElement("div");
    val.className = "kpi-value";
    val.textContent = it.val;
    const sub = document.createElement("div");
    sub.className = "kpi-sub";
    sub.textContent = it.sub;
    card.append(lbl, val, sub);
    grid.append(card);
  }
}

function buildDots7d(dots) {
  const wrap = document.createElement("div");
  wrap.className = "dots-7d";
  wrap.title = "Last 7 days adherence";
  for (const d of dots || []) {
    const el = document.createElement("span");
    el.className = `dot-day ${d.status || "none"}`;
    el.title = `${d.date}: ${d.status}${d.source ? ` (${d.source})` : ""}`;
    wrap.append(el);
  }
  return wrap;
}

function renderDailyPlaybook(interventions) {
  const list = $("daily-playbook-list");
  list.replaceChildren();
  const pinned = interventions.filter((i) => i.status === "playbook" || i.status === "testing");
  if (!pinned.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "No active habits or experiments yet. Ask the AI Advisor to suggest one!";
    list.append(p);
    return;
  }
  for (const iv of pinned) {
    const row = document.createElement("div");
    row.className = `playbook-item${iv.regression_alert ? " has-regression" : ""}`;

    const top = document.createElement("div");
    top.className = "row-between";

    const titleWrap = document.createElement("div");
    const title = document.createElement("strong");
    title.textContent = iv.title;
    const badge = document.createElement("span");
    badge.className = `pill ${iv.status === "playbook" ? "pill-ok" : ""}`;
    badge.style.marginInlineStart = "0.4rem";
    badge.textContent = iv.status === "playbook" ? "Habit" : "Testing";
    titleWrap.append(title, badge);
    if (iv.today_source === "auto") {
      const autoB = document.createElement("span");
      autoB.className = "pill";
      autoB.style.marginInlineStart = "0.3rem";
      autoB.textContent = "Auto";
      titleWrap.append(autoB);
    }

    const actions = document.createElement("div");
    actions.className = "row-inline";
    const doneBtn = document.createElement("button");
    doneBtn.type = "button";
    doneBtn.className = iv.today_status === "done" ? "btn btn-ok btn-sm" : "btn btn-sm";
    doneBtn.textContent = iv.today_status === "done" ? "✓ Done" : "Done";
    doneBtn.addEventListener("click", () =>
      toggleInterventionToday(iv.id, iv.today_status === "done" ? "clear" : "done"),
    );

    const missBtn = document.createElement("button");
    missBtn.type = "button";
    missBtn.className = iv.today_status === "missed" ? "btn btn-danger btn-sm" : "btn btn-ghost btn-sm";
    missBtn.textContent = "Miss";
    missBtn.addEventListener("click", () =>
      toggleInterventionToday(iv.id, iv.today_status === "missed" ? "clear" : "missed"),
    );
    actions.append(doneBtn, missBtn);
    top.append(titleWrap, actions);

    const meta = document.createElement("div");
    meta.className = "row-between muted";
    meta.style.fontSize = "0.8rem";
    const leftMeta = document.createElement("span");
    leftMeta.textContent = iv.proven_effect_summary || iv.rule_text;
    const rightMeta = document.createElement("div");
    rightMeta.className = "row-inline";
    const adhTxt = document.createElement("span");
    adhTxt.className = "num";
    adhTxt.textContent = `7d: ${iv.adherence_7d_done}/${iv.adherence_7d_total}`;
    rightMeta.append(buildDots7d(iv.recent_dots), adhTxt);
    meta.append(leftMeta, rightMeta);

    row.append(top, meta);
    if (iv.regression_alert) {
      const warn = document.createElement("div");
      warn.className = "text-warm";
      warn.style.fontSize = "0.8rem";
      warn.textContent = `⚠ ${iv.regression_alert.message}`;
      row.append(warn);
    }
    list.append(row);
  }
}

function renderMedStacks(stacks) {
  const list = $("med-stacks-list");
  list.replaceChildren();
  if (!stacks.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.style.fontSize = "0.85rem";
    p.textContent = "No recurring medications or supplements set up yet.";
    list.append(p);
    return;
  }
  for (const st of stacks) {
    const row = document.createElement("div");
    row.className = "row-between";
    const info = document.createElement("div");
    const titleRow = document.createElement("div");
    titleRow.className = "row-inline";
    const label = document.createElement("strong");
    label.textContent = st.label || `${st.slot.replace("_", " ").replace(/^\w/, (c) => c.toUpperCase())} Medications`;
    titleRow.append(label);

    const allTaken = st.taken_count >= st.total_count && st.total_count > 0;
    if (st.slot === "weekly") {
      const badge = document.createElement("span");
      if (allTaken) {
        badge.className = "pill pill-ok";
        badge.textContent = "Done this week";
      } else if (st.due_today) {
        badge.className = "pill pill-warn";
        badge.textContent = "Due today";
      } else if (st.overdue) {
        badge.className = "pill pill-warn";
        badge.textContent = "Overdue";
      } else {
        badge.className = "pill";
        badge.textContent = `Every ${(st.schedule_day || "Fri").replace(/^\w/, (c) => c.toUpperCase())}`;
      }
      titleRow.append(badge);
    }

    const names = document.createElement("div");
    names.className = "muted";
    names.style.fontSize = "0.8rem";
    names.textContent = st.meds.map((m) => `${m.name} ${m.dose}`.trim()).join(" · ");
    info.append(titleRow, names);

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = allTaken ? "btn btn-ok btn-sm" : st.due_today || st.overdue ? "btn btn-primary btn-sm" : "btn btn-sm";
    btn.textContent = allTaken
      ? `✓ Taken (${st.taken_count}/${st.total_count})`
      : st.slot === "weekly"
        ? "Mark Taken"
        : `Mark Taken (${st.taken_count}/${st.total_count})`;
    btn.addEventListener("click", async () => {
      await apiJson("/api/meds/log-stack", {
        method: "POST",
        body: JSON.stringify({
          schedule_slot: st.slot,
          schedule_day: st.schedule_day || "",
          local_date: localIsoDate(),
          taken_at: localIsoDatetime(),
        }),
      });
      await loadAllData();
    });
    row.append(info, btn);
    list.append(row);
  }
}

function renderCheckinPills(todayCheckin) {
  for (const group of document.querySelectorAll(".rating-pills[data-checkin-field]")) {
    const field = group.dataset.checkinField;
    const val = todayCheckin[field];
    for (const btn of group.querySelectorAll("button")) {
      btn.setAttribute("aria-pressed", String(Number(btn.dataset.val) === Math.round(Number(val || 0))));
    }
  }
}

function renderTimeline() {
  const list = $("timeline-list");
  list.replaceChildren();
  const filt = state.timelineFilter;

  const combined = [];
  for (const e of state.entries) {
    combined.push({ kind: "entry", sortKey: e.occurred_at || e.local_date, data: e });
  }
  for (const v of state.vitals) {
    if (v.vital_type === "checkin") continue;
    combined.push({ kind: "vital", sortKey: v.recorded_at || v.local_date, data: v });
  }
  combined.sort((a, b) => String(b.sortKey).localeCompare(String(a.sortKey)));

  const filtered = combined.filter((item) => {
    if (filt === "all") return true;
    if (filt === "vitals") return item.kind === "vital";
    if (filt === "needs_review") return Boolean(item.data.needs_review);
    if (filt === "caffeine_alcohol") {
      return item.kind === "entry" && (item.data.entry_type === "caffeine" || item.data.entry_type === "alcohol");
    }
    return item.kind === "entry" && item.data.entry_type === filt;
  });

  if (!filtered.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "No matching entries yet.";
    list.append(p);
    return;
  }

  for (const item of filtered.slice(0, 60)) {
    const row = document.createElement("div");
    row.className = "timeline-row";

    if (item.kind === "entry") {
      const e = item.data;
      const top = document.createElement("div");
      top.className = "row-between";

      const left = document.createElement("div");
      left.className = "row-inline";
      const typePill = document.createElement("span");
      typePill.className = "pill";
      typePill.textContent = e.entry_type;
      const title = document.createElement("strong");
      title.textContent = e.title;
      const when = document.createElement("span");
      when.className = "muted num";
      when.style.fontSize = "0.8rem";
      when.textContent = (e.occurred_at || e.local_date).replace("T", " ");
      left.append(typePill, title, when);
      if (e.needs_review) {
        const nr = document.createElement("span");
        nr.className = "pill pill-warn";
        nr.textContent = "Needs review";
        left.append(nr);
      }

      const actions = document.createElement("div");
      actions.className = "row-inline";
      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "btn btn-ghost btn-sm";
      editBtn.textContent = "Edit";
      editBtn.addEventListener("click", () => openEditEntryDialog(e));

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn btn-ghost btn-sm text-danger";
      delBtn.textContent = "Delete";
      delBtn.addEventListener("click", async () => {
        await apiJson(`/api/entries/${e.id}`, { method: "DELETE" });
        await loadAllData();
      });
      actions.append(editBtn, delBtn);
      top.append(left, actions);
      row.append(top);

      // Metrics & tags line
      const m = e.metrics || {};
      const metricBits = [];
      if (m.kcal) metricBits.push(`~${Math.round(m.kcal)} kcal`);
      if (m.protein_g) metricBits.push(`~${Math.round(m.protein_g)}g protein`);
      if (m.fiber_g) metricBits.push(`~${Math.round(m.fiber_g)}g fiber`);
      if (m.sodium_mg) metricBits.push(`~${Math.round(m.sodium_mg)}mg sodium`);
      if (m.duration_min) metricBits.push(`${Math.round(m.duration_min)} min`);
      if (m.distance_mi) metricBits.push(`${m.distance_mi} mi`);
      if (m.active_kcal) metricBits.push(`${Math.round(m.active_kcal)} active kcal`);
      if (m.avg_hr) metricBits.push(`${Math.round(m.avg_hr)} avg HR`);
      if (m.caffeine_mg) metricBits.push(`~${Math.round(m.caffeine_mg)} mg caffeine`);
      if (m.std_drinks) metricBits.push(`${m.std_drinks} std drinks`);
      if (m.severity_1_5) metricBits.push(`severity ${m.severity_1_5}/5`);

      if (metricBits.length || (e.tags && e.tags.length)) {
        const sub = document.createElement("div");
        sub.className = "row-between";
        const mEl = document.createElement("span");
        mEl.className = "muted num";
        mEl.style.fontSize = "0.82rem";
        mEl.textContent = metricBits.join(" · ");
        const tagsWrap = document.createElement("div");
        tagsWrap.className = "tag-list";
        for (const t of e.tags || []) {
          const chip = document.createElement("span");
          chip.className = "tag-chip";
          chip.textContent = t.replaceAll("_", " ");
          tagsWrap.append(chip);
        }
        sub.append(mEl, tagsWrap);
        row.append(sub);
      }
    } else {
      const v = item.data;
      const top = document.createElement("div");
      top.className = "row-between";
      const left = document.createElement("div");
      left.className = "row-inline";
      const pill = document.createElement("span");
      pill.className = "pill pill-ok";
      pill.textContent = v.vital_type.toUpperCase();
      const summary = document.createElement("strong");
      summary.className = "num";
      if (v.vital_type === "weight") {
        summary.textContent = `${v.weight_lb} lb${v.body_fat_pct ? ` (${v.body_fat_pct}% BF)` : ""}`;
      } else if (v.vital_type === "bp") {
        summary.textContent = `${v.systolic}/${v.diastolic} mmHg${v.pulse ? ` · pulse ${v.pulse}` : ""}`;
      } else if (v.vital_type === "sleep") {
        summary.textContent = `${v.sleep_hours} hrs${v.sleep_quality ? ` · quality ${v.sleep_quality}/5` : ""}${v.awakenings ? ` · ${v.awakenings} wakeups` : ""}`;
      }
      const when = document.createElement("span");
      when.className = "muted num";
      when.style.fontSize = "0.8rem";
      when.textContent = (v.recorded_at || v.local_date).replace("T", " ");
      left.append(pill, summary, when);

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn btn-ghost btn-sm text-danger";
      delBtn.textContent = "Delete";
      delBtn.addEventListener("click", async () => {
        await apiJson(`/api/vitals/${v.id}`, { method: "DELETE" });
        await loadAllData();
      });
      top.append(left, delBtn);
      row.append(top);
    }
    list.append(row);
  }
}

function renderPlaybookTab(interventions) {
  const activeEl = $("playbook-active-list");
  const testEl = $("playbook-testing-list");
  const archEl = $("playbook-archived-list");
  activeEl.replaceChildren();
  testEl.replaceChildren();
  archEl.replaceChildren();

  const playbook = interventions.filter((i) => i.status === "playbook");
  const testing = interventions.filter((i) => i.status === "testing");
  const archived = interventions.filter((i) => i.status === "archived" || i.status === "paused");

  if (!playbook.length) {
    activeEl.innerHTML = "";
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "No proven habits yet. When an experiment works, click 'Keep as Habit' to track it permanently.";
    activeEl.append(p);
  }
  for (const iv of playbook) {
    const card = document.createElement("div");
    card.className = `exp-card${iv.regression_alert ? " has-regression" : ""}`;

    const top = document.createElement("div");
    top.className = "row-between";
    const left = document.createElement("div");
    const h = document.createElement("strong");
    h.textContent = iv.title;
    const rule = document.createElement("div");
    rule.className = "muted";
    rule.style.fontSize = "0.84rem";
    rule.textContent = iv.rule_text;
    left.append(h, rule);

    const actions = document.createElement("div");
    actions.className = "row-inline";
    const doneBtn = document.createElement("button");
    doneBtn.type = "button";
    doneBtn.className = iv.today_status === "done" ? "btn btn-ok btn-sm" : "btn btn-sm";
    doneBtn.textContent = iv.today_status === "done" ? "✓ Done Today" : "Mark Done";
    doneBtn.addEventListener("click", () =>
      toggleInterventionToday(iv.id, iv.today_status === "done" ? "clear" : "done"),
    );

    const pauseBtn = document.createElement("button");
    pauseBtn.type = "button";
    pauseBtn.className = "btn btn-ghost btn-sm";
    pauseBtn.textContent = "Pause";
    pauseBtn.addEventListener("click", async () => {
      await apiJson(`/api/interventions/${iv.id}`, { method: "PATCH", body: JSON.stringify({ status: "paused" }) });
      await loadAllData();
    });
    actions.append(doneBtn, pauseBtn);
    top.append(left, actions);

    const stats = document.createElement("div");
    stats.className = "row-between";
    const pills = document.createElement("div");
    pills.className = "row-inline";
    if (iv.proven_effect_summary) {
      const p1 = document.createElement("span");
      p1.className = "pill pill-ok";
      p1.textContent = iv.proven_effect_summary;
      pills.append(p1);
    }
    const p2 = document.createElement("span");
    p2.className = "pill num";
    p2.textContent = `7d: ${iv.adherence_7d_done}/${iv.adherence_7d_total} · 30d: ${iv.adherence_30d_done}/${iv.adherence_30d_total} · Streak: ${iv.streak_days}d`;
    pills.append(p2);
    stats.append(pills, buildDots7d(iv.recent_dots));

    card.append(top, stats);
    if (iv.regression_alert) {
      const warn = document.createElement("div");
      warn.className = "text-warm strong";
      warn.style.fontSize = "0.84rem";
      warn.textContent = `⚠ Regression Watch: ${iv.regression_alert.message}`;
      card.append(warn);
    }
    activeEl.append(card);
  }

  if (!testing.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "No active experiments running right now.";
    testEl.append(p);
  }
  for (const iv of testing) {
    const card = document.createElement("div");
    card.className = "exp-card";

    const top = document.createElement("div");
    top.className = "row-between";
    const left = document.createElement("div");
    const h = document.createElement("strong");
    h.textContent = iv.title;
    const sub = document.createElement("div");
    sub.className = "muted";
    sub.style.fontSize = "0.84rem";
    sub.textContent = `${iv.rule_text} · Day ${iv.days_active}/${iv.planned_days} (started ${iv.start_date})`;
    left.append(h, sub);

    const actions = document.createElement("div");
    actions.className = "row-inline";
    const gradBtn = document.createElement("button");
    gradBtn.type = "button";
    gradBtn.className = "btn btn-ok btn-sm";
    gradBtn.textContent = "Keep as Habit";
    gradBtn.addEventListener("click", async () => {
      const deltaStr =
        iv.delta !== null && iv.delta !== undefined
          ? `${iv.delta > 0 ? "+" : ""}${iv.delta} ${iv.metric_unit} ${iv.metric_label} vs. baseline`
          : "Graduated from trial";
      await apiJson(`/api/interventions/${iv.id}/graduate`, {
        method: "POST",
        body: JSON.stringify({ proven_effect_summary: deltaStr }),
      });
      await loadAllData();
    });

    const archBtn = document.createElement("button");
    archBtn.type = "button";
    archBtn.className = "btn btn-ghost btn-sm text-danger";
    archBtn.textContent = "Archive (Didn't Help)";
    archBtn.addEventListener("click", async () => {
      await apiJson(`/api/interventions/${iv.id}`, {
        method: "PATCH",
        body: JSON.stringify({ status: "archived", outcome_notes: "Archived after trial — did not show enough benefit." }),
      });
      await loadAllData();
    });
    actions.append(gradBtn, archBtn);
    top.append(left, actions);

    const deltaLine = document.createElement("div");
    deltaLine.className = "row-between";
    const deltaPill = document.createElement("span");
    deltaPill.className = `pill num ${iv.improving === true ? "pill-ok" : iv.improving === false ? "pill-warn" : ""}`;
    if (iv.baseline_avg !== null && iv.during_avg !== null) {
      const sign = iv.delta > 0 ? "+" : "";
      deltaPill.textContent = `${iv.metric_label}: Baseline ${iv.baseline_avg} → During ${iv.during_avg} ${iv.metric_unit} (${sign}${iv.delta})`;
    } else {
      deltaPill.textContent = `${iv.metric_label}: Gathering baseline & trial data`;
    }
    deltaLine.append(deltaPill, buildDots7d(iv.recent_dots));
    card.append(top, deltaLine);
    testEl.append(card);
  }

  if (!archived.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "No paused or archived interventions yet.";
    archEl.append(p);
  }
  for (const iv of archived) {
    const row = document.createElement("div");
    row.className = "playbook-item";
    const top = document.createElement("div");
    top.className = "row-between";
    const left = document.createElement("div");
    const h = document.createElement("strong");
    h.textContent = iv.title;
    const tag = document.createElement("span");
    tag.className = "pill";
    tag.style.marginInlineStart = "0.4rem";
    tag.textContent = iv.status;
    const notes = document.createElement("div");
    notes.className = "muted";
    notes.style.fontSize = "0.82rem";
    notes.textContent = iv.outcome_notes || iv.proven_effect_summary || iv.rule_text;
    left.append(h, tag, notes);

    const actions = document.createElement("div");
    actions.className = "row-inline";
    const retest = document.createElement("button");
    retest.type = "button";
    retest.className = "btn btn-sm";
    retest.textContent = iv.status === "paused" ? "Resume Habit" : "Re-test";
    retest.addEventListener("click", async () => {
      await apiJson(`/api/interventions/${iv.id}`, {
        method: "PATCH",
        body: JSON.stringify({
          status: iv.status === "paused" ? "playbook" : "testing",
          start_date: localIsoDate(),
        }),
      });
      await loadAllData();
    });
    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn btn-ghost btn-sm text-danger";
    delBtn.textContent = "Delete";
    delBtn.addEventListener("click", async () => {
      await apiJson(`/api/interventions/${iv.id}`, { method: "DELETE" });
      await loadAllData();
    });
    actions.append(retest, delBtn);
    top.append(left, actions);
    row.append(top);
    archEl.append(row);
  }
}

function renderTrendsTab(dash) {
  const corrsEl = $("correlations-grid");
  corrsEl.replaceChildren();
  const corrs = dash.correlations || [];
  if (!corrs.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "Log a couple weeks of varied days to unlock sample-size-guarded correlations (requires ≥4 observations in each group).";
    corrsEl.append(p);
  } else {
    for (const c of corrs) {
      const card = document.createElement("div");
      card.className = "corr-card";
      const top = document.createElement("div");
      top.className = "row-between";
      const title = document.createElement("strong");
      title.textContent = `${c.factor} → ${c.outcome_label}`;
      const pill = document.createElement("span");
      pill.className = `pill num ${c.favorable ? "pill-ok" : "pill-warn"}`;
      pill.textContent = `${c.delta > 0 ? "+" : ""}${c.delta} ${c.unit}`;
      top.append(title, pill);

      const desc = document.createElement("div");
      desc.className = "muted";
      desc.style.fontSize = "0.84rem";
      desc.textContent = c.summary;

      const foot = document.createElement("div");
      foot.className = "row-between";
      const conf = document.createElement("span");
      conf.className = "tag-chip";
      conf.textContent = `${c.confidence} signal${c.lag_days ? ` · +${c.lag_days}d lag` : ""}`;
      const askBtn = document.createElement("button");
      askBtn.type = "button";
      askBtn.className = "btn btn-ghost btn-sm";
      askBtn.textContent = "Ask Advisor →";
      askBtn.addEventListener("click", () => {
        openAdvisorWithPrompt(
          `Dig deeper into this pattern in my data: "${c.factor} → ${c.outcome_label} (${c.summary})". Is it confounded by anything else, and should I run an intervention?`,
        );
      });
      foot.append(conf, askBtn);
      card.append(top, desc, foot);
      corrsEl.append(card);
    }
  }

  const series = dash.series || [];
  const markers = dash.markers || [];
  const prof = dash.profile || {};

  renderLineChart($("chart-weight"), series, {
    ariaLabel: "Weight trend",
    unit: "lb",
    targetLine: prof.target_weight_lb,
    markers,
    lines: [
      { key: "weight_lb", label: "Daily Weight", color: "var(--accent)", width: 1.6, pointRadius: 3 },
      { key: "weight_ma7", label: "7-Day MA", color: "var(--warm)", width: 2.5, hidePoints: true },
    ],
  });

  renderLineChart($("chart-bp"), series, {
    ariaLabel: "Blood pressure trend",
    unit: "mmHg",
    targetLine: prof.target_bp_sys || 120,
    markers,
    lines: [
      { key: "bp_systolic", label: "Systolic", color: "var(--danger)", width: 2.2 },
      { key: "bp_diastolic", label: "Diastolic", color: "var(--accent)", width: 2.0 },
    ],
  });

  renderLineChart($("chart-sleep"), series, {
    ariaLabel: "Sleep duration trend",
    unit: "hrs",
    targetLine: prof.target_sleep_hours || 7.5,
    markers,
    lines: [{ key: "sleep_hours", label: "Sleep", color: "var(--purple)", width: 2.2 }],
  });

  renderBarChart($("chart-activity"), series, {
    ariaLabel: "Daily active minutes",
    key: "active_min",
    label: "Active min",
    unit: "min",
    targetLine: 30,
    color: "var(--ok)",
    markers,
  });

  // Saved weekly reviews
  const revList = $("weekly-reviews-list");
  revList.replaceChildren();
  const reviews = state.reviews || [];
  revList.hidden = !reviews.length;
  for (const rev of reviews) {
    const box = document.createElement("details");
    box.className = "playbook-item";
    const sum = document.createElement("summary");
    sum.className = "strong";
    sum.style.cursor = "pointer";
    sum.textContent = `Weekly Review — week ending ${rev.week_end_date}`;
    const body = document.createElement("div");
    body.className = "md-body";
    body.style.marginTop = "0.55rem";
    renderMarkdown(body, rev.content);
    box.append(sum, body);
    revList.append(box);
  }
}

function renderMedsLabsProfile(prof) {
  const medsEl = $("meds-list");
  medsEl.replaceChildren();
  if (!state.meds.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "No medications or supplements recorded.";
    medsEl.append(p);
  }
  for (const m of state.meds) {
    const row = document.createElement("div");
    row.className = "med-row";
    const top = document.createElement("div");
    top.className = "row-between";
    const left = document.createElement("div");
    const name = document.createElement("strong");
    name.textContent = `${m.name} ${m.dose}`.trim();
    const meta = document.createElement("div");
    meta.className = "muted";
    meta.style.fontSize = "0.8rem";
    const schedLabel =
      m.schedule_slot === "weekly" && m.schedule_day
        ? `weekly (${m.schedule_day.replace(/^\w/, (c) => c.toUpperCase())})`
        : m.schedule_slot;
    meta.textContent = `${m.kind} · ${schedLabel} · started ${m.started_on}${m.ended_on ? ` · ended ${m.ended_on}` : ""}`;
    left.append(name, meta);

    const actions = document.createElement("div");
    actions.className = "row-inline";
    const toggleBtn = document.createElement("button");
    toggleBtn.type = "button";
    toggleBtn.className = "btn btn-sm";
    toggleBtn.textContent = m.active ? "Stop" : "Reactivate";
    toggleBtn.addEventListener("click", async () => {
      await apiJson(`/api/meds/${m.id}`, {
        method: "PATCH",
        body: JSON.stringify({ active: !m.active, ended_on: m.active ? localIsoDate() : "" }),
      });
      await loadAllData();
    });
    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn btn-ghost btn-sm text-danger";
    delBtn.textContent = "Delete";
    delBtn.addEventListener("click", async () => {
      await apiJson(`/api/meds/${m.id}`, { method: "DELETE" });
      await loadAllData();
    });
    actions.append(toggleBtn, delBtn);
    top.append(left, actions);
    row.append(top);
    medsEl.append(row);
  }

  const labsEl = $("labs-list");
  labsEl.replaceChildren();
  if (!state.labs.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "No lab results yet.";
    labsEl.append(p);
  } else {
    const formatRefRange = (lb) => {
      const hasLow = lb.ref_low !== null && lb.ref_low !== undefined && lb.ref_low !== "";
      const hasHigh = lb.ref_high !== null && lb.ref_high !== undefined && lb.ref_high !== "";
      if (hasLow && hasHigh) return `${lb.ref_low}–${lb.ref_high}`;
      if (hasHigh) return `<${lb.ref_high}`;
      if (hasLow) return `>${lb.ref_low}`;
      return "—";
    };
    const flagClass = (flag) => {
      if (flag === "abnormal") return "pill-danger";
      if (flag === "high" || flag === "low" || flag === "borderline") return "pill-warn";
      return "pill-ok";
    };

    const wrap = document.createElement("div");
    wrap.className = "table-wrapper labs-table-wrapper";
    wrap.setAttribute("tabindex", "0");
    wrap.setAttribute("role", "region");
    wrap.setAttribute("aria-label", "Lab results");
    const table = document.createElement("table");
    table.className = "labs-table";
    const thead = document.createElement("thead");
    const htr = document.createElement("tr");
    for (const h of ["Biomarker", "Date", "Panel", "Value", "Ref Range", "Flag", ""]) {
      const th = document.createElement("th");
      th.scope = "col";
      th.textContent = h;
      htr.append(th);
    }
    thead.append(htr);
    const tbody = document.createElement("tbody");
    for (const lb of state.labs) {
      const tr = document.createElement("tr");

      const thBio = document.createElement("th");
      thBio.scope = "row";
      const bioName = document.createElement("div");
      bioName.className = "strong";
      bioName.textContent = lb.biomarker;
      thBio.append(bioName);
      if (lb.notes) {
        const noteEl = document.createElement("div");
        noteEl.className = "muted lab-note";
        noteEl.textContent = lb.notes;
        thBio.append(noteEl);
      }

      const tdDate = document.createElement("td");
      tdDate.className = "num";
      tdDate.textContent = lb.test_date;

      const tdPanel = document.createElement("td");
      tdPanel.className = "muted";
      tdPanel.textContent = lb.panel_name || "General";

      const tdVal = document.createElement("td");
      tdVal.className = "num strong";
      const valStr = lb.value_text || (lb.value_num !== null && lb.value_num !== undefined ? String(lb.value_num) : "");
      tdVal.textContent = `${valStr} ${lb.unit || ""}`.trim() || "—";

      const tdRef = document.createElement("td");
      tdRef.className = "num muted";
      tdRef.textContent = formatRefRange(lb);

      const tdFlag = document.createElement("td");
      const pill = document.createElement("span");
      pill.className = `pill ${flagClass(lb.flag)}`;
      pill.textContent = lb.flag || "normal";
      tdFlag.append(pill);

      const tdAct = document.createElement("td");
      const actWrap = document.createElement("div");
      actWrap.className = "row-inline";
      if (lb.attachment_name) {
        const pdfLink = document.createElement("a");
        pdfLink.className = "btn btn-ghost btn-sm";
        pdfLink.href = `/api/labs/files/${encodeURIComponent(lb.attachment_name)}`;
        pdfLink.target = "_blank";
        pdfLink.rel = "noopener noreferrer";
        pdfLink.textContent = "PDF";
        pdfLink.title = "View saved lab report";
        actWrap.append(pdfLink);
      }
      const del = document.createElement("button");
      del.type = "button";
      del.className = "btn btn-ghost btn-sm text-danger";
      del.textContent = "✕";
      del.setAttribute("aria-label", `Delete ${lb.biomarker}`);
      del.addEventListener("click", async () => {
        await apiJson(`/api/labs/${lb.id}`, { method: "DELETE" });
        await loadAllData();
      });
      actWrap.append(del);
      tdAct.append(actWrap);

      tr.append(thBio, tdDate, tdPanel, tdVal, tdRef, tdFlag, tdAct);
      tbody.append(tr);
    }
    table.append(thead, tbody);
    wrap.append(table);
    labsEl.append(wrap);
  }

  // Profile fields
  $("prof-age").value = prof.age ?? "";
  $("prof-sex").value = prof.sex ?? "";
  $("prof-height").value = prof.height_in ?? "";
  $("prof-units").value = prof.units || "us";
  $("prof-tz").value = prof.timezone || "America/Chicago";
  $("prof-target-weight").value = prof.target_weight_lb ?? "";
  $("prof-target-sleep").value = prof.target_sleep_hours ?? 7.5;
  $("prof-target-bp").value = prof.target_bp_sys ?? 120;
  $("prof-target-bp-dia").value = prof.target_bp_dia ?? 80;
  $("prof-goals").value = prof.goals_text || "";
  $("prof-notes").value = prof.health_notes || "";
  $("prof-doc-q").value = (prof.doctor_questions || []).join("\n");
}

// ── Actions & Modals ─────────────────────────────────────────────────────────

async function toggleInterventionToday(id, status) {
  await apiJson(`/api/interventions/${id}/checkin`, {
    method: "POST",
    body: JSON.stringify({ local_date: localIsoDate(), status }),
  });
  await loadAllData();
}

function setAttachedFile(file) {
  state.attachedFile = file || null;
  state.attachedDataUrl = "";
  const wrap = $("omni-preview-wrap");
  const img = $("omni-preview-img");
  if (!file) {
    wrap.hidden = true;
    img.hidden = true;
    img.removeAttribute("src");
    $("omni-file-input").value = "";
    $("omni-keep-lab").checked = false;
    return;
  }
  const isPdf = file.type === "application/pdf" || (file.name || "").toLowerCase().endsWith(".pdf");
  $("omni-keep-lab").checked = isPdf;
  wrap.hidden = false;
  setText("omni-preview-name", file.name || "Pasted screenshot");
  if (file.type.startsWith("image/")) {
    compressImageToDataUrl(file)
      .then((dataUrl) => {
        state.attachedDataUrl = dataUrl;
        img.src = dataUrl;
        img.hidden = false;
      })
      .catch(() => {
        img.hidden = true;
      });
  } else {
    img.hidden = true;
  }
}

async function handleOmniSubmit(e) {
  e.preventDefault();
  const text = $("omni-input").value.trim();
  const file = state.attachedFile;
  if (!text && !file) {
    setText("omni-status", "Type an entry or paste/attach a screenshot or lab PDF first.");
    return;
  }
  const isPdf = Boolean(file && (file.type === "application/pdf" || (file.name || "").toLowerCase().endsWith(".pdf")));
  const btn = $("omni-submit-btn");
  btn.disabled = true;
  setText("omni-status", isPdf ? "Extracting lab results from PDF..." : file ? "Extracting from screenshot..." : "Parsing & saving...");

  const localDate = localIsoDate();
  const occurredAt = localIsoDatetime();
  const keepLab = $("omni-keep-lab").checked;

  // Check if offline or host server asleep — queue locally in IndexedDB!
  const awake = navigator.onLine && (await checkServerAwake(2200));
  if (!awake) {
    if (isPdf) {
      setText("omni-status", "Server is asleep/offline — wake the server before uploading lab PDFs.");
      btn.disabled = false;
      return;
    }
    let dataUrl = state.attachedDataUrl;
    if (file && !dataUrl) {
      dataUrl = await compressImageToDataUrl(file);
    }
    await enqueuePendingLog({
      text,
      local_date: localDate,
      occurred_at: occurredAt,
      image_data_url: dataUrl,
      image_name: file ? file.name || "screenshot.jpg" : "",
      keep_lab_file: keepLab,
    });
    $("omni-input").value = "";
    setAttachedFile(null);
    setText("omni-status", "Server asleep/offline — saved to local queue! Will sync once awake.");
    btn.disabled = false;
    await refreshOfflineQueueBanner();
    return;
  }

  try {
    const fd = new FormData();
    fd.append("text", text);
    fd.append("local_date", localDate);
    fd.append("occurred_at", occurredAt);
    fd.append("keep_lab_file", keepLab ? "true" : "false");
    if (file) {
      fd.append("file", file, file.name || "screenshot.png");
    }
    const resp = await fetch("/api/omni-log", { method: "POST", body: fd, credentials: "same-origin" });
    if (!resp.ok) {
      const errBody = await resp.json().catch(() => ({}));
      throw new Error(errBody.detail || `Failed (${resp.status})`);
    }
    const res = await resp.json();
    $("omni-input").value = "";
    setAttachedFile(null);
    const c = res.created || {};
    const total = (c.entries?.length || 0) + (c.vitals?.length || 0) + (c.med_events?.length || 0) + (c.labs?.length || 0);
    const purgeNote = res.screenshot_purged ? " · file purged" : "";
    if (total === 0) {
      setText("omni-status", res.summary || "No structured items could be saved from that upload.");
    } else if (res.summary) {
      setText("omni-status", `${res.summary} (${total} saved${purgeNote})`);
    } else {
      setText("omni-status", `Logged ${total} item${total === 1 ? "" : "s"}${purgeNote}.`);
    }
    await loadAllData();
  } catch (err) {
    setText("omni-status", `Error: ${err.message}`);
  } finally {
    btn.disabled = false;
  }
}

function openEditEntryDialog(entry) {
  const dlg = $("entry-dialog");
  $("ef-id").value = entry.id;
  $("ef-title").value = entry.title || "";
  $("ef-type").value = entry.entry_type || "meal";
  $("ef-occurred").value = entry.occurred_at || `${entry.local_date}T12:00`;
  $("ef-tags").value = (entry.tags || []).join(", ");
  const m = entry.metrics || {};
  $("ef-kcal").value = m.kcal ?? "";
  $("ef-protein").value = m.protein_g ?? "";
  $("ef-sodium").value = m.sodium_mg ?? "";
  $("ef-dur").value = m.duration_min ?? "";
  $("ef-notes").value = entry.notes || "";
  dlg.showModal();
}

// ── AI Health Advisor Sidebar ────────────────────────────────────────────────

function setAdvisorOpen(open) {
  state.advisorOpen = open;
  $("advisor-sidebar").hidden = !open;
  $("advisor-resizer").hidden = !open;
  $("toggle-advisor-btn").setAttribute("aria-expanded", String(open));
}

async function openAdvisorWithPrompt(promptText) {
  setAdvisorOpen(true);
  if (!state.activeThreadId) {
    await createNewThread();
  }
  $("advisor-input").value = promptText;
  $("advisor-form").requestSubmit();
}

async function loadThreads() {
  try {
    const res = await apiJson("/api/advisor/threads");
    state.threads = res.threads || [];
    const sel = $("chat-thread-select");
    sel.replaceChildren();
    if (!state.threads.length) {
      const th = await apiJson("/api/advisor/threads", {
        method: "POST",
        body: JSON.stringify({ title: "Health Advisor" }),
      });
      state.threads = [th];
    }
    for (const th of state.threads) {
      const opt = document.createElement("option");
      opt.value = th.id;
      opt.textContent = th.title || "Health Advisor";
      sel.append(opt);
    }
    if (!state.activeThreadId || !state.threads.some((t) => t.id === state.activeThreadId)) {
      state.activeThreadId = state.threads[0].id;
    }
    sel.value = state.activeThreadId;
    $("chat-delete-thread-btn").hidden = state.threads.length <= 1;
    await loadThreadDetail(state.activeThreadId);
  } catch {
    // Offline
  }
}

async function createNewThread() {
  const th = await apiJson("/api/advisor/threads", {
    method: "POST",
    body: JSON.stringify({ title: "New Health Thread" }),
  });
  state.activeThreadId = th.id;
  await loadThreads();
}

async function loadThreadDetail(threadId) {
  const res = await apiJson(`/api/advisor/threads/${threadId}`);
  state.activeMessages = res.messages || [];
  state.activeProposals = res.proposals || [];
  renderAdvisorMessages();
}

function renderAdvisorMessages() {
  const box = $("advisor-messages");
  box.replaceChildren();
  if (!state.activeMessages.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.style.fontSize = "0.86rem";
    p.textContent =
      "Ask about your sleep, weight, blood pressure, labs, or habits. The advisor runs Python over your exact logs and can propose 1-click experiments or habits.";
    box.append(p);
    return;
  }

  const propsByMsg = new Map();
  for (const p of state.activeProposals) {
    const arr = propsByMsg.get(p.message_id) || [];
    arr.push(p);
    propsByMsg.set(p.message_id, arr);
  }

  for (const m of state.activeMessages) {
    const bubble = document.createElement("div");
    bubble.className = `msg-bubble ${m.role === "user" ? "msg-user" : "msg-assistant"}`;

    if (m.steps && m.steps.length) {
      const chips = document.createElement("div");
      chips.className = "step-chips";
      for (const s of m.steps) {
        const chip = document.createElement("span");
        chip.className = "step-chip";
        chip.textContent = `${s.tool}${s.duration ? ` (${s.duration}s)` : ""}`;
        chips.append(chip);
      }
      bubble.append(chips);
    }

    const body = document.createElement("div");
    body.className = "md-body";
    if (m.role === "user") {
      body.textContent = m.content;
    } else {
      renderMarkdown(body, m.content);
    }
    bubble.append(body);

    const props = propsByMsg.get(m.id) || [];
    for (const pr of props) {
      const pc = document.createElement("div");
      pc.className = "proposal-card";
      const h = document.createElement("strong");
      h.textContent = pr.title;
      const sum = document.createElement("div");
      sum.className = "muted";
      sum.style.fontSize = "0.82rem";
      sum.textContent = pr.summary || pr.action;
      const row = document.createElement("div");
      row.className = "row-inline";
      if (pr.status === "pending") {
        const appBtn = document.createElement("button");
        appBtn.type = "button";
        appBtn.className = "btn btn-primary btn-sm";
        appBtn.textContent = "Apply";
        appBtn.addEventListener("click", async () => {
          appBtn.disabled = true;
          await apiJson(`/api/advisor/proposals/${pr.id}/apply`, { method: "POST" });
          await loadThreadDetail(state.activeThreadId);
          await loadAllData();
        });
        const disBtn = document.createElement("button");
        disBtn.type = "button";
        disBtn.className = "btn btn-ghost btn-sm";
        disBtn.textContent = "Dismiss";
        disBtn.addEventListener("click", async () => {
          await apiJson(`/api/advisor/proposals/${pr.id}/dismiss`, { method: "POST" });
          await loadThreadDetail(state.activeThreadId);
        });
        row.append(appBtn, disBtn);
      } else {
        const st = document.createElement("span");
        st.className = `pill ${pr.status === "applied" ? "pill-ok" : ""}`;
        st.textContent = pr.status === "applied" ? "✓ Applied" : "Dismissed";
        row.append(st);
      }
      pc.append(h, sum, row);
      bubble.append(pc);
    }

    box.append(bubble);
  }
  box.scrollTop = box.scrollHeight;
}

async function streamSse(url, opts, onEvent) {
  const resp = await fetch(url, { credentials: "same-origin", ...opts });
  if (!resp.ok || !resp.body) {
    const errBody = await resp.json().catch(() => ({}));
    throw new Error(errBody.detail || `Stream failed (${resp.status})`);
  }
  const reader = resp.body.getReader();
  const dec = new TextDecoder();
  let buf = "";
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let sep;
    while ((sep = buf.indexOf("\n\n")) !== -1) {
      const frame = buf.slice(0, sep).trim();
      buf = buf.slice(sep + 2);
      if (!frame.startsWith("data:")) continue;
      const jsonStr = frame.slice(5).trim();
      try {
        onEvent(JSON.parse(jsonStr));
      } catch {
        // ignore partial frame
      }
    }
  }
}

async function handleAdvisorSubmit(e) {
  e.preventDefault();
  if (state.advisorStreaming) return;
  const input = $("advisor-input");
  const text = input.value.trim();
  if (!text) return;
  if (!state.activeThreadId) await createNewThread();

  input.value = "";
  state.advisorStreaming = true;
  $("chat-send-btn").disabled = true;
  $("chat-cancel-btn").hidden = false;
  setText("advisor-status", "Analyzing your health data...");

  state.activeMessages.push({ id: "tmp_u", role: "user", content: text, steps: [] });
  const liveMsg = { id: "tmp_a", role: "assistant", content: "_Thinking..._", steps: [] };
  state.activeMessages.push(liveMsg);
  renderAdvisorMessages();

  try {
    await streamSse(
      `/api/advisor/threads/${state.activeThreadId}/chat`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: text }),
      },
      (ev) => {
        if (ev.type === "delta") {
          liveMsg.content = ev.content;
          renderAdvisorMessages();
        } else if (ev.type === "step") {
          liveMsg.steps = [...liveMsg.steps.filter((s) => s.index !== ev.step.index), ev.step];
          setText("advisor-status", `Running ${ev.step.tool}...`);
          renderAdvisorMessages();
        } else if (ev.type === "error") {
          liveMsg.content = `Error: ${ev.error}`;
          setText("advisor-status", "Error");
          renderAdvisorMessages();
        } else if (ev.type === "done") {
          setText("advisor-status", `Done (${ev.duration_seconds || 0}s)`);
        }
      },
    );
    await loadThreads();
  } catch (err) {
    setText("advisor-status", err.message);
  } finally {
    state.advisorStreaming = false;
    $("chat-send-btn").disabled = false;
    $("chat-cancel-btn").hidden = true;
  }
}

// ── Navigation, Resizer & Event Wiring ───────────────────────────────────────

function switchTab(tabName) {
  state.activeTab = tabName;
  for (const btn of document.querySelectorAll('.tabs-bar [role="tab"]')) {
    btn.setAttribute("aria-selected", String(btn.dataset.tab === tabName));
  }
  for (const panel of document.querySelectorAll('[role="tabpanel"]')) {
    panel.hidden = panel.id !== `panel-${tabName}`;
  }
  if (tabName === "doctor") {
    loadDoctorSummary();
  }
}

function initResizer() {
  const resizer = $("advisor-resizer");
  const sidebar = $("advisor-sidebar");
  let dragging = false;
  resizer.addEventListener("pointerdown", (e) => {
    dragging = true;
    resizer.classList.add("dragging");
    resizer.setPointerCapture(e.pointerId);
  });
  resizer.addEventListener("pointermove", (e) => {
    if (!dragging) return;
    const w = Math.max(280, Math.min(window.innerWidth * 0.62, e.clientX));
    sidebar.style.setProperty("--advisor-width", `${Math.round(w)}px`);
  });
  resizer.addEventListener("pointerup", () => {
    dragging = false;
    resizer.classList.remove("dragging");
  });
  resizer.addEventListener("dblclick", () => {
    sidebar.style.setProperty("--advisor-width", "390px");
  });
}

function wireEvents() {
  initDialogFallbacks();
  initResizer();

  $("dev-login-btn").addEventListener("click", async () => {
    await apiJson("/api/auth/dev-login", { method: "POST", body: JSON.stringify({}) });
    await checkAuthAndBoot();
  });

  $("logout-btn").addEventListener("click", async () => {
    await apiJson("/api/auth/logout", { method: "POST" });
    if (navigator.serviceWorker?.controller) {
      navigator.serviceWorker.controller.postMessage({ type: "CLEAR_USER_CACHES" });
    }
    showAuthGate();
  });

  $("days-select").addEventListener("change", (e) => {
    state.days = Number(e.target.value) || 30;
    loadAllData();
  });

  for (const btn of document.querySelectorAll('.tabs-bar [role="tab"]')) {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  }
  for (const btn of document.querySelectorAll("[data-jump-tab]")) {
    btn.addEventListener("click", () => switchTab(btn.dataset.jumpTab));
  }

  $("seed-demo-btn").addEventListener("click", async () => {
    $("seed-demo-btn").disabled = true;
    await apiJson("/api/sample/seed", { method: "POST" });
    await loadAllData();
    $("seed-demo-btn").disabled = false;
  });

  $("clear-sample-btn").addEventListener("click", async () => {
    await apiJson("/api/sample/clear", { method: "POST" });
    await loadAllData();
  });

  $("sync-queue-btn").addEventListener("click", () => flushOfflineQueue(false));
  window.addEventListener("online", () => flushOfflineQueue(true));

  // Omni-Log form + screenshot paste & picker
  $("omni-form").addEventListener("submit", handleOmniSubmit);
  $("omni-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && !e.isComposing) {
      e.preventDefault();
      $("omni-form").requestSubmit();
    }
  });
  $("omni-pick-file-btn").addEventListener("click", () => $("omni-file-input").click());
  $("omni-file-input").addEventListener("change", (e) => {
    const f = e.target.files?.[0];
    if (f) setAttachedFile(f);
  });
  $("omni-clear-file-btn").addEventListener("click", () => setAttachedFile(null));

  // Drag-and-drop for lab PDFs & screenshots onto the Omni-Log card
  const omniCard = $("omni-form").closest(".omni-card");
  if (omniCard) {
    omniCard.addEventListener("dragover", (e) => {
      e.preventDefault();
      omniCard.classList.add("is-dragover");
    });
    omniCard.addEventListener("dragleave", (e) => {
      if (!omniCard.contains(e.relatedTarget)) {
        omniCard.classList.remove("is-dragover");
      }
    });
    omniCard.addEventListener("drop", (e) => {
      e.preventDefault();
      omniCard.classList.remove("is-dragover");
      const f = e.dataTransfer?.files?.[0];
      if (f) {
        setAttachedFile(f);
        setText("omni-status", `Attached ${f.name} — click Log Entry to extract.`);
      }
    });
  }

  // Global clipboard paste for phone/desktop screenshots!
  document.addEventListener("paste", (e) => {
    if (state.activeTab !== "today") return;
    const items = e.clipboardData?.items || [];
    for (const item of items) {
      if (item.type.startsWith("image/")) {
        const f = item.getAsFile();
        if (f) {
          setAttachedFile(f);
          setText("omni-status", "Screenshot pasted! Click Log Entry to extract metrics.");
          e.preventDefault();
          break;
        }
      }
    }
  });

  // 1-5 Check-in pills (tap any single rating anytime — upserts today's check-in)
  for (const group of document.querySelectorAll(".rating-pills[data-checkin-field]")) {
    group.addEventListener("click", async (e) => {
      const btn = e.target.closest("button[data-val]");
      if (!btn) return;
      const field = group.dataset.checkinField;
      const val = Number(btn.dataset.val);
      const payload = {
        vital_type: "checkin",
        local_date: localIsoDate(),
        recorded_at: localIsoDatetime(),
        [field]: val,
      };
      await apiJson("/api/vitals", { method: "POST", body: JSON.stringify(payload) });
      setText("checkin-status", `Saved ${field}: ${val}/5`);
      await loadAllData();
    });
  }

  // Timeline filters
  $("timeline-filters").addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-filter]");
    if (!btn) return;
    state.timelineFilter = btn.dataset.filter;
    for (const b of $("timeline-filters").querySelectorAll("button")) {
      b.setAttribute("aria-pressed", String(b === btn));
    }
    renderTimeline();
  });

  // Edit entry modal submit
  $("entry-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const id = $("ef-id").value;
    const occ = $("ef-occurred").value.trim();
    const metrics = {};
    if ($("ef-kcal").value) metrics.kcal = Number($("ef-kcal").value);
    if ($("ef-protein").value) metrics.protein_g = Number($("ef-protein").value);
    if ($("ef-sodium").value) metrics.sodium_mg = Number($("ef-sodium").value);
    if ($("ef-dur").value) metrics.duration_min = Number($("ef-dur").value);
    const tags = $("ef-tags")
      .value.split(",")
      .map((t) => t.trim().toLowerCase().replaceAll(" ", "_"))
      .filter(Boolean);
    await apiJson(`/api/entries/${id}`, {
      method: "PATCH",
      body: JSON.stringify({
        title: $("ef-title").value.trim(),
        entry_type: $("ef-type").value,
        local_date: occ.slice(0, 10),
        occurred_at: occ,
        tags,
        metrics,
        needs_review: false,
        notes: $("ef-notes").value.trim(),
      }),
    });
    $("entry-dialog").close();
    await loadAllData();
  });

  // Interventions modal
  $("new-intervention-btn").addEventListener("click", () => {
    $("intervention-form").reset();
    $("intervention-dialog").showModal();
  });
  $("intervention-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    await apiJson("/api/interventions", {
      method: "POST",
      body: JSON.stringify({
        title: String(fd.get("title") || "").trim(),
        rule_text: String(fd.get("rule_text") || "").trim(),
        status: String(fd.get("status") || "testing"),
        target_metric: String(fd.get("target_metric") || "sleep_hours"),
        target_direction: String(fd.get("target_direction") || "higher"),
        auto_detect_rule: String(fd.get("auto_detect_rule") || ""),
        duration_days: Number(fd.get("duration_days") || 14),
        hypothesis: String(fd.get("hypothesis") || "").trim(),
        start_date: localIsoDate(),
      }),
    });
    $("intervention-dialog").close();
    await loadAllData();
  });

  // Meds & Labs modals
  const syncMedDayVisibility = () => {
    $("mf-day-wrap").hidden = $("mf-slot").value !== "weekly";
  };
  $("mf-slot").addEventListener("change", syncMedDayVisibility);
  $("new-med-btn").addEventListener("click", () => {
    $("med-form").reset();
    $("mf-started").value = localIsoDate();
    syncMedDayVisibility();
    $("med-dialog").showModal();
  });
  $("med-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const slot = String(fd.get("schedule_slot") || "morning");
    await apiJson("/api/meds", {
      method: "POST",
      body: JSON.stringify({
        name: String(fd.get("name") || "").trim(),
        kind: String(fd.get("kind") || "medication"),
        dose: String(fd.get("dose") || "").trim(),
        schedule_slot: slot,
        schedule_day: slot === "weekly" ? String(fd.get("schedule_day") || "friday") : "",
        started_on: String(fd.get("started_on") || localIsoDate()),
        notes: String(fd.get("notes") || "").trim(),
      }),
    });
    $("med-dialog").close();
    await loadAllData();
  });

  $("new-lab-btn").addEventListener("click", () => {
    $("lab-form").reset();
    $("lf-date").value = localIsoDate();
    $("lab-dialog").showModal();
  });
  $("lab-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const valText = String(fd.get("value_text") || "").trim();
    const numericMatch = /^[+-]?\d+(?:\.\d+)?$/.test(valText);
    const valNum = numericMatch ? Number(valText) : null;
    const rawLow = String(fd.get("ref_low") || "").trim();
    const rawHigh = String(fd.get("ref_high") || "").trim();
    await apiJson("/api/labs", {
      method: "POST",
      body: JSON.stringify({
        test_date: String(fd.get("test_date") || localIsoDate()),
        panel_name: String(fd.get("panel_name") || "General").trim() || "General",
        biomarker: String(fd.get("biomarker") || "").trim(),
        value_num: valNum,
        value_text: valText,
        unit: String(fd.get("unit") || "").trim(),
        ref_low: rawLow ? Number(rawLow) : null,
        ref_high: rawHigh ? Number(rawHigh) : null,
        flag: String(fd.get("flag") || "normal"),
        notes: String(fd.get("notes") || "").trim(),
      }),
    });
    $("lab-dialog").close();
    await loadAllData();
  });

  // Profile form
  $("profile-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const numOrNull = (id) => ($(id).value.trim() ? Number($(id).value) : null);
    const qs = $("prof-doc-q")
      .value.split("\n")
      .map((s) => s.trim())
      .filter(Boolean);
    await apiJson("/api/profile", {
      method: "PUT",
      body: JSON.stringify({
        age: numOrNull("prof-age"),
        sex: $("prof-sex").value.trim(),
        height_in: numOrNull("prof-height"),
        units: $("prof-units").value,
        timezone: $("prof-tz").value.trim() || "America/Chicago",
        target_weight_lb: numOrNull("prof-target-weight"),
        target_sleep_hours: numOrNull("prof-target-sleep"),
        target_bp_sys: numOrNull("prof-target-bp"),
        target_bp_dia: numOrNull("prof-target-bp-dia"),
        goals_text: $("prof-goals").value.trim(),
        health_notes: $("prof-notes").value.trim(),
        doctor_questions: qs,
      }),
    });
    setText("profile-save-status", "Saved!");
    await loadAllData();
  });

  // Doctor summary actions
  $("copy-doctor-md-btn").addEventListener("click", async () => {
    if (!state.doctorSummary?.markdown) return;
    await navigator.clipboard.writeText(state.doctorSummary.markdown);
    $("copy-doctor-md-btn").textContent = "Copied!";
    setTimeout(() => ($("copy-doctor-md-btn").textContent = "Copy Markdown"), 1500);
  });
  $("print-doctor-btn").addEventListener("click", () => window.print());

  // Weekly Review streaming
  $("generate-weekly-review-btn").addEventListener("click", async () => {
    const btn = $("generate-weekly-review-btn");
    const live = $("weekly-review-live");
    btn.disabled = true;
    live.hidden = false;
    renderMarkdown(live, "_Generating Weekly Health Review from your logs..._");
    try {
      await streamSse("/api/weekly-reviews/generate", { method: "POST" }, (ev) => {
        if (ev.type === "delta") renderMarkdown(live, ev.content);
        if (ev.type === "error") renderMarkdown(live, `**Error:** ${ev.error}`);
      });
      await loadAllData();
      await loadThreads();
    } finally {
      btn.disabled = false;
    }
  });

  // Advisor controls
  $("toggle-advisor-btn").addEventListener("click", () => setAdvisorOpen(!state.advisorOpen));
  $("chat-close-btn").addEventListener("click", () => setAdvisorOpen(false));
  $("chat-reset-btn").addEventListener("click", createNewThread);
  $("chat-thread-select").addEventListener("change", (e) => {
    state.activeThreadId = e.target.value;
    loadThreadDetail(state.activeThreadId);
  });
  $("chat-delete-thread-btn").addEventListener("click", async () => {
    if (!state.activeThreadId) return;
    await apiJson(`/api/advisor/threads/${state.activeThreadId}`, { method: "DELETE" });
    state.activeThreadId = "";
    await loadThreads();
  });
  $("chat-cancel-btn").addEventListener("click", () => apiJson("/api/advisor/cancel", { method: "POST" }));
  $("advisor-form").addEventListener("submit", handleAdvisorSubmit);
  $("advisor-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      $("advisor-form").requestSubmit();
    }
  });
  for (const btn of document.querySelectorAll("[data-quick-prompt]")) {
    btn.addEventListener("click", () => openAdvisorWithPrompt(btn.dataset.quickPrompt));
  }
  $("ask-corrs-btn").addEventListener("click", () =>
    openAdvisorWithPrompt(
      "Run a Python correlation & lag analysis across my last 90 days of health logs (sleep, BP, weight, energy vs. caffeine, alcohol, sodium, meals, walks, and meds). Highlight the strongest actionable levers.",
    ),
  );
}

registerServiceWorker();
wireEvents();
checkAuthAndBoot();
