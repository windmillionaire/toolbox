import { formatDateRange, formatMoney, formatPlainDate, formatRelativeTime } from "/static/dates.js?v=4";

const BOOT = JSON.parse(document.getElementById("plan-boot")?.textContent || "{}");
const LOCAL_INDEX_KEY = "travel_offline_saved_trips_v1";
const CHECKLIST_STATE_KEY = "travel_plan_checklist_state_v1";
const CHECKLIST_QUEUE_KEY = "travel_plan_checklist_queue_v1";

const rootEl = document.getElementById("plan-root");
const badgeEl = document.getElementById("offline-badge");
const saveBtn = document.getElementById("save-offline-btn");
const icsLink = document.getElementById("plan-ics-link");
const tripSwitcher = document.getElementById("plan-trip-switcher");
const wakeLink = document.getElementById("wake-sync-link");
const printBtn = document.getElementById("print-btn");
const toastEl = document.getElementById("plan-toast");

let currentPlan = null;
let toastTimer = null;

function showToast(msg) {
  toastEl.textContent = msg;
  toastEl.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    toastEl.hidden = true;
  }, 3200);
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

function mapsHref(name, address, lat, lng) {
  if (typeof lat === "number" && typeof lng === "number") {
    const q = name ? `${name} ${lat},${lng}` : `${lat},${lng}`;
    return `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(q)}`;
  }
  const q = [name, address].filter(Boolean).join(", ");
  return q ? `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(q)}` : "";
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
  if (mode === "live") {
    badgeEl.classList.add("live");
    badgeEl.textContent = syncedAt ? `Synced · ${formatRelativeTime(syncedAt)}` : "Online · Cached";
    wakeLink.hidden = true;
  } else if (mode === "cached") {
    badgeEl.classList.add("cached");
    badgeEl.textContent = syncedAt ? `Offline copy · ${formatRelativeTime(syncedAt)}` : "Offline copy";
    if (BOOT.wakeOrigin) {
      wakeLink.href = `${BOOT.wakeOrigin}/?next=travel`;
      wakeLink.hidden = false;
    }
  } else {
    badgeEl.textContent = mode;
    if (BOOT.wakeOrigin) {
      wakeLink.href = `${BOOT.wakeOrigin}/?next=travel`;
      wakeLink.hidden = false;
    }
  }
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
    return;
  }
  tripSwitcher.replaceChildren();
  for (const t of list) {
    const opt = new Option(t.title || "Trip", t.id);
    if (t.id === activeTripId) opt.selected = true;
    tripSwitcher.append(opt);
  }
  tripSwitcher.hidden = false;
}

function renderTripIndex(trips, isOffline) {
  rootEl.replaceChildren();
  saveBtn.hidden = true;
  printBtn.hidden = true;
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
      className: "muted",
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

    grid.append(
      el("a", { className: "trip-tile", href: `/plan/${encodeURIComponent(t.id)}` },
        el("strong", { textContent: t.title || "Trip" }),
        legsText ? el("div", { className: "small-text", textContent: legsText }) : null,
        datesText ? el("div", { className: "small-text muted", textContent: datesText }) : null,
        t.syncedAt
          ? el("span", { className: "chip booked", textContent: `Cached ${formatRelativeTime(t.syncedAt)}` })
          : el("span", { className: "chip", textContent: "Tap to open & cache" }),
      ),
    );
  }
  rootEl.append(grid);
}

