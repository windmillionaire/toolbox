/* Interactive, zero-dependency, touch/mouse/keyboard-accessible SVG charts for Health Tracker. */
const SVG_NS = "http://www.w3.org/2000/svg";

// Single module-level active-chart tracker so chart re-renders never leak document listeners
// and focusing/hovering Chart B always dismisses a pinned tooltip on Chart A cleanly.
let _activeChart = null;
if (typeof document !== "undefined") {
  document.addEventListener("pointerdown", (ev) => {
    if (_activeChart && !_activeChart.stage.contains(ev.target)) {
      _activeChart.hide();
    }
  });
}

function svgEl(tag, attrs = {}, text = "") {
  const el = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    el.setAttribute(k, String(v));
  }
  if (text) el.textContent = text;
  return el;
}

function shortDate(ds) {
  if (!ds || ds.length < 10) return ds || "";
  return `${ds.slice(5, 7)}/${ds.slice(8, 10)}`;
}

function prettyDate(iso) {
  if (!iso || iso.length < 10) return iso || "";
  const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
  const dt = new Date(y, m - 1, d);
  if (Number.isNaN(dt.getTime())) return iso;
  return dt.toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" });
}

function formatChartVal(val, unit = "") {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return "—";
  const n = Number(val);
  let txt;
  if (unit === "hrs") txt = Number(n.toFixed(2)).toString();
  else if (unit === "kg" || unit === "lb") txt = n.toFixed(1);
  else if (Number.isInteger(n)) txt = String(n);
  else txt = Number(n.toFixed(1)).toString();
  if (!unit) return txt;
  return unit.startsWith("/") ? `${txt}${unit}` : `${txt} ${unit}`;
}

function niceBarMax(rawMax) {
  const target = Math.max(1, Number(rawMax) * 1.12);
  const stepCandidates = [3, 6, 9, 15, 30, 45, 60, 75, 90, 120, 150, 180, 240, 300, 450, 600, 900];
  for (const c of stepCandidates) {
    if (c >= target) return c;
  }
  return Math.ceil(target / 30) * 30;
}

function markerColorFor(kind) {
  if (kind === "playbook") return "var(--ok)";
  if (kind === "med") return "var(--purple)";
  return "var(--warm)";
}

function markerKindLabel(kind) {
  if (kind === "playbook") return "Proven habit";
  if (kind === "med") return "Med change";
  return "Experiment";
}

function renderEmpty(container, msg) {
  if (_activeChart && container.contains(_activeChart.stage)) {
    _activeChart.hide();
  }
  container.replaceChildren();
  const p = document.createElement("p");
  p.className = "muted chart-empty";
  p.textContent = msg;
  container.append(p);
}

function indexMarkersByDate(markers) {
  const map = new Map();
  for (const mk of markers || []) {
    if (!mk?.date) continue;
    const ds = String(mk.date).slice(0, 10);
    if (!map.has(ds)) map.set(ds, []);
    map.get(ds).push(mk);
  }
  return map;
}

function drawMarkers(svg, dates, markersByDate, xForIdx, padT, plotH) {
  if (!markersByDate.size) return;
  for (let i = 0; i < dates.length; i += 1) {
    const list = markersByDate.get(dates[i]);
    if (!list || !list.length) continue;
    const x = xForIdx(i);
    // Draw a subtle vertical dashed line for the primary marker on this date
    const primaryColor = markerColorFor(list[0].kind);
    svg.append(
      svgEl("line", {
        x1: x.toFixed(1),
        x2: x.toFixed(1),
        y1: padT,
        y2: padT + plotH,
        stroke: primaryColor,
        "stroke-width": 1.4,
        "stroke-dasharray": "3 3",
        opacity: "0.75",
        class: "chart-marker-line",
      }),
    );
    // Stack colored marker dots near top if multiple events share a date
    list.slice(0, 3).forEach((mk, offset) => {
      svg.append(
        svgEl("circle", {
          cx: x.toFixed(1),
          cy: padT + 4 + offset * 7,
          r: 3.8,
          fill: markerColorFor(mk.kind),
          stroke: "var(--surface)",
          "stroke-width": 1,
          class: "chart-marker-dot",
        }),
      );
    });
  }
}

