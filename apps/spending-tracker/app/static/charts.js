const SVG_NS = "http://www.w3.org/2000/svg";

function svgEl(tag, attrs = {}, text = "") {
  const el = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    el.setAttribute(k, String(v));
  }
  if (text) el.textContent = text;
  return el;
}

export function fmtUsd(value, signed = false) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
  const num = Number(value);
  const abs = Math.abs(num);
  const formatted = abs.toLocaleString("en-US", {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: abs >= 1000 ? 0 : 2,
  });
  if (num < 0) return `-${formatted}`;
  if (signed && num > 0) return `+${formatted}`;
  return formatted;
}

export function fmtExactUsd(value, signed = false) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
  const num = Number(value);
  const abs = Math.abs(num);
  const formatted = abs.toLocaleString("en-US", {
    style: "currency",
    currency: "USD",
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  if (num < 0) return `-${formatted}`;
  if (signed && num > 0) return `+${formatted}`;
  return formatted;
}

export function renderCategoryBars(container, categories, onSelectCategory, llcLabel = "LLC") {
  container.replaceChildren();
  const visible = (categories || []).filter((c) => Number(c.total_usd || 0) > 0);
  if (!visible.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "No spending recorded in this timeframe yet.";
    container.append(p);
    return;
  }

  const maxVal = Math.max(1, ...visible.map((c) => Number(c.total_usd || 0)));
  const list = document.createElement("div");
  list.className = "cat-bars";

  for (const c of visible) {
    const row = document.createElement("button");
    row.type = "button";
    row.className = "cat-bar-row";
    row.title = `Filter transactions in ${c.name}`;
    row.addEventListener("click", () => onSelectCategory?.(c.category_id));

    const head = document.createElement("div");
    head.className = "cat-bar-head";

    const left = document.createElement("div");
    left.className = "row-inline cat-bar-left";
    const titleWrap = document.createElement("span");
    titleWrap.className = "cat-bar-title";
    const sw = document.createElement("span");
    sw.className = "swatch";
    sw.style.background = c.color || "var(--accent)";
    const nm = document.createElement("strong");
    nm.textContent = c.name;
    titleWrap.append(sw, nm);
    left.append(titleWrap);
    if (c.entity_scope === "llc") {
      const tag = document.createElement("span");
      tag.className = "pill pill-llc";
      tag.textContent = llcLabel;
      left.append(tag);
    }
    if (c.delta_pct !== null && c.delta_pct !== undefined && Number.isFinite(Number(c.delta_pct))) {
      const pct = Math.round(Number(c.delta_pct));
      if (Math.abs(pct) >= 10) {
        const isUp = pct > 0;
        const drift = document.createElement("span");
        drift.className = `pill pill-drift ${isUp ? "pill-drift-up" : "pill-drift-down"} num`;
        drift.textContent = `${isUp ? "+" : ""}${pct}% vs 3M Avg`;
        if (c.baseline_3m_avg_usd !== null && c.baseline_3m_avg_usd !== undefined) {
          const paceStr = c.recent_pace_usd !== null && c.recent_pace_usd !== undefined
            ? `${fmtUsd(c.recent_pace_usd)}/mo`
            : fmtUsd(c.total_usd);
          drift.title = `${paceStr} vs ${fmtUsd(c.baseline_3m_avg_usd)}/mo prior 3M avg`;
        }
        left.append(drift);
      }
    }

    const right = document.createElement("div");
    right.className = "row-inline num cat-bar-right";
    const totalEl = document.createElement("strong");
    totalEl.textContent = fmtUsd(c.total_usd);
    const metaEl = document.createElement("span");
    metaEl.className = "muted";
    const oneOffPart = Number(c.one_off_usd || 0) > 0 ? ` · ${fmtUsd(c.one_off_usd)} one-off` : "";
    metaEl.textContent = `${Number(c.share_pct || 0).toFixed(1)}%${oneOffPart}`;
    right.append(totalEl, metaEl);
    head.append(left, right);

    const track = document.createElement("div");
    track.className = "cat-bar-track";
    const baseW = Math.max(0, (Number(c.baseline_usd || 0) / maxVal) * 100);
    const oneW = Math.max(0, (Number(c.one_off_usd || 0) / maxVal) * 100);

    if (baseW > 0) {
      const bFill = document.createElement("div");
      bFill.className = "cat-bar-fill";
      bFill.style.width = `${Math.min(100, baseW)}%`;
      bFill.style.background = c.color || "var(--accent)";
      track.append(bFill);
    }
    if (oneW > 0) {
      const oFill = document.createElement("div");
      oFill.className = "cat-bar-oneoff";
      oFill.style.width = `${Math.min(100 - baseW, oneW)}%`;
      oFill.style.backgroundColor = c.color || "var(--warm)";
      oFill.title = `One-off: ${fmtUsd(c.one_off_usd)}`;
      track.append(oFill);
    }

    row.append(head, track);
    list.append(row);
  }

  container.append(list);
}

const SUPPORTS_POPOVER = typeof HTMLElement !== "undefined" && Object.hasOwn(HTMLElement.prototype, "popover");
const SUPPORTS_HINT_POPOVER = (() => {
  if (!SUPPORTS_POPOVER || typeof document === "undefined") return false;
  const probe = document.createElement("div");
  probe.popover = "hint";
  return probe.popover === "hint";
})();

let _donutTooltipSeq = 0;

function truncateLabel(str, maxLen = 18) {
  const s = String(str || "").trim();
  if (s.length <= maxLen) return s;
  return `${s.slice(0, maxLen - 1).trimEnd()}…`;
}

export function renderCategoryDonut(container, categories, totalUsd, onSelectCategory = null, llcLabel = "LLC") {
  // Clean up any previous tooltip listeners/nodes belonging to this container
  if (typeof container._donutCleanup === "function") {
    container._donutCleanup();
    container._donutCleanup = null;
  }
  container.replaceChildren();
  const nonZero = (categories || []).filter((c) => Number(c.total_usd || 0) > 0);
  if (!nonZero.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "Upload CSVs to visualize your category breakdown.";
    container.append(p);
    return;
  }

  const size = 212;
  const cx = size / 2;
  const cy = size / 2;
  const r = 74;
  const stroke = 26;
  const circ = 2 * Math.PI * r;

  const wrap = document.createElement("div");
  wrap.className = "donut-layout";

  const svg = svgEl("svg", {
    viewBox: `0 0 ${size} ${size}`,
    width: size,
    height: size,
    class: "donut-svg",
    role: "group",
    "aria-label": `Spending category donut totaling ${fmtUsd(totalUsd)}. Click any slice to filter transactions.`,
  });

  svg.append(
    svgEl("circle", {
      cx,
      cy,
      r,
      fill: "none",
      stroke: "var(--surface-2)",
      "stroke-width": stroke,
    }),
  );

  // Accessible top-layer hover/focus/tap popover tooltip (WCAG 1.4.13 compliant)
  _donutTooltipSeq += 1;
  const tooltipId = `donut-tooltip-${_donutTooltipSeq}`;
  const tooltip = document.createElement("div");
  tooltip.id = tooltipId;
  tooltip.className = "donut-tooltip";
  tooltip.setAttribute("role", "tooltip");
  if (SUPPORTS_POPOVER) {
    tooltip.setAttribute("popover", SUPPORTS_HINT_POPOVER ? "hint" : "manual");
  }

  let activeCatId = "";
  let hideTimer = null;
  let tooltipOpen = false;
  let tooltipOpenedByTouch = false;
  let lastPointerType = "mouse";
  const sliceByCatId = new Map();
  const legendByCatId = new Map();

  const centerVal = svgEl("text", { x: cx, y: cy - 5, "text-anchor": "middle", class: "donut-center-val" }, fmtUsd(totalUsd));
  const centerSub = svgEl("text", { x: cx, y: cy + 14, "text-anchor": "middle", class: "donut-center-sub" }, "Total Spend");

  const setCenterReadout = (cat = null) => {
    if (!cat) {
      centerVal.textContent = fmtUsd(totalUsd);
      centerSub.textContent = "Total Spend";
      return;
    }
    centerVal.textContent = fmtUsd(cat.total_usd);
    centerSub.textContent = truncateLabel(cat.name, 16);
  };

  const applyHighlight = (catId = "") => {
    const hasActive = Boolean(catId);
    svg.classList.toggle("has-hover", hasActive);
    for (const [id, el] of sliceByCatId.entries()) {
      el.classList.toggle("is-active", id === catId);
    }
    for (const [id, el] of legendByCatId.entries()) {
      el.classList.toggle("is-active", id === catId);
    }
  };

  const cancelHide = () => {
    if (hideTimer !== null) {
      window.clearTimeout(hideTimer);
      hideTimer = null;
    }
  };

  const hideTooltip = () => {
    cancelHide();
    tooltipOpen = false;
    tooltipOpenedByTouch = false;
    activeCatId = "";
    applyHighlight("");
    setCenterReadout(null);
    if (SUPPORTS_POPOVER) {
      try {
        if (tooltip.matches(":popover-open")) tooltip.hidePopover();
      } catch {
        // ignore if already closed or disconnected
      }
    }
    tooltip.classList.remove(":popover-open");
  };

  const scheduleHide = (delayMs = 140) => {
    cancelHide();
    hideTimer = window.setTimeout(() => {
      hideTooltip();
    }, delayMs);
  };

  const positionTooltip = (anchorEl, pointerEvent = null) => {
    const pad = 10;
    const tipRect = tooltip.getBoundingClientRect();
    const tipW = tipRect.width || 220;
    const tipH = tipRect.height || 84;
    let x;
    let y;
    if (pointerEvent && Number.isFinite(pointerEvent.clientX) && pointerEvent.clientX > 0) {
      x = pointerEvent.clientX - tipW / 2;
      y = pointerEvent.clientY - tipH - 14;
    } else if (anchorEl) {
      const rBox = anchorEl.getBoundingClientRect();
      x = rBox.left + rBox.width / 2 - tipW / 2;
      y = rBox.top - tipH - 10;
    } else {
      x = window.innerWidth / 2 - tipW / 2;
      y = window.innerHeight / 2 - tipH / 2;
    }
    if (y < pad) {
      if (pointerEvent && Number.isFinite(pointerEvent.clientY) && pointerEvent.clientY > 0) {
        y = pointerEvent.clientY + 18;
      } else if (anchorEl) {
        y = anchorEl.getBoundingClientRect().bottom + 10;
      } else {
        y = pad;
      }
    }
    x = Math.max(pad, Math.min(x, window.innerWidth - tipW - pad));
    y = Math.max(pad, Math.min(y, window.innerHeight - tipH - pad));
    tooltip.style.left = `${Math.round(x)}px`;
    tooltip.style.top = `${Math.round(y)}px`;
  };

  const showTooltipFor = (cat, anchorEl, { pointerEvent = null, isTouch = false } = {}) => {
    cancelHide();
    activeCatId = cat.category_id;
    applyHighlight(cat.category_id);
    setCenterReadout(cat);

    tooltip.replaceChildren();
    const head = document.createElement("div");
    head.className = "donut-tip-head";
    const sw = document.createElement("span");
    sw.className = "swatch";
    sw.style.background = cat.color || "#64748b";
    const title = document.createElement("strong");
    title.textContent = cat.name;
    head.append(sw, title);
    if (cat.entity_scope === "llc") {
      const tag = document.createElement("span");
      tag.className = "pill pill-llc";
      tag.textContent = llcLabel;
      head.append(tag);
    }

    const totalLine = document.createElement("div");
    totalLine.className = "donut-tip-amount num";
    totalLine.textContent = `${fmtExactUsd(cat.total_usd)} · ${Number(cat.share_pct || 0).toFixed(1)}%`;

    const metaParts = [];
    const baseUsd = Number(cat.baseline_usd || 0);
    const oneOffUsd = Number(cat.one_off_usd || 0);
    if (oneOffUsd > 0) {
      metaParts.push(`Baseline ${fmtUsd(baseUsd)} · One-offs ${fmtUsd(oneOffUsd)}`);
    } else {
      metaParts.push(`Baseline ${fmtUsd(baseUsd)}`);
    }
    if (cat.tx_count) {
      metaParts.push(`${cat.tx_count} tx${cat.tx_count === 1 ? "" : "s"}`);
    }
    if (cat.delta_pct !== null && cat.delta_pct !== undefined && Math.abs(Math.round(Number(cat.delta_pct))) >= 10) {
      const dp = Math.round(Number(cat.delta_pct));
      metaParts.push(`${dp > 0 ? "+" : ""}${dp}% vs 3M avg`);
    }
    const metaLine = document.createElement("div");
    metaLine.className = "donut-tip-meta muted";
    metaLine.textContent = metaParts.join(" · ");

    tooltip.append(head, totalLine, metaLine);

    if (onSelectCategory) {
      if (isTouch) {
        const filterBtn = document.createElement("button");
        filterBtn.type = "button";
        filterBtn.className = "btn btn-primary btn-sm donut-tip-action";
        filterBtn.textContent = "Filter transactions →";
        filterBtn.addEventListener("click", (e) => {
          e.stopPropagation();
          hideTooltip();
          onSelectCategory(cat.category_id);
        });
        tooltip.append(filterBtn);
      } else {
        const hint = document.createElement("div");
        hint.className = "donut-tip-hint";
        hint.textContent = "Click to filter transactions";
        tooltip.append(hint);
      }
    }

    if (SUPPORTS_POPOVER) {
      try {
        if (!tooltip.matches(":popover-open")) tooltip.showPopover();
      } catch {
        tooltip.classList.add(":popover-open");
      }
    } else {
      tooltip.classList.add(":popover-open");
    }
    tooltipOpen = true;
    tooltipOpenedByTouch = Boolean(isTouch);
    positionTooltip(anchorEl, pointerEvent);
  };

  tooltip.addEventListener("pointerenter", cancelHide);
  tooltip.addEventListener("pointerdown", cancelHide);
  tooltip.addEventListener("pointerleave", () => {
    if (!tooltipOpenedByTouch) scheduleHide(120);
  });

  const onDocKeydown = (e) => {
    if (e.key === "Tab") {
      lastPointerType = "mouse";
    }
    if (e.key === "Escape" && tooltipOpen) {
      hideTooltip();
    }
  };
  const onDocPointerDown = (e) => {
    if (tooltipOpen && !wrap.contains(e.target) && !tooltip.contains(e.target)) {
      hideTooltip();
    }
  };
  document.addEventListener("keydown", onDocKeydown);
  document.addEventListener("pointerdown", onDocPointerDown);
  container._donutCleanup = () => {
    cancelHide();
    document.removeEventListener("keydown", onDocKeydown);
    document.removeEventListener("pointerdown", onDocPointerDown);
    if (SUPPORTS_POPOVER) {
      try {
        if (tooltip.matches(":popover-open")) tooltip.hidePopover();
      } catch {
        // ignore
      }
    }
  };

  let offset = 0;
  for (const c of nonZero) {
    const frac = totalUsd > 0 ? Number(c.total_usd) / totalUsd : 0;
    const dash = Math.max(0, frac * circ);
    const seg = svgEl("circle", {
      cx,
      cy,
      r,
      fill: "none",
      stroke: c.color || "#64748b",
      "stroke-width": stroke,
      "stroke-dasharray": `${dash} ${circ - dash}`,
      "stroke-dashoffset": `${-offset}`,
      transform: `rotate(-90 ${cx} ${cy})`,
      class: "donut-slice",
      role: "button",
      tabindex: "0",
      "aria-describedby": tooltipId,
      "aria-label": `${c.name}: ${fmtUsd(c.total_usd)} (${Number(c.share_pct || 0).toFixed(1)}%). Activate to filter transactions.`,
    });

    seg.addEventListener("pointerdown", (e) => {
      lastPointerType = e.pointerType || "mouse";
    });
    seg.addEventListener("pointerenter", (e) => {
      if (e.pointerType === "touch") return;
      showTooltipFor(c, seg, { pointerEvent: e, isTouch: false });
    });
    seg.addEventListener("pointermove", (e) => {
      if (e.pointerType === "touch" || !tooltipOpen || activeCatId !== c.category_id) return;
      positionTooltip(seg, e);
    });
    seg.addEventListener("pointerleave", (e) => {
      if (e.pointerType === "touch") return;
      scheduleHide(140);
    });
    seg.addEventListener("focus", () => {
      if (lastPointerType === "touch") return;
      showTooltipFor(c, seg, { isTouch: false });
    });
    seg.addEventListener("blur", (e) => {
      if (tooltipOpenedByTouch || tooltip.contains(e.relatedTarget)) return;
      scheduleHide(80);
    });
    seg.addEventListener("click", (e) => {
      if (lastPointerType === "touch") {
        lastPointerType = "mouse";
        if (!(tooltipOpen && activeCatId === c.category_id)) {
          e.preventDefault();
          showTooltipFor(c, seg, { pointerEvent: e, isTouch: true });
          return;
        }
      }
      hideTooltip();
      onSelectCategory?.(c.category_id);
    });
    seg.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        hideTooltip();
        onSelectCategory?.(c.category_id);
      }
    });

    sliceByCatId.set(c.category_id, seg);
    svg.append(seg);
    offset += dash;
  }

  svg.append(centerVal, centerSub);

  const legend = document.createElement("ul");
  legend.className = "donut-legend";
  for (const c of nonZero.slice(0, 10)) {
    const li = document.createElement("li");
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "donut-legend-btn";
    btn.setAttribute("aria-describedby", tooltipId);
    btn.setAttribute(
      "aria-label",
      `Filter transactions in ${c.name}: ${fmtUsd(c.total_usd)} (${Number(c.share_pct || 0).toFixed(1)}%)`,
    );

    const sw = document.createElement("span");
    sw.className = "swatch";
    sw.style.background = c.color || "#64748b";
    const nm = document.createElement("span");
    nm.className = "legend-name";
    nm.textContent = c.name;
    const val = document.createElement("span");
    val.className = "num muted";
    val.textContent = `${Number(c.share_pct || 0).toFixed(1)}%`;
    btn.append(sw, nm, val);

    btn.addEventListener("pointerdown", (e) => {
      lastPointerType = e.pointerType || "mouse";
    });
    btn.addEventListener("pointerenter", (e) => {
      if (e.pointerType === "touch") return;
      showTooltipFor(c, btn, { isTouch: false });
    });
    btn.addEventListener("pointerleave", (e) => {
      if (e.pointerType === "touch") return;
      scheduleHide(140);
    });
    btn.addEventListener("focus", () => {
      if (lastPointerType === "touch") return;
      showTooltipFor(c, btn, { isTouch: false });
    });
    btn.addEventListener("blur", (e) => {
      if (tooltipOpenedByTouch || tooltip.contains(e.relatedTarget)) return;
      scheduleHide(80);
    });
    btn.addEventListener("click", () => {
      lastPointerType = "mouse";
      hideTooltip();
      onSelectCategory?.(c.category_id);
    });

    legendByCatId.set(c.category_id, btn);
    li.append(btn);
    legend.append(li);
  }

  wrap.append(svg, legend, tooltip);
  container.append(wrap);
}

