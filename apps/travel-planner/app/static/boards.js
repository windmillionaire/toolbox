import { formatDateRange, formatMoney, formatPlainDate } from "/static/dates.js?v=8";
import { destroyMap, googleMapsUrl, renderLeafletMap } from "/static/map_view.js?v=8";
import {
  appleMapsDirectionsUrl,
  flashCopyButtonState,
  flashTemporaryLabel,
  formatBadgeTitleCase,
  formatBookingStatusLabel,
  formatCategoryLabel,
  formatTimeSlotLabel,
  googleMapsDirectionsUrl,
} from "/static/travel_utils.js?v=8";

const NO_AUTOFILL_ATTRS = Object.freeze({
  autocomplete: "off",
  "data-1p-ignore": "true",
  "data-lpignore": "true",
  "data-bwignore": "true",
  "data-form-type": "other",
});

const SKIP_AUTOFILL_INPUT_TYPES = new Set([
  "hidden",
  "submit",
  "button",
  "reset",
  "checkbox",
  "radio",
  "file",
  "range",
  "color",
]);

function disableAutofill(node, attrs = {}) {
  if (!node || attrs?.["data-auth-form"] === "true") return node;
  const tag = node.tagName?.toLowerCase();
  if (tag === "form") {
    node.setAttribute("autocomplete", "off");
  } else if (tag === "textarea") {
    for (const [k, v] of Object.entries(NO_AUTOFILL_ATTRS)) node.setAttribute(k, v);
  } else if (tag === "input") {
    const inputType = String(attrs?.type || "text").toLowerCase();
    if (!SKIP_AUTOFILL_INPUT_TYPES.has(inputType)) {
      for (const [k, v] of Object.entries(NO_AUTOFILL_ATTRS)) node.setAttribute(k, v);
    }
  }
  return node;
}

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  disableAutofill(node, attrs);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "className") node.className = v;
    else if (k === "textContent") node.textContent = v;
    else if (k === "checked") node.checked = Boolean(v);
    else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2).toLowerCase(), v);
    else node.setAttribute(k, String(v));
  }
  for (const ch of children.flat()) {
    if (ch === null || ch === undefined || ch === false) continue;
    node.append(typeof ch === "string" ? document.createTextNode(ch) : ch);
  }
  return node;
}

export function makeCopyTagButton({ value, display, ariaLabel, toastLabel = "", callbacks, className = "tag-chip copyable-chip" }) {
  const clean = String(value || "").trim();
  if (!clean) return null;
  const icon = el("span", { className: "copy-chip-icon", "aria-hidden": "true", textContent: "⧉" });
  const btn = el("button", {
    type: "button",
    className,
    title: `Click to copy ${toastLabel || clean}`,
    "aria-label": ariaLabel || `Copy ${clean}`,
  },
    el("span", { textContent: display || clean }),
    icon,
  );
  btn.addEventListener("click", async () => {
    const ok = callbacks?.copyValue ? await callbacks.copyValue(clean, toastLabel) : false;
    flashCopyButtonState(btn, ok);
    flashTemporaryLabel(icon, ok ? "✓" : "!", 1500);
  });
  return btn;
}

export function makeCopyAddressButton({ value, display = "", label = "address", callbacks }) {
  const clean = String(value || "").trim();
  if (!clean) return null;
  const badge = el("span", { className: "copy-addr-badge", "aria-hidden": "true", textContent: "Copy" });
  const btn = el("button", {
    type: "button",
    className: "copy-addr-btn",
    title: `Click to copy ${label}`,
    "aria-label": `Copy ${label}: ${clean}`,
  },
    el("span", { className: "copy-addr-text", textContent: display || clean }),
    badge,
  );
  btn.addEventListener("click", async () => {
    const ok = callbacks?.copyValue ? await callbacks.copyValue(clean, label) : false;
    flashCopyButtonState(btn, ok);
    flashTemporaryLabel(badge, ok ? "Copied ✓" : "Failed", 1500);
  });
  return btn;
}

const VOTE_DEFS = [
  { key: "yes", icon: "👍", label: "Yes" },
  { key: "maybe", icon: "🤔", label: "Maybe" },
  { key: "no", icon: "👎", label: "No" },
];

export function renderVoteControls({ approvals = [], currentUser, onVote, compact = false }) {
  const counts = { yes: 0, maybe: 0, no: 0 };
  let myVote = "";
  for (const a of approvals) {
    const v = a.vote === "maybe" || a.vote === "no" ? a.vote : "yes";
    counts[v] += 1;
    if (currentUser && a.user_email === currentUser.email) myVote = v;
  }
  const group = el("div", { className: "vote-group", role: "group", "aria-label": "Vote on option" });
  for (const def of VOTE_DEFS) {
    const active = myVote === def.key;
    const count = counts[def.key];
    const text = compact
      ? `${def.icon}${count ? ` ${count}` : ""}`
      : `${def.icon} ${def.label}${count ? ` (${count})` : ""}`;
    group.append(
      el("button", {
        type: "button",
        className: `vote-btn ${def.key} ${active ? "active" : ""}`,
        "aria-pressed": String(active),
        title: active ? `Remove "${def.label}" vote` : `Vote ${def.label}`,
        textContent: text,
        onClick: () => onVote(def.key),
      }),
    );
  }
  return group;
}

export function renderVoteSummary(approvals = [], { emptyText = "No votes yet" } = {}) {
  const buckets = { yes: [], maybe: [], no: [] };
  for (const a of approvals) {
    const v = a.vote === "maybe" || a.vote === "no" ? a.vote : "yes";
    buckets[v].push(a.user_name || a.user_email);
  }
  const parts = [];
  if (buckets.yes.length) parts.push(`👍 ${buckets.yes.join(", ")}`);
  if (buckets.maybe.length) parts.push(`🤔 ${buckets.maybe.join(", ")}`);
  if (buckets.no.length) parts.push(`👎 ${buckets.no.join(", ")}`);
  return el("div", {
    className: "approvers-line",
    textContent: parts.length ? parts.join(" · ") : emptyText,
  });
}

const AUTHOR_PALETTE = [
  "var(--accent)",
  "var(--warm)",
  "#7c8cff",
  "#d977a6",
  "#4fb87a",
  "#d69e2e",
];

export function authorColor(email = "") {
  let hash = 0;
  const s = String(email || "").toLowerCase();
  for (let i = 0; i < s.length; i += 1) {
    hash = ((hash << 5) - hash + s.charCodeAt(i)) | 0;
  }
  return AUTHOR_PALETTE[Math.abs(hash) % AUTHOR_PALETTE.length];
}

