const SVG_NS = "http://www.w3.org/2000/svg";

let _chartTipSeq = 1;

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

export function fmtPct(value, signed = false, digits = 1) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
  const num = Number(value);
  const s = `${Math.abs(num).toFixed(digits)}%`;
  if (num < 0) return `-${s}`;
  if (signed && num > 0) return `+${s}`;
  return s;
}

/**
 * Shared WCAG 1.4.13-compliant floating tooltip controller for touch, mouse, and keyboard focus.
 * Dismissible via Escape or outside tap, hoverable without flickering, and stays within bounds.
 */
function createChartTooltip(host) {
  host.classList.add("chart-host");
  const tipId = `chart-tip-${_chartTipSeq++}`;
  const tip = document.createElement("div");
  tip.id = tipId;
  tip.className = "chart-tooltip";
  tip.setAttribute("role", "tooltip");
  tip.hidden = true;
  host.append(tip);

  let activeTarget = null;
  let pinnedTarget = null;
  let hideTimer = null;

  const clearHide = () => {
    if (hideTimer !== null) {
      window.clearTimeout(hideTimer);
      hideTimer = null;
    }
  };

  const hide = (force = false) => {
    clearHide();
    if (!force && pinnedTarget) return;
    if (activeTarget) {
      activeTarget.removeAttribute("aria-describedby");
      activeTarget.classList.remove("is-active");
    }
    activeTarget = null;
    pinnedTarget = null;
    tip.hidden = true;
  };

  const scheduleHide = () => {
    clearHide();
    hideTimer = window.setTimeout(() => hide(false), 140);
  };

  const positionAt = (target) => {
    const hostRect = host.getBoundingClientRect();
    const targetRect = target.getBoundingClientRect();
    tip.hidden = false;
    tip.style.left = "0px";
    tip.style.top = "0px";
    const tipRect = tip.getBoundingClientRect();

    let left = targetRect.left - hostRect.left + targetRect.width / 2 - tipRect.width / 2;
    const maxLeft = Math.max(4, hostRect.width - tipRect.width - 4);
    left = Math.max(4, Math.min(maxLeft, left));

    let top = targetRect.top - hostRect.top - tipRect.height - 10;
    let placement = "top";
    if (top < 4) {
      top = targetRect.bottom - hostRect.top + 10;
      placement = "bottom";
    }
    tip.dataset.placement = placement;
    tip.style.left = `${Math.round(left)}px`;
    tip.style.top = `${Math.round(top)}px`;
  };

  const show = (target, lines, { pin = false } = {}) => {
    clearHide();
    if (activeTarget && activeTarget !== target) {
      activeTarget.removeAttribute("aria-describedby");
      activeTarget.classList.remove("is-active");
    }
    activeTarget = target;
    if (pin) pinnedTarget = target;
    target.setAttribute("aria-describedby", tipId);
    target.classList.add("is-active");

    tip.replaceChildren();
    lines.forEach((line, idx) => {
      if (!line) return;
      const div = document.createElement("div");
      div.className = idx === 0 ? "chart-tooltip-title" : "chart-tooltip-sub";
      div.textContent = line;
      tip.append(div);
    });
    positionAt(target);
  };

  // Hoverable: keep tooltip open when pointer enters it
  tip.addEventListener("pointerenter", clearHide);
  tip.addEventListener("pointerleave", () => {
    if (!pinnedTarget) scheduleHide();
  });

  // Dismissible via Escape or outside tap/click (auto-cleans if host is re-rendered/detached)
  const onDocKeyDown = (e) => {
    if (!host.isConnected) {
      document.removeEventListener("keydown", onDocKeyDown);
      document.removeEventListener("pointerdown", onDocPointerDown);
      return;
    }
    if (e.key === "Escape" && !tip.hidden) {
      hide(true);
    }
  };
  const onDocPointerDown = (e) => {
    if (!host.isConnected) {
      document.removeEventListener("keydown", onDocKeyDown);
      document.removeEventListener("pointerdown", onDocPointerDown);
      return;
    }
    if (!tip.hidden && !host.contains(e.target)) {
      hide(true);
    }
  };
  document.addEventListener("keydown", onDocKeyDown);
  document.addEventListener("pointerdown", onDocPointerDown);

  let lastPointerType = "";

  const bind = (target, getLines, { onActivate, onSelect } = {}) => {
    target.classList.add("chart-interactive");
    if (!target.hasAttribute("tabindex")) target.setAttribute("tabindex", "0");

    target.addEventListener("pointerdown", (e) => {
      lastPointerType = e.pointerType || "";
    });
    target.addEventListener("pointerenter", (e) => {
      if (e.pointerType === "touch") return;
      pinnedTarget = null;
      show(target, getLines());
    });
    target.addEventListener("pointerleave", (e) => {
      if (e.pointerType === "touch") return;
      scheduleHide();
    });
    target.addEventListener("focus", () => {
      if (lastPointerType === "touch") return;
      show(target, getLines());
    });
    target.addEventListener("blur", () => {
      if (pinnedTarget !== target) scheduleHide();
    });
    target.addEventListener("click", (e) => {
      if (onActivate) onActivate(e);
      if (typeof onSelect === "function") {
        // On touch devices, tap #1 previews the tooltip and tap #2 triggers the action; on mouse, click acts immediately
        if (lastPointerType === "touch" && (pinnedTarget !== target || tip.hidden)) {
          show(target, getLines(), { pin: true });
          return;
        }
        hide(true);
        onSelect(e);
        return;
      }
      if (pinnedTarget === target && !tip.hidden) {
        hide(true);
      } else {
        show(target, getLines(), { pin: true });
      }
    });
    target.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        if (typeof onSelect === "function") {
          hide(true);
          onSelect(e);
          return;
        }
        if (pinnedTarget === target && !tip.hidden) {
          hide(true);
        } else {
          show(target, getLines(), { pin: true });
        }
      } else if (e.key === "Escape") {
        hide(true);
      }
    });
  };

  return { bind, show, hide };
}

