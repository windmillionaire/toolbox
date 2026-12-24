const SVG_NS = "http://www.w3.org/2000/svg";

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

function renderEmpty(container, msg) {
  container.replaceChildren();
  const p = document.createElement("p");
  p.className = "muted chart-empty";
  p.textContent = msg;
  container.append(p);
}

function drawMarkers(svg, dates, markers, xForIdx, padT, plotH) {
  if (!markers || !markers.length) return;
  const idxByDate = new Map(dates.map((d, i) => [d, i]));
  for (const mk of markers) {
    const idx = idxByDate.get(mk.date);
    if (idx === undefined) continue;
    const x = xForIdx(idx);
    const color =
      mk.kind === "playbook" ? "var(--ok)" : mk.kind === "med" ? "var(--purple)" : "var(--warm)";
    svg.append(
      svgEl("line", {
        x1: x,
        x2: x,
        y1: padT,
        y2: padT + plotH,
        stroke: color,
        "stroke-width": 1.4,
        "stroke-dasharray": "3 3",
        opacity: "0.75",
      }),
    );
    const dot = svgEl("circle", { cx: x, cy: padT + 4, r: 4, fill: color });
    dot.append(svgEl("title", {}, `${mk.date}: ${mk.label}`));
    svg.append(dot);
  }
}

export function renderLineChart(container, series, config) {
  const {
    lines = [],
    markers = [],
    targetLine = null,
    unit = "",
    emptyText = "Not enough data yet.",
    height = 210,
  } = config;

  const dates = series.map((d) => d.date);
  const allVals = [];
  for (const ln of lines) {
    for (const d of series) {
      const v = d[ln.key];
      if (v !== null && v !== undefined && !Number.isNaN(Number(v))) {
        allVals.push(Number(v));
      }
    }
  }
  if (!allVals.length) {
    renderEmpty(container, emptyText);
    return;
  }
  if (targetLine !== null && targetLine !== undefined) {
    allVals.push(Number(targetLine));
  }

  let minV = Math.min(...allVals);
  let maxV = Math.max(...allVals);
  if (minV === maxV) {
    minV -= 2;
    maxV += 2;
  } else {
    const pad = (maxV - minV) * 0.14;
    minV -= pad;
    maxV += pad;
  }

  const width = 560;
  const padL = 44;
  const padR = 16;
  const padT = 16;
  const padB = 28;
  const plotW = width - padL - padR;
  const plotH = height - padT - padB;

  const xForIdx = (i) => padL + (dates.length <= 1 ? plotW / 2 : (i / (dates.length - 1)) * plotW);
  const yForVal = (v) => padT + plotH - ((v - minV) / (maxV - minV)) * plotH;

  const svg = svgEl("svg", {
    viewBox: `0 0 ${width} ${height}`,
    class: "chart-svg",
    role: "img",
    "aria-label": config.ariaLabel || "Trend chart",
  });

  // Grid lines (4 horizontal ticks)
  for (let t = 0; t <= 3; t += 1) {
    const frac = t / 3;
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
        `${Number(val.toFixed(unit === "hrs" ? 1 : 0))}`,
      ),
    );
  }

  // Optional target line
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
        opacity: "0.85",
      }),
    );
    svg.append(
      svgEl(
        "text",
        { x: width - padR, y: ty - 4, "text-anchor": "end", class: "chart-tick", fill: "var(--ok)" },
        `Goal ${targetLine}${unit ? ` ${unit}` : ""}`,
      ),
    );
  }

  drawMarkers(svg, dates, markers, xForIdx, padT, plotH);

  // Series lines & points
  for (const ln of lines) {
    const pts = [];
    for (let i = 0; i < series.length; i += 1) {
      const raw = series[i][ln.key];
      if (raw === null || raw === undefined || Number.isNaN(Number(raw))) continue;
      pts.push({ i, x: xForIdx(i), y: yForVal(Number(raw)), val: Number(raw), date: series[i].date });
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
        const c = svgEl("circle", {
          cx: p.x.toFixed(1),
          cy: p.y.toFixed(1),
          r: ln.pointRadius || 3.2,
          fill: ln.color,
          stroke: "var(--surface)",
          "stroke-width": 1.2,
        });
        c.append(svgEl("title", {}, `${p.date} · ${ln.label}: ${p.val}${unit ? ` ${unit}` : ""}`));
        svg.append(c);
      }
    }
  }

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

  container.replaceChildren(svg);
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

  const maxV = Math.max(...vals, targetLine || 0, 1) * 1.12;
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

  drawMarkers(svg, dates, markers, xForIdx, padT, plotH);

  for (let i = 0; i < series.length; i += 1) {
    const v = Number(series[i][key] || 0);
    if (v <= 0) continue;
    const h = Math.max(2, (v / maxV) * plotH);
    const x = xForIdx(i) - barW / 2;
    const y = padT + plotH - h;
    const rect = svgEl("rect", {
      x: x.toFixed(1),
      y: y.toFixed(1),
      width: barW.toFixed(1),
      height: h.toFixed(1),
      rx: 3,
      fill: color,
      opacity: "0.88",
    });
    rect.append(svgEl("title", {}, `${series[i].date} · ${label}: ${v}${unit ? ` ${unit}` : ""}`));
    svg.append(rect);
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

  container.replaceChildren(svg);
}