function renderTripDossier(plan) {
  currentPlan = plan;
  rootEl.replaceChildren();
  saveBtn.hidden = false;
  printBtn.hidden = false;
  if (icsLink) {
    icsLink.href = `/api/trips/${encodeURIComponent(plan.trip.id)}/export.ics`;
    icsLink.hidden = false;
  }

  const { trip, legs = [], decisions = {}, days = [], ideas_pool = [], checklists = [], cost_rollup = {}, offline_uploads = [] } = plan;

  // 1. Hero
  const firstStart = legs.find((l) => l.start_date)?.start_date || "";
  const lastEnd = [...legs].reverse().find((l) => l.end_date)?.end_date || "";
  const dateSummary = formatDateRange(firstStart, lastEnd);

  const heroChips = el("div", { className: "meta-chips" });
  if (dateSummary) heroChips.append(el("span", { className: "chip accent", textContent: dateSummary }));
  if (legs.length) heroChips.append(el("span", { className: "chip", textContent: legs.map((l) => l.name).join(" → ") }));
  if (trip.home_origin) heroChips.append(el("span", { className: "chip", textContent: `From ${trip.home_origin}` }));
  if (days.length) heroChips.append(el("span", { className: "chip", textContent: `${days.length} days` }));
  for (const [cur, totals] of Object.entries(cost_rollup || {})) {
    if (totals.total > 0) {
      heroChips.append(el("span", { className: "chip", textContent: `Est. ${formatMoney(totals.total, cur)}` }));
    }
  }

  rootEl.append(
    el("section", { className: "card hero-card" },
      el("h1", { textContent: trip.title }),
      trip.description ? el("p", { className: "muted", textContent: trip.description }) : null,
      heroChips,
    ),
  );

  // 2. Flights & Transit
  const flights = decisions.flights || [];
  if (flights.length) {
    const grid = el("div", { className: "dossier-grid" });
    for (const fl of flights) {
      const det = fl.details || {};
      const meta = [det.carrier, det.depart_time && det.arrive_time ? `${det.depart_time} → ${det.arrive_time}` : det.depart_time, det.duration, det.stops].filter(Boolean).join(" · ");
      grid.append(
        el("article", { className: "sub-card" },
          el("h3", { textContent: fl.title }),
          det.direction_or_leg ? el("div", { className: "small-text muted", textContent: det.direction_or_leg }) : null,
          meta ? el("div", { className: "small-text", textContent: meta }) : null,
          fl.summary ? el("p", { className: "small-text muted", textContent: fl.summary }) : null,
          el("div", { className: "meta-chips" },
            el("span", { className: `chip ${fl.booking_status === "booked" ? "booked" : "to-book"}`, textContent: fl.booking_status.replace("_", " ") }),
            fl.confirmation_code ? el("span", { className: "code-pill", textContent: `Ref: ${fl.confirmation_code}` }) : null,
            fl.estimated_cost ? el("span", { className: "chip", textContent: formatMoney(fl.estimated_cost, fl.currency) }) : null,
            fl.booking_url ? el("a", { className: "chip", href: fl.booking_url, target: "_blank", rel: "noopener noreferrer", textContent: "Booking ↗" }) : null,
            fl.attachment_filename ? el("a", { className: "chip", href: `/api/trips/${encodeURIComponent(trip.id)}/uploads/${encodeURIComponent(fl.attachment_filename)}`, target: "_blank", textContent: `📎 ${fl.attachment_filename}` }) : null,
          ),
        ),
      );
    }
    rootEl.append(el("section", { className: "card" }, el("h2", { className: "section-title", textContent: "Flights & Transit" }), grid));
  }

  // 3. Accommodations
  const stays = decisions.accommodations || [];
  const legById = Object.fromEntries(legs.map((l) => [l.id, l]));
  if (stays.length) {
    const grid = el("div", { className: "dossier-grid" });
    for (const st of stays) {
      const det = st.details || {};
      const leg = legById[st.leg_id];
      const legRange = leg ? formatDateRange(leg.start_date, leg.end_date) : "";
      const gurl = mapsHref(st.title, det.address, det.lat, det.lng);
      grid.append(
        el("article", { className: "sub-card" },
          el("h3", { textContent: st.title }),
          leg ? el("div", { className: "small-text muted", textContent: `${leg.name}${legRange ? ` · ${legRange}` : ""}` }) : null,
          det.address ? el("div", { className: "small-text", textContent: det.address }) : null,
          st.summary ? el("p", { className: "small-text muted", textContent: st.summary }) : null,
          el("div", { className: "meta-chips" },
            el("span", { className: `chip ${st.booking_status === "booked" ? "booked" : "to-book"}`, textContent: st.booking_status.replace("_", " ") }),
            st.confirmation_code ? el("span", { className: "code-pill", textContent: `Conf: ${st.confirmation_code}` }) : null,
            st.estimated_cost ? el("span", { className: "chip", textContent: formatMoney(st.estimated_cost, st.currency) }) : null,
            gurl ? el("a", { className: "chip", href: gurl, target: "_blank", rel: "noopener noreferrer", textContent: "Google Maps ↗" }) : null,
            st.attachment_filename ? el("a", { className: "chip", href: `/api/trips/${encodeURIComponent(trip.id)}/uploads/${encodeURIComponent(st.attachment_filename)}`, target: "_blank", textContent: `📎 ${st.attachment_filename}` }) : null,
          ),
        ),
      );
    }
    rootEl.append(el("section", { className: "card" }, el("h2", { className: "section-title", textContent: "Accommodations" }), grid));
  }

  // 4. Day-by-Day Schedule
  if (days.length) {
    const sec = el("section", {}, el("h2", { className: "section-title", textContent: "Day-by-Day Itinerary" }));
    const stack = el("div", { style: "display:flex;flex-direction:column;gap:0.9rem" });
    for (const day of days) {
      const titleText = day.day_date
        ? `Day ${day.day_index} · ${formatPlainDate(day.day_date)}`
        : `Day ${day.day_index}`;
      const locLabel = day.arrival_leg_name
        ? `${day.leg_name} → ${day.arrival_leg_name}`
        : (day.leg_name || "Flexible");

      const ctxRow = el("div", { className: "day-context" });
      if (day.stays?.length) {
        for (const s of day.stays) {
          ctxRow.append(el("span", { textContent: `🏨 ${s.title}${s.confirmation_code ? ` (${s.confirmation_code})` : ""}` }));
        }
      }
      if (day.transit?.length) {
        for (const tr of day.transit) {
          ctxRow.append(el("span", { textContent: `✈️ ${tr.title}${tr.confirmation_code ? ` (${tr.confirmation_code})` : ""}` }));
        }
      }

      const ul = el("ul", { className: "day-items" });
      if (!day.items?.length) {
        ul.append(el("li", { className: "muted small-text", textContent: "Open / exploratory day — no fixed activities scheduled yet." }));
      } else {
        for (const it of day.items) {
          const timeLabel = it.start_time
            ? (it.end_time ? `${it.start_time}–${it.end_time}` : it.start_time)
            : (it.time_slot || "anytime");
          const gurl = mapsHref(it.location_name || it.title, it.address, it.lat, it.lng);
          ul.append(
            el("li", { className: "day-item" },
              el("div", { className: "day-item-top" },
                el("span", { className: "day-item-time", textContent: timeLabel }),
                el("strong", { textContent: it.title }),
                it.booking_status && it.booking_status !== "idea"
                  ? el("span", { className: `chip ${it.booking_status === "booked" ? "booked" : "to-book"}`, textContent: it.booking_status.replace("_", " ") })
                  : null,
                it.confirmation_code ? el("span", { className: "code-pill", textContent: it.confirmation_code }) : null,
              ),
              (it.location_name || it.address)
                ? el("div", { className: "small-text muted", textContent: [it.location_name, it.address].filter(Boolean).join(" · ") })
                : null,
              it.notes ? el("div", { className: "small-text", textContent: it.notes }) : null,
              (gurl || it.booking_url || it.attachment_filename)
                ? el("div", { className: "meta-chips", style: "margin-top:0.35rem" },
                    gurl ? el("a", { className: "chip", href: gurl, target: "_blank", rel: "noopener noreferrer", textContent: "Map ↗" }) : null,
                    it.booking_url ? el("a", { className: "chip", href: it.booking_url, target: "_blank", rel: "noopener noreferrer", textContent: "Link ↗" }) : null,
                    it.attachment_filename ? el("a", { className: "chip", href: `/api/trips/${encodeURIComponent(trip.id)}/uploads/${encodeURIComponent(it.attachment_filename)}`, target: "_blank", textContent: `📎 ${it.attachment_filename}` }) : null,
                  )
                : null,
            ),
          );
        }
      }

      const card = el("article", { className: "day-card" },
        el("div", { className: "day-head" },
          el("h3", { textContent: titleText }),
          el("span", { className: "chip accent", textContent: locLabel }),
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
      const gurl = mapsHref(it.location_name || it.title, it.address, it.lat, it.lng);
      grid.append(
        el("article", { className: "sub-card" },
          el("h3", { textContent: it.title }),
          it.notes ? el("div", { className: "small-text muted", textContent: it.notes }) : null,
          gurl ? el("a", { className: "small-text", href: gurl, target: "_blank", rel: "noopener noreferrer", textContent: "Google Maps ↗" }) : null,
        ),
      );
    }
    rootEl.append(el("section", { className: "card" }, el("h2", { className: "section-title", textContent: "Saved Ideas Pool (Unscheduled)" }), grid));
  }

  // 6. Interactive Offline Prep Checklists
  const localOverrides = getLocalChecklistOverrides(trip.id);
  for (const cl of checklists) {
    const countPill = el("span", { className: "chip num" });
    const updateCount = () => {
      let total = 0;
      let done = 0;
      for (const grp of cl.groups || []) {
        for (const item of grp.items || []) {
          total += 1;
          if (item.checked) done += 1;
        }
      }
      countPill.textContent = `${done}/${total} checked`;
      countPill.classList.toggle("booked", total > 0 && done === total);
    };

    const card = el("section", { className: "card" },
      el("div", { className: "checklist-head-row" },
        el("h2", { className: "section-title", style: "margin:0", textContent: cl.title || "Prep Checklist" }),
        countPill,
      ),
    );
    for (const grp of cl.groups || []) {
      const ul = el("ul", { className: "checklist-list" });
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
          document.createTextNode(item.text),
          item.due_timing || item.notes
            ? el("span", { className: "checklist-meta", textContent: [item.due_timing, item.notes].filter(Boolean).join(" · ") })
            : null,
        );
        li.append(el("label", { className: "checklist-row" }, cb, textWrap));
        ul.append(li);
      }
      card.append(el("div", { style: "margin-bottom:0.75rem" }, el("strong", { textContent: grp.name }), ul));
    }
    updateCount();
    rootEl.append(card);
  }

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
      el("section", { className: "card" },
        el("h2", { className: "section-title", textContent: "Saved Confirmations & Files" }),
        chips,
      ),
    );
  }
}