/**
 * Target vs Actual horizontal allocation & drift chart (supports both flat and nested parent/child buckets).
 */
export function renderAllocationBars(container, allocations, opts = {}) {
  container.replaceChildren();
  if (!allocations || !allocations.length) {
    const empty = document.createElement("p");
    empty.className = "muted";
    empty.textContent = "No target buckets configured yet.";
    container.append(empty);
    return;
  }

  const onAskAdvisor = typeof opts.onAskAdvisor === "function" ? opts.onAskAdvisor : null;
  const tooltip = createChartTooltip(container);

  const hasNested = allocations.some((b) => Boolean(b.parent_id));
  const ordered = [];
  if (hasNested) {
    const topLevel = allocations.filter((b) => !b.parent_id);
    const byParent = new Map();
    for (const b of allocations) {
      if (b.parent_id) {
        if (!byParent.has(b.parent_id)) byParent.set(b.parent_id, []);
        byParent.get(b.parent_id).push(b);
      }
    }
    for (const parent of topLevel) {
      ordered.push(parent);
      for (const child of byParent.get(parent.id) || []) {
        ordered.push(child);
      }
    }
  } else {
    ordered.push(...allocations);
  }

  const maxPct = Math.max(
    10,
    ...ordered.map((b) => Math.max(Number(b.actual_pct || 0), Number(b.target_pct || 0))),
  );
  const scaleMax = Math.min(100, Math.ceil((maxPct + 5) / 10) * 10);

  const list = document.createElement("div");
  list.className = "alloc-bars";

  for (const b of ordered) {
    const isParent = !b.is_leaf && hasNested;
    const isChild = Boolean(b.parent_id);
    const row = document.createElement("div");
    row.className = `alloc-bar-row${isParent ? " is-parent" : ""}${isChild ? " is-child" : ""}`;

    const head = document.createElement("div");
    head.className = "alloc-bar-head";

    const left = document.createElement("div");
    left.className = "alloc-bar-name";
    const swatch = document.createElement("span");
    swatch.className = "swatch";
    swatch.style.background = b.color || "var(--accent)";
    const title = document.createElement("strong");
    title.textContent = b.name;
    left.append(swatch, title);
    if (isParent) {
      const tag = document.createElement("span");
      tag.className = "pill";
      tag.textContent = "Group Total";
      left.append(tag);
    } else if (b.is_flyer_sleeve) {
      const tag = document.createElement("span");
      tag.className = "pill pill-warm";
      tag.textContent = "Flyer Sleeve";
      left.append(tag);
    }

    const right = document.createElement("div");
    right.className = "alloc-bar-nums num";
    const actualSpan = document.createElement("span");
    actualSpan.textContent = `${fmtPct(b.actual_pct)} (${fmtUsd(b.actual_usd)})`;
    const targetSpan = document.createElement("span");
    targetSpan.className = "muted";
    targetSpan.textContent = `Target ${fmtPct(b.target_pct)}`;
    const driftPill = document.createElement("span");
    driftPill.className = `pill num ${
      b.status === "overweight" ? "pill-warm" : b.status === "underweight" ? "pill-info" : "pill-ok"
    }`;
    driftPill.textContent = `${fmtPct(b.drift_pct, true)} (${fmtUsd(b.drift_usd, true)})`;
    right.append(actualSpan, targetSpan, driftPill);

    if (onAskAdvisor) {
      const askBtn = document.createElement("button");
      askBtn.type = "button";
      askBtn.className = "btn btn-ghost btn-sm ask-advisor-link";
      askBtn.textContent = "Ask Advisor →";
      askBtn.setAttribute("aria-label", `Ask AI Advisor about ${b.name} allocation`);
      askBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        onAskAdvisor(b);
      });
      right.append(askBtn);
    }

    head.append(left, right);

    const track = document.createElement("div");
    track.className = "alloc-bar-track";
    track.setAttribute("role", "button");
    track.setAttribute(
      "aria-label",
      `${b.name}: actual ${fmtPct(b.actual_pct)} versus target ${fmtPct(b.target_pct)}, drift ${fmtPct(b.drift_pct, true)}`,
    );

    const fill = document.createElement("div");
    fill.className = "alloc-bar-fill";
    fill.style.width = `${Math.min(100, (Number(b.actual_pct || 0) / scaleMax) * 100)}%`;
    fill.style.background = b.color || "var(--accent)";

    const marker = document.createElement("div");
    marker.className = "alloc-target-marker";
    marker.style.left = `${Math.min(100, (Number(b.target_pct || 0) / scaleMax) * 100)}%`;

    track.append(fill, marker);
    tooltip.bind(
      track,
      () => [
        `${b.name} (${b.status === "overweight" ? "Overweight" : b.status === "underweight" ? "Underweight" : "On Target"})`,
        `Actual: ${fmtPct(b.actual_pct)} (${fmtUsd(b.actual_usd)})`,
        `Target: ${fmtPct(b.target_pct)} · Drift: ${fmtPct(b.drift_pct, true)} (${fmtUsd(b.drift_usd, true)})`,
      ],
      { onActivate: (e) => e.stopPropagation() },
    );

    row.append(head, track);
    list.append(row);
  }

  container.append(list);
}

