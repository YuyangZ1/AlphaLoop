// Small SVG chart kit: a time-series line chart, horizontal bar charts, a dot strip and a heatmap.
// All redraw on resize, carry a hover/focus tooltip, a legend for two or more
// series, and a data table behind a <details> toggle so no value is hover-only.

import { linearScale, niceDomain, monthTicks, nearestIndex } from "./scale.js";
import { date as fmtDate } from "./format.js";

const SVG_NS = "http://www.w3.org/2000/svg";

export function svg(tag, attrs = {}, parent) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  if (parent) parent.appendChild(node);
  return node;
}

export function h(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else node.setAttribute(k, v);
  }
  for (const c of children) if (c != null) node.append(c);
  return node;
}

function onResize(el, draw) {
  let last = 0;
  const ro = new ResizeObserver(() => {
    const w = Math.round(el.clientWidth);
    if (w && w !== last) {
      last = w;
      draw(w);
    }
  });
  ro.observe(el);
}

function legend(series) {
  const ul = h("ul", { class: "legend" });
  for (const s of series) {
    const key = h("span", { class: `key${s.dash ? " key--dash" : ""}` });
    key.style.setProperty("--c", s.color);
    ul.append(h("li", {}, key, h("span", { text: s.name })));
  }
  return ul;
}

function tableView(caption, head, rows) {
  const table = h("table", { class: "data-table" });
  const thead = h("tr");
  for (const c of head) thead.append(h("th", { text: c, scope: "col" }));
  table.append(h("thead", {}, thead));
  const tbody = h("tbody");
  for (const r of rows) {
    const tr = h("tr");
    r.forEach((c, i) => tr.append(h(i === 0 ? "th" : "td", { text: c, ...(i === 0 ? { scope: "row" } : {}) })));
    tbody.append(tr);
  }
  table.append(tbody);
  return h("details", { class: "table-view" }, h("summary", { text: caption }), h("div", { class: "table-scroll" }, table));
}