async function init() {
  await registerSW();

  saveBtn.addEventListener("click", () => {
    if (currentPlan) triggerOfflineCache(currentPlan);
  });
  printBtn.addEventListener("click", () => window.print());
  tripSwitcher?.addEventListener("change", () => {
    if (tripSwitcher.value) {
      window.location.href = `/plan/${encodeURIComponent(tripSwitcher.value)}`;
    }
  });
  window.addEventListener("online", () => {
    if (currentPlan?.trip?.id) flushChecklistQueue(currentPlan.trip.id);
  });

  const parts = window.location.pathname.split("/").filter(Boolean);
  const tripId = parts.length >= 2 && parts[0] === "plan" ? decodeURIComponent(parts[1]) : "";

  if (!tripId) {
    try {
      const res = await fetch("/api/plan/index", { credentials: "same-origin" });
      const fromCache = res.headers.get("X-Travel-Offline-Cache") === "1";
      if (res.status === 401) {
        setStatus("Sign in required");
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
    const res = await fetch(`/api/trips/${encodeURIComponent(tripId)}/plan`, { credentials: "same-origin" });
    const fromCache = res.headers.get("X-Travel-Offline-Cache") === "1";
    if (res.status === 401) {
      setStatus("Sign in required");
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
      // Automatically warm SW cache for any offline-flagged confirmations
      const uploadUrls = (plan.offline_uploads || []).map((u) => u.url);
      navigator.serviceWorker?.ready?.then((reg) => {
        const w = reg?.active || navigator.serviceWorker.controller;
        if (w) w.postMessage({ type: "CACHE_TRIP_PLAN", tripId, uploadUrls });
      }).catch(() => {});
    }
  } catch {
    setStatus("Offline · No copy cached");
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
