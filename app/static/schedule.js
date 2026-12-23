import { formatDateRange, formatMoney, formatPlainDate } from "/static/dates.js";
import { destroyMap, googleMapsUrl, renderLeafletMap } from "/static/map_view.js";
import { authorColor, renderArtifactDetail, renderQuickAskBox, renderVoteControls, renderVoteSummary } from "/static/boards.js";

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

function buildScheduleMapPoints(days, ideasPool) {
  const points = [];
  const polylines = [];
  for (const day of days || []) {
    const coords = [];
    for (const stay of day.stays || []) {
      const det = stay.details || {};
      if (typeof det.lat === "number" && typeof det.lng === "number") {
        points.push({
          lat: det.lat,
          lng: det.lng,
          label: `🏨 ${stay.title}`,
          subtitle: day.leg_name || "Stay",
          address: det.address,
          kind: "stay",
          primary: true,
        });
      }
    }
    for (const it of day.items || []) {
      if (typeof it.lat === "number" && typeof it.lng === "number") {
        coords.push([it.lat, it.lng]);
        points.push({
          lat: it.lat,
          lng: it.lng,
          label: it.title,
          subtitle: `Day ${day.day_index}${day.day_date ? ` (${day.day_date})` : ""} · ${it.start_time || it.time_slot}`,
          address: it.address,
          kind: it.category === "food" || it.category === "coffee" ? "food" : "sight",
        });
      }
    }
    if (coords.length >= 2) {
      polylines.push({ coords, color: "#175c55" });
    }
  }
  for (const it of ideasPool || []) {
    if (typeof it.lat === "number" && typeof it.lng === "number") {
      points.push({
        lat: it.lat,
        lng: it.lng,
        label: `💡 ${it.title}`,
        subtitle: "Ideas Pool",
        address: it.address,
        kind: "experience",
      });
    }
  }
  return { points, polylines };
}

