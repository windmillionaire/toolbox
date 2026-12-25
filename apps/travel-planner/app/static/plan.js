import {
  currentLocalMinutes,
  currentMinutesInTz,
  detectClientTimezone,
  formatCurrentClockInTz,
  formatDateRange,
  formatMoney,
  formatPlainDate,
  formatRelativeTime,
  formatShortDuration,
  getTripTimingStatus,
  parseTimeMinutes,
  resolveActiveTripTimezone,
  syncTimezoneCookie,
  tzHeaders,
} from "/static/dates.js?v=13";
import {
  buildItineraryDigest,
  copyText,
  flashCopyButtonState,
  flashTemporaryLabel,
  formatBookingStatusLabel,
  formatDistanceKm,
  formatTimeSlotLabel,
  googleMapsDirectionsUrl,
  googleMapsMultiStopRouteUrl,
  googleMapsSearchUrl,
  haversineKm,
} from "/static/travel_utils.js?v=13";

const BOOT = JSON.parse(document.getElementById("plan-boot")?.textContent || "{}");
const LOCAL_INDEX_KEY = "travel_offline_saved_trips_v1";
const CHECKLIST_STATE_KEY = "travel_plan_checklist_state_v1";
const CHECKLIST_QUEUE_KEY = "travel_plan_checklist_queue_v1";

const headerEl = document.querySelector(".plan-header");
const rootEl = document.getElementById("plan-root");
const badgeEl = document.getElementById("offline-badge");
const syncDetailEl = document.getElementById("plan-sync-detail");
const saveBtn = document.getElementById("save-offline-btn");
const menuSaveBtn = document.getElementById("menu-save-offline-btn");
const moreBtn = document.getElementById("plan-more-btn");
const morePopover = document.getElementById("plan-more-popover");
const copyItineraryBtn = document.getElementById("copy-itinerary-btn");
const icsLink = document.getElementById("plan-ics-link");
const tripSwitcher = document.getElementById("plan-trip-switcher");
const wakeLink = document.getElementById("wake-sync-link");
const printBtn = document.getElementById("print-btn");
const toastEl = document.getElementById("plan-toast");

let currentPlan = null;
let toastTimer = null;
let lastToastMessage = "";
let stickyObserver = null;

function showToast(msg) {
  let out = String(msg || "");
  if (out === lastToastMessage) out += "\u00A0";
  lastToastMessage = out;
  toastEl.textContent = out;
  toastEl.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    toastEl.hidden = true;
  }, 3200);
}

function closeMorePopover() {
  if (!morePopover) return;
  try {
    morePopover.hidePopover?.();
  } catch {
    // ignore
  }
  morePopover.classList.remove(":popover-open");
}

function wireMorePopoverFallback() {
  if (!moreBtn || !morePopover || morePopover.dataset.popWired === "1") return;
  morePopover.dataset.popWired = "1";

  const positionFallback = () => {
    const r = moreBtn.getBoundingClientRect();
    const popW = Math.min(260, window.innerWidth - 16);
    const left = Math.max(8, Math.min(r.right - popW, window.innerWidth - popW - 8));
    const top = Math.min(r.bottom + 6, window.innerHeight - 160);
    morePopover.style.setProperty("--pop-top", `${Math.round(top)}px`);
    morePopover.style.setProperty("--pop-left", `${Math.round(left)}px`);
  };

  if (Object.hasOwn(HTMLElement.prototype, "popover")) {
    if (!CSS.supports("position-area: block-end")) {
      morePopover.addEventListener("toggle", (e) => {
        if (e.newState === "open") positionFallback();
      });
      window.addEventListener("resize", () => {
        if (morePopover.matches(":popover-open")) positionFallback();
      }, { passive: true });
    }
    return;
  }

  const setOpen = (open) => {
    morePopover.classList.toggle(":popover-open", open);
    moreBtn.setAttribute("aria-expanded", open ? "true" : "false");
    if (open) positionFallback();
  };
  moreBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    setOpen(!morePopover.classList.contains(":popover-open"));
  });
  document.addEventListener("click", (e) => {
    if (morePopover.classList.contains(":popover-open") && !morePopover.contains(e.target) && e.target !== moreBtn) {
      setOpen(false);
    }
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && morePopover.classList.contains(":popover-open")) {
      setOpen(false);
      moreBtn.focus();
    }
  });
}

function syncStickyHeaderHeight() {
  const headerH = headerEl ? Math.round(headerEl.getBoundingClientRect().height) : 50;
  const navWrap = document.querySelector(".plan-quick-nav-wrap");
  const navH = navWrap ? Math.round(navWrap.getBoundingClientRect().height) : 0;
  if (headerH > 0) {
    document.documentElement.style.setProperty("--plan-header-h", `${headerH}px`);
    document.documentElement.style.setProperty("--plan-sticky-h", `${headerH + navH}px`);
  }
}

function observeQuickNavStuck(navWrap) {
  if (stickyObserver) {
    stickyObserver.disconnect();
    stickyObserver = null;
  }
  if (!navWrap || typeof IntersectionObserver === "undefined") return;
  const sentinel = document.createElement("div");
  sentinel.style.cssText = "height:1px;margin-top:-1px;pointer-events:none;";
  navWrap.parentElement?.insertBefore(sentinel, navWrap);
  const headerH = headerEl ? Math.round(headerEl.getBoundingClientRect().height) : 50;
  stickyObserver = new IntersectionObserver(
    ([entry]) => {
      navWrap.classList.toggle("is-stuck", !entry.isIntersecting);
    },
    { rootMargin: `-${headerH}px 0px 0px 0px`, threshold: [0] },
  );
  stickyObserver.observe(sentinel);
}

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "className") node.className = v;
    else if (k === "textContent") node.textContent = v;
    else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2).toLowerCase(), v);
    else node.setAttribute(k, String(v));
  }
  for (const ch of children.flat()) {
    if (ch === null || ch === undefined || ch === false) continue;
    node.append(typeof ch === "string" ? document.createTextNode(ch) : ch);
  }
  return node;
}

function makeCopyChip({ value, display, ariaLabel, className = "code-pill copyable-chip", toastLabel = "" }) {
  const btn = el("button", {
    type: "button",
    className,
    title: `Tap to copy ${toastLabel || value}`,
    "aria-label": ariaLabel || `Copy ${value}`,
  },
    el("span", { className: "copy-chip-text", textContent: display || value }),
    el("span", { className: "copy-chip-icon", "aria-hidden": "true", textContent: "⧉" }),
  );
  btn.addEventListener("click", async () => {
    const ok = await copyText(value);
    flashCopyButtonState(btn, ok);
    const icon = btn.querySelector(".copy-chip-icon");
    if (icon) {
      flashTemporaryLabel(icon, ok ? "✓" : "!", 1500);
    }
    showToast(ok ? `Copied ${toastLabel ? `${toastLabel}: ` : ""}${value}` : "Copy failed — please select and copy manually.");
  });
  return btn;
}