// ---------------------------------------------------------------------------
// Line chart over trading days
//
// opts: { dates, series: [{ name, values, color, dash?, area? }],
//         format(v), height?, zero?: true to always include 0,
//         label: accessible name, tableCaption }
// ---------------------------------------------------------------------------
export function lineChart(container, opts) {
  const { dates, series, format, height = 280 } = opts;
  const frame = h("div", { class: "chart" });
  const plot = h("div", { class: "chart-plot" });
  const tip = h("div", { class: "tooltip", role: "status", "aria-live": "polite" });
  plot.append(tip);
  if (series.length > 1) frame.append(legend(series));
  frame.append(plot);
  frame.append(
    tableView(
      opts.tableCaption || "Show data",
      ["Date", ...series.map((s) => s.name)],
      dates.map((d, i) => [d, ...series.map((s) => format(s.values[i]))]),
    ),
  );
  container.append(frame);

  const all = series.flatMap((s) => s.values);
  let min = Math.min(...all);
  let max = Math.max(...all);
  if (opts.zero) {
    min = Math.min(min, 0);
    max = Math.max(max, 0);
  }
  const { domain, ticks, step } = niceDomain(min, max, 4);
  const tickDigits = decimalsOf(step * (opts.tickUnit ?? 1));

  let state = null;

  function draw(width) {
    plot.querySelector("svg")?.remove();
    const m = { top: 12, right: 92, bottom: 30, left: 52 };
    const x = linearScale([0, dates.length - 1], [m.left, width - m.right]);
    const y = linearScale(domain, [height - m.bottom, m.top]);
    const root = svg("svg", {
      width, height, viewBox: `0 0 ${width} ${height}`, role: "img",
      "aria-label": opts.label, tabindex: "0", class: "chart-svg",
    });

    // grid + y ticks
    for (const t of ticks) {
      const yy = y(t);
      svg("line", { x1: m.left, x2: width - m.right, y1: yy, y2: yy, class: t === 0 && opts.zero ? "axis-zero" : "gridline" }, root);
      const lbl = svg("text", { x: m.left - 10, y: yy, class: "tick", "text-anchor": "end", "dominant-baseline": "middle" }, root);
      lbl.textContent = format(t, tickDigits);
    }
    // x ticks: month starts, skipping one that would crowd the previous label
    let lastX = -Infinity;
    for (const i of monthTicks(dates, width < 520 ? 4 : 7)) {
      if (x(i) - lastX < 56) continue;
      lastX = x(i);
      const lbl = svg("text", { x: x(i), y: height - 8, class: "tick", "text-anchor": "middle" }, root);
      lbl.textContent = fmtDate(dates[i], "month");
    }

    const xs = dates.map((_, i) => x(i));
    for (const s of series) {
      const d = s.values.map((v, i) => `${i ? "L" : "M"}${xs[i].toFixed(1)},${y(v).toFixed(1)}`).join("");
      if (s.area) {
        const base = y(Math.max(domain[0], Math.min(domain[1], 0)));
        svg("path", { d: `${d}L${xs.at(-1).toFixed(1)},${base}L${xs[0].toFixed(1)},${base}Z`, fill: s.color, "fill-opacity": 0.1, stroke: "none" }, root);
      }
      svg("path", {
        d, fill: "none", stroke: s.color, "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round",
        ...(s.dash ? { "stroke-dasharray": "5 4" } : {}),
      }, root);
    }

    // end dots + direct labels (pushed apart only if they would overlap)
    for (const s of series) {
      const ey = y(s.values.at(-1));
      svg("circle", { cx: xs.at(-1), cy: ey, r: 4, fill: s.color, class: "end-dot" }, root);
      const t = svg("text", { x: xs.at(-1) + 10, y: ey - 2, class: "end-label" }, root);
      t.textContent = format(s.values.at(-1));
      const n = svg("text", { x: xs.at(-1) + 10, y: ey + 12, class: "end-name" }, root);
      n.textContent = s.short || s.name;
    }
    separateEndLabels(root);

    // crosshair layer
    const cross = svg("line", { y1: m.top, y2: height - m.bottom, class: "crosshair", visibility: "hidden" }, root);
    const dots = series.map((s) => svg("circle", { r: 4, fill: s.color, class: "hover-dot", visibility: "hidden" }, root));
    const hit = svg("rect", { x: m.left, y: m.top, width: width - m.left - m.right, height: height - m.top - m.bottom, fill: "transparent" }, root);

    const show = (i) => {
      const xx = xs[i];
      cross.setAttribute("x1", xx);
      cross.setAttribute("x2", xx);
      cross.setAttribute("visibility", "visible");
      series.forEach((s, k) => {
        dots[k].setAttribute("cx", xx);
        dots[k].setAttribute("cy", y(s.values[i]));
        dots[k].setAttribute("visibility", "visible");
      });
      tip.replaceChildren(h("div", { class: "tooltip-date", text: fmtDate(dates[i]) }));
      for (const s of series) {
        const key = h("span", { class: `key${s.dash ? " key--dash" : ""}` });
        key.style.setProperty("--c", s.color);
        tip.append(h("div", { class: "tooltip-row" }, key, h("strong", { text: format(s.values[i]) }), h("span", { text: s.name })));
      }
      tip.classList.add("is-visible");
      const tw = tip.offsetWidth;
      tip.style.left = `${Math.min(Math.max(xx - tw / 2, 0), width - tw)}px`;
      tip.style.top = `0px`;
      state = i;
    };
    const hide = () => {
      cross.setAttribute("visibility", "hidden");
      dots.forEach((d) => d.setAttribute("visibility", "hidden"));
      tip.classList.remove("is-visible");
    };
    hit.addEventListener("pointermove", (ev) => {
      const r = root.getBoundingClientRect();
      show(nearestIndex(xs, ev.clientX - r.left));
    });
    hit.addEventListener("pointerleave", hide);
    root.addEventListener("focus", () => show(state ?? dates.length - 1));
    root.addEventListener("blur", hide);
    root.addEventListener("keydown", (ev) => {
      if (ev.key !== "ArrowLeft" && ev.key !== "ArrowRight") return;
      ev.preventDefault();
      const i = (state ?? dates.length - 1) + (ev.key === "ArrowLeft" ? -1 : 1);
      show(Math.max(0, Math.min(dates.length - 1, i)));
    });

    plot.prepend(root);
  }

  onResize(plot, draw);
}

// Decimal places needed to print a tick step exactly (2.5 -> 1, 5 -> 0).
function decimalsOf(v) {
  const s = String(Number(v.toFixed(6)));
  return s.includes(".") ? s.split(".")[1].length : 0;
}