function renderScheduleItemCard(item, { user, trip, days, callbacks }) {
  const isAdmin = user?.role === "admin";
  const canDelete = isAdmin || item.created_by_email === user?.email;
  const approvers = item.approvals || [];
  const gurl = googleMapsUrl({ name: item.location_name || item.title, address: item.address, lat: item.lat, lng: item.lng });

  const statusClass = item.booking_status === "booked" ? "ok" : (item.booking_status === "to_book" ? "warm" : "");
  const timeText = item.start_time
    ? (item.end_time ? `${item.start_time}–${item.end_time}` : item.start_time)
    : (item.time_slot || "anytime");

  const askSlot = el("div", { className: "quick-ask-slot" });
  const toggleItemAsk = () => {
    if (askSlot.childElementCount) {
      askSlot.replaceChildren();
      return;
    }
    askSlot.replaceChildren(
      renderQuickAskBox({
        placeholder: `Ask AI about "${item.title}"...`,
        presets: [
          { label: "Booking tips & timing", prompt: `Give practical tips for "${item.title}"${item.location_name ? ` (${item.location_name})` : ""}: best time of day, whether reservations are needed, and nearby pairings.` },
          { label: "Nearby alternatives", prompt: `Suggest 2–3 strong alternatives to "${item.title}"${item.location_name ? ` near ${item.location_name}` : ""} in case we want to swap it.` },
        ],
        onCancel: () => askSlot.replaceChildren(),
        onAsk: (q) => callbacks.sendQuickPrompt(`Regarding schedule item "${item.title}"${item.day_date ? ` on ${item.day_date}` : ""}: ${q}`),
      }),
    );
  };

  const card = el("article", { className: "sched-item-card" },
    el("div", { className: "sched-item-top" },
      el("div", { className: "meta-row", style: "align-items:center" },
        el("span", { className: "tag-chip", textContent: timeText }),
        el("strong", { textContent: item.title }),
        el("span", { className: `tag-chip ${statusClass}`, textContent: item.booking_status.replace("_", " ") }),
        item.confirmation_code ? el("span", { className: "tag-chip", textContent: `Conf: ${item.confirmation_code}` }) : null,
        item.estimated_cost ? el("span", { className: "tag-chip", textContent: formatMoney(item.estimated_cost, item.currency) }) : null,
      ),
      el("div", { className: "option-actions" },
        renderVoteControls({
          approvals: approvers,
          currentUser: user,
          compact: true,
          onVote: (v) => callbacks.toggleScheduleApproval(item.id, v),
        }),
        el("button", {
          type: "button",
          className: "ghost-btn small",
          textContent: "💬 Ask AI",
          onClick: toggleItemAsk,
        }),
        el("button", {
          type: "button",
          className: "ghost-btn small",
          textContent: "Edit",
          onClick: () => callbacks.openScheduleDialog(item),
        }),
        canDelete
          ? el("button", {
              type: "button",
              className: "ghost-btn small danger",
              textContent: "✕",
              title: "Remove item",
              onClick: () => callbacks.deleteScheduleItem(item.id),
            })
          : null,
      ),
    ),
    askSlot,
  );

  if (item.location_name || item.address) {
    card.append(el("div", { className: "muted-small", textContent: [item.location_name, item.address].filter(Boolean).join(" · ") }));
  }
  if (item.notes) {
    card.append(el("div", { className: "muted-small", textContent: item.notes }));
  }

  const linkRow = el("div", { className: "meta-row" });
  if (gurl) linkRow.append(el("a", { className: "tag-chip", href: gurl, target: "_blank", rel: "noopener noreferrer", textContent: "Google Maps ↗" }));
  if (item.booking_url) linkRow.append(el("a", { className: "tag-chip", href: item.booking_url, target: "_blank", rel: "noopener noreferrer", textContent: "Reservation Link ↗" }));
  if (item.attachment_filename) {
    linkRow.append(
      el("a", {
        className: "tag-chip",
        href: `/api/trips/${encodeURIComponent(trip.id)}/uploads/${encodeURIComponent(item.attachment_filename)}`,
        target: "_blank",
        textContent: `📎 ${item.attachment_filename}`,
      }),
    );
  }
  // Quick Move-to-Day dropdown for unscheduled ideas or quick rescheduling
  if (days.length) {
    const moveSel = el("select", {
      "aria-label": "Move to day",
      style: "font-size:0.78rem;padding:0.15rem 0.35rem;border-radius:6px;border:1px solid var(--border);background:var(--surface);color:var(--text)",
      onChange: (ev) => {
        const val = ev.target.value;
        if (!val) return;
        callbacks.quickMoveScheduleItem(item, val);
      },
    },
      el("option", { value: "", textContent: item.day_date || item.day_index ? "Move to…" : "Schedule on day…" }),
      el("option", { value: "pool", textContent: "Ideas Pool (unscheduled)" }),
      ...days.map((d) =>
        el("option", {
          value: d.day_date ? `date:${d.day_date}:${d.leg_id || ""}` : `idx:${d.day_index}:${d.leg_id || ""}`,
          textContent: d.day_date
            ? `Day ${d.day_index} · ${formatPlainDate(d.day_date)} (${d.leg_name || ""})`
            : `Day ${d.day_index} (${d.leg_name || ""})`,
        }),
      ),
    );
    linkRow.append(moveSel);
  }
  if (linkRow.childElementCount) card.append(linkRow);

  if (approvers.length) {
    card.append(renderVoteSummary(approvers));
  }

  // Inline compact comments
  const box = el("div", { className: "comments-box" });
  if ((item.comments || []).length) {
    const list = el("div", { className: "comment-list" });
    for (const cm of item.comments || []) {
      list.append(
        el("div", { className: "comment-item" },
          el("div", { className: "comment-content" },
            el("span", {
              className: "comment-author",
              style: `color:${authorColor(cm.user_email)}`,
              textContent: cm.user_name || cm.user_email,
            }),
            el("span", { className: "comment-body", textContent: cm.body }),
          ),
        ),
      );
    }
    box.append(list);
  }
    const input = el("input", {
      type: "text",
      placeholder: "Comment...",
      maxlength: 800,
      autocomplete: "off",
      "data-1p-ignore": "true",
      "data-lpignore": "true",
      "data-bwignore": "true",
      "data-form-type": "other",
    });
    input.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && (event.isComposing || event.keyCode === 229)) event.preventDefault();
    });
    box.append(
      el("form", {
        className: "comment-form",
        autocomplete: "off",
        onSubmit: async (ev) => {
          ev.preventDefault();
          const txt = input.value.trim();
          if (!txt) return;
          input.disabled = true;
          try {
            await callbacks.addScheduleComment(item.id, txt);
            input.value = "";
          } finally {
            input.disabled = false;
          }
        },
      },
        input,
        el("button", { type: "submit", className: "ghost-btn small", textContent: "Post" }),
      ),
    );
    card.append(box);

  return card;
}

