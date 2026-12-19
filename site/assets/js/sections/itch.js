// Real exchange data: a full NASDAQ TotalView-ITCH day replayed through the
// engine's books. Data: data/itch.json, parsed from docs/cpp/BENCHMARKS.md
// and docs/cpp/DECISIONS.md (D-021, D-022). Whole-day aggregates only.

import { h, barChart } from "../lib/chart.js";
import { num, int } from "../lib/format.js";
import { sectionHeader, statTiles, card, more } from "../lib/ui.js";

function dayLabel(iso) {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d)).toLocaleDateString("en-US", { year: "numeric", month: "long", day: "numeric", timeZone: "UTC" });
}

function millions(v) {
  return `${num(v / 1e6, 1)}M`;
}

function table(cls, head, rows) {
  const t = h("table", { class: `metrics ${cls}` });
  t.append(h("thead", {}, h("tr", {}, ...head.map((c, i) => h("th", { scope: "col", text: c })))));
  const body = h("tbody");
  for (const r of rows) {
    body.append(h("tr", r.highlight ? { class: "is-chosen" } : {},
      ...r.cells.map((c, i) => (i ? h("td", { text: c }) : h("th", { scope: "row", text: c })))));
  }
  t.append(body);
  return h("div", { class: "table-scroll table-scroll--open" }, t);
}

export default {
  id: "itch",
  nav: "Real data",
  data: ["itch"],
  render(el, { itch }) {
    const opt = itch.books.find((b) => b.book === "OrderBook" && b.window === itch.default_window);
    const base = itch.books.find((b) => b.book === "MapOrderBook");
    const market = itch.queue.find((q) => q.session === "Market hours");
    const below = itch.queue.reduce((s, q) => s + q.below, 0);

    sectionHeader(el, {
      index: "06",
      eyebrow: "Real exchange data",
      title: "A full NASDAQ trading day, rebuilt order by order",
      lede:
        `Every add, execution, cancel, delete and replace that NASDAQ published on ${dayLabel(itch.day)} ` +
        `(TotalView-ITCH 5.0) is replayed through the engine's books: ${int(itch.messages)} messages across ` +
        `${int(itch.instruments)} instruments, up to ${int(itch.peak_orders)} orders resting at once. ` +
        "The exchange reports which order each execution hit, so the rebuilt queues can be checked against its own matching.",
    });

    el.append(statTiles([
      { label: "Messages replayed", value: millions(itch.messages), note: `every one applied · ${int(itch.instruments)} books, all empty at the close` },
      { label: "Speed on the real day", value: `${num(base.seconds / opt.seconds, 1)}×`, note: `the std::map baseline · ${num(opt.mops, 2)}M vs ${num(base.mops, 2)}M messages/s` },
      { label: "Executions first in the queue", value: `${num(market.first_pct, 3)}%`, note: `of ${millions(market.executions)} in market hours · ${below === 0 ? "none" : int(below)} below the best price` },
      { label: "Book differences", value: String(itch.checks.differences), note: `optimized vs baseline book · ${int(itch.checks.comparisons)} comparisons` },
    ]));

    const label = (b) => (b.book === "MapOrderBook" ? "std::map baseline" : `Window ${int(b.window)}`);
    const sub = (b) => (b.book === "MapOrderBook" ? "sorted map of levels" : (b.window === itch.default_window ? "default" : "levels per side"));
    const ordered = [...itch.books.filter((b) => b.book !== "MapOrderBook"), base];
    const speed = card("Time to apply the whole day, books alone");
    barChart(speed, {
      items: ordered.map((b) => ({ label: label(b), sub: sub(b), value: b.seconds })),
      format: (v) => `${num(v, 1)} s`,
      color: "var(--series-1)",
      accent: ordered.indexOf(opt),
      valueHeader: "Seconds",
      seriesName: "Time",
      narrowLabelWidth: 132,
      label: "Seconds to apply the day's book messages, by price-level window and for the std::map baseline",
      tableCaption: "Show values",
    });
    speed.append(h("p", { class: "card-note", text:
      "Lower is better. A small window moves with the market too often; a large one costs memory per book. " +
      "From 1,024 to 4,096 levels the speed is flat, and 1,024 uses the least memory, so it is the default." }));

    const [p50, p99, p999] = [0, 1, 2];
    const ci = itch.latency.columns.findIndex((c) => c.startsWith("OrderBook") && c.includes(int(itch.default_window)));
    const mi = itch.latency.columns.indexOf("MapOrderBook");
    const lat = card("Latency per message, nanoseconds",
      table("metrics--itch metrics--itch-latency",
        ["Message", "p50", "p99", "p99.9", "Baseline p99.9"],
        itch.latency.rows.map((r) => ({ cells: [
          r.message,
          int(r.values[ci][p50]), int(r.values[ci][p99]), int(r.values[ci][p999]), int(r.values[mi][p999]),
        ] }))),
      h("p", { class: "card-note", text:
        `Optimized book with the default window, one clock read around every message; the baseline's p99.9 for comparison. ` +
        "Values are multiples of the 41.67 ns clock step." }));

    el.append(h("div", { class: "grid grid--charts" }, speed));

    const queue = card("Was the executed order first in the queue?",
      table("metrics--itch metrics--itch-queue",
        ["Session", "Executions", "First at the best", "Behind others", "Below the best"],
        itch.queue.map((q) => ({ highlight: q.session === "Market hours", cells: [
          q.session, int(q.executions), `${num(q.first_pct, q.first_pct === 100 ? 0 : 3)}%`, int(q.behind), int(q.below),
        ] }))),
      h("p", { class: "card-note", text:
        "Before each execution the rebuilt book says where the executed order stands. Under price-time priority it " +
        "is always the first at its side's best price. Most of the exceptions were filled in the same match and " +
        "reported after the orders behind them. Executions at a stated price, mostly the opening and closing " +
        "crosses, do not fill in queue order and are counted apart." }));

    el.append(more("latency by message, the queue audit, method", [
      h("div", { class: "grid grid--charts" }, lat),
      h("div", { class: "grid grid--charts" }, queue),
      h("div", { class: "grid grid--3 notes" },
      note("What is replayed",
        "The feed is applied as published, without re-matching: one book per instrument, orders keyed by the " +
        "exchange's reference. Every message must land; the live-order count is checked against the books every hour."),
      note("How it is measured",
        "The day is decoded first, untimed; only applying it to the books is timed. Single thread, Apple M1, " +
        "Clang -O3, median of three runs alternating between configurations."),
      note("How it is verified",
        `The optimized book and the std::map baseline replay the day side by side and are compared level by level at ` +
        `${itch.checks.checkpoints} checkpoints. The raw feed stays local; this page shows whole-day totals only.`),
      ),
    ]));
  },
};

function note(title, text) {
  return h("div", { class: "note" }, h("h3", { text: title }), h("p", { text }));
}