function topRoundedRectPath(x, y, w, h, r) {
  const rad = Math.max(0, Math.min(r, w / 2, h));
  if (rad <= 0.2) {
    return `M${x},${y}h${w}v${h}h${-w}Z`;
  }
  return (
    `M${x},${y + rad}`
    + `a${rad},${rad} 0 0 1 ${rad},${-rad}`
    + `h${w - 2 * rad}`
    + `a${rad},${rad} 0 0 1 ${rad},${rad}`
    + `v${h - rad}`
    + `h${-w}`
    + `Z`
  );
}

function niceAxisScale(rawMax, tickCount = 4) {
  const safeMax = Math.max(100, rawMax);
  const roughStep = safeMax / tickCount;
  const mag = 10 ** Math.floor(Math.log10(roughStep));
  const norm = roughStep / mag;
  let niceNorm = 1;
  if (norm <= 1) niceNorm = 1;
  else if (norm <= 1.5) niceNorm = 1.5;
  else if (norm <= 2) niceNorm = 2;
  else if (norm <= 2.5) niceNorm = 2.5;
  else if (norm <= 5) niceNorm = 5;
  else niceNorm = 10;
  const step = niceNorm * mag;
  const top = Math.ceil(safeMax / step) * step;
  const ticks = [];
  for (let v = 0; v <= top + step * 0.001; v += step) {
    ticks.push(Math.round(v));
  }
  return { maxV: top, ticks };
}