function makeCopyAddressButton(addressText, { display = "", label = "address" } = {}) {
  const clean = String(addressText || "").trim();
  if (!clean) return null;
  const btn = el("button", {
    type: "button",
    className: "copy-addr-btn",
    title: "Tap to copy address",
    "aria-label": `Copy ${label}: ${clean}`,
  },
    el("span", { className: "copy-addr-text", textContent: display || clean }),
    el("span", { className: "copy-addr-badge", "aria-hidden": "true", textContent: "Copy" }),
  );
  btn.addEventListener("click", async () => {
    const ok = await copyText(clean);
    flashCopyButtonState(btn, ok);
    const badge = btn.querySelector(".copy-addr-badge");
    if (badge) {
      flashTemporaryLabel(badge, ok ? "Copied ✓" : "Failed", 1500);
    }
    showToast(ok ? `Copied ${label}.` : "Copy failed — please select and copy manually.");
  });
  return btn;
}

function buildPlaceLinks({ name = "", address = "", lat = null, lng = null, includeDirections = false } = {}) {
  const gurl = googleMapsSearchUrl({ name, address, lat, lng });
  const links = [];
  if (gurl) {
    links.push(el("a", { className: "quiet-link", href: gurl, target: "_blank", rel: "noopener noreferrer", textContent: "Google Maps ↗" }));
  }
  if (includeDirections) {
    const dirUrl = googleMapsDirectionsUrl({ name, address, lat, lng });
    if (dirUrl) {
      links.push(el("a", { className: "quiet-link", href: dirUrl, target: "_blank", rel: "noopener noreferrer", textContent: "Directions ↗" }));
    }
  }
  return links;
}

function findNextUpItem(day, nowMins) {
  if (!day?.items?.length) return null;
  const timed = day.items
    .map((item) => {
      const startMins = parseTimeMinutes(item.start_time);
      if (startMins === null) return null;
      const endMinsRaw = parseTimeMinutes(item.end_time);
      const endMins = endMinsRaw !== null ? (endMinsRaw >= startMins ? endMinsRaw : endMinsRaw + 1440) : null;
      return { item, startMins, endMins };
    })
    .filter(Boolean)
    .sort((a, b) => a.startMins - b.startMins);

  if (!timed.length) return null;
  for (const entry of timed) {
    const activeEnd = entry.endMins !== null ? entry.endMins : entry.startMins + 45;
    if (nowMins >= entry.startMins && nowMins < activeEnd) {
      return { item: entry.item, status: "now", badge: "Now" };
    }
  }
  for (const entry of timed) {
    if (entry.startMins >= nowMins) {
      const delta = entry.startMins - nowMins;
      const badge = delta <= 360 ? `Next Up · in ${formatShortDuration(delta)}` : "Next Up";
      return { item: entry.item, status: "upcoming", badge };
    }
  }
  return null;
}

function buildDayRouteInfo(day) {
  const itemStops = (day.items || []).filter(
    (it) => (typeof it.lat === "number" && typeof it.lng === "number") || it.address || it.location_name,
  );
  let routeStops = itemStops.map((it) => ({
    name: it.location_name || it.title,
    address: it.address,
    lat: it.lat,
    lng: it.lng,
  }));
  if (routeStops.length === 1 && day.stays?.length) {
    const stay = day.stays[0];
    const det = stay.details || {};
    if ((typeof det.lat === "number" && typeof det.lng === "number") || det.address) {
      routeStops = [
        { name: stay.title, address: det.address, lat: det.lat, lng: det.lng },
        routeStops[0],
      ];
    }
  }
  const url = googleMapsMultiStopRouteUrl(routeStops);
  if (!url) return null;

  const coordStops = itemStops.filter((it) => typeof it.lat === "number" && typeof it.lng === "number");
  let totalKm = 0;
  for (let i = 1; i < coordStops.length; i += 1) {
    const d = haversineKm(coordStops[i - 1].lat, coordStops[i - 1].lng, coordStops[i].lat, coordStops[i].lng);
    if (d !== null) totalKm += d;
  }
  return {
    url,
    distLabel: coordStops.length >= 2 && totalKm > 0 ? formatDistanceKm(totalKm) : "",
    stopCount: routeStops.length,
  };
}

function scrollToSection(id, clickedPill = null) {
  const target = document.getElementById(id);
  if (!target) return;
  if (clickedPill) {
    for (const p of document.querySelectorAll(".plan-quick-nav .quick-nav-pill.active")) {
      p.classList.remove("active");
    }
    if (!clickedPill.classList.contains("is-today-jump")) {
      clickedPill.classList.add("active");
    }
  }
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  target.scrollIntoView({ behavior: reducedMotion ? "auto" : "smooth", block: "start" });
}

function readLocalSavedIndex() {
  try {
    return JSON.parse(localStorage.getItem(LOCAL_INDEX_KEY) || "{}");
  } catch {
    return {};
  }
}

function recordLocalSavedTrip(plan) {
  try {
    const map = readLocalSavedIndex();
    map[plan.trip.id] = {
      id: plan.trip.id,
      title: plan.trip.title,
      description: plan.trip.description || "",
      syncedAt: new Date().toISOString(),
      legs_preview: (plan.legs || []).map((l) => ({
        name: l.name,
        start_date: l.start_date,
        end_date: l.end_date,
        nights: l.nights,
      })),
    };
    localStorage.setItem(LOCAL_INDEX_KEY, JSON.stringify(map));
  } catch {
    // ignore storage quota errors
  }
}

async function registerSW() {
  if (!("serviceWorker" in navigator)) return null;
  try {
    return await navigator.serviceWorker.register("/sw.js", { scope: "/" });
  } catch {
    return null;
  }
}

function setStatus(mode, syncedAt = "") {
  badgeEl.className = "status-pill";
  const timeStr = syncedAt ? formatRelativeTime(syncedAt) : "";
  if (mode === "live") {
    badgeEl.classList.add("live");
    badgeEl.replaceChildren(el("span", { textContent: "Synced" }));
    badgeEl.title = timeStr ? `Synced · ${timeStr}` : "Online · Cached";
    if (syncDetailEl) {
      syncDetailEl.textContent = timeStr ? `Synced · ${timeStr}` : "Online · Cached on device";
      syncDetailEl.hidden = false;
    }
    wakeLink.hidden = true;
  } else if (mode === "cached") {
    badgeEl.classList.add("cached");
    badgeEl.replaceChildren(el("span", { textContent: "Offline" }));
    badgeEl.title = timeStr ? `Offline Copy · ${timeStr}` : "Offline Copy";
    if (syncDetailEl) {
      syncDetailEl.textContent = timeStr ? `Offline Copy · ${timeStr}` : "Offline Copy";
      syncDetailEl.hidden = false;
    }
    if (BOOT.wakeOrigin) {
      wakeLink.href = `${BOOT.wakeOrigin}/?next=travel`;
      wakeLink.hidden = false;
    }
  } else {
    badgeEl.replaceChildren(el("span", { textContent: mode }));
    badgeEl.title = mode;
    if (syncDetailEl) {
      syncDetailEl.textContent = mode;
      syncDetailEl.hidden = false;
    }
    if (BOOT.wakeOrigin) {
      wakeLink.href = `${BOOT.wakeOrigin}/?next=travel`;
      wakeLink.hidden = false;
    }
  }
  syncStickyHeaderHeight();
}

