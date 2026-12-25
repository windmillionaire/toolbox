const SVG_NS = "http://www.w3.org/2000/svg";

let _lastPointerType = "mouse";
if (typeof window !== "undefined") {
  window.addEventListener("pointerdown", (e) => {
    _lastPointerType = e.pointerType || "mouse";
  }, { passive: true });
}

function svgEl(tag, attrs = {}, text = "") {
  const el = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v !== undefined && v !== null) el.setAttribute(k, String(v));
  }
  if (text) el.textContent = text;
  return el;
}

export function fmtUsd(n, digits = 0) {
  const num = Number(n || 0);
  const abs = Math.abs(num);
  const s = abs.toLocaleString("en-US", {
    style: "currency",
    currency: "USD",
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
  return num < 0 ? `-${s}` : s;
}

export function fmtCompactUsd(n) {
  const num = Number(n || 0);
  const abs = Math.abs(num);
  const sign = num < 0 ? "-" : "";
  if (abs >= 1_000_000) return `${sign}$${(abs / 1_000_000).toFixed(2)}M`;
  if (abs >= 10_000) return `${sign}$${Math.round(abs / 1_000)}k`;
  if (abs >= 1_000) return `${sign}$${(abs / 1_000).toFixed(1)}k`;
  return fmtUsd(num, 0);
}

function attachChartTooltip(container) {
  container.style.position = "relative";
  const tip = document.createElement("div");
  tip.className = "chart-tooltip";
  tip.hidden = true;
  container.append(tip);

  let hideTimer = null;
  let pinnedTarget = null;

  const cancelHide = () => {
    if (hideTimer) {
      clearTimeout(hideTimer);
      hideTimer = null;
    }
  };
  const scheduleHide = () => {
    cancelHide();
    hideTimer = setTimeout(() => {
      if (!pinnedTarget) tip.hidden = true;
    }, 180);
  };
  tip.addEventListener("pointerenter", cancelHide);
  tip.addEventListener("pointerleave", scheduleHide);

  const showFor = (target, lines) => {
    cancelHide();
    tip.replaceChildren();
    lines.forEach((line, idx) => {
      const div = document.createElement("div");
      if (idx === 0) div.className = "strong";
      div.textContent = line;
      tip.append(div);
    });
    tip.hidden = false;
    const cRect = container.getBoundingClientRect();
    const tRect = target.getBoundingClientRect();
    const tipW = tip.offsetWidth || 160;
    const tipH = tip.offsetHeight || 48;
    const cx = tRect.left - cRect.left + tRect.width / 2;
    const left = Math.max(6, Math.min(cRect.width - tipW - 6, cx - tipW / 2));
    const top = Math.max(6, tRect.top - cRect.top - tipH - 8);
    tip.style.left = `${Math.round(left)}px`;
    tip.style.top = `${Math.round(top)}px`;
  };

  return {
    bind(el, lines) {
      el.classList.add("chart-interactive");
      el.setAttribute("tabindex", "0");
      el.addEventListener("pointerenter", (e) => {
        if (e.pointerType === "touch") return;
        showFor(el, lines);
      });
      el.addEventListener("pointerleave", scheduleHide);
      el.addEventListener("focus", () => {
        if (_lastPointerType === "touch") return;
        showFor(el, lines);
      });
      el.addEventListener("blur", scheduleHide);
      el.addEventListener("click", (e) => {
        e.stopPropagation();
        if (pinnedTarget === el && !tip.hidden) {
          pinnedTarget = null;
          tip.hidden = true;
        } else {
          pinnedTarget = el;
          showFor(el, lines);
        }
      });
    },
    dismiss() {
      pinnedTarget = null;
      tip.hidden = true;
    },
  };
}

/**
 * Interactive SVG Horizontal Bracket Stacking Bar (Federal Ordinary + LTCG + SALT Cliff Marker)
 */
export function renderBracketStackChart(container, computation) {
  container.replaceChildren();
  const fed = computation?.federal;
  const ded = computation?.deductions;
  const inc = computation?.income;
  if (!fed || !inc || inc.fed_agi_usd <= 0) {
    const empty = document.createElement("p");
    empty.className = "muted";
    empty.textContent = "Add income items or load sample data to visualize your federal bracket stack and SALT phase-down cliff.";
    container.append(empty);
    return;
  }

  const tooltip = attachChartTooltip(container);
  const slices = [];
  const ordPalette = ["#1e4e79", "#2c679c", "#3b82b8", "#4f94c4", "#9e5210", "#b33a49", "#96233a"];
  (fed.ordinary_slices || []).forEach((s, idx) => {
    if (s.taxable_usd > 0) {
      slices.push({
        label: `Ordinary ${(s.rate * 100).toFixed(0)}%`,
        amount: s.taxable_usd,
        tax: s.tax_usd,
        color: ordPalette[idx % ordPalette.length],
        kind: "ordinary",
      });
    }
  });
  const ltcgPalette = { 0: "#1b6e3c", 0.15: "#11645c", 0.2: "#7d2e5c" };
  (fed.ltcg_slices || []).forEach((s) => {
    if (s.taxable_usd > 0) {
      slices.push({
        label: `LTCG / Qual Div ${(s.rate * 100).toFixed(0)}%`,
        amount: s.taxable_usd,
        tax: s.tax_usd,
        color: ltcgPalette[s.rate] || "#7d2e5c",
        kind: "ltcg",
      });
    }
  });

  const totalTaxable = Math.max(1, fed.taxable_income_usd);
  const saltCliff = ded?.salt_phaseout_start_usd || 505000;
  const maxAxis = Math.max(totalTaxable, inc.fed_agi_usd, saltCliff * 1.06);

  const W = 680;
  const H = 128;
  const padL = 12;
  const padR = 24;
  const barW = W - padL - padR;
  const barY = 38;
  const barH = 34;

  const svg = svgEl("svg", {
    viewBox: `0 0 ${W} ${H}`,
    class: "flow-svg",
    role: "img",
    "aria-label": "Federal ordinary and long-term capital gains tax bracket stack",
  });

  // Track background
  svg.append(
    svgEl("rect", {
      x: padL,
      y: barY,
      width: barW,
      height: barH,
      rx: 7,
      fill: "var(--surface-2)",
      stroke: "var(--border)",
    }),
  );

  let xCursor = padL;
  for (const sl of slices) {
    const w = Math.max(4, (sl.amount / maxAxis) * barW);
    const rect = svgEl("rect", {
      x: xCursor.toFixed(1),
      y: barY,
      width: w.toFixed(1),
      height: barH,
      rx: 3,
      fill: sl.color,
      stroke: "var(--surface)",
      "stroke-width": 1.2,
    });
    tooltip.bind(rect, [
      sl.label,
      `Taxable slice: ${fmtUsd(sl.amount)}`,
      `Federal tax: ${fmtUsd(sl.tax)}`,
    ]);
    svg.append(rect);
    if (w >= 42) {
      svg.append(
        svgEl(
          "text",
          {
            x: (xCursor + w / 2).toFixed(1),
            y: barY + 21,
            "text-anchor": "middle",
            fill: "#ffffff",
            "font-size": 10.5,
            "font-weight": 600,
            "pointer-events": "none",
          },
          sl.label.replace("Ordinary ", "").replace("LTCG / Qual Div ", "CG "),
        ),
      );
    }
    xCursor += w;
  }

  // SALT Phase-Down Cliff Marker ($505k MAGI)
  const cliffX = padL + (saltCliff / maxAxis) * barW;
  svg.append(
    svgEl("line", {
      x1: cliffX.toFixed(1),
      y1: 20,
      x2: cliffX.toFixed(1),
      y2: barY + barH + 14,
      stroke: "var(--warm)",
      "stroke-width": 1.75,
      "stroke-dasharray": "4 3",
    }),
  );
  const cliffAnchor = cliffX > W - 150 ? "end" : "middle";
  const cliffText = svgEl(
    "text",
    {
      x: (cliffX + (cliffAnchor === "end" ? -4 : 0)).toFixed(1),
      y: 14,
      "text-anchor": cliffAnchor,
      fill: "var(--warm)",
      "font-size": 10.5,
      "font-weight": 700,
    },
    `SALT Phase-Down ${fmtCompactUsd(saltCliff)} MAGI`,
  );
  svg.append(cliffText);

  // NIIT Threshold Marker ($200k Single / $250k MFJ)
  const niitX = padL + (fed.niit_threshold_usd / maxAxis) * barW;
  svg.append(
    svgEl("line", {
      x1: niitX.toFixed(1),
      y1: barY - 6,
      x2: niitX.toFixed(1),
      y2: barY + barH + 16,
      stroke: "var(--muted)",
      "stroke-width": 1.25,
      "stroke-dasharray": "3 3",
    }),
  );
  svg.append(
    svgEl(
      "text",
      {
        x: niitX.toFixed(1),
        y: barY + barH + 30,
        "text-anchor": niitX < 90 ? "start" : "middle",
        class: "chart-axis",
      },
      `NIIT 3.8% (${fmtCompactUsd(fed.niit_threshold_usd)})`,
    ),
  );

  // Axis endpoints
  svg.append(svgEl("text", { x: padL, y: barY + barH + 30, class: "chart-axis" }, "$0"));
  svg.append(
    svgEl(
      "text",
      { x: W - padR, y: barY + barH + 30, "text-anchor": "end", class: "chart-axis" },
      `Taxable ${fmtCompactUsd(totalTaxable)} / AGI ${fmtCompactUsd(inc.fed_agi_usd)}`,
    ),
  );

  container.append(svg);

  // Compact Legend
  const legend = document.createElement("div");
  legend.className = "chart-legend";
  for (const sl of slices) {
    const item = document.createElement("span");
    item.className = "swatch-label";
    const sw = document.createElement("span");
    sw.className = "swatch";
    sw.style.background = sl.color;
    const lbl = document.createElement("span");
    lbl.textContent = `${sl.label} (${fmtCompactUsd(sl.amount)})`;
    item.append(sw, lbl);
    legend.append(item);
  }
  container.append(legend);
}

/**
 * Interactive SVG Donut: Total Tax Breakdown (Federal / CA / NY State / NYC / NYC Pied-a-Terre)
 */
export function renderTaxBreakdownDonut(container, computation) {
  container.replaceChildren();
  const fed = computation?.federal;
  const ca = computation?.california;
  const ny = computation?.new_york;
  const pied = ny?.pied_a_terre;
  const grand = computation?.summary?.grand_total_tax_incl_pied_usd || 0;

  if (!fed || grand <= 0) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "No projected tax liability yet.";
    container.append(p);
    return;
  }

  const slices = [
    { label: "Federal Income + NIIT", value: fed.total_tax_usd, color: "#1e4e79" },
    { label: "California State", value: ca.total_tax_usd, color: "#9e5210" },
    { label: "New York State", value: ny.state_tax_usd, color: "#11645c" },
    { label: "NYC Resident Tax", value: ny.nyc_tax_usd, color: "#7d2e5c" },
    { label: "NYC Non-Primary Surcharge", value: pied?.calendar_year_owed_usd || 0, color: "#96233a" },
  ].filter((s) => s.value > 0);

  const tooltip = attachChartTooltip(container);
  const wrap = document.createElement("div");
  wrap.className = "donut-wrap";

  const svg = svgEl("svg", {
    viewBox: "0 0 180 180",
    class: "donut-svg",
    role: "img",
    "aria-label": "Tax breakdown by jurisdiction",
  });

  const cx = 90;
  const cy = 90;
  const r = 64;
  const circ = 2 * Math.PI * r;
  let offset = 0;

  for (const s of slices) {
    const frac = s.value / grand;
    const len = frac * circ;
    const circle = svgEl("circle", {
      cx,
      cy,
      r,
      fill: "none",
      stroke: s.color,
      "stroke-width": 22,
      "stroke-dasharray": `${Math.max(0.5, len - 1.5).toFixed(2)} ${circ.toFixed(2)}`,
      "stroke-dashoffset": (-offset).toFixed(2),
      transform: `rotate(-90 ${cx} ${cy})`,
    });
    tooltip.bind(circle, [
      s.label,
      `${fmtUsd(s.value)} (${(frac * 100).toFixed(1)}%)`,
    ]);
    svg.append(circle);
    offset += len;
  }

  svg.append(
    svgEl("text", { x: cx, y: cy - 3, "text-anchor": "middle", class: "donut-total num" }, fmtCompactUsd(grand)),
  );
  svg.append(
    svgEl("text", { x: cx, y: cy + 16, "text-anchor": "middle", class: "donut-sub" }, "Est. Total Tax"),
  );

  const list = document.createElement("ul");
  list.className = "donut-legend";
  for (const s of slices) {
    const li = document.createElement("li");
    const left = document.createElement("span");
    left.className = "swatch-label";
    const sw = document.createElement("span");
    sw.className = "swatch";
    sw.style.background = s.color;
    const lbl = document.createElement("span");
    lbl.textContent = s.label;
    left.append(sw, lbl);

    const right = document.createElement("span");
    right.className = "num strong";
    right.textContent = fmtUsd(s.value);
    li.append(left, right);
    list.append(li);
  }

  wrap.append(svg, list);
  container.append(wrap);
}

/**
 * DAF Bunching Strategy Bar Chart (Annual Cash vs. Bunch in CA vs. Bunch in NYC)
 */
export function renderBunchingChart(container, bunching) {
  container.replaceChildren();
  const strats = bunching?.strategies || [];
  if (!strats.length) return;

  const maxVal = Math.max(1000, ...strats.map((s) => s.total_tax_benefit_usd));
  const list = document.createElement("div");
  list.className = "cause-bars";

  for (const st of strats) {
    const isBest = st.key === bunching.recommended_key;
    const row = document.createElement("div");
    row.className = "bunch-row";

    const head = document.createElement("div");
    head.className = "cause-bar-head";
    const left = document.createElement("div");
    left.className = "row-inline";
    const title = document.createElement("strong");
    title.textContent = st.label;
    left.append(title);
    if (isBest) {
      const badge = document.createElement("span");
      badge.className = "pill pill-ok";
      badge.textContent = "Best Value";
      left.append(badge);
    }

    const right = document.createElement("span");
    right.className = "num strong";
    right.textContent = `${fmtUsd(st.total_tax_benefit_usd)} total benefit`;
    head.append(left, right);

    const track = document.createElement("div");
    track.className = "cause-bar-track";
    const dedPct = Math.min(100, (st.deduction_tax_saved_usd / maxVal) * 100);
    const cgPct = Math.min(100 - dedPct, (st.cap_gains_tax_avoided_usd / maxVal) * 100);

    const dedBar = document.createElement("div");
    dedBar.className = "cause-bar-fill";
    dedBar.style.width = `${dedPct.toFixed(1)}%`;
    dedBar.style.background = isBest ? "var(--accent)" : "#4a6318";
    dedBar.style.display = "inline-block";
    dedBar.style.borderRadius = cgPct > 0 ? "6px 0 0 6px" : "6px";

    track.append(dedBar);
    if (cgPct > 0) {
      const cgBar = document.createElement("div");
      cgBar.className = "cause-bar-fill";
      cgBar.style.width = `${cgPct.toFixed(1)}%`;
      cgBar.style.background = "var(--ok)";
      cgBar.style.display = "inline-block";
      cgBar.style.borderRadius = "0 6px 6px 0";
      track.append(cgBar);
    }

    const sub = document.createElement("div");
    sub.className = "meta-inline";
    sub.textContent = `Deduction savings: ${fmtUsd(st.deduction_tax_saved_usd)} · Avoided LTCG: ${fmtUsd(st.cap_gains_tax_avoided_usd)} — ${st.notes}`;

    row.append(head, track, sub);
    list.append(row);
  }
  container.append(list);
}