function formatAxisUsd(v) {
  if (v === 0) return "$0";
  if (v >= 1000) {
    const k = v / 1000;
    return `$${Number.isInteger(k) ? k : k.toFixed(1)}k`;
  }
  return `$${Math.round(v)}`;
}

const SHORT_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
function formatShortMonth(ym, showYear = false) {
  if (!ym || ym.length < 7) return ym || "";
  const y = ym.slice(2, 4);
  const m = Number(ym.slice(5, 7));
  const name = SHORT_MONTHS[m - 1] || ym.slice(5, 7);
  return showYear ? `${name} '${y}` : name;
}

export function renderMonthlyTrendChart(
  container,
  monthlySeries,
  mode = "baseline",
  { llcLabel = "LLC", selectedMonth = "", onSelectMonth = null } = {},
) {
  container.replaceChildren();
  if (!monthlySeries || !monthlySeries.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "Monthly spending bars will appear once transactions are imported.";
    container.append(p);
    return;
  }

  const avgVal = monthlySeries.reduce((acc, m) => acc + Math.max(0, Number(m.total_usd || 0)), 0) / monthlySeries.length;
  const rawMax = Math.max(400, ...monthlySeries.map((m) => Math.max(0, Number(m.total_usd || 0)))) * 1.06;
  const { maxV, ticks } = niceAxisScale(rawMax, 4);
  const showAvg = monthlySeries.length >= 2 && avgVal > 0 && avgVal < maxV * 0.96;

  const w = 740;
  const h = 232;
  const padL = 54;
  const padR = showAvg ? 74 : 16;
  const padT = 26;
  const padB = 34;
  const plotW = w - padL - padR;
  const plotH = h - padT - padB;

  const svg = svgEl("svg", {
    viewBox: `0 0 ${w} ${h}`,
    class: `trend-svg${selectedMonth ? " has-selection" : ""}`,
    role: "img",
    "aria-label": "Monthly spending stacked bar chart — click any month bar to inspect top categories",
  });

  // Soft vertical gradients for polished bars
  const defs = svgEl("defs");
  const addGrad = (id, color, botOpacity) => {
    const lg = svgEl("linearGradient", { id, x1: "0", y1: "0", x2: "0", y2: "1" });
    lg.append(svgEl("stop", { offset: "0%", "stop-color": color, "stop-opacity": "1" }));
    lg.append(svgEl("stop", { offset: "100%", "stop-color": color, "stop-opacity": String(botOpacity) }));
    defs.append(lg);
  };
  addGrad("trend-grad-primary", "var(--accent)", 0.8);
  addGrad("trend-grad-llc", "var(--llc)", 0.84);
  addGrad("trend-grad-oneoff", "var(--warm)", 0.84);
  svg.append(defs);

  // Clean round gridlines
  for (const v of ticks) {
    const frac = maxV > 0 ? v / maxV : 0;
    const y = padT + plotH * (1 - frac);
    svg.append(
      svgEl("line", {
        x1: padL,
        x2: w - padR,
        y1: y,
        y2: y,
        stroke: "var(--border)",
        "stroke-opacity": v === 0 ? "0.9" : "0.55",
        "stroke-dasharray": v === 0 ? "none" : "2 4",
      }),
    );
    svg.append(
      svgEl(
        "text",
        { x: padL - 10, y: y + 3.5, "text-anchor": "end", class: "axis-text" },
        formatAxisUsd(v),
      ),
    );
  }

  // Subtle monthly average reference line (label sits cleanly in dedicated right gutter — zero bar collision)
  if (showAvg) {
    const avgY = padT + plotH * (1 - avgVal / maxV);
    svg.append(
      svgEl("line", {
        x1: padL,
        x2: w - padR + 4,
        y1: avgY,
        y2: avgY,
        class: "trend-avg-line",
      }),
    );
    svg.append(
      svgEl(
        "text",
        { x: w - padR + 8, y: avgY + 3.5, "text-anchor": "start", class: "trend-avg-label" },
        `Avg ${formatAxisUsd(avgVal)}`,
      ),
    );
  }

  const count = monthlySeries.length;
  const slotW = plotW / count;
  const barW = Math.max(12, Math.min(34, slotW * 0.52));
  const multiYear = new Set(monthlySeries.map((m) => m.month.slice(0, 4))).size > 1;

  monthlySeries.forEach((m, idx) => {
    const slotX = padL + idx * slotW;
    const x = slotX + (slotW - barW) / 2;
    const primaryVal = Math.max(0, Number(mode === "entity" ? m.personal_usd : m.baseline_usd) || 0);
    const secondVal = Math.max(0, Number(mode === "entity" ? m.llc_usd : m.one_off_usd) || 0);
    const h1 = (primaryVal / maxV) * plotH;
    const h2 = (secondVal / maxV) * plotH;
    const y1 = padT + plotH - h1;
    const y2 = y1 - h2;
    const topY = h2 > 0 ? y2 : y1;

    const fill1 = "url(#trend-grad-primary)";
    const fill2 = mode === "entity" ? "url(#trend-grad-llc)" : "url(#trend-grad-oneoff)";
    const label1 = mode === "entity" ? "Personal" : "Baseline";
    const label2 = mode === "entity" ? llcLabel : "One-off";
    const isSelected = Boolean(selectedMonth) && m.month === selectedMonth;
    const prevYr = idx > 0 ? monthlySeries[idx - 1].month.slice(0, 4) : "";
    const curYr = m.month.slice(0, 4);
    const showYr = idx === 0 || (multiYear && curYr !== prevYr);

    const grp = svgEl("g", {
      class: `trend-bar-group${isSelected ? " is-selected" : ""}`,
      role: "button",
      tabindex: "0",
      "aria-pressed": String(isSelected),
      "aria-label": `${m.month}: ${fmtUsd(m.total_usd)} total spend. Click to view top categories.`,
    });
    grp.append(
      svgEl(
        "title",
        {},
        `${m.month} · Total ${fmtUsd(m.total_usd)} (${label1} ${fmtUsd(primaryVal)}, ${label2} ${fmtUsd(secondVal)}) — click for top categories`,
      ),
    );

    // Subtle column hitbox & soft highlight
    grp.append(
      svgEl("rect", {
        x: slotX + 3,
        y: padT - 14,
        width: Math.max(8, slotW - 6),
        height: plotH + 38,
        rx: 8,
        class: "trend-slot-bg",
      }),
    );

    // Unified stacked silhouette: flat bottom on axis, flush seam, rounded top corners ONLY
    const topRadius = 4;
    if (h1 > 0 && h2 > 0) {
      // Bottom segment: crisp square top & bottom so it joins seamlessly with top cap
      grp.append(
        svgEl("rect", {
          x,
          y: y1,
          width: barW,
          height: h1,
          fill: fill1,
          class: "trend-bar-rect",
        }),
      );
      // Top cap: flat bottom flush against primary bar, rounded top corners only (no lozenge!)
      grp.append(
        svgEl("path", {
          d: topRoundedRectPath(x, y2, barW, h2, topRadius),
          fill: fill2,
          class: "trend-bar-rect",
        }),
      );
      // Crisp 1px surface hairline seam between segments
      if (h1 >= 3 && h2 >= 3) {
        grp.append(
          svgEl("line", {
            x1: x,
            x2: x + barW,
            y1,
            y2: y1,
            stroke: "var(--surface)",
            "stroke-width": "1.2",
            "stroke-opacity": "0.85",
            class: "trend-bar-rect",
          }),
        );
      }
    } else if (h1 > 0) {
      grp.append(
        svgEl("path", {
          d: topRoundedRectPath(x, y1, barW, h1, topRadius),
          fill: fill1,
          class: "trend-bar-rect",
        }),
      );
    } else if (h2 > 0) {
      grp.append(
        svgEl("path", {
          d: topRoundedRectPath(x, y2, barW, h2, topRadius),
          fill: fill2,
          class: "trend-bar-rect",
        }),
      );
    }

    // Hover / selected total readout right above the bar
    if (m.total_usd > 0) {
      grp.append(
        svgEl(
          "text",
          {
            x: x + barW / 2,
            y: Math.max(12, topY - 7),
            "text-anchor": "middle",
            class: "trend-bar-val",
          },
          formatAxisUsd(m.total_usd),
        ),
      );
    }

    const showLabel = count <= 14 || idx % 2 === 0 || idx === count - 1 || isSelected;
    if (showLabel) {
      grp.append(
        svgEl(
          "text",
          {
            x: x + barW / 2,
            y: h - 10,
            "text-anchor": "middle",
            class: `axis-text${isSelected ? " is-selected" : ""}`,
          },
          formatShortMonth(m.month, showYr),
        ),
      );
    }

    if (isSelected) {
      grp.append(
        svgEl("rect", {
          x: x + barW / 2 - 10,
          y: h - 4,
          width: 20,
          height: 2.5,
          rx: 1.25,
          fill: "var(--accent)",
        }),
      );
    }

    if (onSelectMonth) {
      grp.addEventListener("click", () => onSelectMonth(m.month));
      grp.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          onSelectMonth(m.month);
        }
      });
    }

    svg.append(grp);
  });

  // Compact legend (with monthly average readout aligned cleanly on the right)
  const legend = document.createElement("div");
  legend.className = "trend-legend-bar muted";
  const legendLeft = document.createElement("div");
  legendLeft.className = "row-inline";
  const items = mode === "entity"
    ? [["var(--accent)", "Personal"], ["var(--llc)", llcLabel]]
    : [["var(--accent)", "Baseline Spend"], ["var(--warm)", "One-offs"]];
  for (const [col, txt] of items) {
    const sp = document.createElement("span");
    sp.className = "row-inline";
    const sw = document.createElement("span");
    sw.className = "swatch";
    sw.style.background = col;
    sp.append(sw, document.createTextNode(txt));
    legendLeft.append(sp);
  }
  legend.append(legendLeft);
  if (showAvg) {
    const avgMeta = document.createElement("span");
    avgMeta.className = "row-inline num";
    const swDash = document.createElement("span");
    swDash.className = "swatch-dashed";
    avgMeta.append(swDash, document.createTextNode(`Monthly Avg: ${formatAxisUsd(avgVal)}/mo`));
    legend.append(avgMeta);
  }

  container.append(svg, legend);
}