async function triggerOfflineCache(plan) {
  recordLocalSavedTrip(plan);
  const uploadUrls = (plan.offline_uploads || []).map((u) => u.url);
  if ("serviceWorker" in navigator) {
    const reg = await navigator.serviceWorker.ready.catch(() => null);
    const worker = reg?.active || navigator.serviceWorker.controller;
    if (worker) {
      worker.postMessage({
        type: "CACHE_TRIP_PLAN",
        tripId: plan.trip.id,
        uploadUrls,
      });
    }
  }
  showToast(`Saved offline copy (${uploadUrls.length} attachment${uploadUrls.length === 1 ? "" : "s"} cached).`);
}

function readJsonStorage(key) {
  try {
    return JSON.parse(localStorage.getItem(key) || "{}");
  } catch {
    return {};
  }
}

function writeJsonStorage(key, val) {
  try {
    localStorage.setItem(key, JSON.stringify(val));
  } catch {
    // ignore quota errors
  }
}

function checklistItemKey(artifactId, groupId, itemId) {
  return `${artifactId}:${groupId}:${itemId}`;
}

function getLocalChecklistOverrides(tripId) {
  const all = readJsonStorage(CHECKLIST_STATE_KEY);
  return all[tripId] || {};
}

function setLocalChecklistOverride(tripId, artifactId, groupId, itemId, checked) {
  const all = readJsonStorage(CHECKLIST_STATE_KEY);
  all[tripId] = all[tripId] || {};
  all[tripId][checklistItemKey(artifactId, groupId, itemId)] = {
    checked: Boolean(checked),
    updatedAt: new Date().toISOString(),
  };
  writeJsonStorage(CHECKLIST_STATE_KEY, all);
}

function enqueueChecklistToggle(tripId, artifactId, groupId, itemId, checked) {
  const all = readJsonStorage(CHECKLIST_QUEUE_KEY);
  const queue = Array.isArray(all[tripId]) ? all[tripId] : [];
  const k = checklistItemKey(artifactId, groupId, itemId);
  const filtered = queue.filter((e) => checklistItemKey(e.artifactId, e.groupId, e.itemId) !== k);
  filtered.push({ artifactId, groupId, itemId, checked: Boolean(checked) });
  all[tripId] = filtered;
  writeJsonStorage(CHECKLIST_QUEUE_KEY, all);
}

function dequeueChecklistToggle(tripId, artifactId, groupId, itemId) {
  const all = readJsonStorage(CHECKLIST_QUEUE_KEY);
  const queue = Array.isArray(all[tripId]) ? all[tripId] : [];
  const k = checklistItemKey(artifactId, groupId, itemId);
  const remaining = queue.filter((e) => checklistItemKey(e.artifactId, e.groupId, e.itemId) !== k);
  if (remaining.length) all[tripId] = remaining;
  else delete all[tripId];
  writeJsonStorage(CHECKLIST_QUEUE_KEY, all);

  if (!remaining.some((e) => checklistItemKey(e.artifactId, e.groupId, e.itemId) === k)) {
    const ov = readJsonStorage(CHECKLIST_STATE_KEY);
    if (ov[tripId]) {
      delete ov[tripId][k];
      if (!Object.keys(ov[tripId]).length) delete ov[tripId];
      writeJsonStorage(CHECKLIST_STATE_KEY, ov);
    }
  }
}

async function syncSingleChecklistToggle(tripId, { artifactId, groupId, itemId, checked }) {
  const resp = await fetch(
    `/api/trips/${encodeURIComponent(tripId)}/artifacts/${encodeURIComponent(artifactId)}/checklist-item`,
    {
      method: "PATCH",
      credentials: "same-origin",
      headers: {
        "Content-Type": "application/json",
        "X-Requested-With": "TravelPlanner",
      },
      body: JSON.stringify({ group_id: groupId, item_id: itemId, checked: Boolean(checked) }),
    },
  );
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  dequeueChecklistToggle(tripId, artifactId, groupId, itemId);
  return resp.json();
}

async function flushChecklistQueue(tripId, { silent = false } = {}) {
  const all = readJsonStorage(CHECKLIST_QUEUE_KEY);
  const queue = Array.isArray(all[tripId]) ? [...all[tripId]] : [];
  if (!queue.length) return 0;
  let synced = 0;
  for (const entry of queue) {
    try {
      await syncSingleChecklistToggle(tripId, entry);
      synced += 1;
    } catch {
      break;
    }
  }
  if (synced > 0) {
    if (!silent) showToast(`Synced ${synced} checklist update${synced === 1 ? "" : "s"}.`);
    if (currentPlan && currentPlan.trip.id === tripId) {
      const uploadUrls = (currentPlan.offline_uploads || []).map((u) => u.url);
      navigator.serviceWorker?.ready?.then((reg) => {
        const w = reg?.active || navigator.serviceWorker.controller;
        if (w) w.postMessage({ type: "CACHE_TRIP_PLAN", tripId, uploadUrls });
      }).catch(() => {});
    }
  }
  return synced;
}

async function populateTripSwitcher(activeTripId) {
  if (!tripSwitcher) return;
  const savedMap = readLocalSavedIndex();
  const merged = new Map();
  for (const t of Object.values(savedMap)) merged.set(t.id, t);
  try {
    const res = await fetch("/api/plan/index", { credentials: "same-origin" });
    if (res.ok) {
      const data = await res.json();
      for (const t of data.trips || []) merged.set(t.id, { ...merged.get(t.id), ...t });
    }
  } catch {
    // offline: rely on locally saved trips
  }
  const list = Array.from(merged.values());
  if (list.length < 2) {
    tripSwitcher.hidden = true;
    headerEl?.classList.remove("has-trip-switcher");
    return;
  }
  tripSwitcher.replaceChildren();
  for (const t of list) {
    const opt = new Option(t.title || "Trip", t.id);
    if (t.id === activeTripId) opt.selected = true;
    tripSwitcher.append(opt);
  }
  tripSwitcher.hidden = false;
  headerEl?.classList.add("has-trip-switcher");
  syncStickyHeaderHeight();
}