// Pushes overlapping end-label pairs apart vertically (two series at most).
function separateEndLabels(root) {
  const labels = [...root.querySelectorAll(".end-label")];
  if (labels.length !== 2) return;
  const [a, b] = labels.map((l) => Number(l.getAttribute("y")));
  const gap = 30 - Math.abs(a - b);
  if (gap <= 0) return;
  const [upper, lower] = a < b ? [0, 1] : [1, 0];
  const names = [...root.querySelectorAll(".end-name")];
  const shift = (k, dy) => {
    for (const n of [labels[k], names[k]]) n.setAttribute("y", Number(n.getAttribute("y")) + dy);
  };
  shift(upper, -gap / 2);
  shift(lower, gap / 2);
}

// ---------------------------------------------------------------------------
// Horizontal bar chart, one series
//
// opts: { items: [{ label, sub?, value }], format(v), color, label, seriesName,
//         accent?: index of the bar to draw in the accent colour, others muted,
//         tableCaption, valueHeader, labelHeader? (default "Step"),
//         narrowLabelWidth?: label column on narrow screens (default 96 px,
//         without the sub-labels; when set, sub-labels are kept) }
// ---------------------------------------------------------------------------
export function barChart(container, opts) {
  const { items, format } = opts;
  const frame = h("div", { class: "chart" });
  const plot = h("div", { class: "chart-plot" });
  const tip = h("div", { class: "tooltip", role: "status", "aria-live": "polite" });
  plot.append(tip);
  frame.append(plot);
  frame.append(
    tableView(opts.tableCaption || "Show data", [opts.labelHeader || "Step", opts.valueHeader || "Value"],
      items.map((it) => [it.sub ? `${it.label} · ${it.sub}` : it.label, format(it.value)])),
  );
  container.append(frame);

  const max = Math.max(...items.map((it) => it.value));
  const row = 44;
  const height = items.length * row + 8;

  function draw(width) {
    plot.querySelector("svg")?.remove();
    const narrow = width < 560;
    const labelW = narrow ? (opts.narrowLabelWidth || 96) : 250;
    const m = { left: labelW, right: 76 };
    const x = linearScale([0, max], [m.left, width - m.right]);
    const root = svg("svg", { width, height, viewBox: `0 0 ${width} ${height}`, role: "img", "aria-label": opts.label, class: "chart-svg" });
    svg("line", { x1: m.left, x2: m.left, y1: 0, y2: height - 4, class: "axis-zero" }, root);

    items.forEach((it, i) => {
      const yy = i * row + 8;
      const g = svg("g", { class: "bar", tabindex: "0", role: "img", "aria-label": `${it.label}: ${format(it.value)}` }, root);
      const name = svg("text", { x: 0, y: yy + 11, class: "bar-label" }, g);
      name.textContent = it.label;
      if (it.sub && (!narrow || opts.narrowLabelWidth)) {
        const sub = svg("text", { x: 0, y: yy + 27, class: "bar-sub" }, g);
        sub.textContent = it.sub;
      }
      const w = Math.max(2, x(it.value) - m.left);
      const thick = 18;
      const r = Math.min(4, w);
      const top = yy + 2;
      // square at the baseline, 4px rounded data end
      svg("path", {
        d: `M${m.left},${top}h${w - r}a${r},${r} 0 0 1 ${r},${r}v${thick - 2 * r}a${r},${r} 0 0 1 -${r},${r}h-${w - r}Z`,
        fill: opts.accent == null || opts.accent === i ? opts.color : "var(--bar-muted)",
        class: "bar-mark",
      }, g);
      const val = svg("text", { x: m.left + w + 8, y: top + thick / 2, class: "bar-value", "dominant-baseline": "middle" }, g);
      val.textContent = format(it.value);
      svg("rect", { x: 0, y: yy - 4, width, height: row - 4, fill: "transparent" }, g);

      const show = () => {
        tip.replaceChildren(
          h("div", { class: "tooltip-date", text: it.sub ? `${it.label} · ${it.sub}` : it.label }),
          h("div", { class: "tooltip-row" }, h("strong", { text: format(it.value) }), h("span", { text: opts.seriesName || "" })),
        );
        tip.classList.add("is-visible");
        tip.style.left = `${Math.min(m.left + w + 8, width - tip.offsetWidth)}px`;
        tip.style.top = `${yy + 24}px`;
        g.classList.add("is-hover");
      };
      const hide = () => {
        tip.classList.remove("is-visible");
        g.classList.remove("is-hover");
      };
      g.addEventListener("pointerenter", show);
      g.addEventListener("pointerleave", hide);
      g.addEventListener("focus", show);
      g.addEventListener("blur", hide);
    });
    plot.prepend(root);
  }

  onResize(plot, draw);
}