export function renderScheduleStage(container, state, callbacks) {
  destroyMap();
  container.replaceChildren();

  const {
    user,
    trip,
    legs = [],
    decisions = [],
    days = [],
    ideasPool = [],
    costRollup = {},
    artifacts = [],
    scheduleSubTab = "timeline",
    activeArtifactId = "",
  } = state;
  const isAdmin = user?.role === "admin";
  const scheduleArtifacts = artifacts.filter((a) => a.stage === "schedule");

  // Header & Actions
  const costChips = [];
  for (const [cur, totals] of Object.entries(costRollup || {})) {
    if (totals.total > 0) {
      costChips.push(
        el("span", {
          className: "tag-chip",
          textContent: `Est. ${formatMoney(totals.total, cur)} (Flights ${formatMoney(totals.flights, cur) || 0} · Stays ${formatMoney(totals.accommodations, cur) || 0} · Activities ${formatMoney(totals.activities, cur) || 0})`,
        }),
      );
    }
  }

  container.append(
    el("section", { className: "stage-header-card" },
      el("div", {},
        el("h2", { textContent: "4. Day-by-Day Schedule & Reservations" }),
        el("div", { className: "muted-small", textContent: "Every day reflects where you're staying and locked transit. Explore freely, save ideas, and cache /plan offline." }),
        costChips.length ? el("div", { className: "meta-row", style: "margin-top:0.4rem" }, ...costChips) : null,
      ),
      el("div", { className: "stage-header-actions" },
        el("button", {
          type: "button",
          className: "primary-btn small",
          textContent: "+ Add Activity",
          onClick: () => callbacks.openScheduleDialog(null),
        }),
        el("button", {
          type: "button",
          className: "ghost-btn small",
          textContent: "✦ Generate Plan / Shortlist",
          onClick: () => callbacks.openGenerateArtifact({ stage: "schedule", templateType: "activity_food_shortlist" }),
        }),
        el("a", {
          className: "ghost-btn small",
          href: `/api/trips/${encodeURIComponent(trip.id)}/export.ics`,
          textContent: "Export .ics",
        }),
        el("a", {
          className: "primary-btn small",
          href: `/plan/${encodeURIComponent(trip.id)}`,
          textContent: "Offline /plan ↗",
        }),
      ),
    ),
  );

  // Legs & Start-Date Shift Bar
  const legBar = el("div", { className: "legs-strip" },
    el("span", { className: "muted-small", textContent: "Stops:" }),
  );
  for (const leg of legs) {
    const range = formatDateRange(leg.start_date, leg.end_date);
    legBar.append(
      el("span", { className: "leg-pill" },
        el("strong", { textContent: leg.name }),
        el("span", { className: "muted-small", textContent: range || (leg.nights ? `${leg.nights}n` : "") }),
        isAdmin
          ? el("button", { type: "button", className: "text-btn", textContent: "✎", onClick: () => callbacks.openLegDialog(leg) })
          : null,
      ),
    );
  }
  if (isAdmin) {
    legBar.append(
      el("button", { type: "button", className: "ghost-btn small", textContent: "+ Add Stop", onClick: () => callbacks.openLegDialog(null) }),
    );
    if (legs.length) {
      const dateInput = el("input", {
        type: "date",
        value: legs[0]?.start_date || "",
        "aria-label": "Set trip start date",
        style: "font-size:0.8rem;padding:0.2rem 0.45rem;border-radius:7px;border:1px solid var(--border);background:var(--surface);color:var(--text)",
      });
      legBar.append(
        dateInput,
        el("button", {
          type: "button",
          className: "ghost-btn small",
          textContent: "Apply Start Date",
          onClick: () => {
            if (dateInput.value) callbacks.shiftTripStartDate(dateInput.value);
          },
        }),
      );
    }
  }
  container.append(legBar);

  // Sub-tabs: Timeline | Ideas Pool | Map | Stage Boards
  const subTabs = el("div", { className: "board-tabs" },
    el("button", {
      type: "button",
      className: `board-tab ${scheduleSubTab === "timeline" ? "active" : ""}`,
      textContent: `Timeline (${days.length}d)`,
      onClick: () => callbacks.setScheduleSubTab("timeline"),
    }),
    el("button", {
      type: "button",
      className: `board-tab ${scheduleSubTab === "ideas" ? "active" : ""}`,
      textContent: `Ideas Pool (${ideasPool.length})`,
      onClick: () => callbacks.setScheduleSubTab("ideas"),
    }),
    el("button", {
      type: "button",
      className: `board-tab ${scheduleSubTab === "map" ? "active" : ""}`,
      textContent: "🗺 Trip Map",
      onClick: () => callbacks.setScheduleSubTab("map"),
    }),
    ...scheduleArtifacts.map((art) =>
      el("button", {
        type: "button",
        className: `board-tab ${scheduleSubTab === `art:${art.id}` ? "active" : ""}`,
        textContent: `Board: ${art.title}`,
        onClick: () => callbacks.setScheduleSubTab(`art:${art.id}`, art.id),
      }),
    ),
  );
  container.append(subTabs);

  if (scheduleSubTab.startsWith("art:")) {
    const art = scheduleArtifacts.find((a) => `art:${a.id}` === scheduleSubTab || a.id === activeArtifactId) || scheduleArtifacts[0];
    if (art) {
      renderArtifactDetail(container, art, {
        user,
        trip,
        legs,
        decisions,
        viewMode: state.viewMode || "list",
        callbacks,
      });
    }
    return;
  }

  if (scheduleSubTab === "map") {
    const mapPanel = el("div", { className: "map-panel" });
    container.append(mapPanel);
    const { points, polylines } = buildScheduleMapPoints(days, ideasPool);
    renderLeafletMap(mapPanel, points, { polylines });
    return;
  }

  if (scheduleSubTab === "ideas") {
    if (!ideasPool.length) {
      container.append(
        el("section", { className: "option-card" },
          el("strong", { textContent: "Ideas Pool is empty" }),
          el("p", { className: "muted-small", textContent: "Save unscheduled restaurants, cafes, or sights here from '+ Add Activity' or an Activities & Food Shortlist board, then drag/move them onto any day." }),
        ),
      );
      return;
    }
    const list = el("div", { style: "display:flex;flex-direction:column;gap:0.65rem" });
    for (const it of ideasPool) {
      list.append(renderScheduleItemCard(it, { user, trip, days, callbacks }));
    }
    container.append(list);
    return;
  }

  // Timeline view
  if (!days.length) {
    container.append(
      el("section", { className: "option-card" },
        el("strong", { textContent: "No trip days set up yet" }),
        el("p", { className: "muted-small", textContent: "Lock a Destination / Route decision in Stage 1 or click '+ Add Stop' above to populate your daily calendar." }),
      ),
    );
    return;
  }

  for (const day of days) {
    const dayTitle = day.day_date
      ? `Day ${day.day_index} · ${formatPlainDate(day.day_date)}`
      : `Day ${day.day_index}`;
    const locBadge = day.arrival_leg_name
      ? `${day.leg_name} → ${day.arrival_leg_name}`
      : (day.leg_name || "Flexible");

    const ctx = el("div", { className: "schedule-day-context" });
    if (day.stays?.length) {
      for (const s of day.stays) {
        ctx.append(el("span", { textContent: `🏨 ${s.title}${s.confirmation_code ? ` (${s.confirmation_code})` : ""}` }));
      }
    } else {
      ctx.append(el("span", { textContent: "🏨 No accommodation locked for this stop yet" }));
    }
    for (const tr of day.transit || []) {
      ctx.append(el("span", { textContent: `✈️ ${tr.title}` }));
    }

    const body = el("div", { className: "schedule-day-body" });
    if (!day.items?.length) {
      body.append(el("div", { className: "muted-small", textContent: "Open day — ask the AI for suggestions or add an item." }));
    } else {
      for (const it of day.items) {
        body.append(renderScheduleItemCard(it, { user, trip, days, callbacks }));
      }
    }

    container.append(
      el("section", { className: "schedule-day-card" },
        el("div", { className: "schedule-day-head" },
          el("div", { className: "meta-row", style: "align-items:center" },
            el("strong", { textContent: dayTitle }),
            el("span", { className: "tag-chip ok", textContent: locBadge }),
          ),
          el("div", { className: "option-actions" },
            el("button", {
              type: "button",
              className: "ghost-btn small",
              textContent: "✦ Suggest for Day",
              onClick: () => callbacks.suggestForDay(day),
            }),
            el("button", {
              type: "button",
              className: "ghost-btn small",
              textContent: "+ Add",
              onClick: () => callbacks.openScheduleDialog({
                day_date: day.day_date,
                day_index: day.day_index,
                leg_id: day.leg_id,
              }),
            }),
          ),
        ),
        ctx,
        body,
      ),
    );
  }
}
