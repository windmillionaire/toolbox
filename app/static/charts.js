/* Lightweight, zero-dependency interactive SVG charts for Focus Lab. */
const SVG_NS = "http://www.w3.org/2000/svg";

function el(tag, attrs = {}, text = "") {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    node.setAttribute(k, String(v));
  }
  if (text) node.textContent = text;
  return node;
}

function shortDate(iso) {
  if (!iso || iso.length < 10) return "";
  const [, m, d] = iso.split("-");
  return `${Number(m)}/${Number(d)}`;
}

function prettyDate(iso) {
  if (!iso || iso.length < 10) return iso || "";
  const [y, m, d] = iso.split("-").map(Number);
  const dt = new Date(y, m - 1, d);
  if (Number.isNaN(dt.getTime())) return iso;
  return dt.toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" });
}

/**
 * Renders a calm, interactive Focus, Mood, and optional Energy trend SVG synced to
 * the selected timeframe window, with hover/tap/keyboard-focus tooltips and click-a-day navigation.
 */
export function renderTrendChart(
  container,
  fullSeries,
  windowDays = 30,
  { showEnergy = false, onSelectDate = null } = {},
) {
  container.replaceChildren();
  const all = fullSeries || [];
  const days = Math.max(7, Number(windowDays) || all.length || 14);
  const series = all.slice(-days);
  const hasAny = series.some(
    (d) => d.focus != null || d.mood != null || (showEnergy && d.energy != null),
  );
  if (!hasAny) {
    const empty = document.createElement("p");
    empty.className = "muted small-note";
    empty.textContent = `Log a couple days or quick moments to see your ${days}-day focus & mood curve here.`;
    container.append(empty);
    return;
  }

  const stage = document.createElement("div");
  stage.className = "chart-stage";

  const width = 620;
  const height = 192;
  const padL = 56;
  const padR = 16;
  const padT = 24;
  const padB = 30;
  const innerW = width - padL - padR;
  const innerH = height - padT - padB;

  const svg = el("svg", {
    viewBox: `0 0 ${width} ${height}`,
    class: "trend-svg",
    role: "img",
    "aria-label": `${series.length}-day focus, mood${showEnergy ? ", and energy" : ""} chart`,
  });

  const yFor = (val) => padT + innerH - ((val - 1) / 2) * innerH;
  const xFor = (idx) =>
    series.length <= 1 ? padL + innerW / 2 : padL + (idx / (series.length - 1)) * innerW;

  // Horizontal guide lines for 1, 2, 3
  const levelLabels = { 3: "High", 2: "Mid", 1: "Low" };
  for (const level of [1, 2, 3]) {
    const y = yFor(level);
    svg.append(
      el("line", {
        x1: padL,
        y1: y,
        x2: width - padR,
        y2: y,
        class: "chart-grid",
      }),
    );
    svg.append(
      el(
        "text",
        {
          x: padL - 10,
          y: y + 4,
          "text-anchor": "end",
          class: "chart-axis-label",
        },
        levelLabels[level],
      ),
    );
  }

  // Active day crosshair guide (hidden until hovered/tapped/focused)
  const guideLine = el("line", {
    x1: padL,
    y1: padT - 8,
    x2: padL,
    y2: height - padB,
    class: "chart-active-guide",
    visibility: "hidden",
  });
  svg.append(guideLine);

  // Adaptive x-axis label stride so 14/30/60/90-day labels stay clean & non-overlapping
  const labelStep = Math.max(1, Math.ceil(series.length / 7));
  const lastIdx = series.length - 1;
  const dotR = series.length > 50 ? 2.5 : series.length > 24 ? 3.2 : 4;
  const medR = series.length > 50 ? 2.5 : 3.5;

  // Med-day subtle top band ticks + x-axis labels
  series.forEach((pt, idx) => {
    const x = xFor(idx);
    if (pt.med_status === "taken" || pt.med_status === "half") {
      svg.append(
        el("circle", {
          cx: x,
          cy: 10,
          r: pt.med_status === "half" ? Math.max(2, medR - 0.8) : medR,
          class: "chart-med-dot",
        }),
      );
    }
    const isEdge = idx === 0 || idx === lastIdx;
    const isTick = idx % labelStep === 0 && lastIdx - idx >= Math.ceil(labelStep / 2);
    if (isEdge || isTick) {
      svg.append(
        el(
          "text",
          {
            x,
            y: height - 8,
            "text-anchor": "middle",
            class: "chart-axis-label",
          },
          shortDate(pt.date),
        ),
      );
    }
  });

  const drawLine = (key, lineClass, dotClass) => {
    let pathD = "";
    let penDown = false;
    series.forEach((pt, idx) => {
      const val = pt[key];
      if (val == null) {
        penDown = false;
        return;
      }
      const x = xFor(idx);
      const y = yFor(val);
      pathD += `${penDown ? "L" : "M"}${x.toFixed(1)},${y.toFixed(1)} `;
      penDown = true;
    });
    if (pathD) {
      svg.append(el("path", { d: pathD.trim(), class: `chart-line ${lineClass}` }));
    }
    series.forEach((pt, idx) => {
      const val = pt[key];
      if (val == null) return;
      svg.append(
        el("circle", {
          cx: xFor(idx),
          cy: yFor(val),
          r: dotR,
          class: `chart-dot ${dotClass}`,
        }),
      );
    });
  };

  if (showEnergy) {
    drawLine("energy", "line-energy", "dot-energy");
  }
  drawLine("focus", "line-focus", "dot-focus");
  drawLine("mood", "line-mood", "dot-mood");

  // Interactive HTML tooltip popover (works on hover, touch tap, and keyboard focus)
  const tooltip = document.createElement("div");
  tooltip.className = "chart-tooltip";
  tooltip.setAttribute("role", "status");
  tooltip.hidden = true;

  let activeIdx = -1;
  let pinnedIdx = -1;

  const hideTooltip = () => {
    activeIdx = -1;
    pinnedIdx = -1;
    tooltip.hidden = true;
    guideLine.setAttribute("visibility", "hidden");
  };

  const showTooltipFor = (idx, { pin = false } = {}) => {
    const pt = series[idx];
    if (!pt) return;
    activeIdx = idx;
    if (pin) pinnedIdx = idx;

    const x = xFor(idx);
    guideLine.setAttribute("x1", String(x));
    guideLine.setAttribute("x2", String(x));
    guideLine.setAttribute("visibility", "visible");

    tooltip.replaceChildren();
    const head = document.createElement("div");
    head.className = "chart-tooltip-head";
    const dateEl = document.createElement("strong");
    dateEl.textContent = prettyDate(pt.date);
    head.append(dateEl);
    if (pt.med_status === "taken" || pt.med_status === "half") {
      const mb = document.createElement("span");
      mb.className = "badge badge-accent";
      const names = Array.isArray(pt.med_names_taken) ? pt.med_names_taken.filter(Boolean) : [];
      if (names.length) {
        const joined = names.join(" + ");
        mb.textContent = joined.length > 28 ? `${names.length} meds` : joined;
        mb.title = joined;
      } else {
        mb.textContent = pt.med_status === "half" ? "Half med" : "Med day";
      }
      head.append(mb);
    } else if (pt.med_status === "none") {
      const mb = document.createElement("span");
      mb.className = "badge";
      mb.textContent = "No med";
      head.append(mb);
    }
    tooltip.append(head);

    const metrics = document.createElement("div");
    metrics.className = "chart-tooltip-metrics num";
    const parts = [];
    if (pt.focus != null) parts.push(`Focus ${pt.focus}/3`);
    if (pt.mood != null) parts.push(`Mood ${pt.mood}/3`);
    if (pt.energy != null) parts.push(`Energy ${pt.energy}/3`);
    if (pt.pulse_count) parts.push(`${pt.pulse_count} ${pt.pulse_count === 1 ? "entry" : "entries"}`);
    metrics.textContent = parts.join(" · ") || "Logged day";
    tooltip.append(metrics);

    if (typeof onSelectDate === "function") {
      const foot = document.createElement("div");
      foot.className = "chart-tooltip-foot";
      const jumpBtn = document.createElement("button");
      jumpBtn.type = "button";
      jumpBtn.className = "inline-link-btn";
      jumpBtn.textContent = "View day's entries →";
      jumpBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        onSelectDate(pt.date);
      });
      foot.append(jumpBtn);
      tooltip.append(foot);
    }

    tooltip.hidden = false;
    const stageW = stage.clientWidth || width;
    const tipW = tooltip.offsetWidth || 180;
    const anchorX = (x / width) * stageW;
    const maxLeft = Math.max(4, stageW - tipW - 4);
    const clampedLeft = Math.max(4, Math.min(maxLeft, anchorX - tipW / 2));
    tooltip.style.left = `${Math.round(clampedLeft)}px`;
  };

  // Interactive hit columns per day with logged data
  const colW = series.length <= 1 ? innerW : innerW / (series.length - 1);
  const hitLayer = el("g", { class: "chart-hit-layer" });

  series.forEach((pt, idx) => {
    const hasPoint =
      pt.focus != null || pt.mood != null || pt.energy != null || Boolean(pt.med_status) || pt.pulse_count > 0;
    if (!hasPoint) return;

    const x = xFor(idx);
    const half = Math.max(8, Math.min(22, colW / 2));
    const rectX = Math.max(padL - 4, x - half);
    const rectW = Math.min(width - padR + 4 - rectX, half * 2);

    const labelParts = [prettyDate(pt.date)];
    if (pt.focus != null) labelParts.push(`Focus ${pt.focus} of 3`);
    if (pt.mood != null) labelParts.push(`Mood ${pt.mood} of 3`);
    if (pt.energy != null) labelParts.push(`Energy ${pt.energy} of 3`);
    if (pt.med_status === "taken" || pt.med_status === "half") labelParts.push("Med day");

    const hit = el("rect", {
      x: rectX.toFixed(1),
      y: padT - 10,
      width: Math.max(10, rectW).toFixed(1),
      height: height - padT - padB + 14,
      class: "chart-hit-col",
      tabindex: "0",
      role: "button",
      "aria-label": `${labelParts.join(", ")}. Activate to open day's entries.`,
    });

    let lastPointerType = "";
    hit.addEventListener("pointerdown", (ev) => {
      lastPointerType = ev.pointerType || "";
    });
    hit.addEventListener("pointerenter", (ev) => {
      if (ev.pointerType === "mouse") {
        showTooltipFor(idx, { pin: false });
      }
    });
    hit.addEventListener("focus", () => {
      if (lastPointerType === "touch") return;
      showTooltipFor(idx, { pin: false });
    });
    hit.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const isTouch = ev.pointerType === "touch" || ev.pointerType === "pen" || window.matchMedia("(pointer: coarse)").matches;
      if (isTouch && pinnedIdx !== idx) {
        showTooltipFor(idx, { pin: true });
        return;
      }
      if (typeof onSelectDate === "function") {
        onSelectDate(pt.date);
      } else {
        showTooltipFor(idx, { pin: true });
      }
    });
    hit.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" || ev.key === " ") {
        ev.preventDefault();
        if (typeof onSelectDate === "function") onSelectDate(pt.date);
      } else if (ev.key === "Escape") {
        hideTooltip();
      }
    });

    hitLayer.append(hit);
  });

  svg.append(hitLayer);

  svg.addEventListener("click", () => {
    if (pinnedIdx !== -1) hideTooltip();
  });
  stage.addEventListener("pointerleave", (ev) => {
    if (ev.pointerType === "mouse" && pinnedIdx === -1) {
      hideTooltip();
    }
  });
  stage.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape" && activeIdx !== -1) hideTooltip();
  });

  stage.append(svg, tooltip);
  container.append(stage);

  const legend = document.createElement("div");
  legend.className = "chart-legend";
  const legendItems = [
    ["swatch-focus", "Focus"],
    ["swatch-mood", "Mood"],
  ];
  if (showEnergy) legendItems.push(["swatch-energy", "Energy"]);
  legendItems.push(["swatch-med", "Med day (top dot)"]);

  for (const [cls, label] of legendItems) {
    const item = document.createElement("span");
    item.className = "legend-item";
    const sw = document.createElement("span");
    sw.className = `legend-swatch ${cls}`;
    item.append(sw, document.createTextNode(label));
    legend.append(item);
  }
  const hint = document.createElement("span");
  hint.className = "muted tiny";
  hint.style.marginInlineStart = "auto";
  hint.textContent = "Hover or tap a day to inspect · Click to view entries";
  legend.append(hint);
  container.append(legend);
}