// ---------------------------------------------------------------------------
// Dot strip: one dot per item on a single value axis, for "how spread out are
// these values" at a glance. Dots within one bin stack upward.
//
// opts: { items: [{ label, sub?, value }], format(v), color, domain: [lo, hi],
//         ticks: [values], tickFormat?(v), bin: value width that stacks, label, seriesName,
//         tableCaption, labelHeader, valueHeader }
// ---------------------------------------------------------------------------
export function dotStrip(container, opts) {
  const { items, format } = opts;
  const frame = h("div", { class: "chart chart--strip" });
  const plot = h("div", { class: "chart-plot" });
  const tip = h("div", { class: "tooltip", role: "status", "aria-live": "polite" });
  plot.append(tip);
  frame.append(plot);
  frame.append(
    tableView(opts.tableCaption || "Show data", [opts.labelHeader || "Item", opts.valueHeader || "Value"],
      items.map((it) => [it.sub ? `${it.label} · ${it.sub}` : it.label, format(it.value)])),
  );
  container.append(frame);

  const r = 6;
  const step = 2 * r + 2;
  const stack = new Map();
  const placed = [...items].sort((a, b) => a.value - b.value).map((it) => {
    const key = Math.round(it.value / opts.bin);
    const k = stack.get(key) || 0;
    stack.set(key, k + 1);
    return { it, k, key };
  });
  const tallest = Math.max(...stack.values());
  const base = 8 + tallest * step;
  const height = base + 26;

  function draw(width) {
    plot.querySelector("svg")?.remove();
    const m = { left: 12, right: 12 };
    const x = linearScale(opts.domain, [m.left, width - m.right]);
    const root = svg("svg", { width, height, viewBox: `0 0 ${width} ${height}`, role: "img", "aria-label": opts.label, class: "chart-svg" });
    svg("line", { x1: m.left, x2: width - m.right, y1: base, y2: base, class: "gridline" }, root);
    for (const t of opts.ticks) {
      svg("line", { x1: x(t), x2: x(t), y1: base, y2: base + 4, class: "gridline" }, root);
      const lbl = svg("text", { x: x(t), y: base + 18, class: "tick", "text-anchor": "middle" }, root);
      lbl.textContent = (opts.tickFormat || format)(t);
    }
    for (const { it, k, key } of placed) {
      const cx = x(key * opts.bin);
      const cy = base - r - 2 - k * step;
      const g = svg("g", { class: "dot", tabindex: "0", role: "img", "aria-label": `${it.label}: ${format(it.value)}` }, root);
      svg("circle", { cx, cy, r, fill: opts.color, class: "dot-mark" }, g);
      svg("circle", { cx, cy, r: r + 5, fill: "transparent" }, g);
      const show = () => {
        tip.replaceChildren(
          h("div", { class: "tooltip-date", text: it.sub ? `${it.label} · ${it.sub}` : it.label }),
          h("div", { class: "tooltip-row" }, h("strong", { text: format(it.value) }), h("span", { text: opts.seriesName || "" })),
        );
        tip.classList.add("is-visible");
        tip.style.left = `${Math.max(0, Math.min(cx - tip.offsetWidth / 2, width - tip.offsetWidth))}px`;
        tip.style.top = `${Math.max(0, cy - r - 8 - tip.offsetHeight)}px`;
        g.classList.add("is-hover");
      };
      const hide = () => {
        tip.classList.remove("is-visible");
        g.classList.remove("is-hover");
      };
      g.addEventListener("pointerenter", show);
      g.addEventListener("pointerleave", hide);
      g.addEventListener("focus", show);
      g.addEventListener("blur", hide);
    }
    plot.prepend(root);
  }

  onResize(plot, draw);
}