export function renderQuickAskBox({ placeholder, presets = [], onAsk, onCancel }) {
  const box = el("div", { className: "quick-ask-box" });
  if (presets.length) {
    const presetRow = el("div", { className: "meta-row" });
    for (const p of presets) {
      presetRow.append(
        el("button", {
          type: "button",
          className: "tag-chip quick-preset-btn",
          textContent: `✦ ${p.label}`,
          onClick: () => {
            onCancel();
            onAsk(p.prompt);
          },
        }),
      );
    }
    box.append(presetRow);
  }
  const input = el("input", { type: "text", placeholder, maxlength: 500, ...NO_AUTOFILL_ATTRS });
  input.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      event.stopPropagation();
      onCancel();
    } else if (event.key === "Enter" && (event.isComposing || event.keyCode === 229)) {
      event.preventDefault();
    }
  });
  const form = el("form", {
    className: "comment-form",
    autocomplete: "off",
    onSubmit: (ev) => {
      ev.preventDefault();
      const q = input.value.trim();
      if (!q) return;
      onCancel();
      onAsk(q);
    },
  },
    input,
    el("button", { type: "submit", className: "primary-btn small", textContent: "Ask AI" }),
    el("button", { type: "button", className: "ghost-btn small", textContent: "Cancel", onClick: onCancel }),
  );
  box.append(form);
  setTimeout(() => input.focus(), 0);
  return box;
}

function renderCommentsBlock({ comments, currentUser, onSubmit, onDelete, onAskAI = null, placeholder = "Add a comment..." }) {
  const box = el("div", { className: "comments-box" });
  if (comments.length) {
    const list = el("div", { className: "comment-list" });
    for (const cm of comments) {
      const canDel = currentUser && (currentUser.role === "admin" || currentUser.email === cm.user_email);
      const authorEl = el("span", {
        className: "comment-author",
        style: `color:${authorColor(cm.user_email)}`,
        textContent: cm.user_name || cm.user_email,
      });
      list.append(
        el("div", { className: "comment-item" },
          el("div", { className: "comment-content" },
            authorEl,
            el("span", { className: "comment-body", textContent: cm.body }),
          ),
          canDel
            ? el("button", {
                type: "button",
                className: "comment-del-btn",
                title: "Delete comment",
                "aria-label": "Delete comment",
                textContent: "✕",
                onClick: () => onDelete(cm.id),
              })
            : null,
        ),
      );
    }
    box.append(list);
  }
  const input = el("input", { type: "text", placeholder, maxlength: 1000, ...NO_AUTOFILL_ATTRS });
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      if (event.isComposing || event.keyCode === 229) {
        event.preventDefault();
      }
    }
  });
  const form = el("form", {
    className: "comment-form",
    autocomplete: "off",
    onSubmit: async (ev) => {
      ev.preventDefault();
      const txt = input.value.trim();
      if (!txt) return;
      input.disabled = true;
      try {
        await onSubmit(txt);
        input.value = "";
      } finally {
        input.disabled = false;
      }
    },
  },
    input,
    el("button", { type: "submit", className: "ghost-btn small", textContent: "Post" }),
    onAskAI
      ? el("button", {
          type: "button",
          className: "ghost-btn small",
          title: "Send this directly to the AI with board context",
          textContent: "✦ Ask AI",
          onClick: () => {
            const txt = input.value.trim();
            if (!txt) {
              input.focus();
              return;
            }
            input.value = "";
            onAskAI(txt);
          },
        })
      : null,
  );
  box.append(form);
  return box;
}

function buildMapPointsForArtifact(artifact) {
  const tpl = artifact.template_type;
  const data = artifact.data || {};
  const points = [];
  const polylines = [];

  if (tpl === "destination_comparison") {
    for (const o of data.options || []) {
      if (typeof o.lat === "number" && typeof o.lng === "number") {
        points.push({ lat: o.lat, lng: o.lng, label: o.name, subtitle: o.tagline, kind: "destination" });
      }
    }
  } else if (tpl === "route_options") {
    const palette = ["#a84624", "#1e4e79", "#1b6e3c", "#7d2e5c"];
    (data.options || []).forEach((route, idx) => {
      const coords = [];
      for (const leg of route.legs || []) {
        if (typeof leg.lat === "number" && typeof leg.lng === "number") {
          coords.push([leg.lat, leg.lng]);
          points.push({
            lat: leg.lat,
            lng: leg.lng,
            label: `${leg.name} (${route.title})`,
            subtitle: `${leg.nights} nights`,
            kind: "destination",
          });
        }
      }
      if (coords.length >= 2) {
        polylines.push({ coords, color: palette[idx % palette.length], dashed: idx > 0 });
      }
    });
  } else if (tpl === "stay_comparison") {
    for (const o of data.options || []) {
      if (typeof o.lat === "number" && typeof o.lng === "number") {
        points.push({
          lat: o.lat,
          lng: o.lng,
          label: o.name,
          subtitle: [o.neighborhood, o.nightly_rate ? `${formatMoney(o.nightly_rate, o.currency)}/nt` : ""].filter(Boolean).join(" · "),
          address: o.address,
          kind: "stay",
        });
      }
    }
  } else if (tpl === "activity_food_shortlist") {
    for (const o of data.options || []) {
      if (typeof o.lat === "number" && typeof o.lng === "number") {
        points.push({
          lat: o.lat,
          lng: o.lng,
          label: o.name,
          subtitle: [o.category, o.neighborhood].filter(Boolean).join(" · "),
          address: o.address,
          kind: o.category === "food" || o.category === "coffee" ? "food" : "sight",
        });
      }
    }
  } else if (tpl === "day_plan_proposal") {
    for (const d of data.days || []) {
      const coords = [];
      for (const blk of d.blocks || []) {
        if (typeof blk.lat === "number" && typeof blk.lng === "number") {
          coords.push([blk.lat, blk.lng]);
          points.push({
            lat: blk.lat,
            lng: blk.lng,
            label: blk.title,
            subtitle: `${d.day_label || `Day ${d.day_index}`} · ${blk.start_time || blk.time_slot}`,
            address: blk.address,
            kind: blk.category === "food" ? "food" : "sight",
          });
        }
      }
      if (coords.length >= 2) polylines.push({ coords, color: "#a84624" });
    }
  }
  return { points, polylines };
}