/**
 * Native SVG Donut Chart for actual allocation with interactive touch/click/focus tooltips.
 */
export function renderDonutChart(container, leafAllocations, totalUsd) {
  container.replaceChildren();
  const nonZero = (leafAllocations || []).filter((b) => Number(b.actual_usd || 0) > 0);
  const size = 200;
  const cx = size / 2;
  const cy = size / 2;
  const r = 72;
  const stroke = 26;
  const circ = 2 * Math.PI * r;

  const tooltip = createChartTooltip(container);

  const wrap = document.createElement("div");
  wrap.className = "donut-layout";

  const svg = svgEl("svg", {
    viewBox: `0 0 ${size} ${size}`,
    width: size,
    height: size,
    role: "img",
    "aria-label": `Portfolio allocation donut totaling ${fmtUsd(totalUsd)}`,
    class: "donut-svg",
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

  const segById = new Map();
  let offset = 0;
  for (const b of nonZero) {
    const frac = totalUsd > 0 ? Number(b.actual_usd) / totalUsd : 0;
    const dash = Math.max(0, frac * circ);
    const label = `${b.name}: ${fmtPct(b.actual_pct)} (${fmtUsd(b.actual_usd)})`;
    const seg = svgEl("circle", {
      cx,
      cy,
      r,
      fill: "none",
      stroke: b.color || "var(--accent)",
      "stroke-width": stroke,
      "stroke-dasharray": `${dash} ${circ - dash}`,
      "stroke-dashoffset": `${-offset}`,
      transform: `rotate(-90 ${cx} ${cy})`,
      role: "button",
      tabindex: "0",
      "aria-label": label,
      class: "donut-slice",
    });
    seg.append(svgEl("title", {}, label));
    const lines = () => [
      b.name,
      `${fmtPct(b.actual_pct)} · ${fmtUsd(b.actual_usd)}`,
      b.target_pct != null ? `Target ${fmtPct(b.target_pct)} (${fmtPct(b.drift_pct, true)} drift)` : "",
    ];
    tooltip.bind(seg, lines);
    segById.set(b.id || b.name, seg);
    svg.append(seg);
    offset += dash;
  }

  svg.append(
    svgEl(
      "text",
      {
        x: cx,
        y: cy - 4,
        "text-anchor": "middle",
        class: "donut-center-val",
      },
      fmtUsd(totalUsd),
    ),
  );
  svg.append(
    svgEl(
      "text",
      {
        x: cx,
        y: cy + 16,
        "text-anchor": "middle",
        class: "donut-center-sub",
      },
      "Total Value",
    ),
  );

  const legend = document.createElement("ul");
  legend.className = "donut-legend";
  for (const b of leafAllocations || []) {
    const li = document.createElement("li");
    li.setAttribute("role", "button");
    li.setAttribute("tabindex", "0");
    li.setAttribute("aria-label", `${b.name}: ${fmtPct(b.actual_pct)} (${fmtUsd(b.actual_usd)})`);
    const sw = document.createElement("span");
    sw.className = "swatch";
    sw.style.background = b.color || "var(--accent)";
    const nm = document.createElement("span");
    nm.className = "legend-name";
    nm.textContent = b.name;
    const val = document.createElement("span");
    val.className = "legend-val num";
    val.textContent = `${fmtPct(b.actual_pct)}`;
    li.append(sw, nm, val);

    const linkedSeg = segById.get(b.id || b.name);
    tooltip.bind(li, () => [
      b.name,
      `${fmtPct(b.actual_pct)} · ${fmtUsd(b.actual_usd)}`,
      b.target_pct != null ? `Target ${fmtPct(b.target_pct)} (${fmtPct(b.drift_pct, true)} drift)` : "",
    ]);
    if (linkedSeg) {
      li.addEventListener("pointerenter", () => linkedSeg.classList.add("is-active"));
      li.addEventListener("pointerleave", () => linkedSeg.classList.remove("is-active"));
      li.addEventListener("focus", () => linkedSeg.classList.add("is-active"));
      li.addEventListener("blur", () => linkedSeg.classList.remove("is-active"));
    }
    legend.append(li);
  }

  wrap.append(svg, legend);
  container.append(wrap);
}

/**
 * Stacked horizontal tax-bucket breakdown bar with interactive touch/click/focus tooltips
 * and optional click-through filtering into the Holdings tab.
 */
export function renderTaxBucketsBar(container, taxBuckets, opts = {}) {
  container.replaceChildren();
  const onSelectTaxBucket = typeof opts.onSelectTaxBucket === "function" ? opts.onSelectTaxBucket : null;
  const colors = {
    taxable: "var(--warm)",
    tax_deferred: "var(--info)",
    tax_free: "var(--accent)",
  };
  const tooltip = createChartTooltip(container);

  const bar = document.createElement("div");
  bar.className = "stacked-bar";
  for (const tb of taxBuckets || []) {
    if (Number(tb.pct || 0) <= 0) continue;
    const seg = document.createElement("div");
    seg.className = "stacked-seg";
    seg.style.width = `${tb.pct}%`;
    seg.style.background = colors[tb.key] || "var(--accent)";
    seg.setAttribute("role", "button");
    seg.setAttribute("tabindex", "0");
    seg.setAttribute(
      "aria-label",
      `${tb.label}: ${fmtUsd(tb.value_usd)} (${fmtPct(tb.pct)})${onSelectTaxBucket ? " — click to filter Holdings" : ""}`,
    );
    tooltip.bind(
      seg,
      () => [
        tb.label,
        `${fmtUsd(tb.value_usd)} (${fmtPct(tb.pct)} of portfolio)`,
        onSelectTaxBucket ? "Click to filter Holdings →" : "",
      ],
      onSelectTaxBucket ? { onSelect: () => onSelectTaxBucket(tb.key) } : {},
    );
    bar.append(seg);
  }
  const rows = document.createElement("div");
  rows.className = "tax-legend-grid";
  for (const tb of taxBuckets || []) {
    const clickable = Boolean(onSelectTaxBucket);
    const card = document.createElement(clickable ? "button" : "div");
    if (clickable) {
      card.type = "button";
      card.className = "tax-legend-item tax-legend-btn";
      card.setAttribute("aria-label", `Filter Holdings to ${tb.label} (${fmtUsd(tb.value_usd)})`);
      card.addEventListener("click", () => onSelectTaxBucket(tb.key));
    } else {
      card.className = "tax-legend-item";
    }
    const head = document.createElement("div");
    head.className = "tax-legend-head";
    const left = document.createElement("div");
    left.className = "tax-legend-label";
    const sw = document.createElement("span");
    sw.className = "swatch";
    sw.style.background = colors[tb.key] || "var(--accent)";
    const lbl = document.createElement("span");
    lbl.textContent = tb.label;
    left.append(sw, lbl);
    head.append(left);
    if (clickable) {
      const cue = document.createElement("span");
      cue.className = "tax-legend-cue muted";
      cue.setAttribute("aria-hidden", "true");
      cue.textContent = "→";
      head.append(cue);
    }
    const num = document.createElement("div");
    num.className = "num strong";
    num.textContent = `${fmtUsd(tb.value_usd)} (${fmtPct(tb.pct)})`;
    card.append(head, num);
    rows.append(card);
  }
  container.append(bar, rows);
}

/**
 * Native SVG snapshot net-worth timeline chart with touch-friendly hit targets & tooltips.
 */
export function renderTimelineChart(container, timeline) {
  container.replaceChildren();
  if (!timeline || timeline.length === 0) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "Upload statements across multiple dates to track portfolio growth over time.";
    container.append(p);
    return;
  }

  const tooltip = createChartTooltip(container);

  const w = 540;
  const h = 165;
  const padL = 62;
  const padR = 18;
  const padT = 18;
  const padB = 28;
  const plotW = w - padL - padR;
  const plotH = h - padT - padB;

  const vals = timeline.map((pt) => Number(pt.total_value_usd || 0));
  const minV = Math.min(...vals) * 0.92;
  const maxV = Math.max(...vals, minV + 100) * 1.04;
  const span = Math.max(1, maxV - minV);

  const svg = svgEl("svg", {
    viewBox: `0 0 ${w} ${h}`,
    class: "timeline-svg",
    role: "img",
    "aria-label": "Portfolio value history across dated snapshots",
  });

  // Subtle horizontal gridlines
  for (let g = 0; g <= 2; g += 1) {
    const frac = g / 2;
    const y = padT + plotH * (1 - frac);
    const v = minV + span * frac;
    svg.append(
      svgEl("line", {
        x1: padL,
        x2: w - padR,
        y1: y,
        y2: y,
        stroke: "var(--border)",
        "stroke-dasharray": g === 0 ? "none" : "3 3",
      }),
    );
    svg.append(
      svgEl(
        "text",
        {
          x: padL - 8,
          y: y + 4,
          "text-anchor": "end",
          class: "axis-text",
        },
        v >= 1000000 ? `$${(v / 1000000).toFixed(2)}M` : `$${Math.round(v / 1000)}k`,
      ),
    );
  }

  const coords = timeline.map((pt, idx) => {
    const x =
      timeline.length === 1
        ? padL + plotW / 2
        : padL + (idx / (timeline.length - 1)) * plotW;
    const y = padT + plotH * (1 - (Number(pt.total_value_usd || 0) - minV) / span);
    return { x, y, pt };
  });

  if (coords.length > 1) {
    const areaD =
      `M ${coords[0].x} ${padT + plotH} ` +
      coords.map((c) => `L ${c.x} ${c.y}`).join(" ") +
      ` L ${coords[coords.length - 1].x} ${padT + plotH} Z`;
    svg.append(svgEl("path", { d: areaD, fill: "var(--accent)", opacity: "0.14" }));

    const lineD = coords.map((c, i) => `${i === 0 ? "M" : "L"} ${c.x} ${c.y}`).join(" ");
    svg.append(
      svgEl("path", {
        d: lineD,
        fill: "none",
        stroke: "var(--accent)",
        "stroke-width": "2.5",
        "stroke-linecap": "round",
        "stroke-linejoin": "round",
      }),
    );
  }

  coords.forEach((c, idx) => {
    const prevVal = idx > 0 ? Number(coords[idx - 1].pt.total_value_usd || 0) : null;
    const curVal = Number(c.pt.total_value_usd || 0);
    const delta = prevVal !== null ? curVal - prevVal : null;
    const deltaPct = prevVal && prevVal > 0 ? (delta / prevVal) * 100 : null;
    const label = `${c.pt.date}: ${fmtUsd(curVal)}`;

    const grp = svgEl("g", {
      role: "button",
      tabindex: "0",
      "aria-label": label,
      class: "timeline-point",
    });
    // Generous touch target around visible dot
    grp.append(
      svgEl("circle", {
        cx: c.x,
        cy: c.y,
        r: "14",
        fill: "transparent",
      }),
    );
    const dot = svgEl("circle", {
      cx: c.x,
      cy: c.y,
      r: "4.5",
      fill: "var(--surface)",
      stroke: "var(--accent)",
      "stroke-width": "2.5",
      class: "timeline-dot",
    });
    grp.append(dot, svgEl("title", {}, label));
    tooltip.bind(grp, () => [
      c.pt.date,
      fmtUsd(curVal),
      delta !== null
        ? `${fmtUsd(delta, true)}${deltaPct !== null ? ` (${fmtPct(deltaPct, true)})` : ""} vs prior`
        : "Initial snapshot",
    ]);
    svg.append(grp);

    if (idx === 0 || idx === coords.length - 1 || coords.length <= 5) {
      svg.append(
        svgEl(
          "text",
          {
            x: c.x,
            y: h - 8,
            "text-anchor": idx === 0 && coords.length > 1 ? "start" : idx === coords.length - 1 && coords.length > 1 ? "end" : "middle",
            class: "axis-text",
          },
          c.pt.date,
        ),
      );
    }
  });

  container.append(svg);
}

/**
 * Diverging stress-test tornado bars for What-If flyer upside/downside impact.
 */
export function renderStressTornado(container, stressTests) {
  container.replaceChildren();
  if (!stressTests || !stressTests.length) return;
  const maxAbs = Math.max(100, ...stressTests.map((s) => Math.abs(Number(s.flyer_delta_usd || 0))));

  const list = document.createElement("div");
  list.className = "tornado-list";

  for (const s of stressTests) {
    const row = document.createElement("div");
    row.className = "tornado-row";

    const lbl = document.createElement("div");
    lbl.className = "tornado-label";
    lbl.textContent = s.label;

    const barWrap = document.createElement("div");
    barWrap.className = "tornado-track";
    const leftHalf = document.createElement("div");
    leftHalf.className = "tornado-half left";
    const rightHalf = document.createElement("div");
    rightHalf.className = "tornado-half right";

    const delta = Number(s.flyer_delta_usd || 0);
    const widthPct = Math.min(100, (Math.abs(delta) / maxAbs) * 100);
    const bar = document.createElement("div");
    bar.className = `tornado-bar ${delta < 0 ? "neg" : "pos"}`;
    bar.style.width = `${widthPct}%`;
    if (delta < 0) leftHalf.append(bar);
    else rightHalf.append(bar);
    barWrap.append(leftHalf, rightHalf);

    const val = document.createElement("div");
    val.className = `tornado-val num ${delta < 0 ? "text-danger" : "text-ok"}`;
    val.textContent = `${fmtUsd(delta, true)} (${fmtPct(s.flyer_portfolio_pct, true, 2)})`;

    row.append(lbl, barWrap, val);
    list.append(row);
  }

  container.append(list);
}

const TREASURY_TENORS = ["1M", "3M", "6M", "1Y", "2Y", "3Y", "5Y", "7Y", "10Y", "20Y", "30Y"];

/**
 * Native SVG U.S. Treasury Nominal Par vs. TIPS Real Yield Curve chart
 * with WCAG 1.4.13 pixel-clamped touch, pointer, and keyboard tooltips.
 */
export function renderTreasuryCurveChart(container, curve) {
  container.replaceChildren();
  const nominal = curve?.nominal_par_yields_pct || {};
  const tipsReal = curve?.tips_real_yields_pct || {};
  const breakevens = curve?.breakeven_inflation_pct || {};

  const activeTenors = TREASURY_TENORS.filter((t) => nominal[t] != null || tipsReal[t] != null);
  if (!curve?.available || !activeTenors.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "Official U.S. Treasury yield curve unavailable right now. Click Refresh Yields to retry.";
    container.append(p);
    return;
  }

  const tooltip = createChartTooltip(container);

  const w = 540;
  const h = 195;
  const padL = 46;
  const padR = 16;
  const padT = 18;
  const padB = 30;
  const plotW = w - padL - padR;
  const plotH = h - padT - padB;

  const allRates = [
    ...activeTenors.map((t) => nominal[t]).filter((v) => v != null),
    ...activeTenors.map((t) => tipsReal[t]).filter((v) => v != null),
  ].map(Number);

  const minR = Math.min(0, Math.floor((Math.min(...allRates) - 0.25) * 2) / 2);
  const maxR = Math.max(minR + 1, Math.ceil((Math.max(...allRates) + 0.35) * 2) / 2);
  const span = Math.max(0.5, maxR - minR);

  const xForIdx = (idx) =>
    activeTenors.length === 1 ? padL + plotW / 2 : padL + (idx / (activeTenors.length - 1)) * plotW;
  const yForRate = (rate) => padT + plotH * (1 - (Number(rate) - minR) / span);

  const svg = svgEl("svg", {
    viewBox: `0 0 ${w} ${h}`,
    class: "timeline-svg yield-curve-svg",
    role: "img",
    "aria-label": `U.S. Treasury yield curve as of ${curve.as_of_date || "latest"}`,
  });

  // Horizontal gridlines
  const gridSteps = 4;
  for (let g = 0; g <= gridSteps; g += 1) {
    const frac = g / gridSteps;
    const y = padT + plotH * (1 - frac);
    const val = minR + span * frac;
    svg.append(
      svgEl("line", {
        x1: padL,
        x2: w - padR,
        y1: y,
        y2: y,
        stroke: "var(--border)",
        "stroke-dasharray": g === 0 ? "none" : "3 3",
      }),
    );
    svg.append(
      svgEl(
        "text",
        {
          x: padL - 8,
          y: y + 4,
          "text-anchor": "end",
          class: "axis-text",
        },
        `${val.toFixed(1)}%`,
      ),
    );
  }

  const nomCoords = activeTenors
    .map((tenor, idx) => (nominal[tenor] != null ? { tenor, idx, x: xForIdx(idx), y: yForRate(nominal[tenor]), rate: Number(nominal[tenor]) } : null))
    .filter(Boolean);
  const realCoords = activeTenors
    .map((tenor, idx) => (tipsReal[tenor] != null ? { tenor, idx, x: xForIdx(idx), y: yForRate(tipsReal[tenor]), rate: Number(tipsReal[tenor]) } : null))
    .filter(Boolean);

  // Subtle shaded fill under nominal curve
  if (nomCoords.length > 1) {
    const areaD =
      `M ${nomCoords[0].x} ${padT + plotH} ` +
      nomCoords.map((c) => `L ${c.x} ${c.y}`).join(" ") +
      ` L ${nomCoords[nomCoords.length - 1].x} ${padT + plotH} Z`;
    svg.append(svgEl("path", { d: areaD, fill: "var(--accent)", opacity: "0.10" }));

    const nomD = nomCoords.map((c, i) => `${i === 0 ? "M" : "L"} ${c.x} ${c.y}`).join(" ");
    svg.append(
      svgEl("path", {
        d: nomD,
        fill: "none",
        stroke: "var(--accent)",
        "stroke-width": "2.5",
        "stroke-linecap": "round",
        "stroke-linejoin": "round",
      }),
    );
  }

  // TIPS Real Yield curve (distinct dashed secondary line)
  if (realCoords.length > 1) {
    const realD = realCoords.map((c, i) => `${i === 0 ? "M" : "L"} ${c.x} ${c.y}`).join(" ");
    svg.append(
      svgEl("path", {
        d: realD,
        fill: "none",
        stroke: "var(--info)",
        "stroke-width": "2.2",
        "stroke-dasharray": "5 3",
        "stroke-linecap": "round",
        "stroke-linejoin": "round",
      }),
    );
  }

  // X-axis labels & interactive tenor targets (covers both nominal and TIPS real at each tenor)
  activeTenors.forEach((tenor, idx) => {
    const x = xForIdx(idx);
    const nomVal = nominal[tenor];
    const realVal = tipsReal[tenor];
    const beVal = breakevens[tenor];

    svg.append(
      svgEl(
        "text",
        {
          x,
          y: h - 8,
          "text-anchor": idx === 0 && activeTenors.length > 1 ? "start" : idx === activeTenors.length - 1 && activeTenors.length > 1 ? "end" : "middle",
          class: "axis-text",
        },
        tenor,
      ),
    );

    const anchorY = nomVal != null ? yForRate(nomVal) : yForRate(realVal);
    const ariaParts = [`${tenor} U.S. Treasury`];
    if (nomVal != null) ariaParts.push(`Nominal ${Number(nomVal).toFixed(2)}%`);
    if (realVal != null) ariaParts.push(`TIPS Real ${Number(realVal).toFixed(2)}%`);
    if (beVal != null) ariaParts.push(`Breakeven ${Number(beVal).toFixed(2)}%`);

    const grp = svgEl("g", {
      role: "button",
      tabindex: "0",
      "aria-label": ariaParts.join(", "),
      class: "timeline-point",
    });

    // Vertical hit column so users can hover/tap anywhere on the tenor
    const hitW = activeTenors.length > 1 ? Math.max(20, plotW / activeTenors.length) : 32;
    grp.append(
      svgEl("rect", {
        x: x - hitW / 2,
        y: padT,
        width: hitW,
        height: plotH,
        fill: "transparent",
      }),
    );

    if (nomVal != null) {
      grp.append(
        svgEl("circle", {
          cx: x,
          cy: yForRate(nomVal),
          r: "4.2",
          fill: "var(--surface)",
          stroke: "var(--accent)",
          "stroke-width": "2.4",
          class: "timeline-dot",
        }),
      );
    }
    if (realVal != null) {
      grp.append(
        svgEl("circle", {
          cx: x,
          cy: yForRate(realVal),
          r: "3.8",
          fill: "var(--surface)",
          stroke: "var(--info)",
          "stroke-width": "2.2",
          class: "timeline-dot",
        }),
      );
    }

    // Invisible anchor circle near top curve point for crisp tooltip placement
    grp.append(svgEl("circle", { cx: x, cy: anchorY, r: "1", fill: "none" }));
    grp.append(svgEl("title", {}, ariaParts.join(" · ")));

    tooltip.bind(grp, () => [
      `${tenor} U.S. Treasury${curve.as_of_date ? ` (${curve.as_of_date})` : ""}`,
      nomVal != null ? `Nominal Par: ${Number(nomVal).toFixed(2)}%` : "",
      realVal != null ? `TIPS Real: ${Number(realVal).toFixed(2)}%` : "",
      beVal != null ? `Implied Breakeven: ${Number(beVal).toFixed(2)}%` : "",
    ]);

    svg.append(grp);
  });

  // Compact legend & benchmark pills
  const legendBar = document.createElement("div");
  legendBar.className = "yield-curve-legend row-between";

  const keys = document.createElement("div");
  keys.className = "row-inline";
  const nomItem = document.createElement("span");
  nomItem.className = "row-inline";
  nomItem.style.fontSize = "0.78rem";
  const nomSw = document.createElement("span");
  nomSw.className = "curve-line-swatch nominal";
  nomItem.append(nomSw, document.createTextNode("Nominal Par"));
  keys.append(nomItem);

  if (realCoords.length > 0) {
    const realItem = document.createElement("span");
    realItem.className = "row-inline";
    realItem.style.fontSize = "0.78rem";
    const realSw = document.createElement("span");
    realSw.className = "curve-line-swatch real";
    realItem.append(realSw, document.createTextNode("TIPS Real"));
    keys.append(realItem);
  }

  const pills = document.createElement("div");
  pills.className = "row-inline";
  if (nominal["2Y"] != null && nominal["10Y"] != null) {
    const spread = Number(nominal["10Y"]) - Number(nominal["2Y"]);
    const spPill = document.createElement("span");
    spPill.className = `pill num ${spread < 0 ? "pill-warm" : ""}`;
    spPill.textContent = `10Y–2Y: ${spread >= 0 ? "+" : ""}${spread.toFixed(2)}%`;
    pills.append(spPill);
  }
  if (breakevens["10Y"] != null) {
    const bePill = document.createElement("span");
    bePill.className = "pill num";
    bePill.textContent = `10Y Breakeven: ${Number(breakevens["10Y"]).toFixed(2)}%`;
    pills.append(bePill);
  }

  legendBar.append(keys, pills);
  container.append(svg, legendBar);
}