// ---------------------------------------------------------------------------
// Horizontal bars around zero: contributions that can be positive or negative
//
// opts: { items: [{ label, sub?, value, separate? }], format(v), posColor,
//         negColor, label, seriesName, tableCaption, valueHeader }
// `separate` draws a rule above that row (to set a residual apart). Sign is
// shown by direction from the zero line, by colour, and in the value text.
// ---------------------------------------------------------------------------
export function divergingBars(container, opts) {
  const { items, format } = opts;
  const frame = h("div", { class: "chart" });
  const plot = h("div", { class: "chart-plot" });
  const tip = h("div", { class: "tooltip", role: "status", "aria-live": "polite" });
  plot.append(tip);
  frame.append(plot);
  frame.append(
    tableView(opts.tableCaption || "Show data", ["", opts.valueHeader || "Value"],
      items.map((it) => [it.sub ? `${it.label} · ${it.sub}` : it.label, format(it.value)])),
  );
  container.append(frame);

  const lo = Math.min(0, ...items.map((it) => it.value));
  const hi = Math.max(0, ...items.map((it) => it.value));
  const row = 34;
  const height = items.length * row + 8;

  function draw(width) {
    plot.querySelector("svg")?.remove();
    const labelW = width < 560 ? 104 : 150;
    // Room for the value text beyond each bar end.
    const padL = lo < 0 ? 64 : 0;
    const padR = hi > 0 ? 64 : 0;
    const x = linearScale([lo, hi], [labelW + padL, width - padR]);
    const x0 = x(0);
    const root = svg("svg", { width, height, viewBox: `0 0 ${width} ${height}`, role: "img", "aria-label": opts.label, class: "chart-svg" });

    items.forEach((it, i) => {
      const yy = i * row + 8;
      if (it.separate) svg("line", { x1: 0, x2: width, y1: yy - 5, y2: yy - 5, class: "gridline" }, root);
      const g = svg("g", { class: "bar", tabindex: "0", role: "img", "aria-label": `${it.label}: ${format(it.value)}` }, root);
      const name = svg("text", { x: 0, y: yy + 11, class: "bar-label", "dominant-baseline": "middle" }, g);
      name.textContent = it.label;

      const thick = 16;
      const top = yy + 3;
      const w = Math.max(2, Math.abs(x(it.value) - x0));
      const r = Math.min(4, w);
      const neg = it.value < 0;
      // square at the zero line, 4px rounded data end
      const d = neg
        ? `M${x0},${top}h-${w - r}a${r},${r} 0 0 0 -${r},${r}v${thick - 2 * r}a${r},${r} 0 0 0 ${r},${r}h${w - r}Z`
        : `M${x0},${top}h${w - r}a${r},${r} 0 0 1 ${r},${r}v${thick - 2 * r}a${r},${r} 0 0 1 -${r},${r}h-${w - r}Z`;
      svg("path", { d, fill: neg ? opts.negColor : opts.posColor, class: "bar-mark" }, g);
      const end = neg ? x0 - w - 8 : x0 + w + 8;
      const val = svg("text", { x: end, y: top + thick / 2, class: "bar-value", "dominant-baseline": "middle", "text-anchor": neg ? "end" : "start" }, g);
      val.textContent = format(it.value);
      svg("rect", { x: 0, y: yy - 2, width, height: row - 2, fill: "transparent" }, g);

      const show = () => {
        tip.replaceChildren(
          h("div", { class: "tooltip-date", text: it.sub ? `${it.label} · ${it.sub}` : it.label }),
          h("div", { class: "tooltip-row" }, h("strong", { text: format(it.value) }), h("span", { text: opts.seriesName || "" })),
        );
        tip.classList.add("is-visible");
        tip.style.left = `${Math.max(0, Math.min(neg ? end - tip.offsetWidth : end, width - tip.offsetWidth))}px`;
        tip.style.top = `${yy + 22}px`;
        g.classList.add("is-hover");
      };
      const hide = () => {
        tip.classList.remove("is-visible");
        g.classList.remove("is-hover");
      };
      g.addEventListener("pointerenter", show);
      g.addEventListener("pointerleave", hide);
      g.addEventListener("focus", show);
      g.addEventListener("blur", hide);
    });
    svg("line", { x1: x0, x2: x0, y1: 2, y2: height - 2, class: "axis-zero" }, root);
    plot.prepend(root);
  }

  onResize(plot, draw);
}