export function findLinkedScheduleItem(artifactId, opt, scheduleItems = []) {
  if (!opt || !scheduleItems?.length) return null;
  const optId = opt.id || "";
  const rank = (it) => {
    if (it.booking_status === "booked" && (it.day_date || it.day_index !== null)) return 4;
    if (it.day_date || it.day_index !== null) return 3;
    if (it.booking_status === "booked") return 2;
    return 1;
  };
  let best = null;
  if (artifactId && optId) {
    for (const it of scheduleItems) {
      if (it.source_artifact_id === artifactId && it.source_option_id === optId) {
        if (!best || rank(it) > rank(best)) best = it;
      }
    }
  }
  if (best) return best;
  const targetTitle = String(opt.name || opt.title || "").trim().toLowerCase();
  if (!targetTitle) return null;
  for (const it of scheduleItems) {
    if (String(it.title || "").trim().toLowerCase() === targetTitle) {
      if (!best || rank(it) > rank(best)) best = it;
    }
  }
  return best;
}

export function countUnscheduledShortlistOptions(artifact, scheduleItems = []) {
  const opts = artifact?.data?.options || [];
  let remaining = 0;
  for (const opt of opts) {
    if (!findLinkedScheduleItem(artifact.id, opt, scheduleItems)) remaining += 1;
  }
  return remaining;
}

export function renderStageBoard(container, state, callbacks) {
  destroyMap();
  container.replaceChildren();

  const {
    stage,
    user,
    trip,
    legs = [],
    decisions = [],
    artifacts = [],
    scheduleItems = [],
    days = [],
    activeArtifactId = "",
    viewMode = "list",
    checklistHideChecked = false,
  } = state;
  const isAdmin = user?.role === "admin";
  const stageMeta = {
    destinations: {
      title: "1. Destinations & Multi-Leg Routes",
      subtitle: "Compare candidate destinations or multi-city routes, collect participant approvals & comments, and lock your trip stops.",
      defaultTemplate: "destination_comparison",
    },
    flights: {
      title: "2. Flights & Inter-City Transit",
      subtitle: "Compare outbound, return, and between-stop flights, trains, or ferries. Save chosen transit into the trip plan.",
      defaultTemplate: "flight_transit_matrix",
    },
    accommodations: {
      title: "3. Accommodations & Neighborhoods",
      subtitle: "Compare hotels, ryokans, or apartments for each stop and lock your base for every leg.",
      defaultTemplate: "stay_comparison",
    },
    schedule: {
      title: "Stage Boards",
      subtitle: "Shortlists, day proposals, and prep checklists.",
      defaultTemplate: "activity_food_shortlist",
    },
  }[stage] || { title: "Stage Board", subtitle: "", defaultTemplate: "destination_comparison" };

  const stageDecisions = decisions.filter((d) => d.stage === stage);
  const stageArtifacts = artifacts.filter((a) => a.stage === stage);
  const activeArt =
    stageArtifacts.find((a) => a.id === activeArtifactId)
    || stageArtifacts[0]
    || null;

  // Stage Header
  container.append(
    el("section", { className: "stage-header-card" },
      el("div", {},
        el("h2", { textContent: stageMeta.title }),
        el("div", { className: "muted-small", textContent: stageMeta.subtitle }),
      ),
      el("div", { className: "stage-header-actions" },
        el("button", {
          type: "button",
          className: "primary-btn small",
          textContent: "+ Generate Board",
          onClick: () => callbacks.openGenerateArtifact({ stage, templateType: stageMeta.defaultTemplate }),
        }),
        isAdmin
          ? el("button", {
              type: "button",
              className: "ghost-btn small",
              textContent: "+ Save Manual Decision",
              onClick: () => callbacks.openDecisionDialog({ stage }),
            })
          : null,
      ),
    ),
  );

  // Legs summary strip (helpful on destinations, flights, accommodations)
  if (legs.length || isAdmin) {
    const legRow = el("div", { className: "legs-strip" });
    const legHeader = el("span", { className: "muted-small", textContent: "Trip stops:" });
    legRow.append(legHeader);
    legs.forEach((leg, idx) => {
      const range = formatDateRange(leg.start_date, leg.end_date);
      const swapLegs = (dir) => {
        const nextIdx = idx + dir;
        if (nextIdx < 0 || nextIdx >= legs.length) return;
        const ids = legs.map((l) => l.id);
        [ids[idx], ids[nextIdx]] = [ids[nextIdx], ids[idx]];
        callbacks.reorderLegs(ids);
      };
      legRow.append(
        el("span", { className: "leg-pill" },
          el("strong", { textContent: leg.name }),
          el("span", { className: "muted-small", textContent: range || (leg.nights ? `${leg.nights}n` : "") }),
          isAdmin && legs.length > 1
            ? el("button", {
                type: "button",
                className: "order-btn",
                title: "Move stop earlier",
                "aria-label": `Move ${leg.name} earlier`,
                disabled: idx === 0,
                textContent: "←",
                onClick: () => swapLegs(-1),
              })
            : null,
          isAdmin && legs.length > 1
            ? el("button", {
                type: "button",
                className: "order-btn",
                title: "Move stop later",
                "aria-label": `Move ${leg.name} later`,
                disabled: idx === legs.length - 1,
                textContent: "→",
                onClick: () => swapLegs(1),
              })
            : null,
          isAdmin
            ? el("button", {
                type: "button",
                className: "text-btn",
                title: "Edit stop",
                "aria-label": `Edit ${leg.name}`,
                textContent: "✎",
                onClick: () => callbacks.openLegDialog(leg),
              })
            : null,
        ),
      );
    });
    if (isAdmin) {
      legRow.append(
        el("button", {
          type: "button",
          className: "ghost-btn small",
          textContent: "+ Add Stop",
          onClick: () => callbacks.openLegDialog(null),
        }),
      );
    }
    container.append(legRow);
  }

  // Locked Decisions Strip
  if (stageDecisions.length) {
    const strip = el("section", { className: "decisions-strip" });
    const legById = Object.fromEntries(legs.map((l) => [l.id, l]));
    for (const dec of stageDecisions) {
      const leg = legById[dec.leg_id];
      const det = dec.details || {};
      const dirUrl = (det.address || (typeof det.lat === "number" && typeof det.lng === "number"))
        ? googleMapsDirectionsUrl({ name: dec.title, address: det.address, lat: det.lat, lng: det.lng })
        : "";
      const appleUrl = (det.address || (typeof det.lat === "number" && typeof det.lng === "number"))
        ? appleMapsDirectionsUrl({ name: dec.title, address: det.address, lat: det.lat, lng: det.lng })
        : "";
      const statusTone = dec.booking_status === "booked" ? "ok" : (dec.booking_status === "to_book" ? "warm" : "accent");
      const meta = el("div", { className: "decision-meta" },
        el("span", { className: `tag-chip ${statusTone}`, textContent: formatBookingStatusLabel(dec.booking_status) }),
        leg ? el("span", { className: "tag-chip", textContent: leg.name }) : null,
        dec.confirmation_code
          ? makeCopyTagButton({
              value: dec.confirmation_code,
              display: `Conf: ${dec.confirmation_code}`,
              ariaLabel: `Copy confirmation code ${dec.confirmation_code}`,
              toastLabel: "confirmation code",
              callbacks,
            })
          : null,
        dec.estimated_cost ? el("span", { className: "tag-chip num", textContent: formatMoney(dec.estimated_cost, dec.currency) }) : null,
        dirUrl ? el("a", { className: "tag-chip", href: dirUrl, target: "_blank", rel: "noopener noreferrer", textContent: "Directions ↗" }) : null,
        appleUrl ? el("a", { className: "tag-chip", href: appleUrl, target: "_blank", rel: "noopener noreferrer", textContent: "Apple Maps ↗" }) : null,
        dec.booking_url ? el("a", { className: "tag-chip", href: dec.booking_url, target: "_blank", rel: "noopener noreferrer", textContent: "Booking ↗" }) : null,
        dec.attachment_filename ? el("a", { className: "tag-chip", href: `/api/trips/${encodeURIComponent(trip.id)}/uploads/${encodeURIComponent(dec.attachment_filename)}`, target: "_blank", textContent: `📎 ${dec.attachment_filename}` }) : null,
      );
      strip.append(
        el("article", { className: "decision-banner" },
          el("div", {},
            el("div", {}, el("strong", { textContent: `✓ Decided: ${dec.title}` })),
            dec.summary ? el("div", { className: "muted-small", textContent: dec.summary }) : null,
            det.address ? makeCopyAddressButton({ value: det.address, label: "address", callbacks }) : null,
            meta,
          ),
          isAdmin
            ? el("div", { className: "stage-header-actions" },
                el("button", { type: "button", className: "ghost-btn small", textContent: "Edit", onClick: () => callbacks.openDecisionDialog({ decision: dec }) }),
                el("button", { type: "button", className: "ghost-btn small danger", textContent: "Unlock", onClick: () => callbacks.deleteDecision(dec.id) }),
              )
            : null,
        ),
      );
    }
    container.append(strip);
  }

  // Artifact tabs if any exist in this stage
  if (stageArtifacts.length) {
    const tabBar = el("div", { className: "board-tabs" });
    for (const art of stageArtifacts) {
      tabBar.append(
        el("button", {
          type: "button",
          className: `board-tab ${activeArt && art.id === activeArt.id ? "active" : ""}`,
          textContent: `${art.title} (v${art.version})`,
          onClick: () => callbacks.selectArtifact(art.id),
        }),
      );
    }
    container.append(tabBar);
  }

  if (!activeArt) {
    container.append(
      el("div", { className: "stage-header-card" },
        el("div", {},
          el("strong", { textContent: "No exploration boards in this stage yet" }),
          el("p", { className: "muted-small", textContent: "Click '+ Generate Board' to pick a template and let the AI research options for everyone to comment on and approve, or ask in the group chat." }),
        ),
        el("button", {
          type: "button",
          className: "primary-btn small",
          textContent: "+ Generate Board",
          onClick: () => callbacks.openGenerateArtifact({ stage, templateType: stageMeta.defaultTemplate }),
        }),
      ),
    );
    return;
  }

  renderArtifactDetail(container, activeArt, {
    user,
    trip,
    legs,
    decisions,
    scheduleItems,
    days,
    viewMode,
    checklistHideChecked,
    callbacks,
  });
}