function attachInteractiveStage({
  container,
  svg,
  width,
  height,
  padL,
  padR,
  padT,
  padB,
  dates,
  xForIdx,
  markersByDate,
  targetLine,
  unit,
  buildRowsForIdx,
}) {
  const stage = document.createElement("div");
  stage.className = "chart-stage";

  const guideLine = svgEl("line", {
    x1: padL,
    x2: padL,
    y1: padT - 4,
    y2: height - padB,
    class: "chart-active-guide",
    visibility: "hidden",
  });
  svg.append(guideLine);

  const tooltip = document.createElement("div");
  tooltip.className = "chart-tooltip";
  tooltip.setAttribute("role", "status");
  tooltip.hidden = true;

  let pinnedIdx = -1;

  const hideTooltip = () => {
    pinnedIdx = -1;
    tooltip.hidden = true;
    guideLine.setAttribute("visibility", "hidden");
    if (_activeChart?.stage === stage) {
      _activeChart = null;
    }
  };

  const showTooltipFor = (idx, { pin = false } = {}) => {
    const ds = dates[idx];
    if (!ds) return;
    if (_activeChart && _activeChart.stage !== stage) {
      _activeChart.hide();
    }
    if (pin) pinnedIdx = idx;

    const x = xForIdx(idx);
    guideLine.setAttribute("x1", x.toFixed(1));
    guideLine.setAttribute("x2", x.toFixed(1));
    guideLine.setAttribute("visibility", "visible");

    const rows = buildRowsForIdx(idx);
    const dayMarkers = markersByDate.get(ds) || [];

    tooltip.replaceChildren();
    const head = document.createElement("div");
    head.className = "chart-tooltip-head";
    const dateStrong = document.createElement("strong");
    dateStrong.textContent = prettyDate(ds);
    const isoSub = document.createElement("span");
    isoSub.className = "chart-tooltip-iso num";
    isoSub.textContent = ds;
    head.append(dateStrong, isoSub);
    tooltip.append(head);

    if (rows.length) {
      const listEl = document.createElement("div");
      listEl.className = "chart-tooltip-rows num";
      for (const r of rows) {
        const rowEl = document.createElement("div");
        rowEl.className = "chart-tooltip-row";
        const sw = document.createElement("span");
        sw.className = "chart-tooltip-swatch";
        sw.style.background = r.color;
        const lbl = document.createElement("span");
        lbl.className = "chart-tooltip-label";
        lbl.textContent = r.label;
        const val = document.createElement("strong");
        val.className = "chart-tooltip-val";
        val.textContent = r.text;
        rowEl.append(sw, lbl, val);
        listEl.append(rowEl);
      }
      tooltip.append(listEl);
    }

    if (targetLine !== null && targetLine !== undefined) {
      const goalEl = document.createElement("div");
      goalEl.className = "chart-tooltip-goal num";
      goalEl.textContent = `Goal: ${formatChartVal(targetLine, unit)}`;
      tooltip.append(goalEl);
    }

    if (dayMarkers.length) {
      const mkBox = document.createElement("div");
      mkBox.className = "chart-tooltip-markers";
      for (const mk of dayMarkers) {
        const mkRow = document.createElement("div");
        mkRow.className = "chart-tooltip-marker";
        const dot = document.createElement("span");
        dot.className = "chart-tooltip-swatch";
        dot.style.background = markerColorFor(mk.kind);
        const txt = document.createElement("span");
        txt.textContent = `${markerKindLabel(mk.kind)}: ${mk.label}`;
        mkRow.append(dot, txt);
        mkBox.append(mkRow);
      }
      tooltip.append(mkBox);
    }

    // Unhide first so offsetWidth reflects real rendered width, then clamp strictly inside stage bounds
    tooltip.hidden = false;
    const stageW = stage.clientWidth || width;
    const tipW = tooltip.offsetWidth || 190;
    const anchorX = (x / width) * stageW;
    const maxLeft = Math.max(4, stageW - tipW - 4);
    const clampedLeft = Math.max(4, Math.min(maxLeft, anchorX - tipW / 2));
    tooltip.style.left = `${Math.round(clampedLeft)}px`;

    _activeChart = { stage, hide: hideTooltip };
  };

  // Interactive hit columns per date that has data or a timeline event marker
  const plotW = width - padL - padR;
  const colW = dates.length <= 1 ? plotW : plotW / (dates.length - 1);
  const hitLayer = svgEl("g", { class: "chart-hit-layer" });
  const hitNodes = [];
  let lastPointerType = "";

  for (let idx = 0; idx < dates.length; idx += 1) {
    const rows = buildRowsForIdx(idx);
    const dayMarkers = markersByDate.get(dates[idx]) || [];
    if (!rows.length && !dayMarkers.length) continue;

    const x = xForIdx(idx);
    const half = Math.max(7, Math.min(22, colW / 2));
    const rectX = Math.max(padL - 4, x - half);
    const rectW = Math.min(width - padR + 4 - rectX, half * 2);

    const ariaParts = [prettyDate(dates[idx])];
    for (const r of rows) ariaParts.push(`${r.label} ${r.text}`);
    for (const mk of dayMarkers) ariaParts.push(`${markerKindLabel(mk.kind)}: ${mk.label}`);

    const hit = svgEl("rect", {
      x: rectX.toFixed(1),
      y: (padT - 4).toFixed(1),
      width: Math.max(10, rectW).toFixed(1),
      height: (height - padT - padB + 8).toFixed(1),
      class: "chart-hit-col",
      tabindex: "0",
      role: "button",
      "aria-label": ariaParts.join(", "),
    });

    const nodePos = hitNodes.length;
    hitNodes.push(hit);

    hit.addEventListener("pointerdown", (ev) => {
      lastPointerType = ev.pointerType || "";
    });
    hit.addEventListener("pointerenter", (ev) => {
      if (ev.pointerType === "mouse" && pinnedIdx === -1) {
        showTooltipFor(idx, { pin: false });
      }
    });
    hit.addEventListener("focus", () => {
      if (lastPointerType === "touch") return;
      showTooltipFor(idx, { pin: false });
    });
    hit.addEventListener("click", (ev) => {
      ev.stopPropagation();
      if (pinnedIdx === idx) {
        hideTooltip();
      } else {
        showTooltipFor(idx, { pin: true });
      }
    });
    hit.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" || ev.key === " ") {
        ev.preventDefault();
        if (pinnedIdx === idx) hideTooltip();
        else showTooltipFor(idx, { pin: true });
      } else if (ev.key === "Escape") {
        ev.preventDefault();
        hideTooltip();
      } else if (ev.key === "ArrowRight" && nodePos + 1 < hitNodes.length) {
        ev.preventDefault();
        hitNodes[nodePos + 1].focus();
      } else if (ev.key === "ArrowLeft" && nodePos > 0) {
        ev.preventDefault();
        hitNodes[nodePos - 1].focus();
      }
    });

    hitLayer.append(hit);
  }
  svg.append(hitLayer);

  stage.addEventListener("pointerleave", (ev) => {
    if (ev.pointerType === "mouse" && pinnedIdx === -1) {
      hideTooltip();
    }
  });
  stage.addEventListener("focusout", (ev) => {
    if (!stage.contains(ev.relatedTarget) && pinnedIdx === -1) {
      hideTooltip();
    }
  });
  svg.addEventListener("click", () => {
    hideTooltip();
  });

  if (_activeChart && container.contains(_activeChart.stage)) {
    _activeChart.hide();
  }
  stage.append(svg, tooltip);
  container.replaceChildren(stage);
}

