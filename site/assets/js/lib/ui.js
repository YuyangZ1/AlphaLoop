// Building blocks shared by sections: headers, stat tiles, cards.

import { h } from "./chart.js";

export function sectionHeader(el, { index, eyebrow, title, lede }) {
  const head = h("header", { class: "section-head" },
    h("div", { class: "eyebrow" }, h("span", { class: "eyebrow-index", text: index }), h("span", { text: eyebrow })),
    h("h2", { text: title }),
  );
  if (lede) head.append(h("p", { class: "lede", text: lede }));
  el.append(head);
  return head;
}

// tiles: [{ label, value, note? }]
export function statTiles(tiles, cls = "") {
  const grid = h("div", { class: `tiles ${cls}` });
  for (const t of tiles) {
    grid.append(h("div", { class: "tile" },
      h("div", { class: "tile-label", text: t.label }),
      h("div", { class: "tile-value", text: t.value }),
      t.note ? h("div", { class: "tile-note", text: t.note }) : null,
    ));
  }
  return grid;
}

export function card(title, ...children) {
  const c = h("div", { class: "card" });
  if (title) c.append(h("h3", { class: "card-title", text: title }));
  for (const ch of children) if (ch) c.append(ch);
  return c;
}

export function chips(items, cls = "") {
  const ul = h("ul", { class: `chips ${cls}` });
  for (const it of items) ul.append(h("li", { text: it }));
  return ul;
}

// Accessible segmented control. options: [{ value, label }]
export function segmented(name, options, value, onChange) {
  const group = h("div", { class: "segmented", role: "radiogroup", "aria-label": name });
  const buttons = options.map((o) => {
    const b = h("button", { type: "button", role: "radio", text: o.label });
    b.addEventListener("click", () => select(o.value));
    group.append(b);
    return [o.value, b];
  });
  function select(v) {
    for (const [val, b] of buttons) {
      b.setAttribute("aria-checked", String(val === v));
      b.tabIndex = val === v ? 0 : -1;
    }
    onChange(v);
  }
  group.addEventListener("keydown", (ev) => {
    if (ev.key !== "ArrowLeft" && ev.key !== "ArrowRight") return;
    const i = buttons.findIndex(([, b]) => b.getAttribute("aria-checked") === "true");
    const j = (i + (ev.key === "ArrowRight" ? 1 : buttons.length - 1)) % buttons.length;
    select(buttons[j][0]);
    buttons[j][1].focus();
  });
  select(value);
  return group;
}

// The second layer of a section: tables, notes and secondary charts, closed by
// default so the section reads as headline, tiles and one main chart.
// `what` names what is inside, e.g. "metrics table, holdings". Charts inside
// draw on open: they size themselves with a ResizeObserver.
export function more(what, children, open = false) {
  const body = h("div", { class: "more-body" });
  for (const ch of children) if (ch) body.append(ch);
  const d = h("details", { class: "more" },
    h("summary", {},
      h("span", { class: "more-label" },
        h("span", { class: "more-show", text: "Show details" }),
        h("span", { class: "more-hide", text: "Hide details" })),
      h("span", { class: "more-what", text: what })),
    body);
  d.open = open;
  return d;
}

// Backtest windows in display order: out-of-sample, the second out-of-sample
// window, in-sample. items: [{ id, ... }]
export function windowOrder(items) {
  const rank = { oos: 0, oos2: 1, is: 2 };
  return [...items].sort((a, b) => (rank[a.id] ?? 9) - (rank[b.id] ?? 9));
}
