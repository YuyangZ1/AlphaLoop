// Real exchange data: NASDAQ TotalView-ITCH days replayed through the
// engine's books, twenty days (D-023), one in detail, and one on several
// cores (D-025). Data: data/itch.json,
// parsed from docs/cpp/BENCHMARKS.md and docs/cpp/DECISIONS.md (D-021, D-022).
// Whole-day aggregates only.

import { h, barChart, dotStrip } from "../lib/chart.js";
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
    const days = itch.days;
    const total = days.reduce((s, d) => s + d.messages, 0);
    const speeds = days.map((d) => d.speedup);
    const firsts = days.map((d) => d.first_pct);
    const years = `${days[0].day.slice(0, 4)}–${days[days.length - 1].day.slice(0, 4)}`;
    const most = days.reduce((a, d) => (d.messages > a.messages ? d : a));

    sectionHeader(el, {
      index: "06",
      eyebrow: "Real exchange data",
      title: `${days.length} NASDAQ trading days, rebuilt order by order`,
      lede:
        `Every add, execution, cancel, delete and replace that NASDAQ published (TotalView-ITCH 5.0) on ${days.length} ` +
        `trading days from ${years.replace("–", " to ")} is replayed through the engine's books: ${num(total / 1e9, 1)} billion book messages, ` +
        `up to ${millions(most.messages)} messages and ${int(Math.max(...days.map((d) => d.books)))} instruments in a single day. ` +
        "The exchange reports which order each execution hit, so the rebuilt queues can be checked against its own matching.",
    });

    el.append(statTiles([
      { label: "Messages replayed", value: `${num(total / 1e9, 1)}B`, note: `${days.length} days · every one applied, every book empty at each close` },
      { label: "Speed on real data", value: `${num(Math.min(...speeds), 1)}–${num(Math.max(...speeds), 1)}×`, note: "the std::map baseline, on every day" },
      { label: "Executions first in the queue", value: `${num(Math.min(...firsts), 1)}%+`, note: "plain executions in market hours, on every day" },
      { label: "Book differences", value: String(days.reduce((s, d) => s + d.differences, 0)), note: `optimized vs baseline book · ${num(days.reduce((s, d) => s + d.comparisons, 0) / 1e6, 1)}M comparisons` },
    ]));

    const dayItems = days.map((d) => ({ label: dayLabel(d.day), sub: `${millions(d.messages)} messages`, value: d.speedup }));
    const lo = Math.floor(Math.min(...speeds) * 2) / 2;
    const hi = Math.ceil((Math.max(...speeds) + 0.01) * 2) / 2;
    const strip = card("Speed-up over the std::map baseline, one dot per day");
    dotStrip(strip, {
      items: dayItems,
      format: (v) => `${num(v, 2)}×`,
      tickFormat: (v) => `${num(v, 1)}×`,
      color: "var(--series-1)",
      domain: [lo, hi],
      ticks: Array.from({ length: Math.round((hi - lo) / 0.5) + 1 }, (_, i) => lo + i * 0.5),
      bin: 0.05,
      labelHeader: "Day",
      valueHeader: "Speed-up",
      seriesName: "Speed-up",
      label: `Speed-up of the optimized book over the std::map baseline on each of ${days.length} days, from ${num(Math.min(...speeds), 2)}× to ${num(Math.max(...speeds), 2)}×`,
      tableCaption: "Show values",
    });
    strip.append(h("p", { class: "card-note", text:
      "Books alone, median of three alternating runs per book and day. The recent days carry more instruments and " +
      "resting orders, and gain a little less." }));
    const cores = itch.cores.books_alone;
    const four = cores.find((c) => c.threads === 4);
    const multi = card("On several cores, books split by instrument");
    barChart(multi, {
      items: cores.map((c) => ({ label: `${c.threads} ${c.threads === 1 ? "thread" : "threads"}`, sub: `${num(c.seconds, 1)} s`, value: c.speedup })),
      format: (v) => `${num(v, 2)}×`,
      color: "var(--series-1)",
      accent: cores.indexOf(four),
      valueHeader: "Speed-up",
      labelHeader: "Threads",
      seriesName: "Speed-up",
      narrowLabelWidth: 132,
      label: `Speed-up of the books on ${dayLabel(itch.day)} with the instruments split across threads: ${cores.map((c) => `${c.threads} threads ${num(c.speedup, 2)}×`).join(", ")}`,
      tableCaption: "Show values",
    });
    multi.append(h("p", { class: "card-note", text:
      `Each instrument's book changes only with its own messages, so the books run on separate threads. ` +
      `Every one of the day's ${int(itch.cores.verified_instruments)} instruments ends identical to the single-threaded replay. ` +
      "Books alone, median of three rounds; Apple M1, four performance and four efficiency cores." }));
    el.append(h("div", { class: "grid grid--charts" }, strip, multi));

    const byDay = card("Speed-up by day");
    barChart(byDay, {
      items: dayItems,
      format: (v) => `${num(v, 2)}×`,
      color: "var(--series-1)",
      valueHeader: "Speed-up",
      labelHeader: "Day",
      seriesName: "Speed-up",
      narrowLabelWidth: 132,
      label: "Speed-up of the optimized book over the std::map baseline on each of the replayed days",
      tableCaption: "Show values",
    });

    const dayTable = card("Every day, checked",
      table("metrics--itch metrics--itch-days",
        ["Day", "Book messages", "Books", "Peak resting orders", "First at the best", "Differences"],
        days.map((d) => ({ cells: [
          d.day, int(d.messages), int(d.books), int(d.peak_orders), `${num(d.first_pct, 3)}%`, int(d.differences),
        ] }))),
      h("p", { class: "card-note", text:
        "First at the best: plain executions in market hours that hit the first order in the rebuilt queue at the best price. " +
        "Differences: hourly full-depth comparisons of the optimized book against the baseline." }));

    const market = itch.queue.find((q) => q.session === "Market hours");
    const label = (b) => (b.book === "MapOrderBook" ? "std::map baseline" : `Window ${int(b.window)}`);
    const sub = (b) => (b.book === "MapOrderBook" ? "sorted map of levels" : (b.window === itch.default_window ? "default" : "levels per side"));
    const ordered = [...itch.books.filter((b) => b.book !== "MapOrderBook"), base];
    const speed = card(`Time to apply ${dayLabel(itch.day)}, books alone`);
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

    el.append(more("every day, 30 January 2019 in detail, method", [
      h("div", { class: "grid grid--charts" }, byDay),
      h("div", { class: "grid grid--charts" }, dayTable),
      h("p", { class: "card-note", text: `One day in detail, ${dayLabel(itch.day)}: ${int(itch.messages)} messages, ` +
        `${int(itch.instruments)} instruments, up to ${int(itch.peak_orders)} orders resting at once; ` +
        `${num(market.first_pct, 3)}% of ${millions(market.executions)} executions in market hours first in the queue.` }),
      h("div", { class: "grid grid--charts" }, speed),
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
