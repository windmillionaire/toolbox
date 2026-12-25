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

function fmtMetric(val) {
  const n = Number(val);
  return Number.isFinite(n) ? n.toFixed(2) : "—";
}

function diamondPoints(cx, cy, r) {
  return `${cx.toFixed(1)},${(cy - r).toFixed(1)} ${(cx + r).toFixed(1)},${cy.toFixed(1)} ${cx.toFixed(1)},${(cy + r).toFixed(1)} ${(cx - r).toFixed(1)},${cy.toFixed(1)}`;
}

function clampTooltipPixels(stage, tooltip, anchorX, svgWidth) {
  tooltip.hidden = false;
  const stageW = stage.clientWidth || svgWidth;
  const tipW = tooltip.offsetWidth || 180;
  const pxAnchor = (anchorX / svgWidth) * stageW;
  const maxLeft = Math.max(4, stageW - tipW - 4);
  const clampedLeft = Math.max(4, Math.min(maxLeft, pxAnchor - tipW / 2));
  tooltip.style.left = `${Math.round(clampedLeft)}px`;
}

/**
 * Renders a calm, interactive Focus, Mood, and optional Energy trend SVG synced to
 * the selected timeframe window, with optional experiment check-in overlay, crash/wear-off
 * markers, hover/tap/keyboard-focus tooltips, and click-a-day navigation.
 */