export function renderArtifactDetail(container, artifact, { user, trip, legs, decisions, scheduleItems = [], days = [], viewMode, checklistHideChecked = false, callbacks }) {
  const isAdmin = user?.role === "admin";
  const tpl = artifact.template_type;
  const data = artifact.data || {};
  const canDeleteArt = isAdmin || artifact.created_by_email === user?.email;
  const hasMap = ["destination_comparison", "route_options", "stay_comparison", "activity_food_shortlist", "day_plan_proposal"].includes(tpl);

  // Board toolbar
  const toolbar = el("section", { className: "stage-header-card" },
    el("div", {},
      el("h2", { textContent: artifact.title }),
      el("div", { className: "muted-small", textContent: artifact.summary || `${tpl.replaceAll("_", " ")} · v${artifact.version}` }),
    ),
    el("div", { className: "stage-header-actions" },
      hasMap
        ? el("button", {
            type: "button",
            className: "ghost-btn small",
            textContent: viewMode === "map" ? "☰ Cards" : "🗺 Map",
            onClick: () => callbacks.toggleViewMode(viewMode === "map" ? "list" : "map"),
          })
        : null,
      el("button", {
        type: "button",
        className: "ghost-btn small",
        textContent: "✦ Refine",
        title: "Refine board with AI",
        onClick: () => callbacks.openGenerateArtifact({ artifact }),
      }),
      el("button", {
        type: "button",
        className: "ghost-btn small",
        title: "Have the AI refine this board based on everyone's votes and comments",
        textContent: "✦ Apply Votes",
        onClick: () => callbacks.sendQuickPrompt(
          `Update the board "${artifact.title}" (artifacts/${artifact.slug}/data.json) in place based on our current Yes/Maybe/No votes and comments in trip_state.json: drop or replace any "No" options with better alternatives, address questions raised in comments, and preserve the existing option IDs for options you keep.`,
          { artifact },
        ),
      }),
      tpl !== "day_plan_proposal"
        ? el("button", {
            type: "button",
            className: "ghost-btn small",
            textContent: tpl === "prep_checklist" ? "+ Item" : "+ Option",
            title: tpl === "prep_checklist" ? "Add checklist item" : "Add option manually",
            onClick: () => callbacks.openManualOptionDialog(artifact),
          })
        : null,
      canDeleteArt
        ? el("button", {
            type: "button",
            className: "ghost-btn small danger",
            textContent: "Delete",
            onClick: () => callbacks.deleteArtifact(artifact.id),
          })
        : null,
    ),
  );
  container.append(toolbar);

  // Map view if toggled
  if (hasMap && viewMode === "map") {
    const mapPanel = el("div", { className: "map-panel" });
    container.append(mapPanel);
    const { points, polylines } = buildMapPointsForArtifact(artifact);
    renderLeafletMap(mapPanel, points, { polylines });
  }

  // Group comments & approvals by option_id
  const commentsByOpt = new Map();
  for (const cm of artifact.comments || []) {
    const key = cm.option_id || "";
    if (!commentsByOpt.has(key)) commentsByOpt.set(key, []);
    commentsByOpt.get(key).push(cm);
  }
  const approvalsByOpt = new Map();
  for (const ap of artifact.approvals || []) {
    const key = ap.option_id || "";
    if (!approvalsByOpt.has(key)) approvalsByOpt.set(key, []);
    approvalsByOpt.get(key).push(ap);
  }

  const decidedOptionIds = new Set(
    (decisions || []).filter((d) => d.artifact_id === artifact.id && d.option_id).map((d) => d.option_id),
  );

  // Render template body
  if (tpl === "prep_checklist") {
    const groups = data.groups || [];
    let totalItems = 0;
    let doneItems = 0;
    for (const grp of groups) {
      for (const item of grp.items || []) {
        totalItems += 1;
        if (item.checked) doneItems += 1;
      }
    }
    const pct = totalItems ? Math.round((doneItems / totalItems) * 100) : 0;
    const isComplete = totalItems > 0 && doneItems === totalItems;

    const progressEl = el("progress", {
      className: `checklist-progress ${isComplete ? "is-complete" : ""}`,
      max: String(Math.max(1, totalItems)),
      value: String(doneItems),
      "aria-label": "Checklist completion progress",
    });

    container.append(
      el("section", { className: "checklist-progress-card" },
        el("div", { className: "checklist-progress-head" },
          el("div", { className: "meta-row", style: "align-items:center" },
            el("span", {
              className: `tag-chip num ${isComplete ? "ok" : ""}`,
              textContent: `${doneItems}/${totalItems} Checked (${pct}%)`,
            }),
            totalItems > 0 && doneItems < totalItems
              ? el("span", { className: "muted-small num", textContent: `${totalItems - doneItems} remaining` })
              : null,
          ),
          el("button", {
            type: "button",
            className: `filter-pill ${checklistHideChecked ? "active" : ""}`,
            "aria-pressed": String(Boolean(checklistHideChecked)),
            textContent: checklistHideChecked ? `Showing Unchecked (${totalItems - doneItems})` : "Hide Checked",
            onClick: () => callbacks.toggleChecklistHideChecked?.(),
          }),
        ),
        progressEl,
      ),
    );

    let visibleItemCount = 0;
    for (const grp of groups) {
      const grpItems = grp.items || [];
      const grpDone = grpItems.filter((it) => it.checked).length;
      const shownItems = checklistHideChecked ? grpItems.filter((it) => !it.checked) : grpItems;
      if (checklistHideChecked && !shownItems.length) continue;

      const card = el("section", { className: "option-card" },
        el("div", { className: "checklist-group-head" },
          el("h3", { textContent: grp.name }),
          el("span", {
            className: `tag-chip num ${grpItems.length > 0 && grpDone === grpItems.length ? "ok" : ""}`,
            textContent: `${grpDone}/${grpItems.length}`,
          }),
        ),
      );
      for (const item of shownItems) {
        visibleItemCount += 1;
        const chk = el("input", {
          type: "checkbox",
          checked: item.checked,
          onChange: () => callbacks.toggleChecklistItem(artifact, grp.id, item.id, !item.checked),
        });
        card.append(
          el("div", { className: "checklist-row-wrap" },
            el("label", { className: "member-check-row", style: "cursor:pointer" },
              chk,
              el("div", { style: "flex:1" },
                el("div", {
                  style: item.checked ? "text-decoration:line-through;opacity:0.65" : "",
                  textContent: item.text,
                }),
                (item.due_timing || item.notes)
                  ? el("div", { className: "muted-small", textContent: [item.due_timing, item.notes].filter(Boolean).join(" · ") })
                  : null,
              ),
              item.link
                ? el("a", { className: "tag-chip", href: item.link, target: "_blank", rel: "noopener noreferrer", textContent: "Link ↗" })
                : null,
            ),
            el("div", { className: "checklist-item-actions" },
              el("button", {
                type: "button",
                className: "ghost-btn small",
                title: "Edit checklist item",
                "aria-label": `Edit ${item.text}`,
                textContent: "✎",
                onClick: () => callbacks.openManualOptionDialog(artifact, { groupId: grp.id, item }),
              }),
              el("button", {
                type: "button",
                className: "ghost-btn small danger",
                title: "Delete checklist item",
                "aria-label": `Delete ${item.text}`,
                textContent: "✕",
                onClick: () => callbacks.deleteChecklistItem(artifact, grp.id, item),
              }),
            ),
          ),
        );
      }
      container.append(card);
    }

    if (checklistHideChecked && totalItems > 0 && visibleItemCount === 0) {
      container.append(
        el("section", { className: "option-card all-scheduled-card" },
          el("div", { className: "option-head", style: "align-items:center" },
            el("div", {},
              el("strong", { textContent: `✓ All ${totalItems} checklist items are done!` }),
              el("div", { className: "muted-small", textContent: "Toggle off 'Hide checked' above to review or uncheck items." }),
            ),
            el("button", {
              type: "button",
              className: "ghost-btn small",
              textContent: "Show all items",
              onClick: () => callbacks.toggleChecklistHideChecked?.(),
            }),
          ),
        ),
      );
    }
  } else if (tpl === "day_plan_proposal") {
    const days = data.days || [];
    const applyAllRow = el("div", { className: "stage-header-actions" },
      el("button", {
        type: "button",
        className: "primary-btn small",
        textContent: "Apply All Days to Schedule (Keep Booked)",
        onClick: () => callbacks.applyProposal(artifact.id, "", false),
      }),
    );
    container.append(applyAllRow);

    for (const day of days) {
      const card = el("section", { className: "schedule-day-card" },
        el("div", { className: "schedule-day-head" },
          el("div", {},
            el("strong", { textContent: day.day_label || (day.day_date ? formatPlainDate(day.day_date) : `Day ${day.day_index}`) }),
            day.theme ? el("div", { className: "muted-small", textContent: day.theme }) : null,
          ),
          el("div", { className: "stage-header-actions" },
            day.leg_name ? el("span", { className: "tag-chip", textContent: day.leg_name }) : null,
            el("button", {
              type: "button",
              className: "ghost-btn small",
              textContent: "+ Apply Day to Schedule",
              onClick: () => callbacks.applyProposal(artifact.id, day.id, false),
            }),
          ),
        ),
      );
      const body = el("div", { className: "schedule-day-body" });
      for (const blk of day.blocks || []) {
        const approvers = approvalsByOpt.get(blk.id) || [];
        const cmts = commentsByOpt.get(blk.id) || [];
        const linkedBlk = findLinkedScheduleItem(artifact.id, blk, scheduleItems);
        const gurl = googleMapsUrl({ name: blk.location_name || blk.title, address: blk.address, lat: blk.lat, lng: blk.lng });
        const dirUrl = googleMapsDirectionsUrl({ name: blk.location_name || blk.title, address: blk.address, lat: blk.lat, lng: blk.lng });
        const appleUrl = appleMapsDirectionsUrl({ name: blk.location_name || blk.title, address: blk.address, lat: blk.lat, lng: blk.lng });
        body.append(
          el("article", { className: "sched-item-card" },
            el("div", { className: "sched-item-top" },
              el("div", { className: "meta-row", style: "align-items:center" },
                el("span", { className: "tag-chip num", textContent: blk.start_time || formatTimeSlotLabel(blk.time_slot || "anytime") }),
                el("strong", { textContent: blk.title }),
                linkedBlk
                  ? el("span", {
                      className: `tag-chip ${linkedBlk.booking_status === "booked" ? "ok" : ""}`,
                      textContent: linkedBlk.booking_status === "booked" ? "✓ Booked" : "✓ On Schedule",
                    })
                  : null,
              ),
              el("div", { className: "option-actions" },
                renderVoteControls({
                  approvals: approvers,
                  currentUser: user,
                  compact: true,
                  onVote: (v) => callbacks.toggleApproval(artifact.id, blk.id, v),
                }),
                dirUrl ? el("a", { className: "tag-chip", href: dirUrl, target: "_blank", rel: "noopener noreferrer", textContent: "Directions ↗" }) : null,
                appleUrl ? el("a", { className: "tag-chip", href: appleUrl, target: "_blank", rel: "noopener noreferrer", textContent: "Apple Maps ↗" }) : null,
                !dirUrl && gurl ? el("a", { className: "tag-chip", href: gurl, target: "_blank", rel: "noopener noreferrer", textContent: "Map ↗" }) : null,
              ),
            ),
            blk.address ? makeCopyAddressButton({ value: blk.address, display: [blk.location_name, blk.address].filter(Boolean).join(" · "), label: "address", callbacks }) : null,
            blk.notes ? el("div", { className: "muted-small", textContent: blk.notes }) : null,
            approvers.length ? renderVoteSummary(approvers) : null,
            renderCommentsBlock({
              comments: cmts,
              currentUser: user,
              placeholder: "Comment on this stop...",
              onSubmit: (txt) => callbacks.addComment(artifact.id, blk.id, txt),
              onDelete: (cid) => callbacks.deleteComment(artifact.id, cid),
            }),
          ),
        );
      }
      card.append(body);
      container.append(card);
    }
  } else {
    // Options-based boards (destination_comparison, route_options, flight_transit_matrix, stay_comparison, activity_food_shortlist)
    const allOptions = data.options || [];
    const activeOptions = [];
    const handledShortlist = [];
    if (tpl === "activity_food_shortlist") {
      for (const opt of allOptions) {
        const linked = findLinkedScheduleItem(artifact.id, opt, scheduleItems);
        if (linked) handledShortlist.push({ opt, item: linked });
        else activeOptions.push(opt);
      }
    } else {
      activeOptions.push(...allOptions);
    }

    if (tpl === "activity_food_shortlist" && !activeOptions.length && handledShortlist.length) {
      container.append(
        el("section", { className: "option-card all-scheduled-card" },
          el("div", { className: "option-head", style: "align-items:center" },
            el("div", {},
              el("strong", { textContent: "✓ Everything on this shortlist is now on your schedule" }),
              el("div", {
                className: "muted-small",
                textContent: `${handledShortlist.length} item${handledShortlist.length === 1 ? "" : "s"} moved to your Timeline or Ideas Pool. Expand below to review or edit.`,
              }),
            ),
            el("button", {
              type: "button",
              className: "primary-btn small",
              textContent: "Open Timeline →",
              onClick: () => callbacks.setScheduleSubTab("timeline"),
            }),
          ),
        ),
      );
    }

    const grid = el("div", { className: "options-grid" });
    for (const opt of activeOptions) {
      const approvers = approvalsByOpt.get(opt.id) || [];
      const cmts = commentsByOpt.get(opt.id) || [];
      const isDecided = decidedOptionIds.has(opt.id);

      const card = el("article", { className: `option-card ${isDecided ? "decided" : ""}` });
      const titleText = opt.name || opt.title || opt.route_label || opt.id;

      let priceLabel = "";
      if (opt.estimated_budget_pp) priceLabel = opt.estimated_budget_pp;
      else if (opt.nightly_rate) priceLabel = `${formatMoney(opt.nightly_rate, opt.currency)}/nt`;
      else if (opt.estimated_price) priceLabel = formatMoney(opt.estimated_price, opt.currency);
      else if (opt.estimated_cost) priceLabel = formatMoney(opt.estimated_cost, opt.currency);

      card.append(
        el("div", { className: "option-head" },
          el("div", {},
            el("h3", { textContent: titleText }),
            opt.country || opt.neighborhood || opt.carrier || opt.direction_or_leg
              ? el("div", { className: "muted-small", textContent: [opt.direction_or_leg, opt.carrier, opt.stay_type, opt.neighborhood, opt.country].filter(Boolean).join(" · ") })
              : null,
          ),
          priceLabel ? el("span", { className: `price-tag ${priceLabel.length > 18 ? "long" : ""}`, textContent: priceLabel }) : null,
        ),
      );

      if (opt.tagline || opt.summary || opt.why_go) {
        card.append(el("div", { className: "muted-small", textContent: opt.tagline || opt.summary || opt.why_go }));
      }

      // Template-specific rich details
      const chips = el("div", { className: "meta-row" });
      if (isDecided) chips.append(el("span", { className: "tag-chip ok", textContent: "✓ Selected Decision" }));
      if (opt.suggested_days) chips.append(el("span", { className: "tag-chip num", textContent: `${opt.suggested_days} Days` }));
      if (opt.total_days) chips.append(el("span", { className: "tag-chip num", textContent: `${opt.total_days} Days` }));
      if (opt.pacing) chips.append(el("span", { className: "tag-chip", textContent: formatBadgeTitleCase(opt.pacing) }));
      if (opt.weather_summary) chips.append(el("span", { className: "tag-chip", textContent: `☀ ${opt.weather_summary}` }));
      if (opt.estimated_flight_time) chips.append(el("span", { className: "tag-chip", textContent: `✈ ${opt.estimated_flight_time}` }));
      if (opt.mode) chips.append(el("span", { className: "tag-chip", textContent: formatBadgeTitleCase(opt.mode) }));
      if (opt.depart_time || opt.arrive_time) {
        chips.append(el("span", { className: "tag-chip num", textContent: `${opt.depart_time || ""} → ${opt.arrive_time || ""}`.trim() }));
      }
      if (opt.duration) chips.append(el("span", { className: "tag-chip num", textContent: opt.duration }));
      if (opt.stops) chips.append(el("span", { className: "tag-chip", textContent: formatBadgeTitleCase(opt.stops) }));
      if (opt.total_estimate) chips.append(el("span", { className: "tag-chip num", textContent: `Total ~${formatMoney(opt.total_estimate, opt.currency)}` }));
      if (opt.cancellation_policy) chips.append(el("span", { className: "tag-chip", textContent: opt.cancellation_policy }));
      if (opt.category) chips.append(el("span", { className: "tag-chip", textContent: formatCategoryLabel(opt.category) }));
      if (opt.best_time && opt.best_time !== "anytime") chips.append(el("span", { className: "tag-chip", textContent: `Best: ${formatTimeSlotLabel(opt.best_time)}` }));
      if (opt.reservation_needed) chips.append(el("span", { className: "tag-chip warm", textContent: "Reservation Recommended" }));
      for (const bf of (opt.best_for || []).slice(0, 4)) {
        chips.append(el("span", { className: "tag-chip", textContent: formatBadgeTitleCase(bf) }));
      }
      if (chips.childElementCount) card.append(chips);

      // Multi-leg route breakdown
      if (tpl === "route_options" && (opt.legs || []).length) {
        const ul = el("ul", { className: "route-legs-list" });
        for (const leg of opt.legs) {
          ul.append(
            el("li", { className: "route-leg-row" },
              el("strong", { textContent: `${leg.name} (${leg.nights}n)` }),
              leg.transit_from_prev ? el("span", { className: "muted-small", textContent: ` · ${leg.transit_from_prev}` }) : null,
              leg.highlights?.length ? el("div", { className: "muted-small", textContent: leg.highlights.join(" · ") }) : null,
            ),
          );
        }
        card.append(ul);
      }

      // Pros/Cons or Highlights/Tradeoffs
      const pros = opt.pros || opt.highlights || [];
      const cons = opt.cons || opt.tradeoffs || [];
      if (pros.length || cons.length) {
        card.append(
          el("div", { className: "pros-cons" },
            el("div", {},
              el("div", { className: "pros-title", textContent: "Highlights" }),
              el("ul", {}, ...pros.map((p) => el("li", { textContent: p }))),
            ),
            el("div", {},
              el("div", { className: "cons-title", textContent: "Tradeoffs" }),
              el("ul", {}, ...cons.map((c) => el("li", { textContent: c }))),
            ),
          ),
        );
      }

      if (opt.address) {
        card.append(makeCopyAddressButton({ value: opt.address, label: "address", callbacks }));
      }
      if (opt.notes || opt.tips) {
        card.append(el("div", { className: "muted-small", textContent: [opt.notes, opt.tips].filter(Boolean).join(" · ") }));
      }

      // Links row
      const gurl = googleMapsUrl({ name: titleText, address: opt.address, lat: opt.lat, lng: opt.lng });
      const dirUrl = googleMapsDirectionsUrl({ name: titleText, address: opt.address, lat: opt.lat, lng: opt.lng });
      const appleUrl = appleMapsDirectionsUrl({ name: titleText, address: opt.address, lat: opt.lat, lng: opt.lng });
      const linksRow = el("div", { className: "meta-row" });
      if (tpl !== "flight_transit_matrix") {
        if (dirUrl) {
          linksRow.append(el("a", { className: "tag-chip", href: dirUrl, target: "_blank", rel: "noopener noreferrer", textContent: "Directions ↗" }));
        }
        if (appleUrl) {
          linksRow.append(el("a", { className: "tag-chip", href: appleUrl, target: "_blank", rel: "noopener noreferrer", textContent: "Apple Maps ↗" }));
        }
        if (!dirUrl && gurl) {
          linksRow.append(el("a", { className: "tag-chip", href: gurl, target: "_blank", rel: "noopener noreferrer", textContent: "Google Maps ↗" }));
        }
      }
      if (opt.booking_url) {
        linksRow.append(el("a", { className: "tag-chip", href: opt.booking_url, target: "_blank", rel: "noopener noreferrer", textContent: "Check / Book ↗" }));
      }
      for (const lk of opt.links || []) {
        linksRow.append(el("a", { className: "tag-chip", href: lk.url, target: "_blank", rel: "noopener noreferrer", textContent: `${lk.label} ↗` }));
      }
      if (linksRow.childElementCount) card.append(linksRow);

      // Footer: 3-Way Votes + Ask AI + Decision Lock / Schedule Promote + Comments
      const askSlot = el("div", { className: "quick-ask-slot" });
      const toggleOptionAsk = () => {
        if (askSlot.childElementCount) {
          askSlot.replaceChildren();
          return;
        }
        askSlot.replaceChildren(
          renderQuickAskBox({
            placeholder: `Ask AI about ${titleText} (or request a change)...`,
            presets: [
              {
                label: "Deep-dive details",
                prompt: `Give a concise practical deep-dive on "${titleText}" from our "${artifact.title}" board (logistics, hidden tradeoffs, best time/neighborhood, and whether it fits our constraints).`,
              },
              {
                label: "Swap for alternative",
                prompt: `In "${artifact.title}" (artifacts/${artifact.slug}/data.json), replace "${titleText}" (id: "${opt.id}") with a better-fitting alternative while keeping all other options and their IDs unchanged.`,
              },
            ],
            onCancel: () => askSlot.replaceChildren(),
            onAsk: (q) => callbacks.sendQuickPrompt(
              `Regarding "${titleText}" (option id "${opt.id}" on board "${artifact.title}", artifacts/${artifact.slug}/data.json): ${q}`,
              { artifact },
            ),
          }),
        );
      };

      const actions = el("div", { className: "option-actions" },
        renderVoteControls({
          approvals: approvers,
          currentUser: user,
          onVote: (v) => callbacks.toggleApproval(artifact.id, opt.id, v),
        }),
        el("button", {
          type: "button",
          className: "ghost-btn small",
          title: `Ask AI about ${titleText}`,
          textContent: "💬 Ask AI",
          onClick: toggleOptionAsk,
        }),
        el("button", {
          type: "button",
          className: "ghost-btn small",
          title: `Edit ${titleText}`,
          "aria-label": `Edit ${titleText}`,
          textContent: "✎ Edit",
          onClick: () => callbacks.openManualOptionDialog(artifact, { option: opt }),
        }),
        el("button", {
          type: "button",
          className: "ghost-btn small danger",
          title: `Remove ${titleText}`,
          "aria-label": `Remove ${titleText}`,
          textContent: "✕",
          onClick: () => callbacks.deleteBoardOption(artifact, opt),
        }),
      );

      if (isAdmin && ["destination_comparison", "route_options", "flight_transit_matrix", "stay_comparison"].includes(tpl)) {
        actions.append(
          el("button", {
            type: "button",
            className: "primary-btn small",
            textContent: isDecided ? "Update Decision" : "Save as Decision",
            onClick: () => callbacks.openDecisionDialog({ stage: artifact.stage, artifact, option: opt }),
          }),
        );
      }
      if (tpl === "activity_food_shortlist") {
        actions.append(
          el("button", {
            type: "button",
            className: "primary-btn small",
            textContent: "+ Schedule / Book",
            onClick: () => callbacks.openScheduleDialogFromOption(artifact, opt),
          }),
        );
      }

      const footer = el("div", { className: "option-footer" },
        actions,
        askSlot,
        renderVoteSummary(approvers),
        renderCommentsBlock({
          comments: cmts,
          currentUser: user,
          placeholder: "Comment on this option...",
          onSubmit: (txt) => callbacks.addComment(artifact.id, opt.id, txt),
          onDelete: (cid) => callbacks.deleteComment(artifact.id, cid),
        }),
      );
      card.append(footer);
      grid.append(card);
    }
    if (grid.childElementCount) container.append(grid);

    if (handledShortlist.length) {
      const hasPoolOnly = handledShortlist.some(({ item }) => !item.day_date && item.day_index === null);
      const summaryLabel = hasPoolOnly
        ? `Scheduled / In Pool (${handledShortlist.length})`
        : `Scheduled & Booked (${handledShortlist.length})`;
      const dayIndexByDate = new Map((days || []).filter((d) => d.day_date).map((d) => [d.day_date, d.day_index]));
      const list = el("ul", { className: "handled-shortlist-list", role: "list" });

      for (const { opt, item } of handledShortlist) {
        const isScheduled = Boolean(item.day_date || item.day_index !== null);
        const statusText = item.booking_status === "booked"
          ? "✓ Booked"
          : (isScheduled ? "Scheduled" : "In Ideas Pool");
        const statusClass = item.booking_status === "booked"
          ? "ok"
          : (isScheduled ? "" : "warm");
        const whenParts = [];
        if (item.day_date) {
          const dIdx = dayIndexByDate.get(item.day_date);
          whenParts.push(dIdx ? `Day ${dIdx} · ${formatPlainDate(item.day_date)}` : formatPlainDate(item.day_date));
        } else if (item.day_index !== null && item.day_index !== undefined) {
          whenParts.push(`Day ${item.day_index}`);
        } else {
          whenParts.push("Ideas Pool");
        }
        if (item.start_time) {
          whenParts.push(item.end_time ? `${item.start_time}–${item.end_time}` : item.start_time);
        } else if (item.time_slot && item.time_slot !== "anytime") {
          whenParts.push(formatTimeSlotLabel(item.time_slot));
        }

        const itemLabel = item.title || opt.name || opt.title || "Item";
        list.append(
          el("li", { className: "handled-shortlist-row" },
            el("div", { className: "handled-shortlist-info" },
              el("span", { className: `tag-chip ${statusClass}`, textContent: statusText }),
              el("strong", { textContent: itemLabel }),
              el("span", { className: "muted-small", textContent: whenParts.join(" · ") }),
              item.confirmation_code
                ? makeCopyTagButton({
                    value: item.confirmation_code,
                    display: `Conf: ${item.confirmation_code}`,
                    ariaLabel: `Copy confirmation code ${item.confirmation_code}`,
                    toastLabel: "confirmation code",
                    callbacks,
                  })
                : null,
            ),
            el("div", { className: "option-actions" },
              el("button", {
                type: "button",
                className: "ghost-btn small",
                textContent: isScheduled ? "View in Timeline" : "View in Pool",
                onClick: () => callbacks.setScheduleSubTab(isScheduled ? "timeline" : "ideas"),
              }),
              el("button", {
                type: "button",
                className: "ghost-btn small",
                "aria-label": `Edit ${itemLabel}`,
                textContent: "Edit",
                onClick: () => callbacks.openScheduleDialog(item),
              }),
            ),
          ),
        );
      }

      container.append(
        el("details", { className: "handled-shortlist-details" },
          el("summary", { className: "handled-shortlist-summary" },
            el("span", { textContent: summaryLabel }),
            el("span", { className: "muted-small", textContent: "Removed from active shortlist · click to view or edit" }),
          ),
          list,
        ),
      );
    }
  }

  // Board-level discussion & global Ask AI
  const boardComments = commentsByOpt.get("") || [];

  container.append(
    el("section", { className: "option-card" },
      el("div", { className: "option-head" },
        el("div", {},
          el("h3", { textContent: "Board Notes & Discussion" }),
          el("div", { className: "muted-small", textContent: "Post notes for fellow travelers, or click ✦ Ask AI to ask a question or update the whole board." }),
        ),
      ),
      renderCommentsBlock({
        comments: boardComments,
        currentUser: user,
        placeholder: "Leave a note for the group, or type a question/edit and click ✦ Ask AI...",
        onSubmit: (txt) => callbacks.addComment(artifact.id, "", txt),
        onDelete: (cid) => callbacks.deleteComment(artifact.id, cid),
        onAskAI: (q) => callbacks.sendQuickPrompt(
          `Regarding the board "${artifact.title}" (artifacts/${artifact.slug}/data.json): ${q}`,
          { artifact },
        ),
      }),
    ),
  );
}