function renderTripIndex(trips, isOffline) {
  rootEl.replaceChildren();
  headerEl?.classList.remove("is-trip-view", "has-trip-switcher");
  saveBtn.hidden = true;
  if (moreBtn) moreBtn.hidden = true;
  if (icsLink) icsLink.hidden = true;
  if (tripSwitcher) tripSwitcher.hidden = true;

  const savedMap = readLocalSavedIndex();
  const merged = new Map();
  for (const t of Object.values(savedMap)) {
    merged.set(t.id, { ...t, cachedLocal: true });
  }
  for (const t of trips || []) {
    merged.set(t.id, { ...merged.get(t.id), ...t });
  }
  const list = Array.from(merged.values());

  const intro = el("section", { className: "card hero-card" },
    el("h1", { textContent: "Offline Pocket Itineraries" }),
    el("p", {
      className: "hero-desc",
      textContent: isOffline
        ? "Showing trips saved on this device. Open any trip below even while offline or while the server is asleep."
        : "Open any trip below to cache its full itinerary, hotel addresses, flight confirmations, and offline PDFs on this device.",
    }),
  );
  rootEl.append(intro);

  if (!list.length) {
    rootEl.append(
      el("section", { className: "card" },
        el("p", {
          className: "muted",
          textContent: isOffline
            ? "No offline trip itineraries have been cached on this device yet. Connect online once and open a trip's /plan page."
            : "No trips yet. Create a trip in the main workspace first.",
        }),
        el("a", { className: "primary-btn", href: "/", textContent: "Go to Travel Workspace" }),
      ),
    );
    return;
  }

  const grid = el("div", { className: "trip-grid" });
  for (const t of list) {
    const legsText = (t.legs_preview || []).map((l) => l.name).filter(Boolean).join(" → ");
    const firstStart = (t.legs_preview || []).find((l) => l.start_date)?.start_date || "";
    const lastEnd = [...(t.legs_preview || [])].reverse().find((l) => l.end_date)?.end_date || "";
    const datesText = formatDateRange(firstStart, lastEnd);
    const timing = getTripTimingStatus({ legs: t.legs_preview || [] });

    const chipRow = el("div", { className: "meta-chips", style: "margin-top:0.35rem" },
      timing
        ? el("span", {
            className: `chip num ${timing.mode === "active" ? "booked" : (timing.mode === "upcoming" ? "accent" : "")}`,
            textContent: timing.label,
          })
        : null,
      t.syncedAt
        ? el("span", { className: "chip booked", textContent: `Cached ${formatRelativeTime(t.syncedAt)}` })
        : el("span", { className: "chip", textContent: "Tap to Open & Cache" }),
    );

    grid.append(
      el("a", { className: "trip-tile", href: `/plan/${encodeURIComponent(t.id)}` },
        el("strong", { textContent: t.title || "Trip" }),
        legsText ? el("div", { className: "small-text", textContent: legsText }) : null,
        datesText ? el("div", { className: "small-text muted", textContent: datesText }) : null,
        chipRow,
      ),
    );
  }
  rootEl.append(grid);
  syncStickyHeaderHeight();
}