export function renderTrendChart(
  container,
  fullSeries,
  windowDays = 30,
  { showEnergy = false, onSelectDate = null, overlayExperiment = null, facetLabels = null } = {},
) {
  container.replaceChildren();
  const fLbl = facetLabels?.focus?.label || "Focus";
  const mLbl = facetLabels?.mood?.label || "Mood";
  const eLbl = facetLabels?.energy?.label || "Energy";
  const fOn = facetLabels?.focus?.enabled !== false;
  const mOn = facetLabels?.mood?.enabled !== false;
  const eOn = facetLabels?.energy?.enabled !== false;
  const all = fullSeries || [];
  const days = Math.max(7, Number(windowDays) || all.length || 14);
  const series = all.slice(-days);
  const hasAny = series.some(
    (d) => (fOn && d.focus != null) || (mOn && d.mood != null) || (showEnergy && eOn && d.energy != null),
  );
  if (!hasAny) {
    const empty = document.createElement("p");
    empty.className = "muted small-note";
    empty.textContent = `Log a couple days to see your ${days}-day chart here.`;
    container.append(empty);
    return;
  }

  const expDoneSet = new Set(overlayExperiment?.done_dates || []);
  const expPartialSet = new Set(overlayExperiment?.partial_dates || []);
  const hasOverlay = Boolean(overlayExperiment && expDoneSet.size > 0);
  const hasAnyDrops = series.some((pt) => Boolean(pt.has_crash || pt.has_wear_off));

  const stage = document.createElement("div");
  stage.className = "chart-stage";

  const width = 560;
  const height = hasOverlay ? 214 : 200;
  const padL = 52;
  const padR = 26;
  const padT = hasAnyDrops ? 28 : 24;
  const padB = hasOverlay ? 40 : 32;
  const innerW = width - padL - padR;
  const innerH = height - padT - padB;

  const svg = el("svg", {
    viewBox: `0 0 ${width} ${height}`,
    class: "trend-svg",
    role: "img",
    "aria-label": `${series.length}-day ${fLbl}, ${mLbl}${showEnergy && eOn ? `, and ${eLbl}` : ""}${hasOverlay ? `, with ${overlayExperiment.title} overlay` : ""} chart`,
  });

  const yFor = (val) => padT + innerH - ((val - 1) / 2) * innerH;
  const xFor = (idx) =>
    series.length <= 1 ? padL + innerW / 2 : padL + (idx / (series.length - 1)) * innerW;

  const colW = series.length <= 1 ? innerW : innerW / (series.length - 1);

  // Subtle vertical experiment-day bands behind the lines + bottom-rail ticks
  if (hasOverlay) {
    const bandW = Math.max(4, Math.min(18, colW * 0.72));
    const tickY = height - padB + 6;
    series.forEach((pt, idx) => {
      if (!expDoneSet.has(pt.date)) return;
      const isPartial = expPartialSet.has(pt.date);
      const x = xFor(idx);
      svg.append(
        el("rect", {
          x: (x - bandW / 2).toFixed(1),
          y: padT,
          width: bandW.toFixed(1),
          height: innerH,
          rx: 2,
          class: isPartial ? "chart-exp-band chart-exp-band-partial" : "chart-exp-band",
        }),
      );
      svg.append(
        el("rect", {
          x: (x - Math.max(3, bandW / 2)).toFixed(1),
          y: tickY,
          width: Math.max(6, bandW).toFixed(1),
          height: 5,
          rx: 2.5,
          class: isPartial ? "chart-exp-tick chart-exp-tick-partial" : "chart-exp-tick",
        }),
      );
    });
  }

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
  const dropR = series.length > 50 ? 3.0 : 3.8;

  // Med-day top dots, crash/wear-off diamonds, and x-axis labels
  series.forEach((pt, idx) => {
    const x = xFor(idx);
    if (pt.med_status === "taken" || pt.med_status === "half") {
      svg.append(
        el("circle", {
          cx: x,
          cy: 9,
          r: pt.med_status === "half" ? Math.max(2, medR - 0.8) : medR,
          class: "chart-med-dot",
        }),
      );
    }
    if (pt.has_crash) {
      svg.append(
        el("polygon", {
          points: diamondPoints(x, 19, dropR),
          class: "chart-crash-marker",
        }),
      );
    } else if (pt.has_wear_off) {
      svg.append(
        el("polygon", {
          points: diamondPoints(x, 19, Math.max(2.6, dropR - 0.5)),
          class: "chart-wearoff-marker",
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

  if (showEnergy && eOn) {
    drawLine("energy", "line-energy", "dot-energy");
  }
  if (fOn) drawLine("focus", "line-focus", "dot-focus");
  if (mOn) drawLine("mood", "line-mood", "dot-mood");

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
        mb.textContent = joined.length > 28 ? `${names.length} Meds` : joined;
        mb.title = joined;
      } else {
        mb.textContent = pt.med_status === "half" ? "Half Med" : "Med Day";
      }
      head.append(mb);
    } else if (pt.med_status === "none") {
      const mb = document.createElement("span");
      mb.className = "badge";
      mb.textContent = "No Med";
      head.append(mb);
    }
    if (pt.has_crash) {
      const cb = document.createElement("span");
      cb.className = "badge badge-danger";
      cb.textContent = pt.crash_count > 1 ? `${pt.crash_count} Crashes` : "Crash";
      head.append(cb);
    } else if (pt.has_wear_off) {
      const wb = document.createElement("span");
      wb.className = "badge badge-warn";
      wb.textContent = "Wear-Off";
      head.append(wb);
    }
    tooltip.append(head);

    const metrics = document.createElement("div");
    metrics.className = "chart-tooltip-metrics num";
    const parts = [];
    if (fOn && pt.focus != null) parts.push(`${fLbl} ${fmtMetric(pt.focus)}/3`);
    if (mOn && pt.mood != null) parts.push(`${mLbl} ${fmtMetric(pt.mood)}/3`);
    if (eOn && pt.energy != null) parts.push(`${eLbl} ${fmtMetric(pt.energy)}/3`);
    if (pt.pulse_count) parts.push(`${pt.pulse_count} ${pt.pulse_count === 1 ? "entry" : "entries"}`);
    metrics.textContent = parts.join(" · ") || "Logged day";
    tooltip.append(metrics);

    if (hasOverlay && expDoneSet.has(pt.date)) {
      const expLine = document.createElement("div");
      expLine.className = "chart-tooltip-exp tiny";
      expLine.textContent = expPartialSet.has(pt.date)
        ? `◐ ${overlayExperiment.title} (partial)`
        : `✓ ${overlayExperiment.title}`;
      tooltip.append(expLine);
    }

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

    clampTooltipPixels(stage, tooltip, x, width);
  };

  // Interactive hit columns per day with logged data (or experiment check-in)
  const hitLayer = el("g", { class: "chart-hit-layer" });

  series.forEach((pt, idx) => {
    const hasPoint =
      pt.focus != null ||
      pt.mood != null ||
      pt.energy != null ||
      Boolean(pt.med_status) ||
      pt.pulse_count > 0 ||
      (hasOverlay && expDoneSet.has(pt.date));
    if (!hasPoint) return;

    const x = xFor(idx);
    const half = Math.max(8, Math.min(22, colW / 2));
    const rectX = Math.max(padL - 4, x - half);
    const rectW = Math.min(width - padR + 4 - rectX, half * 2);

    const labelParts = [prettyDate(pt.date)];
    if (fOn && pt.focus != null) labelParts.push(`${fLbl} ${pt.focus} of 3`);
    if (mOn && pt.mood != null) labelParts.push(`${mLbl} ${pt.mood} of 3`);
    if (eOn && pt.energy != null) labelParts.push(`${eLbl} ${pt.energy} of 3`);
    if (pt.med_status === "taken" || pt.med_status === "half") labelParts.push("Med day");
    if (pt.has_crash) labelParts.push("Crash logged");
    else if (pt.has_wear_off) labelParts.push("Wearing off logged");
    if (hasOverlay && expDoneSet.has(pt.date)) labelParts.push(`${overlayExperiment.title} done`);

    const hit = el("rect", {
      x: rectX.toFixed(1),
      y: padT - 12,
      width: Math.max(10, rectW).toFixed(1),
      height: height - padT - padB + 16,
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
      const isTouch =
        ev.pointerType === "touch" ||
        ev.pointerType === "pen" ||
        window.matchMedia("(pointer: coarse)").matches;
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
  const legendItems = [];
  if (fOn) legendItems.push(["swatch-focus", fLbl]);
  if (mOn) legendItems.push(["swatch-mood", mLbl]);
  if (showEnergy && eOn) legendItems.push(["swatch-energy", eLbl]);
  legendItems.push(["swatch-med", "Med day"]);
  if (hasAnyDrops) legendItems.push(["swatch-crash", "Crash / wear-off"]);
  if (hasOverlay) {
    const shortTitle =
      overlayExperiment.title.length > 26
        ? `${overlayExperiment.title.slice(0, 25)}…`
        : overlayExperiment.title;
    legendItems.push(["swatch-exp", `Exp: ${shortTitle}`]);
  }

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
  hint.textContent = "Hover or tap a day · Click to open entries";
  legend.append(hint);
  container.append(legend);
}

/**
 * Renders the Post-Dose Response Curve SVG across 2-hour post-dose buckets (0–2h … 10h+)
 * with Focus, Mood, optional Energy curves, crash/wear-off markers, and interactive tooltips.
 */
export function renderPostDoseChart(
  container,
  curveData,
  { showEnergy = false, onSelectCrash = null, facetLabels = null } = {},
) {
  container.replaceChildren();
  const fLbl = facetLabels?.focus?.label || "Focus";
  const mLbl = facetLabels?.mood?.label || "Mood";
  const eLbl = facetLabels?.energy?.label || "Energy";
  const fOn = facetLabels?.focus?.enabled !== false;
  const mOn = facetLabels?.mood?.enabled !== false;
  const eOn = facetLabels?.energy?.enabled !== false;
  const buckets = Array.isArray(curveData?.buckets) ? curveData.buckets : [];
  const hasAny = buckets.some(
    (b) => b.focus != null || b.mood != null || (showEnergy && b.energy != null) || b.drop_count > 0,
  );
  if (!curveData?.sufficient && !hasAny) {
    const empty = document.createElement("p");
    empty.className = "muted small-note";
    empty.textContent =
      "Log 'Took med' plus follow-up check-ins later the same day to map your post-dose onset, peak, and wear-off curve.";
    container.append(empty);
    return;
  }

  const stage = document.createElement("div");
  stage.className = "chart-stage";

  const width = 560;
  const height = 204;
  const padL = 52;
  const padR = 22;
  const padT = 28;
  const padB = 44;
  const innerW = width - padL - padR;
  const innerH = height - padT - padB;

  const svg = el("svg", {
    viewBox: `0 0 ${width} ${height}`,
    class: "trend-svg",
    role: "img",
    "aria-label": `Post-dose ${fLbl}, ${mLbl}${showEnergy && eOn ? `, and ${eLbl}` : ""} response curve across hours after dose`,
  });

  const yFor = (val) => padT + innerH - ((val - 1) / 2) * innerH;
  const xFor = (idx) =>
    buckets.length <= 1 ? padL + innerW / 2 : padL + ((idx + 0.5) / buckets.length) * innerW;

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

  const guideLine = el("line", {
    x1: padL,
    y1: padT - 6,
    x2: padL,
    y2: height - padB,
    class: "chart-active-guide",
    visibility: "hidden",
  });
  svg.append(guideLine);

  const hasAnyDrops = buckets.some((b) => (b.drop_count || 0) > 0);

  // X-axis bucket labels, entry counts, and crash/wear-off markers
  buckets.forEach((b, idx) => {
    const x = xFor(idx);
    svg.append(
      el(
        "text",
        {
          x,
          y: height - 22,
          "text-anchor": "middle",
          class: "chart-axis-label",
        },
        b.label,
      ),
    );
    svg.append(
      el(
        "text",
        {
          x,
          y: height - 8,
          "text-anchor": "middle",
          class: "chart-axis-sub",
        },
        b.count > 0 ? `n=${b.count}` : "—",
      ),
    );

    if (b.drop_count > 0) {
      svg.append(
        el("polygon", {
          points: diamondPoints(x, 12, 4.5),
          class: b.crash_count > 0 ? "chart-crash-marker" : "chart-wearoff-marker",
        }),
      );
      if (b.drop_count > 1) {
        svg.append(
          el(
            "text",
            {
              x: x + 9,
              y: 15,
              "text-anchor": "start",
              class: "chart-drop-count",
            },
            `×${b.drop_count}`,
          ),
        );
      }
    }
  });

  const drawCurve = (key, lineClass, dotClass) => {
    let pathD = "";
    let penDown = false;
    buckets.forEach((b, idx) => {
      const val = b[key];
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
    buckets.forEach((b, idx) => {
      const val = b[key];
      if (val == null) return;
      svg.append(
        el("circle", {
          cx: xFor(idx),
          cy: yFor(val),
          r: 4.2,
          class: `chart-dot ${dotClass}`,
        }),
      );
    });
  };

  if (showEnergy && eOn) {
    drawCurve("energy", "line-energy", "dot-energy");
  }
  if (fOn) drawCurve("focus", "line-focus", "dot-focus");
  if (mOn) drawCurve("mood", "line-mood", "dot-mood");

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
    const b = buckets[idx];
    if (!b) return;
    activeIdx = idx;
    if (pin) pinnedIdx = idx;

    const x = xFor(idx);
    guideLine.setAttribute("x1", String(x));
    guideLine.setAttribute("x2", String(x));
    guideLine.setAttribute("visibility", "visible");

    tooltip.replaceChildren();
    const head = document.createElement("div");
    head.className = "chart-tooltip-head";
    const title = document.createElement("strong");
    title.textContent = `${b.label} post-dose`;
    head.append(title);
    const cnt = document.createElement("span");
    cnt.className = "badge num";
    cnt.textContent = `${b.count} ${b.count === 1 ? "Entry" : "Entries"}`;
    head.append(cnt);
    tooltip.append(head);

    const metrics = document.createElement("div");
    metrics.className = "chart-tooltip-metrics num";
    const parts = [];
    if (fOn && b.focus != null) parts.push(`${fLbl} ${fmtMetric(b.focus)}/3`);
    if (mOn && b.mood != null) parts.push(`${mLbl} ${fmtMetric(b.mood)}/3`);
    if (eOn && b.energy != null) parts.push(`${eLbl} ${fmtMetric(b.energy)}/3`);
    metrics.textContent = parts.join(" · ") || "No ratings";
    tooltip.append(metrics);

    if (b.drop_count > 0) {
      const dropLine = document.createElement("div");
      dropLine.className = "chart-tooltip-metrics";
      const dParts = [];
      if (b.crash_count > 0) dParts.push(`${b.crash_count} crash`);
      if (b.wear_off_count > 0) dParts.push(`${b.wear_off_count} wearing off`);
      dropLine.textContent = dParts.join(" · ");
      tooltip.append(dropLine);

      if (typeof onSelectCrash === "function") {
        const foot = document.createElement("div");
        foot.className = "chart-tooltip-foot";
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "inline-link-btn";
        btn.textContent = "View crash / wear-off entries →";
        btn.addEventListener("click", (ev) => {
          ev.stopPropagation();
          onSelectCrash();
        });
        foot.append(btn);
        tooltip.append(foot);
      }
    }

    clampTooltipPixels(stage, tooltip, x, width);
  };

  const slotW = innerW / Math.max(1, buckets.length);
  const hitLayer = el("g", { class: "chart-hit-layer" });

  buckets.forEach((b, idx) => {
    if (b.count <= 0) return;
    const x = xFor(idx);
    const rectX = Math.max(padL, x - slotW / 2);
    const labelParts = [`${b.label} post-dose`, `${b.count} entries`];
    if (fOn && b.focus != null) labelParts.push(`${fLbl} ${b.focus} of 3`);
    if (mOn && b.mood != null) labelParts.push(`${mLbl} ${b.mood} of 3`);
    if (eOn && b.energy != null) labelParts.push(`${eLbl} ${b.energy} of 3`);
    if (b.drop_count > 0) labelParts.push(`${b.drop_count} crash or wear-off entries`);

    const hit = el("rect", {
      x: rectX.toFixed(1),
      y: 4,
      width: Math.max(20, slotW).toFixed(1),
      height: height - padB + 4,
      class: "chart-hit-col",
      tabindex: "0",
      role: "button",
      "aria-label": labelParts.join(", "),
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
      const isTouch =
        ev.pointerType === "touch" ||
        ev.pointerType === "pen" ||
        window.matchMedia("(pointer: coarse)").matches;
      if (isTouch && pinnedIdx !== idx) {
        showTooltipFor(idx, { pin: true });
        return;
      }
      if (b.drop_count > 0 && typeof onSelectCrash === "function") {
        onSelectCrash();
      } else {
        showTooltipFor(idx, { pin: pinnedIdx !== idx });
      }
    });
    hit.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" || ev.key === " ") {
        ev.preventDefault();
        if (b.drop_count > 0 && typeof onSelectCrash === "function") onSelectCrash();
        else showTooltipFor(idx, { pin: true });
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
  const legendItems = [];
  if (fOn) legendItems.push(["swatch-focus", fLbl]);
  if (mOn) legendItems.push(["swatch-mood", mLbl]);
  if (showEnergy && eOn) legendItems.push(["swatch-energy", eLbl]);
  if (hasAnyDrops) legendItems.push(["swatch-crash", "Crash / wear-off"]);

  for (const [cls, label] of legendItems) {
    const item = document.createElement("span");
    item.className = "legend-item";
    const sw = document.createElement("span");
    sw.className = `legend-swatch ${cls}`;
    item.append(sw, document.createTextNode(label));
    legend.append(item);
  }
  if (curveData?.peak_focus_window) {
    const pk = document.createElement("span");
    pk.className = "muted tiny";
    pk.style.marginInlineStart = "auto";
    pk.textContent = `Peak ${fLbl.toLowerCase()}: ${curveData.peak_focus_window} post-dose`;
    legend.append(pk);
  }
  container.append(legend);
}
