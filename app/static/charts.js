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

export function fmtPct(value, signed = false, digits = 1) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
  const num = Number(value);
  const s = `${Math.abs(num).toFixed(digits)}%`;
  if (num < 0) return `-${s}`;
  if (signed && num > 0) return `+${s}`;
  return s;
}

/**
 * Target vs Actual horizontal allocation & drift chart (supports both flat and nested parent/child buckets).
 */
export function renderAllocationBars(container, allocations) {
  container.replaceChildren();
  if (!allocations || !allocations.length) {
    const empty = document.createElement("p");
    empty.className = "muted";
    empty.textContent = "No target buckets configured yet.";
    container.append(empty);
    return;
  }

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
    driftPill.className = `pill ${
      b.status === "overweight" ? "pill-warm" : b.status === "underweight" ? "pill-info" : "pill-ok"
    }`;
    driftPill.textContent = `${fmtPct(b.drift_pct, true)} (${fmtUsd(b.drift_usd, true)})`;
    right.append(actualSpan, targetSpan, driftPill);

    head.append(left, right);

    const track = document.createElement("div");
    track.className = "alloc-bar-track";
    track.setAttribute("role", "img");
    track.setAttribute(
      "aria-label",
      `${b.name}: actual ${b.actual_pct}% versus target ${b.target_pct}%, drift ${fmtPct(b.drift_pct, true)}`,
    );

    const fill = document.createElement("div");
    fill.className = "alloc-bar-fill";
    fill.style.width = `${Math.min(100, (Number(b.actual_pct || 0) / scaleMax) * 100)}%`;
    fill.style.background = b.color || "var(--accent)";

    const marker = document.createElement("div");
    marker.className = "alloc-target-marker";
    marker.style.left = `${Math.min(100, (Number(b.target_pct || 0) / scaleMax) * 100)}%`;
    marker.title = `Target: ${b.target_pct}%`;

    track.append(fill, marker);
    row.append(head, track);
    list.append(row);
  }

  container.append(list);
}

/**
 * Native SVG Donut Chart for actual allocation.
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

  let offset = 0;
  for (const b of nonZero) {
    const frac = totalUsd > 0 ? Number(b.actual_usd) / totalUsd : 0;
    const dash = Math.max(0, frac * circ);
    const seg = svgEl("circle", {
      cx,
      cy,
      r,
      fill: "none",
      stroke: b.color || "#1c6b5e",
      "stroke-width": stroke,
      "stroke-dasharray": `${dash} ${circ - dash}`,
      "stroke-dashoffset": `${-offset}`,
      transform: `rotate(-90 ${cx} ${cy})`,
    });
    const titleEl = svgEl("title", {}, `${b.name}: ${fmtPct(b.actual_pct)} (${fmtUsd(b.actual_usd)})`);
    seg.append(titleEl);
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
    legend.append(li);
  }

  wrap.append(svg, legend);
  container.append(wrap);
}

/**
 * Stacked horizontal tax-bucket breakdown bar.
 */
export function renderTaxBucketsBar(container, taxBuckets) {
  container.replaceChildren();
  const colors = {
    taxable: "#b8651f",
    tax_deferred: "#2f7da3",
    tax_free: "#1c6b5e",
  };
  const bar = document.createElement("div");
  bar.className = "stacked-bar";
  for (const tb of taxBuckets || []) {
    if (Number(tb.pct || 0) <= 0) continue;
    const seg = document.createElement("div");
    seg.className = "stacked-seg";
    seg.style.width = `${tb.pct}%`;
    seg.style.background = colors[tb.key] || "var(--accent)";
    seg.title = `${tb.label}: ${fmtUsd(tb.value_usd)} (${fmtPct(tb.pct)})`;
    bar.append(seg);
  }
  const rows = document.createElement("div");
  rows.className = "tax-legend-grid";
  for (const tb of taxBuckets || []) {
    const card = document.createElement("div");
    card.className = "tax-legend-item";
    const head = document.createElement("div");
    head.className = "row-inline";
    const sw = document.createElement("span");
    sw.className = "swatch";
    sw.style.background = colors[tb.key] || "var(--accent)";
    const lbl = document.createElement("span");
    lbl.textContent = tb.label;
    head.append(sw, lbl);
    const num = document.createElement("div");
    num.className = "num strong";
    num.textContent = `${fmtUsd(tb.value_usd)} (${fmtPct(tb.pct)})`;
    card.append(head, num);
    rows.append(card);
  }
  container.append(bar, rows);
}

/**
 * Native SVG snapshot net-worth timeline chart.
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
    const dot = svgEl("circle", {
      cx: c.x,
      cy: c.y,
      r: "4.5",
      fill: "var(--surface)",
      stroke: "var(--accent)",
      "stroke-width": "2.5",
    });
    dot.append(svgEl("title", {}, `${c.pt.date}: ${fmtUsd(c.pt.total_value_usd)}`));
    svg.append(dot);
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