function renderTripDossier(plan) {
  currentPlan = plan;
  rootEl.replaceChildren();
  headerEl?.classList.add("is-trip-view");
  saveBtn.hidden = false;
  if (moreBtn) moreBtn.hidden = false;
  if (icsLink) {
    icsLink.href = `/api/trips/${encodeURIComponent(plan.trip.id)}/export.ics`;
    icsLink.hidden = false;
  }

  const { trip, legs = [], decisions = {}, days = [], ideas_pool = [], checklists = [], cost_rollup = {}, offline_uploads = [] } = plan;
  const flights = decisions.flights || [];
  const stays = decisions.accommodations || [];

  const activeDestTz = resolveActiveTripTimezone({ days, legs });
  const deviceTz = detectClientTimezone();
  const timing = activeDestTz?.isActiveDay
    ? getTripTimingStatus({ days, legs, todayIso: activeDestTz.todayIso })
    : getTripTimingStatus({ days, legs });
  const todayDay = timing?.mode === "active" ? timing.todayDay : null;
  const activeDayTz = todayDay
    ? String(todayDay.arrival_leg_timezone || todayDay.leg_timezone || activeDestTz?.timezone || "").trim()
    : "";
  const nowMinutes = activeDayTz ? currentMinutesInTz(activeDayTz) : currentLocalMinutes();
  const nextUp = todayDay ? findNextUpItem(todayDay, nowMinutes) : null;
  const clockTz = activeDayTz || activeDestTz?.timezone || "";
  const clockLabel = clockTz ? formatCurrentClockInTz(clockTz) : "";
  const clockCity = (todayDay && (todayDay.arrival_leg_name || todayDay.leg_name)) || activeDestTz?.label || "";
  const tzDiffers = Boolean(clockTz && deviceTz && clockTz !== deviceTz);

  // 1. Editorial Hero + On-Trip Spotlight
  const firstStart = legs.find((l) => l.start_date)?.start_date || days.find((d) => d.day_date)?.day_date || "";
  const lastEnd = [...legs].reverse().find((l) => l.end_date)?.end_date || [...days].reverse().find((d) => d.day_date)?.day_date || "";
  const dateSummary = formatDateRange(firstStart, lastEnd);
  const routeSummary = legs.map((l) => l.name).filter(Boolean).join(" → ");

  const costParts = Object.entries(cost_rollup || {})
    .filter(([, totals]) => totals.total > 0)
    .map(([cur, totals]) => `Est. ${formatMoney(totals.total, cur)}`);

  const heroKickerRow = el("div", { className: "hero-kicker-row" },
    timing
      ? el("span", {
          className: `chip num ${timing.mode === "active" ? "booked" : (timing.mode === "upcoming" ? "accent" : "")}`,
          textContent: timing.mode === "active" ? timing.longLabel : timing.label,
        })
      : null,
    clockLabel
      ? el("span", {
          className: "chip num",
          title: tzDiffers
            ? `Destination time (${clockTz}) — your device is in ${deviceTz}`
            : `Local destination time (${clockTz})`,
          textContent: clockCity ? `${clockCity} · ${clockLabel}` : clockLabel,
        })
      : null,
    routeSummary ? el("span", { className: "hero-route-kicker", textContent: routeSummary }) : null,
  );

  const metaBits = [
    dateSummary,
    days.length ? `${days.length} ${days.length === 1 ? "Day" : "Days"}` : "",
    trip.home_origin ? `From ${trip.home_origin}` : "",
    ...costParts,
  ].filter(Boolean);

  let spotlightEl = null;
  if (todayDay) {
    const todayLoc = todayDay.arrival_leg_name
      ? `${todayDay.leg_name} → ${todayDay.arrival_leg_name}`
      : (todayDay.leg_name || "");
    const nextItem = nextUp?.item || null;
    const nextTime = nextItem
      ? (nextItem.end_time ? `${nextItem.start_time}–${nextItem.end_time}` : nextItem.start_time)
      : "";
    const nextDirUrl = nextItem
      ? googleMapsDirectionsUrl({ name: nextItem.location_name || nextItem.title, address: nextItem.address, lat: nextItem.lat, lng: nextItem.lng })
      : "";

    spotlightEl = el("div", { className: "today-spotlight" },
      el("div", { className: "today-spotlight-copy" },
        el("div", { className: "today-spotlight-kicker" },
          el("span", { className: "chip booked num", textContent: `Today · Day ${todayDay.day_index}` }),
          todayLoc ? el("span", { className: "small-text muted", textContent: todayLoc }) : null,
          nextUp ? el("span", { className: "chip accent num", textContent: nextUp.badge }) : null,
        ),
        nextItem
          ? el("div", { className: "today-spotlight-next" },
              el("strong", { textContent: `${nextTime ? `${nextTime} · ` : ""}${nextItem.title}` }),
              (nextItem.location_name || nextItem.address)
                ? el("span", { className: "small-text muted", textContent: ` — ${[nextItem.location_name, nextItem.address].filter(Boolean).join(" · ")}` })
                : null,
            )
          : el("div", { className: "small-text muted", textContent: todayDay.items?.length ? "All timed activities for today are done or flexible." : "Open day — explore at your own pace." }),
      ),
      el("div", { className: "today-spotlight-actions no-print" },
        nextDirUrl
          ? el("a", { className: "ghost-btn small", href: nextDirUrl, target: "_blank", rel: "noopener noreferrer", textContent: "Directions ↗" })
          : null,
        el("button", {
          type: "button",
          className: "primary-btn small",
          textContent: `Day ${todayDay.day_index} ↓`,
          onClick: () => scrollToSection(`plan-day-${todayDay.day_index}`),
        }),
      ),
    );
  }

  rootEl.append(
    el("section", { className: "card hero-card" },
      heroKickerRow.childElementCount ? heroKickerRow : null,
      el("h1", { textContent: trip.title }),
      metaBits.length ? el("div", { className: "hero-meta-line num", textContent: metaBits.join(" · ") }) : null,
      trip.description ? el("p", { className: "hero-desc", textContent: trip.description }) : null,
      spotlightEl,
    ),
  );

  // Sticky Offline Quick-Nav Bar
  const navPills = [];
  if (todayDay) {
    navPills.push(
      el("button", {
        type: "button",
        className: "quick-nav-pill is-today-jump",
        textContent: "Today",
        onClick: (ev) => scrollToSection(`plan-day-${todayDay.day_index}`, ev.currentTarget),
      }),
    );
  }
  if (flights.length) {
    navPills.push(
      el("button", {
        type: "button",
        className: "quick-nav-pill",
        textContent: "Flights",
        onClick: (ev) => scrollToSection("plan-flights", ev.currentTarget),
      }),
    );
  }
  if (stays.length) {
    navPills.push(
      el("button", {
        type: "button",
        className: "quick-nav-pill",
        textContent: "Stays",
        onClick: (ev) => scrollToSection("plan-stays", ev.currentTarget),
      }),
    );
  }
  for (const d of days) {
    const isToday = Boolean(todayDay && d.day_index === todayDay.day_index);
    navPills.push(
      el("button", {
        type: "button",
        className: `quick-nav-pill num ${isToday ? "is-today" : ""}`,
        "aria-current": isToday ? "date" : null,
        title: d.day_date ? `Day ${d.day_index} · ${formatPlainDate(d.day_date)}` : `Day ${d.day_index}`,
        textContent: `D${d.day_index}`,
        onClick: (ev) => scrollToSection(`plan-day-${d.day_index}`, ev.currentTarget),
      }),
    );
  }
  if (ideas_pool.length) {
    navPills.push(
      el("button", {
        type: "button",
        className: "quick-nav-pill",
        textContent: "Ideas",
        onClick: (ev) => scrollToSection("plan-ideas", ev.currentTarget),
      }),
    );
  }
  if (checklists.length) {
    navPills.push(
      el("button", {
        type: "button",
        className: "quick-nav-pill",
        textContent: "Checklist",
        onClick: (ev) => scrollToSection("plan-checklists", ev.currentTarget),
      }),
    );
  }
  if (offline_uploads.length) {
    navPills.push(
      el("button", {
        type: "button",
        className: "quick-nav-pill",
        textContent: "Files",
        onClick: (ev) => scrollToSection("plan-files", ev.currentTarget),
      }),
    );
  }
  let navWrapEl = null;
  if (navPills.length >= 2) {
    navWrapEl = el("div", { className: "plan-quick-nav-wrap no-print" },
      el("nav", { className: "plan-quick-nav", "aria-label": "Jump to itinerary section" }, ...navPills),
    );
    rootEl.append(navWrapEl);
  }

  // 2. Flights & Transit
  if (flights.length) {
    const grid = el("div", { className: "dossier-grid" });
    for (const fl of flights) {
      const det = fl.details || {};
      const meta = [
        det.date || det.depart_date ? formatPlainDate(det.date || det.depart_date) : "",
        det.carrier,
        det.depart_time && det.arrive_time ? `${det.depart_time} → ${det.arrive_time}` : det.depart_time,
        det.duration,
        det.stops,
      ].filter(Boolean).join(" · ");
      const flLinks = el("div", { className: "item-links-row" },
        fl.booking_url ? el("a", { className: "quiet-link", href: fl.booking_url, target: "_blank", rel: "noopener noreferrer", textContent: "Booking ↗" }) : null,
        fl.attachment_filename ? el("a", { className: "quiet-link", href: `/api/trips/${encodeURIComponent(trip.id)}/uploads/${encodeURIComponent(fl.attachment_filename)}`, target: "_blank", textContent: `📎 ${fl.attachment_filename}` }) : null,
      );
      grid.append(
        el("article", { className: "sub-card" },
          el("h3", { textContent: fl.title }),
          det.direction_or_leg ? el("div", { className: "small-text muted", textContent: det.direction_or_leg }) : null,
          meta ? el("div", { className: "small-text num", textContent: meta }) : null,
          fl.summary ? el("p", { className: "small-text muted", textContent: fl.summary }) : null,
          el("div", { className: "meta-chips" },
            el("span", {
              className: `chip ${fl.booking_status === "booked" ? "booked" : (fl.booking_status === "to_book" ? "to-book" : "accent")}`,
              textContent: formatBookingStatusLabel(fl.booking_status),
            }),
            fl.confirmation_code
              ? makeCopyChip({
                  value: fl.confirmation_code,
                  display: `Ref: ${fl.confirmation_code}`,
                  ariaLabel: `Copy confirmation code ${fl.confirmation_code}`,
                  toastLabel: "confirmation code",
                })
              : null,
            fl.estimated_cost ? el("span", { className: "chip num", textContent: formatMoney(fl.estimated_cost, fl.currency) }) : null,
          ),
          flLinks.childElementCount ? flLinks : null,
        ),
      );
    }
    rootEl.append(
      el("section", { id: "plan-flights", className: "card plan-anchor-section" },
        el("h2", { className: "section-title", textContent: "Flights & Transit" }),
        grid,
      ),
    );
  }

  // 3. Accommodations
  const legById = Object.fromEntries(legs.map((l) => [l.id, l]));
  if (stays.length) {
    const grid = el("div", { className: "dossier-grid" });
    for (const st of stays) {
      const det = st.details || {};
      const leg = legById[st.leg_id];
      const legRange = leg ? formatDateRange(leg.start_date, leg.end_date) : "";
      const placeLinks = buildPlaceLinks({ name: st.title, address: det.address || leg?.name || "", lat: det.lat, lng: det.lng });
      const stayLinks = el("div", { className: "item-links-row" },
        ...placeLinks,
        st.booking_url ? el("a", { className: "quiet-link", href: st.booking_url, target: "_blank", rel: "noopener noreferrer", textContent: "Booking ↗" }) : null,
        st.attachment_filename ? el("a", { className: "quiet-link", href: `/api/trips/${encodeURIComponent(trip.id)}/uploads/${encodeURIComponent(st.attachment_filename)}`, target: "_blank", textContent: `📎 ${st.attachment_filename}` }) : null,
      );
      grid.append(
        el("article", { className: "sub-card" },
          el("h3", { textContent: st.title }),
          leg ? el("div", { className: "small-text muted", textContent: `${leg.name}${legRange ? ` · ${legRange}` : ""}` }) : null,
          det.address ? makeCopyAddressButton(det.address, { label: "hotel address" }) : null,
          st.summary ? el("p", { className: "small-text muted", textContent: st.summary }) : null,
          el("div", { className: "meta-chips" },
            el("span", {
              className: `chip ${st.booking_status === "booked" ? "booked" : (st.booking_status === "to_book" ? "to-book" : "accent")}`,
              textContent: formatBookingStatusLabel(st.booking_status),
            }),
            st.confirmation_code
              ? makeCopyChip({
                  value: st.confirmation_code,
                  display: `Conf: ${st.confirmation_code}`,
                  ariaLabel: `Copy confirmation code ${st.confirmation_code}`,
                  toastLabel: "confirmation code",
                })
              : null,
            st.estimated_cost ? el("span", { className: "chip num", textContent: formatMoney(st.estimated_cost, st.currency) }) : null,
          ),
          stayLinks.childElementCount ? stayLinks : null,
        ),
      );
    }
    rootEl.append(
      el("section", { id: "plan-stays", className: "card plan-anchor-section" },
        el("h2", { className: "section-title", textContent: "Accommodations" }),
        grid,
      ),
    );
  }

  // 4. Day-by-Day Schedule
  if (days.length) {
    const sec = el("section", { id: "plan-days", className: "plan-anchor-section" },
      el("h2", { className: "section-title", textContent: "Day-by-Day Itinerary" }),
    );
    const stack = el("div", { className: "plan-days-stack" });
    for (const day of days) {
      const isToday = Boolean(todayDay && day.day_index === todayDay.day_index);
      const titleText = day.day_date
        ? `Day ${day.day_index} · ${formatPlainDate(day.day_date)}`
        : `Day ${day.day_index}`;
      const locLabel = day.arrival_leg_name
        ? `${day.leg_name} → ${day.arrival_leg_name}`
        : (day.leg_name || "Flexible");
      const dayRoute = buildDayRouteInfo(day);

      const ctxRow = el("div", { className: "day-context" });
      if (day.stays?.length) {
        for (const s of day.stays) {
          const itemWrap = el("span", { className: "day-context-entry" },
            el("span", { textContent: `🏨 ${s.title}` }),
            s.confirmation_code
              ? makeCopyChip({
                  value: s.confirmation_code,
                  display: s.confirmation_code,
                  ariaLabel: `Copy stay confirmation code ${s.confirmation_code}`,
                  className: "code-pill copyable-chip compact",
                  toastLabel: "stay confirmation",
                })
              : null,
          );
          ctxRow.append(itemWrap);
        }
      }
      if (day.transit?.length) {
        for (const tr of day.transit) {
          const det = tr.details || {};
          const timePart = det.depart_time ? ` (${det.depart_time}${det.arrive_time ? `→${det.arrive_time}` : ""})` : "";
          const itemWrap = el("span", { className: "day-context-entry" },
            el("span", { textContent: `✈️ ${tr.title}${timePart}` }),
            tr.confirmation_code
              ? makeCopyChip({
                  value: tr.confirmation_code,
                  display: tr.confirmation_code,
                  ariaLabel: `Copy transit confirmation code ${tr.confirmation_code}`,
                  className: "code-pill copyable-chip compact",
                  toastLabel: "flight confirmation",
                })
              : null,
          );
          ctxRow.append(itemWrap);
        }
      }

      const ul = el("ul", { className: "day-items" });
      if (!day.items?.length) {
        ul.append(el("li", { className: "muted small-text", textContent: "Open / exploratory day — no fixed activities scheduled yet." }));
      } else {
        for (const it of day.items) {
          const isNextItem = Boolean(isToday && nextUp?.item?.id === it.id);
          const timeLabel = it.start_time
            ? (it.end_time ? `${it.start_time}–${it.end_time}` : it.start_time)
            : formatTimeSlotLabel(it.time_slot || "anytime");
          const hasItemPlace = Boolean(
            it.address || it.location_name || (typeof it.lat === "number" && typeof it.lng === "number"),
          );
          const placeLinks = hasItemPlace
            ? buildPlaceLinks({
                name: it.location_name || it.title,
                address: it.address || day.leg_name || "",
                lat: it.lat,
                lng: it.lng,
                includeDirections: isToday,
              })
            : [];
          const copyAddrText = it.address || it.location_name || "";
          const displayAddrText = [it.location_name, it.address].filter(Boolean).join(" · ");
          const linksEl = el("div", { className: "item-links-row" },
            ...placeLinks,
            it.booking_url ? el("a", { className: "quiet-link", href: it.booking_url, target: "_blank", rel: "noopener noreferrer", textContent: "Link ↗" }) : null,
            it.attachment_filename ? el("a", { className: "quiet-link", href: `/api/trips/${encodeURIComponent(trip.id)}/uploads/${encodeURIComponent(it.attachment_filename)}`, target: "_blank", textContent: `📎 ${it.attachment_filename}` }) : null,
          );

          ul.append(
            el("li", { className: `day-item ${isNextItem ? "is-next-up" : ""}` },
              el("div", { className: "day-item-meta" },
                el("span", { className: "day-item-time num", textContent: timeLabel }),
                isNextItem
                  ? el("span", { className: "chip accent num", textContent: nextUp.badge })
                  : null,
                it.booking_status && it.booking_status !== "idea"
                  ? el("span", {
                      className: `chip ${it.booking_status === "booked" ? "booked" : "to-book"}`,
                      textContent: formatBookingStatusLabel(it.booking_status),
                    })
                  : null,
                it.confirmation_code
                  ? makeCopyChip({
                      value: it.confirmation_code,
                      display: it.confirmation_code,
                      ariaLabel: `Copy confirmation code ${it.confirmation_code}`,
                      toastLabel: "confirmation code",
                    })
                  : null,
              ),
              el("strong", { className: "day-item-title", textContent: it.title }),
              copyAddrText
                ? makeCopyAddressButton(copyAddrText, { display: displayAddrText, label: "address" })
                : null,
              it.notes ? el("div", { className: "day-item-notes", textContent: it.notes }) : null,
              linksEl.childElementCount ? linksEl : null,
            ),
          );
        }
      }

      const card = el("article", { id: `plan-day-${day.day_index}`, className: `day-card plan-anchor-section ${isToday ? "is-today" : ""}` },
        el("div", { className: "day-head" },
          el("div", { className: "day-head-title" },
            el("h3", { textContent: titleText }),
            isToday ? el("span", { className: "chip booked", textContent: "Today" }) : null,
          ),
          el("div", { className: "day-head-meta" },
            el("span", { className: "chip accent", textContent: locLabel }),
            dayRoute
              ? el("a", {
                  className: "chip route-chip num no-print",
                  href: dayRoute.url,
                  target: "_blank",
                  rel: "noopener noreferrer",
                  title: `Open ${dayRoute.stopCount}-stop route in Google Maps`,
                  textContent: dayRoute.distLabel ? `Route · ${dayRoute.distLabel} ↗` : "Route ↗",
                })
              : null,
          ),
        ),
        ctxRow.childElementCount ? ctxRow : null,
        ul,
      );
      stack.append(card);
    }
    sec.append(stack);
    rootEl.append(sec);
  }

  // 5. Saved Ideas Pool
  if (ideas_pool.length) {
    const grid = el("div", { className: "dossier-grid" });
    for (const it of ideas_pool) {
      const hasIdeaPlace = Boolean(
        it.address || it.location_name || (typeof it.lat === "number" && typeof it.lng === "number"),
      );
      const placeLinks = hasIdeaPlace
        ? buildPlaceLinks({
            name: it.location_name || it.title,
            address: it.address,
            lat: it.lat,
            lng: it.lng,
          })
        : [];
      const copyAddrText = it.address || it.location_name || "";
      grid.append(
        el("article", { className: "sub-card" },
          el("h3", { textContent: it.title }),
          copyAddrText ? makeCopyAddressButton(copyAddrText, { display: [it.location_name, it.address].filter(Boolean).join(" · "), label: "address" }) : null,
          it.notes ? el("div", { className: "small-text muted", textContent: it.notes }) : null,
          placeLinks.length ? el("div", { className: "item-links-row" }, ...placeLinks) : null,
        ),
      );
    }
    rootEl.append(
      el("section", { id: "plan-ideas", className: "card plan-anchor-section" },
        el("h2", { className: "section-title", textContent: "Saved Ideas Pool" }),
        grid,
      ),
    );
  }

  // 6. Interactive Offline Prep Checklists
  const localOverrides = getLocalChecklistOverrides(trip.id);
  checklists.forEach((cl, clIdx) => {
    const countPill = el("span", { className: "chip num" });
    const progressEl = el("progress", { className: "plan-checklist-progress", value: "0", max: "1", "aria-label": "Checklist progress" });
    let hideChecked = false;

    const listNodes = [];
    const card = el("section", {
      id: clIdx === 0 ? "plan-checklists" : `plan-checklist-${cl.id}`,
      className: "card plan-anchor-section",
    });

    const hideBtn = el("button", {
      type: "button",
      className: "quick-nav-pill no-print",
      "aria-pressed": "false",
      textContent: "Hide Checked",
      onClick: () => {
        hideChecked = !hideChecked;
        hideBtn.classList.toggle("active", hideChecked);
        hideBtn.setAttribute("aria-pressed", String(hideChecked));
        applyHideChecked();
      },
    });

    const allDoneNote = el("p", {
      className: "small-text muted",
      textContent: "All checklist items checked ✓ — turn off 'Hide Checked' to review.",
      hidden: true,
    });

    const updateCount = () => {
      let total = 0;
      let done = 0;
      for (const grp of cl.groups || []) {
        for (const item of grp.items || []) {
          total += 1;
          if (item.checked) done += 1;
        }
      }
      countPill.textContent = `${done}/${total} Checked`;
      countPill.classList.toggle("booked", total > 0 && done === total);
      progressEl.max = Math.max(1, total);
      progressEl.value = done;
      progressEl.classList.toggle("is-complete", total > 0 && done === total);
      applyHideChecked();
    };

    const applyHideChecked = () => {
      let anyVisible = false;
      for (const { grpWrap, items } of listNodes) {
        let grpVisible = 0;
        for (const { li, item } of items) {
          const shouldHide = hideChecked && Boolean(item.checked);
          li.hidden = shouldHide;
          if (!shouldHide) grpVisible += 1;
        }
        grpWrap.hidden = hideChecked && grpVisible === 0;
        if (grpVisible > 0) anyVisible = true;
      }
      allDoneNote.hidden = !(hideChecked && !anyVisible && listNodes.length > 0);
    };

    card.append(
      el("div", { className: "checklist-head-row" },
        el("h2", { className: "section-title", style: "margin:0", textContent: cl.title || "Prep Checklist" }),
        el("div", { className: "checklist-head-controls" }, countPill, hideBtn),
      ),
      progressEl,
      allDoneNote,
    );

    for (const grp of cl.groups || []) {
      const ul = el("ul", { className: "checklist-list" });
      const tracked = [];
      for (const item of grp.items || []) {
        const k = checklistItemKey(cl.id, grp.id, item.id);
        if (localOverrides[k] !== undefined) {
          item.checked = Boolean(localOverrides[k].checked);
        }
        const li = el("li", { className: item.checked ? "checked" : "" });
        const cb = el("input", { type: "checkbox" });
        cb.checked = Boolean(item.checked);
        cb.addEventListener("change", async () => {
          const nextChecked = cb.checked;
          item.checked = nextChecked;
          li.classList.toggle("checked", nextChecked);
          updateCount();
          setLocalChecklistOverride(trip.id, cl.id, grp.id, item.id, nextChecked);
          enqueueChecklistToggle(trip.id, cl.id, grp.id, item.id, nextChecked);
          try {
            await syncSingleChecklistToggle(trip.id, {
              artifactId: cl.id,
              groupId: grp.id,
              itemId: item.id,
              checked: nextChecked,
            });
          } catch {
            showToast("Saved locally — will sync when online.");
          }
        });
        const textWrap = el("span", { className: "checklist-text" },
          el("span", { className: "checklist-title", textContent: item.text }),
          item.due_timing || item.notes
            ? el("span", { className: "checklist-meta", textContent: [item.due_timing, item.notes].filter(Boolean).join(" · ") })
            : null,
        );
        li.append(el("label", { className: "checklist-row" }, cb, textWrap));
        ul.append(li);
        tracked.push({ li, item });
      }
      const grpWrap = el("div", { style: "margin-bottom:0.75rem" }, el("strong", { textContent: grp.name }), ul);
      listNodes.push({ grpWrap, items: tracked });
      card.append(grpWrap);
    }
    updateCount();
    rootEl.append(card);
  });

  // 7. Offline Attachments
  if (offline_uploads.length) {
    const chips = el("div", { className: "meta-chips" });
    for (const u of offline_uploads) {
      chips.append(
        el("a", {
          className: "chip",
          href: u.url,
          target: "_blank",
          textContent: `📎 ${u.original_name || u.filename}`,
        }),
      );
    }
    rootEl.append(
      el("section", { id: "plan-files", className: "card plan-anchor-section" },
        el("h2", { className: "section-title", textContent: "Saved Confirmations & Files" }),
        chips,
      ),
    );
  }

  syncStickyHeaderHeight();
  if (navWrapEl) observeQuickNavStuck(navWrapEl);
}