export function renderLineChart(container, series, config) {
  const {
    lines = [],
    markers = [],
    targetLine = null,
    unit = "",
    emptyText = "Not enough data yet.",
    height = 210,
    yMin = null,
    yMax = null,
    rightYMin = null,
    rightYMax = null,
  } = config;

  const dates = series.map((d) => d.date);
  const leftVals = [];
  const rightVals = [];
  for (const ln of lines) {
    const bucket = ln.axis === "right" ? rightVals : leftVals;
    for (const d of series) {
      const v = d[ln.key];
      if (v !== null && v !== undefined && !Number.isNaN(Number(v))) {
        bucket.push(Number(v));
      }
    }
  }
  const hasLeft = leftVals.length > 0;
  const hasRight = rightVals.length > 0;
  if (!hasLeft && !hasRight) {
    renderEmpty(container, emptyText);
    return;
  }

  // If only right-axis lines have data, promote them to the primary left axis cleanly
  const useDualAxis = hasLeft && hasRight;
  const primaryVals = hasLeft ? [...leftVals] : [...rightVals];
  if (hasLeft && targetLine !== null && targetLine !== undefined) {
    primaryVals.push(Number(targetLine));
  }

  const computeBounds = (vals, fixedMin, fixedMax) => {
    let lo = fixedMin !== null && fixedMin !== undefined ? Number(fixedMin) : Math.min(...vals);
    let hi = fixedMax !== null && fixedMax !== undefined ? Number(fixedMax) : Math.max(...vals);
    if (lo === hi) {
      lo -= 2;
      hi += 2;
    } else if (fixedMin === null && fixedMax === null) {
      const pad = (hi - lo) * 0.14;
      lo -= pad;
      hi += pad;
    }
    return [lo, hi];
  };

  const [minV, maxV] = computeBounds(
    primaryVals,
    hasLeft ? yMin : rightYMin,
    hasLeft ? yMax : rightYMax,
  );
  const [rMinV, rMaxV] = useDualAxis ? computeBounds(rightVals, rightYMin, rightYMax) : [minV, maxV];

  const width = 560;
  const padL = 44;
  const padR = useDualAxis ? 34 : 16;
  const padT = 16;
  const padB = 28;
  const plotW = width - padL - padR;
  const plotH = height - padT - padB;

  const xForIdx = (i) => padL + (dates.length <= 1 ? plotW / 2 : (i / (dates.length - 1)) * plotW);
  const yForLeft = (v) => padT + plotH - ((v - minV) / (maxV - minV)) * plotH;
  const yForRight = (v) => padT + plotH - ((v - rMinV) / (rMaxV - rMinV)) * plotH;

  const svg = svgEl("svg", {
    viewBox: `0 0 ${width} ${height}`,
    class: "chart-svg",
    role: "img",
    "aria-label": config.ariaLabel || "Trend chart",
  });

  // Grid lines (use exact 5 integer ticks for 1-5 rating scales, else 4 ticks)
  const leftUnit = hasLeft ? unit : (lines.find((l) => l.axis === "right")?.unit || unit);
  const isLeftOneToFive = minV === 1 && maxV === 5;
  const isRightOneToFive = useDualAxis && rMinV === 1 && rMaxV === 5;
  const tickSteps = isLeftOneToFive || isRightOneToFive ? 4 : 3;
  const leftDecimals = isLeftOneToFive ? 0 : leftUnit === "hrs" || leftUnit === "/5" ? 1 : 0;
  const rightLine = lines.find((l) => l.axis === "right");
  const rightDecimals = isRightOneToFive ? 0 : rightLine?.unit === "/5" || rightLine?.unit === "hrs" ? 1 : 0;

  for (let t = 0; t <= tickSteps; t += 1) {
    const frac = t / tickSteps;
    const val = minV + (maxV - minV) * (1 - frac);
    const y = padT + plotH * frac;
    svg.append(
      svgEl("line", {
        x1: padL,
        x2: width - padR,
        y1: y,
        y2: y,
        stroke: "var(--border)",
        "stroke-width": 1,
        opacity: "0.7",
      }),
    );
    svg.append(
      svgEl(
        "text",
        { x: padL - 6, y: y + 4, "text-anchor": "end", class: "chart-tick" },
        `${Number(val.toFixed(leftDecimals))}`,
      ),
    );
    if (useDualAxis) {
      const rVal = rMinV + (rMaxV - rMinV) * (1 - frac);
      svg.append(
        svgEl(
          "text",
          {
            x: width - padR + 6,
            y: y + 4,
            "text-anchor": "start",
            class: "chart-tick",
            fill: rightLine?.color || "var(--purple)",
          },
          `${Number(rVal.toFixed(rightDecimals))}`,
        ),
      );
    }
  }

  // Optional target line (drawn cleanly, with label rendered AFTER series lines so a surface halo keeps it legible)
  let targetLabelEl = null;
  if (hasLeft && targetLine !== null && targetLine !== undefined) {
    const ty = yForLeft(Number(targetLine));
    svg.append(
      svgEl("line", {
        x1: padL,
        x2: width - padR,
        y1: ty,
        y2: ty,
        stroke: "var(--ok)",
        "stroke-width": 1.2,
        "stroke-dasharray": "5 4",
        opacity: "0.85",
      }),
    );
    targetLabelEl = svgEl(
      "text",
      { x: width - padR - 2, y: Math.max(padT + 9, ty - 5), "text-anchor": "end", class: "chart-tick chart-goal-label", fill: "var(--ok)" },
      `Goal ${formatChartVal(targetLine, unit)}`,
    );
  }

  const markersByDate = indexMarkersByDate(markers);
  drawMarkers(svg, dates, markersByDate, xForIdx, padT, plotH);

  // Series lines & points
  for (const ln of lines) {
    const yFn = useDualAxis && ln.axis === "right" ? yForRight : yForLeft;
    const pts = [];
    for (let i = 0; i < series.length; i += 1) {
      const raw = series[i][ln.key];
      if (raw === null || raw === undefined || Number.isNaN(Number(raw))) continue;
      pts.push({ i, x: xForIdx(i), y: yFn(Number(raw)), val: Number(raw), date: series[i].date });
    }
    if (pts.length >= 2) {
      const dPath = pts.map((p, idx) => `${idx === 0 ? "M" : "L"}${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
      svg.append(
        svgEl("path", {
          d: dPath,
          fill: "none",
          stroke: ln.color,
          "stroke-width": ln.width || 2.2,
          "stroke-dasharray": ln.dashed ? "4 3" : "",
          "stroke-linecap": "round",
          "stroke-linejoin": "round",
        }),
      );
    }
    if (!ln.hidePoints) {
      for (const p of pts) {
        svg.append(
          svgEl("circle", {
            cx: p.x.toFixed(1),
            cy: p.y.toFixed(1),
            r: ln.pointRadius || 3.2,
            fill: ln.color,
            stroke: "var(--surface)",
            "stroke-width": 1.2,
          }),
        );
      }
    }
  }

  if (targetLabelEl) svg.append(targetLabelEl);

  // X-axis date ticks (~5 labels)
  const tickCount = Math.min(5, dates.length);
  for (let k = 0; k < tickCount; k += 1) {
    const idx = tickCount === 1 ? 0 : Math.round((k * (dates.length - 1)) / (tickCount - 1));
    svg.append(
      svgEl(
        "text",
        { x: xForIdx(idx), y: height - 6, "text-anchor": "middle", class: "chart-tick" },
        shortDate(dates[idx]),
      ),
    );
  }

  attachInteractiveStage({
    container,
    svg,
    width,
    height,
    padL,
    padR,
    padT,
    padB,
    dates,
    xForIdx,
    markersByDate,
    targetLine: hasLeft ? targetLine : null,
    unit,
    buildRowsForIdx: (idx) => {
      const pt = series[idx];
      const rows = [];
      for (const ln of lines) {
        const raw = pt?.[ln.key];
        if (raw === null || raw === undefined || Number.isNaN(Number(raw))) continue;
        rows.push({
          label: ln.label,
          color: ln.color,
          text: formatChartVal(raw, ln.unit !== undefined ? ln.unit : unit),
        });
      }
      return rows;
    },
  });
}

export function renderBarChart(container, series, config) {
  const {
    key,
    label = "",
    color = "var(--accent)",
    markers = [],
    targetLine = null,
    unit = "",
    emptyText = "Not enough data yet.",
    height = 210,
  } = config;

  const vals = series.map((d) => Number(d[key] || 0));
  if (!vals.some((v) => v > 0)) {
    renderEmpty(container, emptyText);
    return;
  }

  const maxV = niceBarMax(Math.max(...vals, targetLine || 0, 1));
  const dates = series.map((d) => d.date);
  const width = 560;
  const padL = 44;
  const padR = 16;
  const padT = 16;
  const padB = 28;
  const plotW = width - padL - padR;
  const plotH = height - padT - padB;
  const slotW = plotW / Math.max(1, series.length);
  const barW = Math.max(3, Math.min(20, slotW * 0.68));

  const xForIdx = (i) => padL + slotW * i + slotW / 2;
  const yForVal = (v) => padT + plotH - (v / maxV) * plotH;

  const svg = svgEl("svg", {
    viewBox: `0 0 ${width} ${height}`,
    class: "chart-svg",
    role: "img",
    "aria-label": config.ariaLabel || "Bar chart",
  });

  for (let t = 0; t <= 3; t += 1) {
    const frac = t / 3;
    const val = maxV * (1 - frac);
    const y = padT + plotH * frac;
    svg.append(
      svgEl("line", {
        x1: padL,
        x2: width - padR,
        y1: y,
        y2: y,
        stroke: "var(--border)",
        "stroke-width": 1,
        opacity: "0.7",
      }),
    );
    svg.append(
      svgEl(
        "text",
        { x: padL - 6, y: y + 4, "text-anchor": "end", class: "chart-tick" },
        `${Math.round(val)}`,
      ),
    );
  }

  if (targetLine !== null && targetLine !== undefined) {
    const ty = yForVal(Number(targetLine));
    svg.append(
      svgEl("line", {
        x1: padL,
        x2: width - padR,
        y1: ty,
        y2: ty,
        stroke: "var(--ok)",
        "stroke-width": 1.2,
        "stroke-dasharray": "5 4",
      }),
    );
  }

  const markersByDate = indexMarkersByDate(markers);
  drawMarkers(svg, dates, markersByDate, xForIdx, padT, plotH);

  for (let i = 0; i < series.length; i += 1) {
    const v = Number(series[i][key] || 0);
    if (v <= 0) continue;
    const h = Math.max(2, (v / maxV) * plotH);
    const x = xForIdx(i) - barW / 2;
    const y = padT + plotH - h;
    svg.append(
      svgEl("rect", {
        x: x.toFixed(1),
        y: y.toFixed(1),
        width: barW.toFixed(1),
        height: h.toFixed(1),
        rx: 3,
        fill: color,
        opacity: "0.88",
      }),
    );
  }

  const tickCount = Math.min(5, dates.length);
  for (let k = 0; k < tickCount; k += 1) {
    const idx = tickCount === 1 ? 0 : Math.round((k * (dates.length - 1)) / (tickCount - 1));
    svg.append(
      svgEl(
        "text",
        { x: xForIdx(idx), y: height - 6, "text-anchor": "middle", class: "chart-tick" },
        shortDate(dates[idx]),
      ),
    );
  }

  attachInteractiveStage({
    container,
    svg,
    width,
    height,
    padL,
    padR,
    padT,
    padB,
    dates,
    xForIdx,
    markersByDate,
    targetLine,
    unit,
    buildRowsForIdx: (idx) => {
      const v = Number(series[idx]?.[key] || 0);
      if (v <= 0) return [];
      return [{ label: label || "Value", color, text: formatChartVal(v, unit) }];
    },
  });
}

export function renderMiniSparkline(
  points,
  {
    refLow = null,
    refHigh = null,
    width = 86,
    height = 24,
    color = "var(--accent)",
    dotColor = "",
    ariaLabel = "Biomarker trend",
  } = {},
) {
  const clean = (points || [])
    .filter((p) => p && p.value !== null && p.value !== undefined && !Number.isNaN(Number(p.value)))
    .map((p) => ({ date: String(p.date || ""), value: Number(p.value) }));
  if (clean.length < 2) return null;

  const vals = clean.map((p) => p.value);
  const allVals = [...vals];
  const hasLow = refLow !== null && refLow !== undefined && refLow !== "" && !Number.isNaN(Number(refLow));
  const hasHigh = refHigh !== null && refHigh !== undefined && refHigh !== "" && !Number.isNaN(Number(refHigh));
  if (hasLow) allVals.push(Number(refLow));
  if (hasHigh) allVals.push(Number(refHigh));

  let minV = Math.min(...allVals);
  let maxV = Math.max(...allVals);
  if (minV === maxV) {
    minV -= 1;
    maxV += 1;
  } else {
    const pad = (maxV - minV) * 0.14;
    minV -= pad;
    maxV += pad;
  }

  const padX = 4;
  const padY = 4;
  const plotW = width - padX * 2;
  const plotH = height - padY * 2;
  const xAt = (i) => padX + (clean.length <= 1 ? plotW / 2 : (i / (clean.length - 1)) * plotW);
  const yAt = (v) => padY + plotH - ((v - minV) / (maxV - minV)) * plotH;

  const svg = svgEl("svg", {
    viewBox: `0 0 ${width} ${height}`,
    width,
    height,
    class: "lab-sparkline-svg",
    role: "img",
    "aria-label": ariaLabel,
  });

  if (hasLow || hasHigh) {
    const bandTop = hasHigh ? Math.max(padY, Math.min(padY + plotH, yAt(Number(refHigh)))) : padY;
    const bandBot = hasLow ? Math.max(padY, Math.min(padY + plotH, yAt(Number(refLow)))) : padY + plotH;
    const bandH = Math.max(1.5, bandBot - bandTop);
    svg.append(
      svgEl("rect", {
        x: padX,
        y: bandTop.toFixed(1),
        width: plotW,
        height: bandH.toFixed(1),
        rx: 2,
        fill: "var(--ok)",
        opacity: "0.14",
      }),
    );
  }

  const dPath = clean
    .map((p, idx) => `${idx === 0 ? "M" : "L"}${xAt(idx).toFixed(1)},${yAt(p.value).toFixed(1)}`)
    .join(" ");
  svg.append(
    svgEl("path", {
      d: dPath,
      fill: "none",
      stroke: color,
      "stroke-width": 1.65,
      "stroke-linecap": "round",
      "stroke-linejoin": "round",
    }),
  );

  for (let i = 0; i < clean.length; i += 1) {
    const isLast = i === clean.length - 1;
    svg.append(
      svgEl("circle", {
        cx: xAt(i).toFixed(1),
        cy: yAt(clean[i].value).toFixed(1),
        r: isLast ? 2.9 : 1.7,
        fill: isLast ? dotColor || color : color,
        stroke: isLast ? "var(--surface)" : "none",
        "stroke-width": isLast ? 1 : 0,
      }),
    );
  }

  return svg;
}