// ---------------------------------------------------------------------------
// Heatmap over a grid of parameters, one sequential colour scale
//
// opts: { rows: [label], cols: [label], values: [[v | null]], color(v),
//         format(v), rowTitle, colTitle, highlight?: [row, col],
//         details(r, c) -> [[value, name]] for the tooltip and table,
//         cellLabel(r, c), label, tableCaption, tableHead }
// ---------------------------------------------------------------------------
export function heatmap(container, opts) {
  const { rows, cols, values, format } = opts;
  const frame = h("div", { class: "chart" });
  const plot = h("div", { class: "chart-plot" });
  const tip = h("div", { class: "tooltip", role: "status", "aria-live": "polite" });
  plot.append(tip);
  frame.append(plot);
  const tableRows = [];
  rows.forEach((_, r) => cols.forEach((_, c) => {
    tableRows.push([opts.cellLabel(r, c), ...opts.details(r, c).map(([v]) => v)]);
  }));
  frame.append(tableView(opts.tableCaption || "Show data", opts.tableHead, tableRows));
  container.append(frame);

  const cellH = 26;
  const gap = 2;
  const m = { top: 8, right: 8, bottom: 44, left: 62 };
  const height = m.top + rows.length * cellH + m.bottom;

  function draw(width) {
    plot.querySelector("svg")?.remove();
    const cellW = (width - m.left - m.right) / cols.length;
    const root = svg("svg", { width, height, viewBox: `0 0 ${width} ${height}`, role: "img", "aria-label": opts.label, class: "chart-svg heatmap" });

    rows.forEach((label, r) => {
      const t = svg("text", { x: m.left - 10, y: m.top + r * cellH + cellH / 2, class: "tick", "text-anchor": "end", "dominant-baseline": "middle" }, root);
      t.textContent = label;
    });
    const step = cellW < 34 ? 2 : 1;
    cols.forEach((label, c) => {
      if (c % step) return;
      const t = svg("text", { x: m.left + c * cellW + cellW / 2, y: m.top + rows.length * cellH + 16, class: "tick", "text-anchor": "middle" }, root);
      t.textContent = label;
    });
    const xt = svg("text", { x: m.left + (width - m.left - m.right) / 2, y: height - 6, class: "axis-title", "text-anchor": "middle" }, root);
    xt.textContent = opts.colTitle;
    const yt = svg("text", { x: 12, y: m.top + (rows.length * cellH) / 2, class: "axis-title", "text-anchor": "middle", transform: `rotate(-90 12 ${m.top + (rows.length * cellH) / 2})` }, root);
    yt.textContent = opts.rowTitle;

    const ring = svg("rect", { class: "heat-hover", rx: 4, fill: "none", visibility: "hidden" });
    rows.forEach((_, r) => cols.forEach((_, c) => {
      const v = values[r][c];
      const x = m.left + c * cellW;
      const y = m.top + r * cellH;
      const g = svg("g", { class: "heat-cell", tabindex: "0", role: "img", "aria-label": `${opts.cellLabel(r, c)}: ${v == null ? "no result" : format(v)}` }, root);
      svg("rect", {
        x: x + gap / 2, y: y + gap / 2, width: Math.max(1, cellW - gap), height: cellH - gap, rx: 3,
        fill: v == null ? "var(--bar-muted)" : opts.color(v),
      }, g);
      const show = () => {
        tip.replaceChildren(
          h("div", { class: "tooltip-date", text: opts.cellLabel(r, c) }),
          ...opts.details(r, c).map(([val, name]) => h("div", { class: "tooltip-row" }, h("strong", { text: val }), h("span", { text: name }))),
        );
        tip.classList.add("is-visible");
        const left = x + cellW + 10;
        tip.style.left = `${left + tip.offsetWidth > width ? Math.max(0, x - tip.offsetWidth - 10) : left}px`;
        tip.style.top = `${Math.max(0, y - 8)}px`;
        for (const [k, val] of Object.entries({ x: x + gap / 2 - 1, y: y + gap / 2 - 1, width: cellW - gap + 2, height: cellH - gap + 2 })) ring.setAttribute(k, val);
        ring.setAttribute("visibility", "visible");
      };
      const hide = () => {
        tip.classList.remove("is-visible");
        ring.setAttribute("visibility", "hidden");
      };
      g.addEventListener("pointerenter", show);
      g.addEventListener("pointerleave", hide);
      g.addEventListener("focus", show);
      g.addEventListener("blur", hide);
    }));

    if (opts.highlight) {
      const [r, c] = opts.highlight;
      svg("rect", { x: m.left + c * cellW + gap / 2 - 1, y: m.top + r * cellH + gap / 2 - 1, width: cellW - gap + 2, height: cellH - gap + 2, rx: 4, class: "heat-chosen" }, root);
    }
    root.append(ring);
    plot.prepend(root);
  }

  onResize(plot, draw);
}