async function init() {
  wireMorePopoverFallback();
  syncStickyHeaderHeight();
  window.addEventListener("resize", syncStickyHeaderHeight, { passive: true });
  await registerSW();

  const onSaveOffline = () => {
    closeMorePopover();
    if (currentPlan) triggerOfflineCache(currentPlan);
  };
  saveBtn?.addEventListener("click", onSaveOffline);
  menuSaveBtn?.addEventListener("click", onSaveOffline);

  copyItineraryBtn?.addEventListener("click", async () => {
    closeMorePopover();
    if (!currentPlan) return;
    const digest = buildItineraryDigest(currentPlan);
    const ok = await copyText(digest);
    if (ok) {
      showToast("Copied itinerary digest to clipboard.");
    } else {
      showToast("Copy failed — please try again.");
    }
  });
  printBtn?.addEventListener("click", () => {
    closeMorePopover();
    window.print();
  });
  tripSwitcher?.addEventListener("change", () => {
    if (tripSwitcher.value) {
      window.location.href = `/plan/${encodeURIComponent(tripSwitcher.value)}`;
    }
  });
  window.addEventListener("online", () => {
    if (currentPlan?.trip?.id) flushChecklistQueue(currentPlan.trip.id);
  });

  syncTimezoneCookie();
  let liveTickTimer = null;
  const refreshLiveTiming = () => {
    if (document.visibilityState && document.visibilityState !== "visible") return;
    syncTimezoneCookie();
    if (currentPlan) {
      renderTripDossier(currentPlan);
    }
  };
  document.addEventListener("visibilitychange", refreshLiveTiming);
  window.addEventListener("pageshow", refreshLiveTiming);
  liveTickTimer = window.setInterval(() => {
    if (document.visibilityState === "visible" && currentPlan) {
      const hasActive = resolveActiveTripTimezone({
        days: currentPlan.days || [],
        legs: currentPlan.legs || [],
      })?.isActiveDay;
      if (hasActive) renderTripDossier(currentPlan);
    }
  }, 60_000);
  window.addEventListener("pagehide", () => {
    if (liveTickTimer) window.clearInterval(liveTickTimer);
  }, { once: true });

  const parts = window.location.pathname.split("/").filter(Boolean);
  const tripId = parts.length >= 2 && parts[0] === "plan" ? decodeURIComponent(parts[1]) : "";

  if (!tripId) {
    try {
      const res = await fetch("/api/plan/index", { credentials: "same-origin", headers: tzHeaders() });
      const fromCache = res.headers.get("X-Travel-Offline-Cache") === "1";
      if (res.status === 401) {
        setStatus("Sign In Required");
        rootEl.replaceChildren(
          el("section", { className: "card" },
            el("h2", { textContent: "Sign in to load your trips" }),
            el("p", { className: "muted", textContent: "Sign in once on Travel Planner, then open /plan to save itineraries offline on this device." }),
            el("a", { className: "primary-btn", href: "/", textContent: "Sign In" }),
          ),
        );
        return;
      }
      if (!res.ok) throw new Error("offline");
      const data = await res.json();
      setStatus(fromCache ? "cached" : "live");
      renderTripIndex(data.trips || [], fromCache);
    } catch {
      setStatus("cached");
      renderTripIndex([], true);
    }
    return;
  }

  try {
    const res = await fetch(`/api/trips/${encodeURIComponent(tripId)}/plan`, {
      credentials: "same-origin",
      headers: tzHeaders(),
    });
    const fromCache = res.headers.get("X-Travel-Offline-Cache") === "1";
    if (res.status === 401) {
      setStatus("Sign In Required");
      rootEl.replaceChildren(
        el("section", { className: "card" },
          el("h2", { textContent: "Sign in required" }),
          el("a", { className: "primary-btn", href: "/", textContent: "Go to Sign In" }),
        ),
      );
      return;
    }
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const plan = await res.json();
    recordLocalSavedTrip(plan);
    setStatus(fromCache ? "cached" : "live", plan.generated_at);
    renderTripDossier(plan);
    populateTripSwitcher(tripId);
    if (!fromCache) {
      flushChecklistQueue(tripId, { silent: false });
      const uploadUrls = (plan.offline_uploads || []).map((u) => u.url);
      navigator.serviceWorker?.ready?.then((reg) => {
        const w = reg?.active || navigator.serviceWorker.controller;
        if (w) w.postMessage({ type: "CACHE_TRIP_PLAN", tripId, uploadUrls });
      }).catch(() => {});
    }
  } catch {
    setStatus("Offline · Not Cached");
    rootEl.replaceChildren(
      el("section", { className: "card" },
        el("h2", { textContent: "Trip not cached on this device yet" }),
        el("p", { className: "muted", textContent: "Reconnect (or wake the server) and open this page once to store a full offline copy." }),
        el("div", { className: "meta-chips" },
          el("a", { className: "ghost-btn", href: "/plan", textContent: "View Cached Trips" }),
          BOOT.wakeOrigin ? el("a", { className: "primary-btn", href: `${BOOT.wakeOrigin}/?next=travel`, textContent: "Wake Server" }) : null,
        ),
      ),
    );
  }
}

init();
